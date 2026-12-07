import logging
import os
from datetime import date
from pathlib import Path
from typing import Literal
from functools import lru_cache
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field

logger = logging.getLogger(__name__)
_DEPRECATED_AGENT_ENV = (
    "AGENT_ENGINE",
    "AGENT_PLANNING_MODEL",
    "AGENT_PLANNER_MAX_TOKENS",
    "AGENT_DECISION_CACHE_TTL_SECONDS",
    "AGENT_DECISION_CACHE_MAX_SIZE",
)


def runtime_choice(path: str, default: str, choices: set[str]) -> str:
    """Read a small, operator-owned choice for a new turn or operator invocation."""
    if path:
        try:
            with Path(path).open(encoding="ascii") as source:
                value = source.read(32).strip()
                if value in choices and not source.read(1):
                    return value
        except (OSError, UnicodeError):
            pass
        logger.warning("Runtime selection file missing or invalid, using configured default")
    return default


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "backend/.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    deployment_environment: Literal["development", "production"] = "development"
    @field_validator("deployment_environment", mode="before")
    @classmethod
    def normalize_deployment_environment(cls, value):
        return value.strip().lower() if isinstance(value, str) else value

    agent_as_of_date: str = ""

    @field_validator("agent_as_of_date")
    @classmethod
    def validate_as_of_date(cls, value: str) -> str:
        value = value.strip()
        if value:
            try:
                if len(value) != 10 or date.fromisoformat(value).isoformat() != value: raise ValueError()
            except ValueError:
                raise ValueError("AGENT_AS_OF_DATE must use a valid YYYY-MM-DD date") from None
        return value

    app_host: str = "0.0.0.0"
    app_port: int = 3000
    app_reload: bool = False
    log_level: str = "INFO"
    storage_upload_dir: str = "backend/storage/uploads"
    storage_orphan_max_age_hours: int = 24

    ai_provider: str = "openai-compatible"
    ai_base_url: str = "https://api.openai.com/v1"
    ai_api_key: str = ""
    ai_default_model: str = "gpt-4.1-mini"
    ai_thinking_budget: int = 128
    # 思考强度分档（三档都开思考，预算真正拉开 → 时长/速度/精度不同）。
    # thinking_strength=None / 旧客户端回落到 ai_thinking_budget（保持旧行为）。
    ai_thinking_budget_low: int = 128
    ai_thinking_budget_medium: int = 1024
    ai_thinking_budget_max: int = 8192
    ai_timeout_seconds: float = 60
    ai_max_retries: int = 2
    ai_trust_env_proxy: bool = False
    ai_max_history_messages: int = 24
    ai_max_context_chars: int = 24000
    ai_context_max_total_chars: int | None = None
    ai_context_max_loaded_messages: int | None = None
    ai_context_max_recent_chars: int = 16000
    ai_context_max_recent_messages: int | None = None
    ai_context_max_user_extra_chars: int = 2000
    ai_context_max_summary_chars: int = 3000
    ai_context_max_memory_chars: int = 3000
    ai_context_max_rag_chars: int = 10000
    ai_context_max_tool_chars: int = 6000
    # 注：与其它 ai_context_max_*_chars 同样语义上是"估算 token 预算"而非字符数
    # （见 budget.py 模块说明）。本对话已产出分析结果的回注块预算。
    ai_context_max_prior_results_chars: int = 2000
    ai_context_max_imagery_chars: int = 2000
    ai_context_max_document_chars: int = 3000
    ai_context_max_geo_chars: int = 2000
    ai_prompt_profile: str = "agent_rs_core_v1"
    ai_prompt_enable_dynamic_modules: bool = True
    ai_prompt_include_reasoning_boundary: bool = True
    ai_prompt_max_core_chars: int | None = None
    ai_prompt_max_optional_chars: int | None = None
    ai_system_prompt_language: str = "zh-CN"
    ai_assistant_name: str = "Agent-RS Assistant"

    # 默认 False：锁定服务端密钥、禁止客户端请求覆盖 provider/base_url/api_key。
    # 仅在本地单机调试且 env 未填 AI_API_KEY 时按需改为 true。
    allow_client_provider_config: bool = False
    # provider_config.base_url 主机白名单（逗号分隔）。命中者跳过 DNS/内网校验，
    # 用于可信内部端点与测试。留空 = 仅放行通过校验的公网 https / 回环地址。
    ai_provider_allowed_hosts: str = ""
    allow_user_extra_instructions: bool = True
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    max_json_body_bytes: int = 2_000_000
    # Multipart framing and ordinary form fields are counted in the raw request
    # limit in addition to the exact per-file limit enforced by the upload stream.
    max_multipart_overhead_bytes: int = 1024 * 1024

    tavily_api_key: str = ""
    tavily_search_url: str = "https://api.tavily.com/search"
    tavily_search_depth: str = "basic"
    agent_document_inventory_limit: int = 100
    # 影像清单注入上下文的上限（最新优先）。此前无上限，重度用户靠字符预算硬截断，
    # 可能把最新上传的影像截掉——模型恰好最常被问"这张刚传的图"。
    agent_imagery_inventory_limit: int = 20
    agent_web_search_max_calls: int = 3
    agent_web_search_max_results: int = 5
    agent_web_search_country: str = "china"
    agent_web_search_min_score: float = 0.4
    agent_web_search_timeout_seconds: float = 15
    agent_web_search_input_max_chars: int = 2000
    agent_web_search_result_max_chars: int = 6000
    agent_result_cache_ttl_seconds: float = 300
    agent_result_cache_max_size: int = 64
    agent_web_search_rerank_enabled: bool = True
    agent_web_search_rerank_top_n: int = 5

    # ---- 免账号卫星影像检索（Phase 7：EarthSearch + Planetary Computer）----
    # 单轮对话内 search_imagery 工具的调用上限（外部 API，防刷）。
    agent_imagery_search_max_calls: int = 2
    # 单轮对话内 fetch_scene（远程合成并导入影像库）的调用上限，重活默认 1 次。
    agent_scene_fetch_max_calls: int = 1
    # 场景合成（下载/导入）的窗口像素封顶：超出按比例降采样，防流量失控。
    agent_scene_window_max_pixels: int = 4000
    # 预览 PNG 最长边像素。
    agent_scene_preview_size: int = 1024
    # STAC 搜索与远程 COG 读取的超时（秒）。
    stac_timeout_seconds: float = 20.0
    # Nominatim 地理编码超时（地名→坐标，逆地理 O-D 同步解析也用它）。
    geocode_timeout_seconds: float = 5.0
    overpass_url: str = "https://maps.mail.ru/osm/tools/overpass/api/interpreter"
    overpass_fallback_urls: str = ""
    osm_map_api_url: str = ""
    overture_release: str = "2026-11-18.0"
    overture_parquet_uri: str = ""
    overture_fallback_enabled: bool = False
    nasa_firms_map_key: str = ""
    nasa_firms_base_url: str = "https://firms.modaps.eosdis.nasa.gov"
    # GDAL 读取远程 COG 的出网代理（如 http://127.0.0.1:7890）。留空走系统默认；
    # STAC 搜索走 HTTP(S)_PROXY 环境变量。本机 TUN 模式代理下两者都可留空。
    stac_http_proxy: str = ""

    # ---- AutoGen 唯一编排引擎 ----
    # 标准作业先由结构化路由 Agent 判断是否走 GraphFlow；其余请求由主 Agent 直跑。
    agent_router_model: str = ""
    agent_router_max_tokens: int = 1024
    # 路由快车道：用户没有影像时跳过路由 LLM 调用直达主 Agent（三条标准流程
    # 都需要影像，无影像绝无命中可能）。省掉闲聊/概念提问的路由延迟与费用。
    agent_router_fast_path: bool = True
    agent_auto_flow_enabled: bool = True
    # 单轮内允许的工具调用轮数上限。
    agent_max_tool_iterations: int = 5
    # GPU 重工具（detect_objects / segment_instances）单轮调用次数上限。
    # 与 agent_max_tool_iterations 分开限制：轻工具串 5 步只是秒级，
    # 而两个 GPU 工具串起来可能到分钟级，单独设闸避免单次请求超时。
    agent_max_gpu_tool_calls: int = 1
    # AutoGen 只认识 OpenAI 官方模型名，其它一律要求显式声明能力（vision/function_calling/
    # json_output/structured_output/family）。留空 = 先试 AutoGen 推断，失败则用兼容端点默认集
    # （见 app/agent/engine/model_client.py:_COMPATIBLE_DEFAULT）。
    # 换到不支持 function calling 的供应商时，用这个 JSON 覆盖。
    agent_model_info: str = ""

    auth_enabled: bool = False
    auth_admin_user_ids: str = ""
    auth_secret_key: str = ""
    auth_session_cookie_name: str = "agent_rs_session"
    auth_session_days: int = 30
    auth_cookie_secure: bool = False
    auth_cookie_samesite: str = "lax"
    auth_password_min_length: int = 10
    auth_password_max_length: int = 128
    auth_hash_max_concurrency: int = Field(default=4, ge=1, le=16)
    auth_login_max_failures: int = Field(default=5, ge=1, le=100)
    auth_login_failure_window_seconds: int = Field(default=900, ge=10, le=86400)
    auth_login_lockout_seconds: int = Field(default=300, ge=10, le=86400)
    auth_login_ip_max_attempts: int = Field(default=30, ge=1, le=10000)
    auth_login_ip_window_seconds: int = Field(default=60, ge=10, le=86400)
    auth_register_ip_max_attempts: int = Field(default=5, ge=1, le=1000)
    auth_register_ip_window_seconds: int = Field(default=3600, ge=10, le=604800)
    auth_rate_limit_max_entries: int = Field(default=10000, ge=128, le=1000000)
    auth_max_active_sessions_per_user: int = Field(default=10, ge=1, le=1000)

    database_enabled: bool = True
    database_url: str = ""
    sqlite_db_path: str = ""
    storage_root: str = ""
    database_pool_min_size: int = 1
    database_pool_max_size: int = 5
    # RAG 检索引擎：仅预留开关，当前只有 builtin（现有 hybrid+RRF+rerank+MMR）。
    rag_engine: str = "builtin"
    knowledge_graph_enabled: bool = False
    mcp_hotplug_enabled: bool = True
    mcp_allowed_hosts: str = ""
    mcp_static_servers_file: str = ""
    mcp_external_default_timeout: float = Field(default=30, gt=0, le=600)
    mcp_external_max_calls_per_turn: int = Field(default=3, ge=0, le=100)
    rs_tools_transport: Literal["stdio_docker", "streamable_http", "local_stdio"] = "stdio_docker"
    rs_tools_transport_file: str = ""
    rs_tools_http_url: str = ""
    rs_detect_http_url: str = ""
    rs_doc_http_url: str = ""
    rs_tools_http_token: str = ""
    rs_tools_http_workspace: str = ""
    agent_engine_backend: Literal["autogen", "langgraph"] = "autogen"
    agent_engine_backend_file: str = ""
    ontology_enabled: bool = True

    default_user_id: str = "00000000-0000-4000-8000-000000000001"
    default_workspace_id: str = "00000000-0000-4000-8000-000000000001"
    default_user_email: str = "default@local.agent-rs"
    default_user_name: str = "Default User"
    default_workspace_slug: str = "default"
    default_workspace_name: str = "Default Workspace"

    embedding_base_url: str = ""
    embedding_api_key: str = ""
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = 1536
    embedding_batch_size: int = 10
    embedding_background_concurrency: int = 8
    embedding_max_retries: int = 2
    embedding_retry_base_delay_seconds: float = 0.5

    rerank_enabled: bool = True
    rerank_base_url: str = ""
    rerank_api_key: str = ""
    rerank_model: str = "gte-rerank-v2"
    rerank_top_n: int = 5
    rag_candidate_limit: int = 30
    sam3_max_resolution_m: float = Field(default=5.0, gt=0)
    rag_min_similarity: float = Field(default=0.40, ge=0.0, le=1.0)
    rag_rrf_k: int = 60
    rag_mmr_enabled: bool = True
    rag_mmr_lambda: float = 0.7
    # 上下文链接（Context Expansion）：检索命中的锚点块按 chunk_index 补回相邻块，
    # 修复"命中孤立块、跨块论述被切断"。radius=1 即各补前后 1 块。仅用于喂 LLM 的
    # retrieve_rag_context；/documents/search 直接展示命中块、不扩展（保精确粒度）。
    rag_context_expansion_enabled: bool = True
    rag_context_expansion_radius: int = 1
    # 原生多跳迭代检索开关（默认关闭以免增加简单单跳延迟，多跳问答/评测按需开启）。
    rag_multihop_enabled: bool = False
    rag_multihop_max_hops: int = Field(default=3, ge=1, le=5)
    rag_multihop_max_context_chars: int = Field(default=12000, ge=1000, le=50000)

    memory_judge_enabled: bool = True
    memory_judge_model: str = ""
    memory_judge_min_user_chars: int = 10
    memory_retrieval_limit: int = 5
    rag_retrieval_limit: int = 5

    document_max_file_bytes: int = 20 * 1024 * 1024
    document_max_pdf_pages: int = 200
    document_max_chunks: int = 240
    chunk_size: int = 800
    chunk_overlap: int = 150
    chunk_min_size: int = 200
    document_ocr_max_pages: int = 20
    document_ocr_timeout_seconds: int = 120
    document_ocr_min_chars_per_page: int = 50
    document_ocr_languages: str = "chi_sim+eng"
    # Office 文档（docx/pptx/xlsx 均为 zip 包）解压预检上限（G1，防 zip 炸弹）：
    # 预检目录和实际有界展开；格式解析在受限进程中执行。
    document_office_max_total_uncompressed_bytes: int = Field(default=100 * 1024 * 1024, ge=1)
    document_office_max_entry_compression_ratio: int = Field(default=100, ge=1)
    document_office_max_entries: int = Field(default=10_000, ge=1, le=100_000)
    document_office_max_entry_bytes: int = Field(default=32 * 1024 * 1024, ge=1)
    document_max_text_chars: int = Field(default=2_000_000, ge=1)
    document_max_sheet_rows: int = Field(default=100_000, ge=1)
    document_max_sheet_columns: int = Field(default=1024, ge=1)
    document_parse_max_concurrent: int = Field(default=2, ge=1, le=16)
    document_parse_timeout_seconds: float = Field(default=60, gt=0)
    document_parse_memory_bytes: int = Field(default=768 * 1024 * 1024, ge=64 * 1024 * 1024)

    # 免账号影像检索的场景产物（预览 PNG / 合成 TIF）目录，per-user 隔离。
    scene_cache_dir: str = "backend/storage/scenes"
    imagery_upload_dir: str = "storage/imagery"
    imagery_max_file_bytes: int = 500_000_000
    imagery_working_max_dimension: int = Field(default=4096, ge=1, le=16384)
    imagery_preview_max_dimension: int = Field(default=2048, ge=1, le=8192)
    imagery_compression: str = "deflate"
    # 影像工作图预算上限（G2，防多波段 OOM）：上传时在 _extract_metadata 之后校验
    # 波段数与 count×工作宽×工作高×itemsize，超限 413；工作图本身逐波段读写，
    # 单波段峰值内存 = 一个波段工作数组而非全波段总量。
    imagery_max_band_count: int = Field(default=64, ge=1, le=512)
    imagery_max_working_bytes: int = Field(default=1024 * 1024 * 1024, ge=1)
    imagery_preprocess_max_bytes: int = Field(default=384 * 1024 * 1024, ge=1)
    raster_preprocess_max_concurrent: int = Field(default=2, ge=1, le=16)
    # SAM3 推理输入像元上限（G3）：与 ops/sam3_service.py 的 SAM3_MAX_PIXELS 同名同默认
    # （64M），运维两端一起调。超限时后端先按比例降采样读取（out_shape），
    # 不再整幅读入后才被服务端拒绝。
    sam3_max_pixels: int = Field(default=64 * 1024 * 1024, ge=1)
    sam3_preprocess_max_bytes: int = Field(default=256 * 1024 * 1024, ge=64)
    # 影像二进制存储后端：local=本地盘（默认，与迁移前一致）；minio=对象存储（多实例可迁移）。
    # 逐景灰度由 imagery 表 storage_backend 列承载；此处是新上传的默认落点。
    storage_backend: str = "local"
    minio_endpoint: str = "127.0.0.1:9000"
    minio_access_key: str = ""
    minio_secret_key: str = ""
    minio_bucket: str = "agent-rs"
    minio_secure: bool = False
    # 同时运行的遥感工具容器上限；超出则排队等待（见 app/mcp/concurrency.py）。
    # 取保守值覆盖最坏情况：detect/segment 各吃 6g，3 个并发约 18g 峰值。
    rs_tools_max_concurrent: int = 3
    # durable 工具任务队列（见 app/agent/tool_jobs.py + 0008_tool_jobs.sql）。
    # enabled=false 退回纯同步执行、不写 job（与迁移前等价，回退用）。
    # 正常流量仍在请求内同步执行实时推 SSE；本队列只做持久化记录 + 重启恢复孤儿任务。
    tool_jobs_enabled: bool = True
    # worker 轮询间隔（秒）：每隔此久扫一次孤儿 job。
    tool_jobs_poll_interval_seconds: int = 30
    # 孤儿判定阈值（秒）：running 状态 heartbeat 超过此值视为被重启打断的孤儿。
    # 取 max(工具 timeout)×1.5 ≈ 450s 覆盖 segment 的 300s，避免长任务被误判。
    tool_jobs_stale_after_seconds: int = 450
    # 失败 job 重排队后的退避（秒）：requeue 把 heartbeat_at 置到 now()+backoff，claim 在此窗口内
    # 不重领，避免必失败 job 在一个 poll cycle 内连跑 max_attempts 次 docker（P2-9）。
    tool_jobs_requeue_backoff_seconds: float = 10.0
    rs_tools_docker_timeout_seconds: int = 120
    rs_tools_mcp_image: str = "rs-tools-mcp:0.2.0"
    rs_tools_mcp_use_docker: bool = True
    # 预留开关，当前未接线：docker 关闭时各工具直接报 mcp_disabled，不做本地降级计算。
    # 保留此项仅为 .env 兼容；如需本地回退须另行实现并在此处接线。
    rs_tools_mcp_allow_local_fallback: bool = False
    rs_tools_mcp_memory_limit: str = "2g"
    rs_tools_mcp_cpus: float = 2.0
    rs_tools_mcp_network: str = "none"
    rs_detect_docker_timeout_seconds: int = 300
    rs_detect_mcp_image: str = "rs-detect-mcp:0.1.0"
    rs_detect_mcp_use_docker: bool = True
    rs_detect_mcp_memory_limit: str = "6g"
    rs_detect_mcp_cpus: float = 4.0
    rs_detect_mcp_network: str = "none"
    rs_detect_mcp_gpus: str = "all"
    rs_detect_mcp_accelerator: str = "nvidia"
    sam3_enabled: bool = True
    sam3_transport: Literal["local_service", "stdio_docker", "streamable_http"] = "local_service"
    sam3_gateway_image: str = "rs-sam3-gateway:local"
    sam3_gateway_url: str = ""
    sam3_gateway_token: str = ""
    sam3_upstream_root: str = ""
    sam3_gateway_network: str = "host"
    sam3_service_url: str = "http://127.0.0.1:18082"
    sam3_inference_timeout_seconds: float = 900.0
    prithvi_enabled: bool = False
    prithvi_service_url: str = "http://127.0.0.1:18083"
    prithvi_inference_timeout_seconds: float = 300.0
    rs_doc_docker_timeout_seconds: int = 180
    rs_doc_mcp_image: str = "rs-doc-mcp:0.1.0"
    rs_doc_mcp_use_docker: bool = True
    rs_doc_mcp_memory_limit: str = "4g"
    rs_doc_mcp_cpus: float = 2.0
    rs_doc_mcp_network: str = "none"

    def model_post_init(self, __context) -> None:
        configured = [name for name in _DEPRECATED_AGENT_ENV if name in os.environ]
        if configured:
            logger.warning(
                "Ignoring retired legacy Agent settings: %s; AutoGen is the only engine.",
                ", ".join(configured),
            )

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @field_validator("tool_jobs_stale_after_seconds")
    @classmethod
    def _stale_after_floor(cls, value: int) -> int:
        # P2-8：stale_after 过小（如 0）会让 claim 谓词 heartbeat_at < now() - stale 退化为恒真，
        # 误领在途 running job 双跑 docker。强制下限 15s（> 心跳间隔 max(5, stale//3)）。
        return max(15, value)

    @property
    def ai_provider_allowed_host_set(self) -> set[str]:
        return {h.strip().lower() for h in self.ai_provider_allowed_hosts.split(",") if h.strip()}

    @property
    def auth_required(self) -> bool:
        """是否强制登录：鉴权开启且持久化可用时为真。

        本地 DB 关闭场景（database_enabled=false）仍返回 false，保留零依赖默认用户开发路径。
        """
        return self.auth_enabled and self.database_enabled

    def is_admin_user_id(self, user_id: str) -> bool:
        return user_id in {item.strip() for item in self.auth_admin_user_ids.split(",") if item.strip()}

    @property
    def storage_active(self) -> bool:
        """持久化能力是否可用：本地 SQLite 默认常开，零外部数据库依赖。"""
        return self.database_enabled

    @property
    def context_max_total_chars(self) -> int:
        # 命名澄清：配置名带 chars，但 BudgetedChatCompletionContext 拿它当 **token 预算**
        # 用（estimate_tokens 的估算结果与之比较）。中文场景下 1 token ≈ 1~2 字符，
        # 按字符数配置略偏保守，不会超支——改这里时别按"精确 token 数"理解。
        return self.ai_context_max_total_chars or self.ai_max_context_chars

    @property
    def context_max_recent_messages(self) -> int:
        return self.ai_context_max_recent_messages or self.ai_max_history_messages

    @property
    def context_max_loaded_messages(self) -> int:
        configured = self.ai_context_max_loaded_messages
        recent = self.context_max_recent_messages
        if configured and configured > 0:
            return max(configured, recent)
        # DB 预取只需覆盖“最近对话 + 可压缩的较早对话”。默认 200 条会在长会话中
        # 构造大量随后立刻被预算器丢弃的对象；96 条可为默认 24 条最近消息保留
        # 三倍的摘要候选，同时让显式调大的 recent 配置继续生效。
        return max(recent, 96)

    @property
    def resolved_embedding_base_url(self) -> str:
        return self.embedding_base_url or self.ai_base_url

    @property
    def resolved_embedding_api_key(self) -> str:
        return self.embedding_api_key or self.ai_api_key

    @property
    def resolved_rerank_base_url(self) -> str:
        if self.rerank_base_url:
            return self.rerank_base_url
        if "dashscope.aliyuncs.com" in self.ai_base_url:
            return "https://dashscope.aliyuncs.com/api/v1/services/rerank/text-rerank/text-rerank"
        return ""

    @property
    def resolved_rerank_api_key(self) -> str:
        return self.rerank_api_key or self.ai_api_key


@lru_cache
def get_settings() -> Settings:
    """Return one immutable configuration snapshot for this process.

    Environment-file changes intentionally require a service restart. Hot-reloading only this
    object would leave pools, clients and background workers on the previous configuration and
    create a split-brain process. Tests that change environment values call ``cache_clear()``.
    """
    return Settings()
