import asyncio
import pathlib
import sys
import types
from typing import Any, Callable

import pytest

try:  # pragma: no cover - exercised when FastAPI is available
    from fastapi import HTTPException  # type: ignore
except ModuleNotFoundError:  # pragma: no cover - exercised in lightweight test envs
    fastapi_stub = types.ModuleType("fastapi")

    class HTTPException(Exception):
        def __init__(self, status_code: int, detail: Any = None) -> None:
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail

    class WebSocket:  # Minimal placeholder to satisfy imports
        async def accept(self) -> None:  # pragma: no cover - not exercised in tests
            raise NotImplementedError

        async def send_text(self, data: str) -> None:  # pragma: no cover
            raise NotImplementedError

        async def receive_text(self) -> str:  # pragma: no cover
            raise NotImplementedError

        async def close(self) -> None:  # pragma: no cover
            raise NotImplementedError

    class WebSocketDisconnect(Exception):
        pass

    def _decorator() -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def wrapper(func: Callable[..., Any]) -> Callable[..., Any]:
            return func

        return wrapper

    class FastAPI:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.routes: list[tuple[str, Callable[..., Any]]] = []

        def post(self, path: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
            return _decorator()

        def get(self, path: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
            return _decorator()

        def websocket(self, path: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
            return _decorator()

        def on_event(self, event: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
            return _decorator()

        def exception_handler(
            self, exc_type: type[BaseException]
        ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
            return _decorator()

    def Body(default: Any = None) -> Any:  # pragma: no cover
        return default

    def Query(default: Any = None, *args: Any, **kwargs: Any) -> Any:  # pragma: no cover
        return default

    class Request:  # pragma: no cover
        def __init__(self) -> None:
            self.cookies: dict[str, str] = {}

    class Response:  # pragma: no cover
        def __init__(self, content: Any = None, status_code: int = 200) -> None:
            self.content = content
            self.status_code = status_code

        def set_cookie(self, *args: Any, **kwargs: Any) -> None:
            pass

    responses_stub = types.ModuleType("fastapi.responses")

    class JSONResponse(Response):  # pragma: no cover
        pass

    fastapi_stub.FastAPI = FastAPI
    fastapi_stub.WebSocket = WebSocket
    fastapi_stub.WebSocketDisconnect = WebSocketDisconnect
    fastapi_stub.HTTPException = HTTPException
    fastapi_stub.Query = Query
    fastapi_stub.Body = Body
    fastapi_stub.Request = Request
    fastapi_stub.Response = Response
    fastapi_stub.responses = responses_stub
    sys.modules["fastapi"] = fastapi_stub
    responses_stub.JSONResponse = JSONResponse
    sys.modules["fastapi.responses"] = responses_stub

try:  # pragma: no cover - exercised when Pydantic is available
    import pydantic  # type: ignore  # noqa: F401
except ModuleNotFoundError:  # pragma: no cover
    pydantic_stub = types.ModuleType("pydantic")

    class BaseModel:
        def dict(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            return self.__dict__

    def Field(default: Any = None, *args: Any, **kwargs: Any) -> Any:
        return default

    pydantic_stub.BaseModel = BaseModel
    pydantic_stub.Field = Field
    sys.modules["pydantic"] = pydantic_stub

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SERVER_DIR = ROOT / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from server.config import Settings
from server.market_bridge_server import CmdClient


class _DummyWriter:
    def __init__(self) -> None:
        self.writes: list[bytes] = []

    def write(self, data: bytes) -> None:
        self.writes.append(data)

    async def drain(self) -> None:
        await asyncio.sleep(0)


def test_cmdclient_request_timeout() -> None:
    async def _run() -> None:
        client = CmdClient("/tmp/test.sock", settings=Settings(request_timeout=0.01))
        client._connected_evt.set()
        client._writer = _DummyWriter()  # type: ignore[assignment]

        with pytest.raises(HTTPException) as excinfo:
            await client.request("test.op", {})

        assert excinfo.value.status_code == 504
        assert excinfo.value.detail == "CMD_TIMEOUT"
        assert client._pending == {}

    asyncio.run(_run())
