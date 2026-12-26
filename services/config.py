"""应用配置 — 从环境变量加载"""

from functools import lru_cache

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """应用配置，支持 .env 文件和环境变量"""

    # ── App ──
    app_name: str = "zhiqu-classroom"
    app_version: str = "0.1.0"
    debug: bool = False
    agent_progress_enabled: bool = False
    agent_practice_enabled: bool = False
    agent_verified_practice_enabled: bool = False
    agent_skills_enabled: bool = False
    agent_skills_allowlist: str = ""
    agent_memory_enabled: bool = False
    agent_memory_extract_enabled: bool = False
    agent_summary_enabled: bool = False
    agent_memory_allowlist: str = ""
    agent_progress_allowlist: str = ""  # Comma-separated pilot account IDs.
    agent_gateway_version: str = "unversioned"  # Rotate when the upstream channel changes.

    # ── Database ──
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/zhiqu"
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_echo: bool = False

    # ── Redis ──
    redis_url: str = "redis://localhost:6379/0"

    # ── MinIO ──
    minio_endpoint: str = "localhost:9000"
    minio_access_key: str = "minioadmin"
    minio_secret_key: str = "minioadmin"
    minio_bucket: str = "zhiqu"
    minio_secure: bool = False

    # ── Encryption ──
    secret_key: str = "change-me-in-production"  # 用于 API Key 等敏感数据加密

    # ── JWT ──
    jwt_secret: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    jwt_access_expire_minutes: int = 30
    jwt_refresh_expire_days: int = 7

    # ── LLM ──
    llm_api_key: str = ""
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_model: str = "deepseek-chat"
    llm_embedding_model: str = "text-embedding-v3"
    llm_embedding_dim: int = 1024

    # Voice services
    stt_service_url: str = "https://stt.yueying.cloud"
    tts_service_url: str = "https://tts.yueying.cloud"
    openvoice_service_url: str = "https://openvoice.yueying.cloud"
    default_tts_model: str = "kokoro"
    default_tts_voice: str = "af_heart"
    default_tts_chinese_voice: str = "zf_xiaoxiao"

    # WeChat Mini Program
    wechat_miniapp_appid: str = ""
    wechat_miniapp_secret: str = ""
    wechat_code2session_url: str = "https://api.weixin.qq.com/sns/jscode2session"

    # ── SMS ──
    sms_provider: str = "mock"  # mock / aliyun
    sms_access_key: str = ""
    sms_secret_key: str = ""
    sms_sign_name: str = "知趣课堂"
    sms_template_code: str = ""

    # ── CORS ──
    # 开发阶段允许所有来源（Cloudflare Tunnel 域名每次变化）
    cors_origins: list[str] = ["*"]

    # ── Trace Log Platform ──
    trace_enabled: bool = True
    trace_platform_url: str = "https://trace.yueying.cloud"
    trace_project_key: str = "zhiqu-classroom"
    trace_service_name: str = "zhiqu-backend"

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "case_sensitive": False,
    }


@lru_cache
def get_settings() -> Settings:
    return Settings()
