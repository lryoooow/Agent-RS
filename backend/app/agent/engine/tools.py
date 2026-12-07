"""把 12 个遥感工具包成 AutoGen Tool。

## 核心约束：安全管线不许绕过

每个包装器内部走的是 `app/agent/tool_execution.py` 那一份共享管线
（可用性 → 参数模型 → **归属鉴权** → durable 队列 → staging → runner → 终态落库），
这里**不重新实现任何安全或执行步骤**。

多步链路下这点尤其要紧：模型可能连续要 3 个工具，中间步骤的 `imagery_id` 是它现编的，
所以**每一步都要各自过鉴权**，不存在"第一步过了后面放行"。

## 身份从哪来

AutoGen 的工具签名里没有 `user_id`，塞进参数模型又等于让模型自己声明身份（灾难）。
所以走请求级 contextvar `app.auth.peek_current_user_id()`——注意是 `peek_` 而不是
`get_current_user_id()`，后者未设置时会回退成默认用户，等于把匿名请求当登录用户放行。

## 返回值只给模型看文本

`run()` 返回 `ToolRunResult.tool_context`（已经是给模型消费的摘要）。
图层、执行详情等产物不进返回值，改由 `turn_context` 收集，编排层回合结束时取走。
理由见 turn_context 的模块文档。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from autogen_core import CancellationToken
from autogen_core.tools import BaseTool
from pydantic import BaseModel

from app.agent.engine.turn_context import (
    GPU_HEAVY_TOOLS,
    ToolInvocation,
    current_turn_state,
)
from app.agent.tool_execution import PrepareRejected, prepare_tool_call, run_prepared_tool
from app.agent.tool_registry import TOOLS, RegisteredTool, effective_registry
from app.agent.types import ToolRunResult
from app.auth import peek_current_user_id
from app.core.settings import get_settings

logger = logging.getLogger(__name__)


class ToolExecutionFailure(RuntimeError):
    """Controlled tool failure: AutoGen converts this into is_error=True."""

    def __init__(self, code: str, message: str):
        self.code = code if re.fullmatch(r"[a-z0-9_]{1,64}", code) else "tool_error"
        super().__init__(f"[{self.code}] {message}")


class RemoteSensingTool(BaseTool[BaseModel, str]):
    """单个已注册工具的 AutoGen 包装。"""

    def __init__(self, tool: RegisteredTool) -> None:
        definition = tool.definition.get("function", {})
        super().__init__(
            args_type=tool.argument_model,
            return_type=str,
            name=tool.name,
            description=definition.get("description", "") or tool.name,
        )
        self._tool = tool

    async def run_json(self, args: dict, cancellation_token: CancellationToken, call_id: str | None = None):
        from app.mcp.progress import progress_scope
        state = current_turn_state()
        if call_id and state and state.progress_callback:
            with progress_scope(lambda update: state.progress_callback(call_id, self.name, update)):
                return await super().run_json(args, cancellation_token, call_id=call_id)
        return await super().run_json(args, cancellation_token, call_id=call_id)

    async def run(self, args: BaseModel, cancellation_token: CancellationToken) -> str:
        if cancellation_token.is_cancelled():
            raise asyncio.CancelledError()
        # AutoGen runs tools in detached tasks. Link only our owned execution,
        # never the caller task (which may continue other work after this tool).
        task = asyncio.create_task(self._run(args), name=f"tool:{self._tool.name}")
        cancellation_token.link_future(task)
        return await task

    async def _run(self, args: BaseModel) -> str:
        state = current_turn_state()
        if state is not None and self._tool.name in state.precondition_blocks:
            raise ToolExecutionFailure("analysis_precondition", f"未执行 {self._tool.name}：{state.precondition_blocks[self._tool.name]}。前提未改变，停止重复提交。")

        from app.mcp.rs_tools_client import tool_requires_docker
        needs_docker = tool_requires_docker(self._tool.name, self._tool.tags)
        if state is not None and needs_docker and "docker_mcp" in state.broken_capabilities:
            raise ToolExecutionFailure(
                "tool_unavailable",
                f"未执行 {self._tool.name}：{state.broken_capabilities['docker_mcp']}。本轮停止继续调用依赖 Docker 的同类算子，请直接向用户说明限制。",
            )

        # 配额（GPU 重工具 / 联网检索）：**执行前**占名额（并行工具调用下"跑完再记账"
        # 拦不住，详见 turn_context 模块文档）。超了就如实告诉模型让它自己收敛，
        # 而不是抛异常炸链路。
        if state is not None and not state.try_reserve(self._tool.name):
            limit = state.quota_limit(self._tool.name)
            logger.info("工具 %s 被回合配额拦下（上限 %s 次）", self._tool.name, limit)
            raise ToolExecutionFailure("tool_quota_exceeded",
                f"未执行 {self._tool.name}：本轮该工具调用已达上限（{limit} 次）。"
                "停止重复提交并基于已有结果回答。若执行因服务故障失败，应说明需修复服务，不要诱导用户换一轮盲目重试。"
                "不要假装已经执行过，也不要编造结果。"
            )

        user_id = peek_current_user_id()
        arguments = args.model_dump(exclude_unset=True)
        if state is not None:
            arguments = state.arguments_for(self._tool.name, arguments)

        args_sig = json.dumps(arguments, sort_keys=True, ensure_ascii=False, default=str)
        if state is not None and (self._tool.name, args_sig) in state.failed_calls:
            prev_code = state.failed_calls[(self._tool.name, args_sig)]
            state.release(self._tool.name)
            raise ToolExecutionFailure(
                "analysis_precondition",
                f"未执行 {self._tool.name}：本轮已使用完全相同的参数失败（{prev_code}），停止重复重试并如实向用户说明原因。",
            )

        # 审计日志：多步链路下一个回合可能有 5 次工具调用，出问题时需要能回溯
        # 「谁、用什么身份、对哪个资源」调了什么。这里是唯一同时掌握这三样的位置。
        logger.info(
            "tool.invoke name=%s user=%s imagery=%s document=%s",
            self._tool.name,
            user_id or "<anonymous>",
            arguments.get("imagery_id") or "-",
            arguments.get("document_id") or "-",
        )

        if arguments.get("imagery_id") == "map_roi_pending":
            if state is not None:
                state.release(self._tool.name)
            raise ToolExecutionFailure("analysis_precondition", "请先调用 prepare_map_roi 获取当前地图选区影像，成功后继续本次分析。无需用户重新上传、搜索或确认。")
        prepared = await prepare_tool_call(self._tool.name, arguments, user_id=user_id)
        if isinstance(prepared, PrepareRejected):
            # 拒绝一律留痕：鉴权失败尤其要能在日志里查到。
            logger.warning(
                "tool.rejected name=%s user=%s reason=%s detail=%s",
                self._tool.name,
                user_id or "<anonymous>",
                prepared.failure,
                prepared.error_detail,
            )
            # 没真跑就把名额还回去，否则一次参数写错就白白吃掉本轮的 GPU 配额。
            if state is not None:
                state.release(self._tool.name)
                if prepared.failure == "analysis_precondition" and "imagery_id" in state.trusted_tool_arguments.get(self._tool.name, {}):
                    state.precondition_blocks[self._tool.name] = prepared.result.tool_context
            self._record(state, arguments, prepared.result)
            raise ToolExecutionFailure(prepared.failure, self._rejection_text(prepared))

        result = await run_prepared_tool(prepared)
        self._record(state, arguments, result)
        # 对话控图：产物经 result.metadata 回流（业务 runner 不写编排状态），
        # 这里转移到回合状态，service 层 mid-stream 取走发 map_control 事件。
        map_target = getattr(result, "metadata", None) or {}
        if isinstance(map_target, dict) and map_target.get("map_target") and state is not None:
            state.map_target = dict(map_target["map_target"])

        if result.error:
            err_code = str(result.metadata.get("error_code") or result.error or "tool_error")
            if state is not None:
                state.failed_calls[(self._tool.name, args_sig)] = err_code
                if err_code in {"docker_unavailable", "mcp_disabled"} and needs_docker:
                    state.broken_capabilities["docker_mcp"] = result.tool_context
            raise ToolExecutionFailure(err_code,
                f"{self._tool.name} 执行失败：{result.tool_context}"
                "\n请如实告知用户这一步没有成功，不要编造结果，也不要重复使用相同参数重试。"
            )
        return result.tool_context

    def _record(self, state, arguments: dict[str, Any], result: ToolRunResult) -> None:
        if state is None:
            # 没有回合作用域（单测直接调用工具等场景）：产物无处可收，但执行本身有效。
            logger.debug("工具 %s 在回合作用域之外执行，产物未收集", self._tool.name)
            return
        state.record(ToolInvocation(name=self._tool.name, arguments=arguments, result=result))

    def _rejection_text(self, rejected: PrepareRejected) -> str:
        # 把拒绝原因翻译成模型能据以调整行为的话术。
        # 关键：明确禁止编造结果——被拒之后模型最常见的失败模式就是「假装做过了」。
        hints = {
            "analysis_precondition": f"未执行 {self._tool.name}：{rejected.result.tool_context} 不要编造结果，也不要要求用户无条件重试。",
            "tool_unavailable": (
                f"未执行 {self._tool.name}：该工具当前不可用。请如实告知用户，不要编造结果。"
            ),
            "invalid_arguments": (
                f"未执行 {self._tool.name}：参数不符合要求（{rejected.error_detail}）。"
                "请检查参数后重试；若缺少必要信息，请向用户询问，不要编造结果。"
            ),
            "access_denied": (
                f"未执行 {self._tool.name}：当前用户无权访问该资源"
                f"（{rejected.error_detail}）。请让用户确认资源 ID 是否属于自己。"
                "不要改用其它 ID 重试，也不要编造结果。"
            ),
        }
        return hints[rejected.failure]


async def invoke_mcp_tool(name: str, arguments: dict):
    from app.agent.tool_registry import get_tool
    if current_turn_state() is None or not peek_current_user_id():
        raise ValueError("需要已鉴权的平台回合")
    tool = get_tool(name)
    if tool is None:
        raise ValueError("工具已停用")
    return await RemoteSensingTool(tool).run_json(arguments, CancellationToken())


def build_tools(names: tuple[str, ...] | None = None) -> list[RemoteSensingTool]:
    """构造工具包装列表。

    Args:
        names: 只包这些工具（领域 Agent 用来限定自己的工具集）。None = 全部已启用工具。
    """
    registry = effective_registry()
    selected = registry if names is None else {n: registry[n] for n in names if n in registry}
    return [RemoteSensingTool(tool) for tool in selected.values() if tool.is_enabled()]


def shared_tool_names() -> tuple[str, ...]:
    """共享工具名单（已启用的）。Agent 名册与 system prompt 引用它保持一致。"""
    return tuple(
        tool.name for tool in TOOLS.values() if tool.scope == "shared" and tool.is_enabled()
    )


def build_shared_tools() -> list[RemoteSensingTool]:
    """平台级共享工具（联网检索/地图定位/报告生成）：每个 Agent 都持有。"""
    return [
        RemoteSensingTool(tool)
        for tool in TOOLS.values()
        if tool.scope == "shared" and tool.is_enabled()
    ]


def build_tool_map() -> dict[str, RemoteSensingTool]:
    return {tool.name: tool for tool in build_tools()}
