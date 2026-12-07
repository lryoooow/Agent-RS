from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import threading
from typing import Any

from app.mcp.types import LEGACY_VERSIONS, MAX_FRAME_BYTES, MCPCallError, MCPPrimitives, Request, response

PROTOCOL_VERSION = LEGACY_VERSIONS[0]

logger = logging.getLogger(__name__)

# G11：stderr 后台持续读取时保留的尾部字节上限（报错信息只用末尾若干 KB）。
STDERR_TAIL_LIMIT = 16 * 1024
# G10：docker kill 的等待上限；容器已退出/不存在时 docker kill 非零返回，忽略。
CONTAINER_KILL_TIMEOUT_SECONDS = 10.0


def _container_name_from_command(command: list[str]) -> str | None:
    """从命令行解析 ``--name <value>``（G10：超时按名 kill 容器用）。"""
    for index, arg in enumerate(command):
        if arg.startswith("--name="):
            value = arg.split("=", 1)[1]
            return value or None
        if arg == "--name" and index + 1 < len(command):
            return command[index + 1] or None
    return None


class StdioMCPClient(MCPPrimitives):
    def __init__(
        self,
        *,
        command: list[str],
        timeout_seconds: int,
        client_name: str,
        client_version: str,
    ) -> None:
        self.command = command
        self.timeout_seconds = timeout_seconds
        self.client_name = client_name
        self.client_version = client_version
        # G10：docker run 的本地客户端进程被 kill 并不会停止容器本体；
        # 命令带 --name 时超时/取消改为（并）按名 docker kill 容器。
        self._container_name = _container_name_from_command(command)
        # G11：stderr 持续读取后保留的尾部（报错时取用；无并发共享）。
        self._stderr_tail = bytearray()
        self._stderr_drain: asyncio.Task | None = None

    def for_invocation(self):
        """A static server may run several subprocesses concurrently, each with its own stderr."""
        return type(self)(command=self.command, timeout_seconds=self.timeout_seconds,
                          client_name=self.client_name, client_version=self.client_version)

    async def _list(self, key: str):
        result = await self.request(Request(f"{key}/list", {}, collection=key))
        return result[key]

    @staticmethod
    def _collect_page(request, page, items, cursors):
        if not request.collection:
            return page
        entries = page.get(request.collection)
        if (not isinstance(entries, list) or not all(isinstance(item, dict) for item in entries)
                or len(items) + len(entries) > 2048):
            raise MCPCallError("invalid MCP listing")
        items.extend(entries)
        cursor = page.get("nextCursor")
        if cursor is None:
            return {request.collection: items}
        if not isinstance(cursor, str) or cursor in cursors or len(cursors) >= 63:
            raise MCPCallError("invalid or excessive MCP pagination")
        cursors.add(cursor)
        request.request_id += 1
        request.params = {"cursor": cursor}
        return None

    async def request(self, request: Request) -> dict[str, Any]:
        try:
            proc = await asyncio.create_subprocess_exec(
                *self.command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=MAX_FRAME_BYTES,
            )
        except NotImplementedError:
            return await self._call_tool_sync_with_timeout(request)
        completed = False
        # G11：后台持续读取 stderr。OS 管道缓冲有限（Linux ~64KB），只写不读
        # 时子进程会在写满后阻塞，永不产出 stdout 应答——表现为"假超时"。
        self._stderr_tail = bytearray()
        drain = asyncio.create_task(self._drain_stderr(proc))
        self._stderr_drain = drain
        try:
            result = await asyncio.wait_for(
                self._handshake_and_call(proc, request),
                timeout=self.timeout_seconds,
            )
            completed = True
            return result
        except (asyncio.CancelledError, Exception) as error:
            if request.sent and isinstance(error, (asyncio.CancelledError, TimeoutError)):
                try:
                    await asyncio.wait_for(self._send(proc, self._cancel_frame(request.request_id)), timeout=0.2)
                except Exception:
                    pass
            # G10：先按名杀容器（容器退出后其占用的 stdin/stdout/stderr 管道
            # 写端关闭，stderr 读取与本地进程回收才能正常收尾），再回收本地进程。
            try:
                await self._kill_container()
            finally:
                await self._kill_process(proc)
            raise
        finally:
            drain.cancel()
            await asyncio.gather(drain, return_exceptions=True)
            self._stderr_drain = None
            if completed:
                await self._close_stdin_and_wait(proc)

    def _initialize_frame(self) -> dict:
        return {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
            "clientInfo": {"name": self.client_name, "version": self.client_version},
        }}

    @staticmethod
    def _cancel_frame(request_id: int) -> dict:
        return {"jsonrpc": "2.0", "method": "notifications/cancelled",
                "params": {"requestId": request_id, "reason": "caller cancelled"}}

    @staticmethod
    def _check_version(result: dict) -> None:
        if result.get("protocolVersion", PROTOCOL_VERSION) not in LEGACY_VERSIONS:
            raise MCPCallError("unsupported MCP handshake version")

    async def _receive_response(self, proc, request_id, method, request):
        while True:
            frame = await self._recv(proc)
            result = response(frame, request_id, method)
            if result is not None:
                return result
            request.notification(frame)

    async def _handshake_and_call(self, proc, request: Request) -> dict:
        await self._send(proc, self._initialize_frame())
        self._check_version(await self._receive_response(proc, 1, "initialize", request))
        await self._send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        items, cursors = [], set()
        while True:
            await self._send(proc, request.frame())
            request.sent = True
            page = await self._receive_response(proc, request.request_id, request.method, request)
            result = self._collect_page(request, page, items, cursors)
            if result is not None:
                return result

    @staticmethod
    async def _send(proc: asyncio.subprocess.Process, msg: dict[str, Any]) -> None:
        if proc.stdin is None:
            raise MCPCallError("MCP process stdin is not available")
        line = (json.dumps(msg) + "\n").encode("utf-8")
        proc.stdin.write(line)
        await proc.stdin.drain()

    async def _drain_stderr(self, proc: asyncio.subprocess.Process) -> None:
        """G11：持续读空 stderr，仅保留尾部若干 KB 供报错。

        历史 bug：stderr=PIPE 却只在失败路径 read()——子进程 stderr 写满 OS
        管道缓冲后阻塞，无法继续产出 stdout，健康调用被误判为超时。
        """
        if proc.stderr is None:
            return
        while True:
            chunk = await proc.stderr.read(65536)
            if not chunk:
                break
            self._stderr_tail.extend(chunk)
            if len(self._stderr_tail) > STDERR_TAIL_LIMIT:
                del self._stderr_tail[:-STDERR_TAIL_LIMIT]

    def _stderr_tail_text(self) -> str:
        return bytes(self._stderr_tail[-2000:]).decode("utf-8", errors="replace")

    async def _await_stderr_drain(self, proc: asyncio.subprocess.Process) -> None:
        """stdout 关闭时给后台 stderr 读取一个有界收尾窗口（0.2s）。

        进程可能已退出（管道将 EOF，读取很快完成），也可能还活着并仍在写
        stderr——两种情况都只等 0.2s，超时即用已收集的尾部，不阻塞报错路径。
        """
        task = self._stderr_drain
        if task is None or task.done():
            return
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=0.2)
        except (asyncio.TimeoutError, Exception):  # noqa: BLE001 - 诊断信息尽力而为
            pass

    async def _recv(self, proc: asyncio.subprocess.Process) -> dict[str, Any]:
        if proc.stdout is None:
            raise MCPCallError("MCP process stdout is not available")
        try:
            line = await proc.stdout.readline()
        except ValueError as exc:
            raise MCPCallError("MCP response exceeds frame limit") from exc
        if len(line) > MAX_FRAME_BYTES:
            raise MCPCallError("MCP response exceeds frame limit")
        if not line:
            await self._await_stderr_drain(proc)
            # 取尾部而非开头：stderr 的末尾通常是致命错误的落点。
            raise MCPCallError(f"MCP server closed stdout. stderr: {self._stderr_tail_text()[-500:]}")
        try:
            return json.loads(line.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise MCPCallError(f"invalid JSON from server: {exc}: {line[:200]!r}")

    @staticmethod
    async def _close_stdin_and_wait(proc: asyncio.subprocess.Process) -> None:
        try:
            if proc.stdin is not None and not proc.stdin.is_closing():
                proc.stdin.close()
                wait_closed = getattr(proc.stdin, "wait_closed", None)
                if wait_closed is not None:
                    await wait_closed()
        except Exception:
            pass

        if getattr(proc, "returncode", None) is None:
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()

    @staticmethod
    async def _kill_process(proc: asyncio.subprocess.Process) -> None:
        if getattr(proc, "returncode", None) is None:
            proc.kill()
        try:
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        except asyncio.TimeoutError:
            pass

    async def _kill_container(self) -> None:
        """G10：按名 docker kill 容器。

        kill 本地 ``docker run`` 客户端进程不会停止容器本体——容器继续占用
        CPU/内存/挂载直至自行结束。命令带 ``--name`` 时按名杀容器；容器已
        退出（``--rm`` 自动清理）时 docker kill 非零返回，属预期，忽略。
        """
        if not self._container_name:
            return
        try:
            kill = await asyncio.create_subprocess_exec(
                "docker",
                "kill",
                self._container_name,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(kill.wait(), timeout=CONTAINER_KILL_TIMEOUT_SECONDS)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 清理失败不得掩盖原始异常
            logger.debug("docker kill %s failed during cleanup", self._container_name, exc_info=True)

    def _kill_container_sync(self) -> None:
        if not self._container_name:
            return
        try:
            subprocess.run(
                ["docker", "kill", self._container_name],
                capture_output=True,
                timeout=CONTAINER_KILL_TIMEOUT_SECONDS,
                check=False,
            )
        except Exception:  # noqa: BLE001 - 清理失败不得掩盖原始异常
            logger.debug("docker kill %s failed during cleanup", self._container_name, exc_info=True)

    async def _call_tool_sync_with_timeout(
        self,
        request: Request,
    ) -> dict[str, Any]:
        if request.on_progress:
            loop = asyncio.get_running_loop()
            callback = request.on_progress
            request.on_progress = lambda progress: loop.call_soon_threadsafe(callback, progress)
        proc_holder: dict[str, subprocess.Popen] = {}
        cancelled = threading.Event()
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._call_tool_sync, request, proc_holder, cancelled),
                timeout=self.timeout_seconds,
            )
        except (asyncio.TimeoutError, asyncio.CancelledError):
            cancelled.set()
            proc = proc_holder.get("proc")
            if proc is not None:
                if request.sent:
                    try:
                        await asyncio.wait_for(asyncio.to_thread(self._send_sync, proc, self._cancel_frame(request.request_id)), 0.2)
                    except Exception:
                        pass
                # G10：线程内先按名杀容器再回收本地进程（同异步路径的顺序）。
                await asyncio.to_thread(self._kill_container_sync)
                await asyncio.to_thread(self._kill_process_sync, proc)
            raise

    def _call_tool_sync(
        self,
        request: Request,
        proc_holder: dict[str, subprocess.Popen] | None = None,
        cancelled: threading.Event | None = None,
    ) -> dict[str, Any]:
        proc = subprocess.Popen(
            self.command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        if proc_holder is not None:
            proc_holder["proc"] = proc
        # G11：后台线程持续读空 stderr（同异步路径的 drain 任务）。
        self._stderr_tail = bytearray()
        drain = threading.Thread(target=self._drain_stderr_sync, args=(proc,), daemon=True)
        drain.start()
        completed = False
        try:
            # Popen can finish after the caller has already cancelled. Do not
            # start the handshake/tool in that race; the exception closes it.
            if cancelled is not None and cancelled.is_set():
                raise MCPCallError("MCP execution cancelled before startup completed")
            result = self._handshake_and_call_sync(proc, request)
            completed = True
            return result
        except Exception:
            self._kill_container_sync()
            self._kill_process_sync(proc)
            raise
        finally:
            if completed:
                self._close_stdin_and_wait_sync(proc)
            # 进程退出后 stderr 写端关闭，读取线程随即 EOF 结束。
            drain.join(timeout=CONTAINER_KILL_TIMEOUT_SECONDS)

    def _drain_stderr_sync(self, proc: subprocess.Popen) -> None:
        stream = proc.stderr
        if stream is None:
            return
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            self._stderr_tail.extend(chunk.encode("utf-8", errors="replace"))
            if len(self._stderr_tail) > STDERR_TAIL_LIMIT:
                del self._stderr_tail[:-STDERR_TAIL_LIMIT]

    def _receive_response_sync(self, proc, request_id, method, request):
        while True:
            frame = self._recv_sync(proc)
            result = response(frame, request_id, method)
            if result is not None:
                return result
            request.notification(frame)

    def _handshake_and_call_sync(self, proc, request: Request) -> dict:
        self._send_sync(proc, self._initialize_frame())
        self._check_version(self._receive_response_sync(proc, 1, "initialize", request))
        self._send_sync(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        items, cursors = [], set()
        while True:
            self._send_sync(proc, request.frame())
            request.sent = True
            page = self._receive_response_sync(proc, request.request_id, request.method, request)
            result = self._collect_page(request, page, items, cursors)
            if result is not None:
                return result

    @staticmethod
    def _send_sync(proc: subprocess.Popen, msg: dict[str, Any]) -> None:
        if proc.stdin is None:
            raise MCPCallError("MCP process stdin is not available")
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()

    def _recv_sync(self, proc: subprocess.Popen) -> dict[str, Any]:
        if proc.stdout is None:
            raise MCPCallError("MCP process stdout is not available")
        line = proc.stdout.readline(MAX_FRAME_BYTES + 1)
        if len(line.encode("utf-8")) > MAX_FRAME_BYTES:
            raise MCPCallError("MCP response exceeds frame limit")
        if not line:
            # G11：不再在这里 read() 到 EOF——若子进程因 stderr 管道写满而阻塞，
            # 该调用本身就会挂死。改用后台读取线程攒下的尾部。
            stderr = bytes(self._stderr_tail[-2000:]).decode("utf-8", errors="replace")
            raise MCPCallError(f"MCP server closed stdout. stderr: {stderr[-500:]}")
        try:
            return json.loads(line)
        except json.JSONDecodeError as exc:
            raise MCPCallError(f"invalid JSON from server: {exc}: {line[:200]!r}")

    @staticmethod
    def _close_stdin_and_wait_sync(proc: subprocess.Popen) -> None:
        try:
            if proc.stdin is not None and not proc.stdin.closed:
                proc.stdin.close()
        except Exception:
            pass

        if proc.poll() is None:
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

    @staticmethod
    def _kill_process_sync(proc: subprocess.Popen) -> None:
        if proc.poll() is None:
            proc.kill()
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            pass
