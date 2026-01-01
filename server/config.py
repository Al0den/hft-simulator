import os
from dataclasses import dataclass
from typing import List


def _load_dotenv() -> None:
    base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    dot_path = os.path.join(base_dir, ".env")
    if not os.path.exists(dot_path):
        return
    try:
        with open(dot_path, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                key, val = s.split("=", 1)
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = val
    except Exception:
        pass


_load_dotenv()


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
    admin_passkey: str = ""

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
        cmd_sock = os.getenv("CMD_SOCK") or os.getenv("HFT_CMD_SOCK", "/tmp/hft_cmd.sock")
        md_sock = os.getenv("MD_SOCK") or os.getenv("HFT_MD_SOCK", "/tmp/hft_md.sock")
        return Settings(
            cmd_sock=cmd_sock,
            md_sock=md_sock,
            log_level=os.getenv("GATEWAY_LOG_LEVEL", "INFO"),
            users_store=os.getenv("GATEWAY_USERS_FILE", "./users.json"),
            admins_file=os.getenv("GATEWAY_ADMINS_FILE", "./admins.txt"),
            # Disable auth by default; can be re-enabled via env
            enable_auth=Settings._env_bool("GATEWAY_ENABLE_AUTH", True),
            allowed_origins=Settings._env_list("GATEWAY_ALLOWED_ORIGINS"),
            request_timeout=timeout,
            cookie_secure=Settings._env_bool("GATEWAY_COOKIE_SECURE", False),
            cookie_samesite=os.getenv("GATEWAY_COOKIE_SAMESITE", "Lax"),
            admin_passkey=os.getenv("ADMIN_KEY", "").strip() or os.getenv("GATEWAY_ADMIN_PASSKEY", "").strip(),
        )


_SETTINGS = Settings.from_env()


def get_settings() -> Settings:
    return _SETTINGS
