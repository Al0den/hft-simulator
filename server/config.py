import os
from dataclasses import dataclass
from typing import List


@dataclass
class Settings:
    cmd_sock: str = "/tmp/hft_cmd.sock"
    md_sock: str = "/tmp/hft_md.sock"
    log_level: str = "INFO"
    users_store: str = "./users.json"
    admins_file: str = "./admins.txt"
    enable_auth: bool = False
    allowed_origins: List[str] | None = None  # None => use ["*"]
    request_timeout: float = 2.5
    cookie_secure: bool = False
    cookie_samesite: str = "Lax"  # Lax|Strict|None
    static_dir: str | None = None

    @staticmethod
    def _env_bool(name: str, default: bool) -> bool:
        v = os.getenv(name)
        if v is None:
            return default
        v = v.strip().lower()
        return v in {"1", "true", "yes", "on"}

    @staticmethod
    def _env_list(name: str) -> List[str] | None:
        raw = os.getenv(name)
        if not raw:
            return None
        parts = [p.strip() for p in raw.split(",")]
        return [p for p in parts if p]

    @staticmethod
    def from_env() -> "Settings":
        # Timeouts and numerics
        try:
            timeout = float(os.getenv("GATEWAY_REQUEST_TIMEOUT", "2.5"))
        except Exception:
            timeout = 2.5
        return Settings(
            cmd_sock=os.getenv("HFT_CMD_SOCK", "/tmp/hft_cmd.sock"),
            md_sock=os.getenv("HFT_MD_SOCK", "/tmp/hft_md.sock"),
            log_level=os.getenv("GATEWAY_LOG_LEVEL", "INFO"),
            users_store=os.getenv("GATEWAY_USERS_FILE", "./users.json"),
            admins_file=os.getenv("GATEWAY_ADMINS_FILE", "./admins.txt"),
            # Disable auth by default; can be re-enabled via env
            enable_auth=Settings._env_bool("GATEWAY_ENABLE_AUTH", False),
            allowed_origins=Settings._env_list("GATEWAY_ALLOWED_ORIGINS"),
            request_timeout=timeout,
            cookie_secure=Settings._env_bool("GATEWAY_COOKIE_SECURE", False),
            cookie_samesite=os.getenv("GATEWAY_COOKIE_SAMESITE", "Lax"),
            static_dir=os.getenv("GATEWAY_STATIC_DIR") or None,
        )


_SETTINGS = Settings.from_env()


def get_settings() -> Settings:
    return _SETTINGS
