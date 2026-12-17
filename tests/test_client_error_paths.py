"""Chemins d'erreur du client réseau, contre une session HTTP scriptée.

Le faux appareil (`tests/mock_remote.py`) répond toujours correctement : ces tests rejouent à la place
les réponses invalides, les erreurs réseau et les refus que la vraie télécommande peut renvoyer.
"""

from __future__ import annotations

from collections.abc import Callable
import json
import logging
from typing import Any
from unittest.mock import AsyncMock

import aiohttp
from cryptography.hazmat.primitives.asymmetric import ed25519
import pytest

from custom_components.smart_remote_rebirth.client import (
    AsyncSmartRemoteClient,
    SmartRemoteAuthError,
    SmartRemoteConnectionError,
)
from custom_components.smart_remote_rebirth.crypto import encode_tlv, encrypt_api_payload

KEY = bytes(range(32))


class FakeResponse:
    def __init__(self, status: int = 200, body: bytes = b"", headers: dict[str, str] | None = None) -> None:
        self.status = status
        self._body = body
        self.headers = headers or {}

    async def read(self) -> bytes:
        return self._body

    async def __aenter__(self) -> FakeResponse:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None


class FakeSession:
    """Rejoue, dans l'ordre, une réponse ou une exception par appel HTTP."""

    def __init__(self, *replies: FakeResponse | Exception) -> None:
        self.replies = list(replies)

    def _next(self, *args: object, **kwargs: object) -> FakeResponse:
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    post = request = get = _next


def make_client(session: Any = None, *, verified: bool = False, **keys: Any) -> AsyncSmartRemoteClient:
    client = AsyncSmartRemoteClient(host="remote.test", session=session or FakeSession(), keys=keys)
    if verified:
        client._session_write_key = KEY
        client._session_read_key = KEY
        client._controller_id = "controller"
    return client


def encrypted(payload: object) -> bytes:
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return encrypt_api_payload(KEY, raw)


def route(responses: dict[tuple[str, str], object]) -> Callable[..., Any]:
    """Faux `async_request` : renvoie la réponse prévue, ou lève l'exception prévue."""
    calls: list[tuple[str, str, Any]] = []

    async def fake_request(method: str, path: str, payload: Any = None, extra_headers: Any = None) -> Any:
        calls.append((method, path, payload))
        reply = responses.get((method, path))
        if isinstance(reply, Exception):
            raise reply
        return reply

    fake_request.calls = calls  # type: ignore[attr-defined]
    return fake_request


class TestKeyLoading:
    def test_raw_bytes_keys_are_accepted(self) -> None:
        sk = ed25519.Ed25519PrivateKey.generate()
        pk = ed25519.Ed25519PrivateKey.generate().public_key()
        client = make_client(
            client_private_key=sk.private_bytes_raw(),
            remote_public_key=bytearray(pk.public_bytes_raw()),
        )
        assert client._client_sk is not None
        assert client._remote_pk is not None


class TestVersionHeaders:
    def test_min_version_is_lowered_with_the_remote_version(self) -> None:
        client = make_client()
        client._min_api_version = "30"
        assert client._update_api_version_from_headers({"X-Version": "25"}) is True
        assert (client.api_version, client.min_api_version) == ("25", "25")


class TestEncryptedRequest:
    async def test_missing_session_keys(self) -> None:
        with pytest.raises(SmartRemoteAuthError, match="Clés de session"):
            await make_client()._raw_encrypted_request("GET", "/api/settings")

    async def test_forbidden_after_version_change(self) -> None:
        session = FakeSession(FakeResponse(403, headers={"X-Version": "99"}))
        with pytest.raises(SmartRemoteAuthError, match="403"):
            await make_client(session, verified=True)._raw_encrypted_request("GET", "/api/settings")

    async def test_unreadable_400_means_an_expired_session(self) -> None:
        session = FakeSession(FakeResponse(400, b"bad session"))
        with pytest.raises(SmartRemoteAuthError, match="bad session"):
            await make_client(session, verified=True)._raw_encrypted_request("GET", "/api/settings")

    async def test_hello_404_still_proves_the_remote_is_up(self) -> None:
        client = make_client(FakeSession(FakeResponse(404)), verified=True)
        assert await client._raw_encrypted_request("GET", "/api/hello") == {"status": "ok", "code": 404}

    async def test_server_error_reports_the_decrypted_detail(self) -> None:
        session = FakeSession(FakeResponse(500, encrypted(b"boom")))
        with pytest.raises(SmartRemoteConnectionError, match="500 - boom"):
            await make_client(session, verified=True)._raw_encrypted_request("GET", "/api/settings")

    async def test_no_content(self) -> None:
        client = make_client(FakeSession(FakeResponse(204)), verified=True)
        assert await client._raw_encrypted_request("DELETE", "/api/devices", {"id": "x"}) == {}

    async def test_forged_response_is_rejected(self) -> None:
        client = make_client(FakeSession(FakeResponse(200, b"x" * 40)), verified=True)
        with pytest.raises(SmartRemoteAuthError, match="Poly1305"):
            await client._raw_encrypted_request("GET", "/api/settings")
        assert client.is_verified is False

    async def test_decrypted_garbage_is_rejected(self) -> None:
        client = make_client(FakeSession(FakeResponse(200, encrypted(b"not json"))), verified=True)
        with pytest.raises(SmartRemoteAuthError, match="Contenu déchiffré invalide"):
            await client._raw_encrypted_request("GET", "/api/settings")

    async def test_network_error(self) -> None:
        client = make_client(FakeSession(aiohttp.ClientConnectionError("reset")), verified=True)
        with pytest.raises(SmartRemoteConnectionError, match="reset"):
            await client._raw_encrypted_request("GET", "/api/settings")

    def test_error_body_description(self) -> None:
        client = make_client()
        assert client._try_decode_error_bytes(b"") == ""
        assert client._try_decode_error_bytes(b"\xff\x00") == " (payload 2 octets)"


class TestPairSetup:
    @pytest.mark.parametrize(
        ("reply", "error", "message"),
        [
            (FakeResponse(500), SmartRemoteConnectionError, "500"),
            (aiohttp.ClientConnectionError("down"), SmartRemoteConnectionError, "down"),
            (FakeResponse(200, encode_tlv([(0x07, 2)])), SmartRemoteAuthError, "erreur code"),
            (FakeResponse(200, encode_tlv([(0x02, b"salt")])), SmartRemoteAuthError, "incomplète"),
        ],
    )
    async def test_m1_failures(self, reply: Any, error: type[Exception], message: str) -> None:
        with pytest.raises(error, match=message):
            await make_client(FakeSession(reply)).async_pair_setup_m1()


class TestPairVerify:
    async def test_needs_a_controller_key(self) -> None:
        with pytest.raises(SmartRemoteAuthError, match="Clé privée"):
            await make_client()._do_execute_pair_verify_handshake()

    async def test_needs_a_controller_id(self) -> None:
        sk = ed25519.Ed25519PrivateKey.generate().private_bytes_raw().hex()
        with pytest.raises(SmartRemoteAuthError, match="controller_id"):
            await make_client(client_private_key=sk)._do_execute_pair_verify_handshake()

    @pytest.mark.parametrize(
        ("reply", "error", "message"),
        [
            (FakeResponse(500), SmartRemoteAuthError, "500"),
            (aiohttp.ClientConnectionError("down"), SmartRemoteConnectionError, "down"),
            (FakeResponse(200, encode_tlv([(0x07, 2)])), SmartRemoteAuthError, "tag 0x07"),
            (FakeResponse(200, encode_tlv([(0x03, bytes(32))])), SmartRemoteAuthError, "incomplet"),
            (
                FakeResponse(200, encode_tlv([(0x03, bytes(range(1, 33))), (0x05, b"x" * 40)])),
                SmartRemoteAuthError,
                "déchiffrement de M2",
            ),
        ],
    )
    async def test_m1_and_m2_failures(self, reply: Any, error: type[Exception], message: str) -> None:
        sk = ed25519.Ed25519PrivateKey.generate().private_bytes_raw().hex()
        client = make_client(FakeSession(reply), client_private_key=sk, controller_id="controller")
        with pytest.raises(error, match=message):
            await client._do_execute_pair_verify_handshake()


class TestWebhookAssistant:
    def test_empty_state_builds_no_payload(self) -> None:
        assert make_client().build_lua_payload(None) == {}

    @pytest.mark.parametrize(
        ("responses", "message"),
        [
            ({("GET", "/api/manifests"): {"not": "a list"}}, "Format inattendu"),
            ({("GET", "/api/manifests"): [{"id": "other"}]}, "introuvable"),
            (
                {
                    ("GET", "/api/manifests"): [{"id": "sevenhugs.control.webhooks"}],
                    ("POST", "/api/devices"): {"no": "url"},
                },
                "initialisation",
            ),
        ],
    )
    async def test_setup_cannot_start(self, responses: dict, message: str) -> None:
        client = make_client()
        client.async_request = route(responses)  # type: ignore[method-assign]
        with pytest.raises(SmartRemoteConnectionError, match=message):
            await client.async_push_webhooks(["Test|POST|http://ha/x"])


class TestRemoteItems:
    async def test_rename_handles_groups_missing_items_and_failures(self, caplog: pytest.LogCaptureFixture) -> None:
        client = make_client()
        client.async_request = route({  # type: ignore[method-assign]
            ("GET", "/api/devices"): [
                {"devices_info": [{"package_id": "pkg", "device_id": "tv", "name": "TV"}]}
            ],
            ("GET", "/api/components-groups"): [{"id": "g1", "name": "Salon"}, "garbage"],
            ("PUT", "/api/devices"): SmartRemoteConnectionError("refused"),
        })
        with caplog.at_level(logging.WARNING):
            await client._async_rename_carousel_items({
                "sevenhugs.control.groups:g1": "Séjour",
                "sevenhugs.control.groups:g2": "Absent",
                "pkg:missing": "Absent",
                "pkg:tv": "Télé",
            })
        assert ("PUT", "/api/components-groups", {"id": "g1", "name": "Séjour"}) in client.async_request.calls
        assert "Groupe sevenhugs.control.groups:g2 introuvable" in caplog.text
        assert "Appareil pkg:missing introuvable" in caplog.text
        assert "Échec du renommage de pkg:tv" in caplog.text

    async def test_groups_unavailable(self) -> None:
        client = make_client()
        client.async_request = route({("GET", "/api/components-groups"): SmartRemoteConnectionError("x")})  # type: ignore[method-assign]
        assert await client._async_load_groups_map() == {}

    async def test_delete_continues_when_the_carousel_cannot_be_updated(self) -> None:
        client = make_client()
        client.async_request = route({  # type: ignore[method-assign]
            ("GET", "/api/settings"): SmartRemoteConnectionError("asleep"),
        })
        assert await client.async_delete_remote_items(["sevenhugs.control.groups:g1"]) == 1
        assert ("DELETE", "/api/components-groups", {"id": "g1", "package_id": "sevenhugs.control.groups"}) in (
            client.async_request.calls
        )

    async def test_delete_failure_is_not_counted(self) -> None:
        client = make_client()
        client.async_request = route({("DELETE", "/api/devices"): SmartRemoteConnectionError("x")})  # type: ignore[method-assign]
        assert await client.async_delete_remote_items(["pkg:tv"]) == 0


class TestScreensBackup:
    async def test_export_needs_the_carousel(self) -> None:
        client = make_client()
        client.async_request = route({("GET", "/api/settings"): {"no": "carousel"}})  # type: ignore[method-assign]
        with pytest.raises(SmartRemoteConnectionError, match="carousel_order"):
            await client.async_export_screens()

    async def test_export_keeps_only_screens_with_an_id(self) -> None:
        client = make_client()
        client.async_request = route({  # type: ignore[method-assign]
            ("GET", "/api/settings"): {"carousel_order": [
                {"id": "pkg:tv", "name": "TV"},
                {"name": "no id"},
                "garbage",
            ]},
        })
        exported = await client.async_export_screens()
        assert exported == {"carousel_order": [{"id": "pkg:tv", "name": "TV"}]}

    async def test_restore_keeps_current_names_when_the_backup_has_none(self) -> None:
        client = make_client()
        client.async_request = route({("GET", "/api/settings"): {"carousel_order": [{"id": "pkg:tv", "name": "TV"}]}})  # type: ignore[method-assign]
        orders: list[Any] = []

        async def update(items: Any, **kwargs: Any) -> list[Any]:
            orders.append(items)
            return []

        client.async_update_carousel_order = update  # type: ignore[method-assign]
        result = await client.async_restore_screens(
            # Sauvegarde antérieure à la 0.12 : ses grilles 6x12 sont ignorées
            {"carousel_order": [{"id": "pkg:tv"}, "garbage"], "custom_ui": {"pkg:tv": {"customized": True}}}
        )
        assert orders == [[{"id": "pkg:tv", "hidden": False}]]
        assert result == {"screens": 1, "missing": []}

    async def test_restore_with_nothing_left_on_the_remote(self) -> None:
        client = make_client()
        client.async_request = route({("GET", "/api/settings"): None})  # type: ignore[method-assign]
        result = await client.async_restore_screens({"carousel_order": [{"id": "pkg:tv"}]})
        assert result == {"screens": 0, "missing": ["pkg:tv"]}

    async def test_restore_finds_the_only_home_assistant_screen_without_its_name(self) -> None:
        client = make_client()
        client.async_request = route({  # type: ignore[method-assign]
            ("GET", "/api/settings"): {"carousel_order": [{"id": "pkg:tv"}, {"id": "sevenhugs.control.webhooks:new"}]},
        })
        orders: list[Any] = []

        async def update(items: Any, **kwargs: Any) -> list[Any]:
            orders.append(items)
            return []

        client.async_update_carousel_order = update  # type: ignore[method-assign]
        result = await client.async_restore_screens({
            "carousel_order": [{"id": "sevenhugs.control.webhooks:old", "name": " Maison "}, {"id": "pkg:tv"}],
        })
        # Le nom d'un écran Home Assistant vient des options : il n'est pas réécrit
        assert orders == [[
            {"id": "sevenhugs.control.webhooks:new", "hidden": False},
            {"id": "pkg:tv", "hidden": False},
        ]]
        assert result["missing"] == []

    async def test_restore_finds_home_assistant_screens_by_name(self) -> None:
        client = make_client()
        client.async_request = route({  # type: ignore[method-assign]
            ("GET", "/api/settings"): {"carousel_order": [
                {"id": "sevenhugs.control.webhooks:a"}, {"id": "sevenhugs.control.webhooks:b"}, {"id": "pkg:tv"},
            ]},
        })
        orders: list[Any] = []

        async def update(items: Any, **kwargs: Any) -> list[Any]:
            orders.append(items)
            return []

        client.async_update_carousel_order = update  # type: ignore[method-assign]
        result = await client.async_restore_screens(
            {"carousel_order": [
                {"id": "pkg:tv"},
                {"id": "sevenhugs.control.webhooks:old2", "name": "Chambre", "hidden": True},
                {"id": "sevenhugs.control.webhooks:old1", "name": "Salon"},
                {"id": "sevenhugs.control.webhooks:old3", "name": "Garage"},
            ]},
            {"salon": "sevenhugs.control.webhooks:a", "Chambre ": "sevenhugs.control.webhooks:b"},
        )
        assert [item["id"] for item in orders[0]] == [
            "pkg:tv", "sevenhugs.control.webhooks:b", "sevenhugs.control.webhooks:a",
        ]
        assert orders[0][1]["hidden"] is True
        assert result["missing"] == ["sevenhugs.control.webhooks:old3"]

    async def test_new_webhook_screen_is_found_by_comparing_the_carousel(self) -> None:
        client = make_client()
        carousels = [
            {"carousel_order": [{"id": "sevenhugs.control.webhooks:a"}]},
            {"carousel_order": [{"id": "sevenhugs.control.webhooks:a"}, {"id": "sevenhugs.control.webhooks:b"}]},
        ]

        async def request(method: str, path: str, *args: Any, **kwargs: Any) -> Any:
            return carousels.pop(0)

        client.async_request = request  # type: ignore[method-assign]
        client.async_push_webhooks = AsyncMock(return_value=True)  # type: ignore[method-assign]
        assert await client.async_create_webhook_screen([]) == "sevenhugs.control.webhooks:b"

    async def test_webhook_screen_creation_fails_when_nothing_appears(self) -> None:
        client = make_client()
        client.async_request = route({("GET", "/api/settings"): {"carousel_order": []}})  # type: ignore[method-assign]
        client.async_push_webhooks = AsyncMock(return_value=True)  # type: ignore[method-assign]
        with pytest.raises(SmartRemoteConnectionError, match="introuvable"):
            await client.async_create_webhook_screen([])
        client.async_push_webhooks = AsyncMock(return_value=False)  # type: ignore[method-assign]
        with pytest.raises(SmartRemoteConnectionError, match="n'a pas créé"):
            await client.async_create_webhook_screen([])

    async def test_webhook_screen_list_needs_the_carousel(self) -> None:
        client = make_client()
        client.async_request = route({("GET", "/api/settings"): {"no": "carousel"}})  # type: ignore[method-assign]
        with pytest.raises(SmartRemoteConnectionError, match="carousel_order"):
            await client.async_list_webhook_screens()
