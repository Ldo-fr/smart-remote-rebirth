"""Configuration du banc d'essais et fixtures pour Sevenhugs Smart Remote (Phase 1).

Fournit les fixtures d'isolation, l'émulateur asynchrone Keep-Alive (MockSmartRemoteServer),
et garantit la compatibilité complète avec pytest et l'Event Loop asyncio.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import types
from typing import Any, Callable

# 1. Configuration des chemins d'importation
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PYLIB_DIR = os.path.join(PROJECT_ROOT, ".pylib")

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
if os.path.isdir(PYLIB_DIR) and PYLIB_DIR not in sys.path:
    sys.path.insert(0, PYLIB_DIR)

# 2. Fourniture d'un module pytest compatible si non installé sur l'hôte
try:
    import pytest
except ImportError:
    class _RaisesContext:
        def __init__(self, expected_exc: type[Exception] | tuple[type[Exception], ...], match: str | None = None) -> None:
            self.expected_exc = expected_exc
            self.match = match
            self.value: Exception | None = None

        def __enter__(self) -> _RaisesContext:
            return self

        def __exit__(self, exc_type: type[Exception] | None, exc_val: Exception | None, exc_tb: Any) -> bool:
            if exc_type is None:
                exc_name = (
                    tuple(e.__name__ for e in self.expected_exc)
                    if isinstance(self.expected_exc, tuple)
                    else getattr(self.expected_exc, "__name__", str(self.expected_exc))
                )
                raise AssertionError(f"Exception {exc_name} attendue mais non levée")
            if not issubclass(exc_type, self.expected_exc):
                return False
            self.value = exc_val
            if self.match is not None and exc_val is not None:
                if self.match not in str(exc_val):
                    raise AssertionError(f"Le message '{exc_val}' ne contient pas le motif '{self.match}'")
            return True

    def _raises(expected_exc: type[Exception], *args: Any, **kwargs: Any) -> Any:
        match_str = kwargs.get("match")
        if args and callable(args[0]):
            fn = args[0]
            try:
                fn(*args[1:], **kwargs)
            except expected_exc as e:
                return e
            raise AssertionError(f"Exception {expected_exc.__name__} attendue mais non levée")
        return _RaisesContext(expected_exc, match=match_str)

    def _fixture(*args: Any, **kwargs: Any) -> Callable:
        def decorator(fn: Callable) -> Callable:
            fn.__pytest_fixture__ = True
            return fn
        if args and callable(args[0]):
            return decorator(args[0])
        return decorator

    class _Mark:
        def asyncio(self, fn: Callable) -> Callable:
            fn.__pytest_asyncio__ = True
            return fn

        def parametrize(self, argnames: str | list[str], argvalues: list[Any]) -> Callable:
            def decorator(fn: Callable) -> Callable:
                fn.__pytest_parametrize__ = (argnames, argvalues)
                return fn
            return decorator

    pytest_shim = types.ModuleType("pytest")
    pytest_shim.raises = _raises
    pytest_shim.fixture = _fixture
    pytest_shim.mark = _Mark()
    pytest_shim.fail = lambda msg="": (_ for _ in ()).throw(AssertionError(msg))
    pytest_shim.skip = lambda msg="": (_ for _ in ()).throw(Exception(f"Skipped: {msg}"))
    sys.modules["pytest"] = pytest_shim
    pytest = pytest_shim

# 3. Fourniture d'un aiohttp compatible Keep-Alive si non installé sur l'hôte
try:
    import aiohttp
    import aiohttp.web
except ImportError:
    class ClientError(Exception):
        pass

    class ClientConnectionError(ClientError):
        pass

    class ClientPayloadError(ClientError):
        pass

    class ClientTimeout:
        def __init__(self, total: float | None = None) -> None:
            self.total = total

    class TCPConnector:
        def __init__(
            self,
            force_close: bool = False,
            limit: int = 1,
            limit_per_host: int = 1,
            enable_cleanup_closed: bool = True,
            keepalive_timeout: float = 60.0,
        ) -> None:
            self.force_close = force_close
            self.limit = limit
            self.limit_per_host = limit_per_host
            self.enable_cleanup_closed = enable_cleanup_closed
            self.keepalive_timeout = keepalive_timeout
            self.active_connections: dict[tuple[str, int], tuple[asyncio.StreamReader, asyncio.StreamWriter]] = {}

        async def get_connection(self, host: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
            key = (host, port)
            if not self.force_close and key in self.active_connections:
                r, w = self.active_connections[key]
                if not w.is_closing():
                    return r, w

            r, w = await asyncio.open_connection(host, port)
            if not self.force_close:
                self.active_connections[key] = (r, w)
            return r, w

        def release_connection(self, host: str, port: int, close: bool = False) -> None:
            key = (host, port)
            if close and key in self.active_connections:
                r, w = self.active_connections.pop(key)
                try:
                    w.close()
                    loop = asyncio.get_running_loop()
                    if loop.is_running():
                        loop.create_task(w.wait_closed())
                except Exception:
                    pass

        def close(self) -> None:
            for r, w in list(self.active_connections.values()):
                try:
                    w.close()
                    loop = asyncio.get_running_loop()
                    if loop.is_running():
                        loop.create_task(w.wait_closed())
                except Exception:
                    pass
            self.active_connections.clear()

    class _ClientResponseContext:
        def __init__(self, coro: Any) -> None:
            self.coro = coro
            self.response: Any = None

        async def __aenter__(self) -> Any:
            self.response = await self.coro
            return self.response

        async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
            pass

    class FakeClientResponse:
        def __init__(self, status: int, headers: dict[str, str], body: bytes) -> None:
            self.status = status
            self.headers = headers
            self._body = body
            self.cookies = {}
            if "Set-Cookie" in headers:
                cookie_val = headers["Set-Cookie"].split(";")[0]
                if "=" in cookie_val:
                    cname, cval = cookie_val.split("=", 1)
                    obj = types.SimpleNamespace()
                    obj.value = cval
                    self.cookies[cname] = obj

        async def read(self) -> bytes:
            return self._body

        async def text(self) -> str:
            return self._body.decode("utf-8", errors="replace")

        async def json(self) -> Any:
            return json.loads(self._body.decode("utf-8"))

    class ClientSession:
        def __init__(self, connector: TCPConnector | None = None) -> None:
            self.connector = connector or TCPConnector()
            self._closed = False

        async def close(self) -> None:
            self._closed = True
            self.connector.close()

        @property
        def closed(self) -> bool:
            return self._closed

        def detach(self) -> None:
            # Le vrai detach() laisse ouvert le connecteur partagé de Home Assistant ; ici chaque
            # session possède le sien, qu'il faut fermer pour ne pas laisser de sockets ouvertes.
            self._closed = True
            self.connector.close()

        def request(
            self,
            method: str,
            url: str,
            data: bytes | str | None = None,
            headers: dict[str, str] | None = None,
            timeout: Any = None,
        ) -> _ClientResponseContext:
            return _ClientResponseContext(self._async_request(method, url, data, headers, timeout))

        def get(self, url: str, headers: dict[str, str] | None = None, timeout: Any = None) -> _ClientResponseContext:
            return self.request("GET", url, headers=headers, timeout=timeout)

        def post(
            self,
            url: str,
            data: bytes | str | None = None,
            headers: dict[str, str] | None = None,
            timeout: Any = None,
        ) -> _ClientResponseContext:
            return self.request("POST", url, data=data, headers=headers, timeout=timeout)

        async def _async_request(
            self,
            method: str,
            url: str,
            data: bytes | str | None = None,
            headers: dict[str, str] | None = None,
            timeout: Any = None,
        ) -> FakeClientResponse:
            if self._closed:
                raise ClientConnectionError("ClientSession is closed")

            # Extraction de l'hôte et du chemin
            clean_url = url.replace("http://", "")
            host_port, _, path = clean_url.partition("/")
            path = "/" + path
            if ":" in host_port:
                h, p = host_port.split(":")
                port = int(p)
            else:
                h = host_port
                port = 80

            timeout_sec = 15.0
            if timeout is not None:
                if isinstance(timeout, (int, float)):
                    timeout_sec = float(timeout)
                elif hasattr(timeout, "total") and timeout.total is not None:
                    timeout_sec = float(timeout.total)

            async def _perform_io() -> FakeClientResponse:
                r, w = await self.connector.get_connection(h, port)
                req_headers = dict(headers or {})
                if "Host" not in req_headers:
                    req_headers["Host"] = host_port
                if "Connection" not in req_headers and not self.connector.force_close:
                    req_headers["Connection"] = "Keep-Alive"

                body_bytes = b""
                if data is not None:
                    if isinstance(data, str):
                        body_bytes = data.encode("utf-8")
                    elif isinstance(data, (bytes, bytearray)):
                        body_bytes = bytes(data)
                req_headers["Content-Length"] = str(len(body_bytes))

                req_lines = [f"{method} {path} HTTP/1.1"]
                for k, v in req_headers.items():
                    req_lines.append(f"{k}: {v}")
                req_lines.append("")
                req_lines.append("")
                header_bytes = "\r\n".join(req_lines).encode("latin-1")

                try:
                    w.write(header_bytes + body_bytes)
                    await w.drain()
                except Exception as e:
                    self.connector.release_connection(h, port, close=True)
                    raise ClientConnectionError(f"Connection failed writing: {e}") from e

                # Lecture de la réponse HTTP
                try:
                    status_line = await r.readline()
                    if not status_line:
                        self.connector.release_connection(h, port, close=True)
                        raise ClientConnectionError("Server disconnected unexpectedly")

                    parts = status_line.decode("latin-1").split(" ", 2)
                    status_code = int(parts[1]) if len(parts) > 1 else 500

                    # Lecture des en-têtes
                    resp_headers: dict[str, str] = {}
                    while True:
                        hline = await r.readline()
                        if hline in (b"\r\n", b"\n", b""):
                            break
                        hstr = hline.decode("latin-1").strip()
                        if ":" in hstr:
                            hk, hv = hstr.split(":", 1)
                            resp_headers[hk.strip()] = hv.strip()

                    # Lecture du corps
                    cl_str = resp_headers.get("Content-Length")
                    if cl_str is not None:
                        body_len = int(cl_str)
                        resp_body = await r.readexactly(body_len) if body_len > 0 else b""
                    elif resp_headers.get("Transfer-Encoding", "").lower() == "chunked":
                        chunks = []
                        while True:
                            size_line = await r.readline()
                            chunk_size = int(size_line.strip(), 16)
                            if chunk_size == 0:
                                await r.readline()  # \r\n
                                break
                            chunk = await r.readexactly(chunk_size)
                            chunks.append(chunk)
                            await r.readline()  # \r\n
                        resp_body = b"".join(chunks)
                    else:
                        resp_body = b""

                    if self.connector.force_close or resp_headers.get("Connection", "").lower() == "close":
                        self.connector.release_connection(h, port, close=True)

                    return FakeClientResponse(status_code, resp_headers, resp_body)

                except Exception as e:
                    self.connector.release_connection(h, port, close=True)
                    if isinstance(e, ClientError):
                        raise
                    raise ClientConnectionError(f"HTTP request error: {e}") from e

            try:
                return await asyncio.wait_for(_perform_io(), timeout=timeout_sec)
            except asyncio.TimeoutError as err:
                self.connector.release_connection(h, port, close=True)
                raise asyncio.TimeoutError(f"HTTP timeout after {timeout_sec}s") from err

    aiohttp_shim = types.ModuleType("aiohttp")
    aiohttp_shim.ClientSession = ClientSession
    aiohttp_shim.TCPConnector = TCPConnector
    aiohttp_shim.ClientTimeout = ClientTimeout
    aiohttp_shim.ClientError = ClientError
    aiohttp_shim.ClientConnectionError = ClientConnectionError
    aiohttp_shim.ClientPayloadError = ClientPayloadError

    web_shim = types.ModuleType("aiohttp.web")
    aiohttp_shim.web = web_shim

    sys.modules["aiohttp"] = aiohttp_shim
    sys.modules["aiohttp.web"] = web_shim
    aiohttp = aiohttp_shim

# Chargement immédiat des mocks Home Assistant (Phase 2), avant tout import de l'intégration
import tests.ha_mock  # noqa: F401, I001

from cryptography.hazmat.primitives.asymmetric import ed25519

from custom_components.smart_remote_rebirth.client import AsyncSmartRemoteClient
from tests.mock_remote import MockSmartRemoteServer  # noqa: F401 - réexporté pour les tests existants


@pytest.fixture
def test_keys() -> dict[str, Any]:
    """Fixture fournissant un jeu de clés déterministe valide."""
    client_sk = ed25519.Ed25519PrivateKey.generate()
    client_pk = client_sk.public_key().public_bytes_raw()

    remote_sk = ed25519.Ed25519PrivateKey.generate()
    remote_pk = remote_sk.public_key().public_bytes_raw()

    return {
        "controller_id": "test-controller-uuid-1234",
        "client_private_key": client_sk.private_bytes_raw().hex(),
        "client_public_key": client_pk.hex(),
        "remote_id": "5726",
        "remote_public_key": remote_pk.hex(),
    }


@pytest.fixture
async def mock_server():
    """Fixture démarrant le serveur mock asynchrone."""
    server = MockSmartRemoteServer(pair_setup_delay=0.05)
    await server.start()
    yield server
    await server.stop()


@pytest.fixture
async def client(mock_server, test_keys):
    """Fixture instanciant le client connecté au serveur mock."""
    connector = aiohttp.TCPConnector(
        force_close=False,
        limit=1,
        limit_per_host=1,
        enable_cleanup_closed=True,
        keepalive_timeout=60.0,
    )
    session = aiohttp.ClientSession(connector=connector)
    # Aligner la clé publique du serveur mock avec les clés de test
    test_keys["remote_public_key"] = mock_server.remote_pk.hex()
    client_obj = AsyncSmartRemoteClient(
        host=f"{mock_server.host}:{mock_server.port}",
        session=session,
        keys=test_keys,
    )
    yield client_obj
    await client_obj.close()
    await session.close()
