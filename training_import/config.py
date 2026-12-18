import os
from dataclasses import dataclass


def _csv_env(name: str, default: str) -> list[str]:
    return [item.strip().rstrip("/") for item in os.getenv(name, default).split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    info_base_url: str = os.getenv("INFO_BASE_URL", "http://127.0.0.1:8848").rstrip("/")
    model_base_urls: tuple[str, ...] = tuple(_csv_env(
        "MODEL_BASE_URLS",
        "http://127.0.0.1:8080/v1",
    ))
    model_names: tuple[str, ...] = tuple(_csv_env(
        "MODEL_NAMES",
        "qwen2.5-coder-7b",
    ))
    model_timeout: float = float(os.getenv("MODEL_TIMEOUT_SECONDS", "120"))
    session_hours: int = int(os.getenv("SESSION_HOURS", "8"))
    draft_hours: int = int(os.getenv("DRAFT_HOURS", "2"))
    max_upload_bytes: int = int(os.getenv("MAX_UPLOAD_MB", "12")) * 1024 * 1024
    cookie_secure: bool = os.getenv("COOKIE_SECURE", "false").lower() == "true"
    enable_writes: bool = os.getenv("ENABLE_WRITES", "true").lower() == "true"

    def model_pairs(self) -> list[tuple[str, str]]:
        pairs = list(zip(self.model_base_urls, self.model_names))
        if not pairs:
            raise RuntimeError("至少需要配置一个本地模型端点")
        return pairs


settings = Settings()
