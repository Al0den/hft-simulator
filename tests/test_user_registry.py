import asyncio
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest


def _install_fastapi_stub() -> None:
    fastapi_stub = ModuleType("fastapi")

    class _Dummy:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def on_event(self, *_args, **_kwargs):
            def _decorator(func):
                return func

            return _decorator

        def _route(self, *_args, **_kwargs):
            def _decorator(func):
                return func

            return _decorator

        get = post = put = delete = patch = websocket = _route  # type: ignore

        def exception_handler(self, *_args, **_kwargs):
            return self._route()

    class _HTTPException(Exception):
        def __init__(self, status_code: int, detail: object = None) -> None:
            self.status_code = status_code
            self.detail = detail
            super().__init__(status_code, detail)

    fastapi_stub.FastAPI = _Dummy
    fastapi_stub.WebSocket = _Dummy
    fastapi_stub.WebSocketDisconnect = Exception
    fastapi_stub.HTTPException = _HTTPException
    fastapi_stub.Query = lambda *args, **kwargs: None
    fastapi_stub.Body = lambda *args, **kwargs: None
    fastapi_stub.Request = _Dummy
    fastapi_stub.Response = _Dummy

    responses_stub = ModuleType("fastapi.responses")

    class _JSONResponse:
        def __init__(self, *args, **kwargs) -> None:
            pass

    responses_stub.JSONResponse = _JSONResponse

    fastapi_stub.responses = responses_stub

    sys.modules.setdefault("fastapi", fastapi_stub)
    sys.modules.setdefault("fastapi.responses", responses_stub)


def _install_pydantic_stub() -> None:
    pydantic_stub = ModuleType("pydantic")

    class _BaseModel:
        def __init__(self, **data: object) -> None:
            for key, value in data.items():
                setattr(self, key, value)

        def dict(self) -> dict:
            return dict(self.__dict__)

    def _field(*args, **kwargs):  # pragma: no cover - simple stub
        return kwargs.get("default")

    pydantic_stub.BaseModel = _BaseModel
    pydantic_stub.Field = _field

    sys.modules.setdefault("pydantic", pydantic_stub)


_install_fastapi_stub()
_install_pydantic_stub()

root_dir = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root_dir))
sys.path.insert(0, str(root_dir / "server"))

from server.market_bridge_server import UserRegistry, cmd, settings


def test_require_user_starts_single_shared_login(monkeypatch):
    original_enable_auth = settings.enable_auth
    settings.enable_auth = False
    registry = UserRegistry()

    call_count = 0

    async def fake_request(op: str, payload: dict) -> dict:
        nonlocal call_count
        call_count += 1
        await asyncio.sleep(0)
        return {"payload": {"status": "ok", "user": "shared", "session": "shared"}}

    monkeypatch.setattr(cmd, "request", fake_request)

    request = SimpleNamespace(cookies={})

    async def _exercise() -> None:
        for _ in range(3):
            entry, _ = await registry.require_user(request)
            assert entry.uid == "shared"

        task = registry._shared_login_task
        assert task is not None
        await task

    try:
        asyncio.run(_exercise())
        assert call_count == 1
    finally:
        settings.enable_auth = original_enable_auth
