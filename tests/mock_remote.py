"""Faux appareil Sevenhugs SR1A : serveur TCP local parlant le vrai protocole.

Ne dépend d'aucun module Home Assistant : il implémente le côté télécommande (SRP-6a, Pair-Verify,
API chiffrée, assistant Lua) pour que l'intégration soit testée de bout en bout sans matériel.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
from typing import Any

from cryptography.hazmat.primitives.asymmetric import ed25519, x25519
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

from custom_components.smart_remote_rebirth.crypto import (
    API_NONCE,
    NONCE_PS_MSG06,
    NONCE_PV_MSG02,
    SRP_G,
    SRP_N,
    big_integer_from_bytes,
    big_integer_to_bytes,
    decode_tlv,
    encode_tlv,
    hkdf_sha512,
    pad_to_n,
)


class MockSmartRemoteServer:
    """Serveur asynchrone émulant fidèlement la télécommande Sevenhugs SR1A."""

    def __init__(self, pair_setup_delay: float = 0.05) -> None:
        self.pair_setup_delay = pair_setup_delay
        self.remote_sk = ed25519.Ed25519PrivateKey.generate()
        self.remote_pk = self.remote_sk.public_key().public_bytes_raw()
        self.remote_id = "5726"
        # Configuration active, comme le vrai firmware v0.76.4 la renvoie (GET /api/config)
        self.config_id: str = "p58fpw6yikbpllnvv44gdvtxmw9d3vcx"
        self.config_name: str = "Maison"
        self.config_key: str = "ab" * 64

        self.server: asyncio.Server | None = None
        self.port: int = 0
        self.host: str = "127.0.0.1"

        # Suivi de la socket TCP active Keep-Alive
        self.active_verify_sessions: dict[Any, dict[str, Any]] = {}
        self.verified_connections: dict[Any, dict[str, Any]] = {}
        self.active_writers: set[asyncio.StreamWriter] = set()

        # Compteurs d'appels pour la détection du Thundering Herd
        self.m1_verify_count: int = 0
        self.m3_verify_count: int = 0

        # Drapeaux de test de résilience
        self.force_disconnect_next_api: bool = False
        self.force_auth_error_next_api: bool = False
        # Contrôleur oublié par la télécommande (réinitialisation) : Pair-Verify refusé
        self.reject_pair_verify: bool = False
        self.last_api_request_data: dict | None = None
        self.lua_steps_called: list[str] = []
        # Boutons Webhook ajoutés par l'assistant Lua (nom, URL et corps de requête)
        self.lua_webhook_buttons: list[dict[str, str]] = []
        self.serial_number: str = "a06fe048b48b260139"
        self.pin: str = "123-45-678"
        self.salt: bytes = b"\x11" * 16
        self.srp_b_secret: bytes | None = None
        self.srp_b_pub: bytes | None = None
        self.srp_v: int | None = None
        self.srp_shared_k: bytes | None = None
        self.fail_pair_setup_m1: str | None = None
        self.fail_hello: bool = False
        self.hello_not_found: bool = False
        self.api_version: str = "31"
        self.min_api_version: str = "24"
        self.enforce_api_version: bool = False
        self.fail_srp_m3: bool = False
        self.fail_m5_disconnect: bool = False
        self.carousel_order: list[dict[str, Any]] = [
            {
                "hidden": False,
                "ui_package_id": "sevenhugs.ui.infrared",
                "id": "sevenhugs.control.infrared:osm_T3825_31572c5c",
                "category": "tv-media",
                "name": "Panasonic TV",
            },
            {
                "hidden": False,
                "ui_package_id": "sevenhugs.ui.infrared",
                "id": "sevenhugs.control.infrared:SOLO5_M3708_fff1980f",
                "category": "speakers",
                "name": "Bose SOLO5",
            },
        ]
        self.custom_ui_store: dict[str, dict[str, Any]] = {}
        self.restored_custom_ui_ids: list[str] = []
        # DeviceInfo reçus par PUT /api/devices (renommages)
        self.renamed_devices: list[dict[str, Any]] = []
        # Comme le vrai firmware, chaque écran Webhooks créé par l'assistant Lua a un nouvel identifiant
        self.webhook_screens_created = 0

    async def start(self, port: int = 0) -> None:
        """Démarre le serveur mock sur un port local (dynamique par défaut, ou celui d'un redémarrage)."""
        self.server = await asyncio.start_server(self._handle_client, self.host, port)
        self.port = self.server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        """Arrête le serveur mock et libère les sockets."""
        for w in list(self.active_writers):
            try:
                w.close()
            except Exception:
                pass
        for w in list(self.active_writers):
            try:
                await w.wait_closed()
            except Exception:
                pass
        self.active_writers.clear()

        if self.server:
            self.server.close()
            await self.server.wait_closed()

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Gère les requêtes HTTP/1.1 séquentielles sur la même connexion TCP Keep-Alive."""
        peer = writer.get_extra_info("peername")
        conn_id = peer  # Tuple (client_ip, client_port) garantit l'unicité de la socket active
        self.active_writers.add(writer)

        try:
            while True:
                req_line = await reader.readline()
                if not req_line:
                    break
                line_str = req_line.decode("latin-1").strip()
                if not line_str:
                    continue

                parts = line_str.split(" ")
                if len(parts) < 2:
                    break
                method, path = parts[0], parts[1]

                # Lecture des en-têtes
                headers: dict[str, str] = {}
                while True:
                    hline = await reader.readline()
                    if hline in (b"\r\n", b"\n", b""):
                        break
                    hstr = hline.decode("latin-1").strip()
                    if ":" in hstr:
                        hk, hv = hstr.split(":", 1)
                        headers[hk.strip()] = hv.strip()

                # Lecture du corps
                body = b""
                if "Content-Length" in headers:
                    blen = int(headers["Content-Length"])
                    if blen > 0:
                        body = await reader.readexactly(blen)

                # Traitement de la route
                status, resp_headers, resp_body = await self._route_request(
                    method, path, headers, body, conn_id, writer
                )

                if status is None:
                    # Connexion brutalement interrompue par le test
                    return

                resp_lines = [f"HTTP/1.1 {status} OK"]
                resp_headers["Content-Length"] = str(len(resp_body))
                resp_headers["Connection"] = "keep-alive"
                for hk, hv in resp_headers.items():
                    resp_lines.append(f"{hk}: {hv}")
                resp_lines.append("")
                resp_lines.append("")

                header_bytes = "\r\n".join(resp_lines).encode("latin-1")
                writer.write(header_bytes + resp_body)
                await writer.drain()

        except (asyncio.IncompleteReadError, ConnectionResetError):
            pass
        finally:
            self.active_writers.discard(writer)
            self.active_verify_sessions.pop(conn_id, None)
            self.verified_connections.pop(conn_id, None)
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    async def _route_request(
        self,
        method: str,
        path: str,
        headers: dict[str, str],
        body: bytes,
        conn_id: Any,
        writer: asyncio.StreamWriter,
    ) -> tuple[int | None, dict[str, str], bytes]:
        """Achemine la requête vers l'endpoint émulé approprié."""
        ver_headers = (
            {"X-Version": self.api_version, "X-Min-Version": self.min_api_version}
            if self.enforce_api_version
            else {}
        )
        if self.enforce_api_version and path != "/api/hello":
            req_min = headers.get("x-min-version")
            if req_min and str(req_min).strip().isdigit() and int(str(req_min).strip()) > int(self.api_version):
                return 403, dict(ver_headers), b"Forbidden: incompatible API version"

        if path == "/api/hello":
            if getattr(self, "fail_hello", False):
                return 500, dict(ver_headers), b"Error"
            if getattr(self, "hello_not_found", False):
                return 404, dict(ver_headers), b"Not Found"
            return 200, {"Content-Type": "application/json", **ver_headers}, b'{"status": "ok"}'
        elif path == "/pair-setup":
            st, h, b = await self._handle_pair_setup(body, writer)
            return st, {**ver_headers, **h}, b
        elif path == "/pair-verify":
            st, h, b = await self._handle_pair_verify(body, conn_id)
            return st, {**ver_headers, **h}, b
        elif path == "/api/devices/sevenhugs.control.webhooks/setup":
            st, h, b = await self._handle_lua_setup(method, body, headers)
            return st, {**ver_headers, **h}, b
        elif path.startswith("/api/"):
            st, h, b = await self._handle_api(path, body, conn_id, writer, method)
            return st, {**ver_headers, **h}, b
        return 404, dict(ver_headers), b"Not Found"

    async def _handle_pair_setup(self, body: bytes, writer: asyncio.StreamWriter | None = None) -> tuple[int | None, dict[str, str], bytes]:
        tlv = decode_tlv(body)
        state = tlv.get(0x06)

        if state in (1, b"\x01"):
            if getattr(self, "fail_pair_setup_m1", None) == "500":
                return 500, {}, b"Internal Server Error (Remote Busy)"
            if getattr(self, "fail_pair_setup_m1", None) == "timeout":
                await asyncio.sleep(65.0)

            # Validation formelle du Tag 0x00 (kTLVType_Method = 1 pour SRP-6a Pair Setup)
            if tlv.get(0x00) not in (1, b"\x01"):
                err_tlv = encode_tlv([(0x06, 2), (0x07, 2)])
                return 400, {"Content-Type": "application/pairing+tlv8"}, err_tlv

            # Simulation de la latence matérielle de 16 secondes (non-bloquante)
            await asyncio.sleep(self.pair_setup_delay)

            # Calcul SRP serveur M1
            self.srp_b_secret = secrets.token_bytes(64)
            b_int = big_integer_from_bytes(self.srp_b_secret)

            username = b"Pair-Setup"
            pin_str = getattr(self, "pin", "123-45-678")
            h_i_p = hashlib.sha512(username + b":" + pin_str.encode("utf-8")).digest()
            s_bytes = big_integer_to_bytes(big_integer_from_bytes(self.salt))
            x = big_integer_from_bytes(hashlib.sha512(s_bytes + h_i_p).digest())
            self.srp_v = pow(SRP_G, x, SRP_N)

            n_padded = pad_to_n(big_integer_to_bytes(SRP_N), 384)
            g_padded = pad_to_n(big_integer_to_bytes(SRP_G), 384)
            k = big_integer_from_bytes(hashlib.sha512(n_padded + g_padded).digest())

            b_pub_val = (k * self.srp_v + pow(SRP_G, b_int, SRP_N)) % SRP_N
            self.srp_b_pub = pad_to_n(big_integer_to_bytes(b_pub_val), 384)

            resp = encode_tlv([(0x06, 2), (0x02, self.salt), (0x03, self.srp_b_pub)])
            return 200, {"Content-Type": "application/pairing+tlv8"}, resp

        elif state in (3, b"\x03"):
            if getattr(self, "fail_srp_m3", False):
                err_tlv = encode_tlv([(0x06, 4), (0x07, 2)])
                return 400, {"Content-Type": "application/pairing+tlv8"}, err_tlv

            a_bytes = tlv.get(0x03)
            m1_proof = tlv.get(0x04)

            a_int = big_integer_from_bytes(a_bytes)
            b_int = big_integer_from_bytes(self.srp_b_secret or secrets.token_bytes(64))

            # u = SHA512(pad384(A) || pad384(B))
            a_padded = pad_to_n(a_bytes, 384)
            b_padded = pad_to_n(self.srp_b_pub or (b"\x22" * 384), 384)
            u = big_integer_from_bytes(hashlib.sha512(a_padded + b_padded).digest())

            # S = (A * v^u mod N)^b mod N
            v = self.srp_v if self.srp_v is not None else 1
            val1 = (a_int * pow(v, u, SRP_N)) % SRP_N
            s_int = pow(val1, b_int, SRP_N)
            self.srp_shared_k = hashlib.sha512(big_integer_to_bytes(s_int)).digest()

            # Vérification de la preuve M1 du client
            username = b"Pair-Setup"
            hn = hashlib.sha512(big_integer_to_bytes(SRP_N)).digest()
            hg = hashlib.sha512(big_integer_to_bytes(SRP_G)).digest()
            h_xor = big_integer_to_bytes(big_integer_from_bytes(hn) ^ big_integer_from_bytes(hg))
            hi = hashlib.sha512(username).digest()
            s_bytes = big_integer_to_bytes(big_integer_from_bytes(self.salt))

            b_bytes_clean = big_integer_to_bytes(big_integer_from_bytes(self.srp_b_pub)) if self.srp_b_pub else b""
            expected_m1_input = h_xor + hi + s_bytes + a_bytes + b_bytes_clean + self.srp_shared_k
            expected_m1 = big_integer_to_bytes(big_integer_from_bytes(hashlib.sha512(expected_m1_input).digest()))
            client_m1 = big_integer_to_bytes(big_integer_from_bytes(m1_proof))

            if expected_m1 != client_m1:
                # Mauvais code PIN : retour HTTP 400 avec tag 0x07 = 2
                err_tlv = encode_tlv([(0x06, 4), (0x07, 2)])
                return 400, {"Content-Type": "application/pairing+tlv8"}, err_tlv

            # Preuve serveur M2 = SHA512(A || M1 || K)
            m2_hash = hashlib.sha512(a_bytes + m1_proof + self.srp_shared_k).digest()
            m2_proof = big_integer_to_bytes(big_integer_from_bytes(m2_hash))
            resp = encode_tlv([(0x06, 4), (0x04, m2_proof)])
            return 200, {"Content-Type": "application/pairing+tlv8"}, resp

        elif state in (5, b"\x05"):
            if getattr(self, "fail_m5_disconnect", False):
                if writer:
                    writer.close()
                return None, {}, b""

            session_key = hkdf_sha512(
                ikm=self.srp_shared_k or (b"\x33" * 64),
                salt=b"Pair-Setup-Encrypt-Salt",
                info=b"Pair-Setup-Encrypt-Info",
                length=32,
            )
            sub_m6 = encode_tlv([(0x01, self.remote_id), (0x03, self.remote_pk)])
            enc_m6 = ChaCha20Poly1305(session_key).encrypt(NONCE_PS_MSG06, sub_m6, None)
            resp = encode_tlv([(0x06, 6), (0x05, enc_m6)])
            return 200, {"Content-Type": "application/pairing+tlv8"}, resp

        return 400, {}, b"Bad Request"

    async def _handle_pair_verify(self, body: bytes, conn_id: Any) -> tuple[int, dict[str, str], bytes]:
        tlv = decode_tlv(body)
        state = tlv.get(0x06)

        if state in (1, b"\x01"):
            self.m1_verify_count += 1
            client_eph_pk = tlv[0x03]
            server_eph_sk = x25519.X25519PrivateKey.generate()
            server_eph_pk = server_eph_sk.public_key().public_bytes_raw()

            shared_secret = server_eph_sk.exchange(x25519.X25519PublicKey.from_public_bytes(client_eph_pk))
            verify_key = hkdf_sha512(
                shared_secret,
                salt=b"Pair-Verify-Encrypt-Salt",
                info=b"Pair-Verify-Encrypt-Info",
                length=32,
            )

            # Enregistrement de la session sur la socket active conn_id
            self.active_verify_sessions[conn_id] = {
                "verify_key": verify_key,
                "shared_secret": shared_secret,
                "server_eph_pk": server_eph_pk,
                "client_eph_pk": client_eph_pk,
            }

            sig = self.remote_sk.sign(server_eph_pk + self.remote_id.encode("utf-8") + client_eph_pk)
            sub_m2 = encode_tlv([(0x01, self.remote_id), (0x0A, sig)])
            enc_m2 = ChaCha20Poly1305(verify_key).encrypt(NONCE_PV_MSG02, sub_m2, None)
            m2_data = encode_tlv([(0x03, server_eph_pk), (0x05, enc_m2), (0x06, 2)])
            return 200, {"Content-Type": "application/pairing+tlv8"}, m2_data

        elif state in (3, b"\x03"):
            self.m3_verify_count += 1
            if self.reject_pair_verify:
                # Code d'erreur TLV 0x07 = 2 (authentification) : signature du contrôleur inconnue
                return 400, {"Content-Type": "application/pairing+tlv8"}, encode_tlv([(0x06, 4), (0x07, 2)])
            # CONTRÔLE CRITIQUE DE L'UNICITÉ DU DESCRIPTEUR DE SOCKET TCP
            if conn_id not in self.active_verify_sessions:
                # Socket différente ou fermée : HTTP 400 avec code d'erreur TLV 0x07 = 2
                err_tlv = encode_tlv([(0x06, 4), (0x07, 2)])
                return 400, {"Content-Type": "application/pairing+tlv8"}, err_tlv

            sess = self.active_verify_sessions.pop(conn_id)
            shared_secret = sess["shared_secret"]

            # Clés de session :
            # Client chiffre avec write_key et déchiffre avec read_key
            # Serveur déchiffre avec client_write_key et chiffre avec client_read_key
            client_write_key = hkdf_sha512(
                shared_secret,
                salt=b"Control-Salt",
                info=b"Control-Write-Encryption-Key",
                length=32,
            )
            client_read_key = hkdf_sha512(
                shared_secret,
                salt=b"Control-Salt",
                info=b"Control-Read-Encryption-Key",
                length=32,
            )

            self.verified_connections[conn_id] = {
                "server_read_key": client_write_key,
                "server_write_key": client_read_key,
            }

            m4_data = encode_tlv([(0x06, 4)])
            return 200, {"Content-Type": "application/pairing+tlv8"}, m4_data

        return 400, {}, b"Bad Request"

    async def _handle_api(
        self,
        path: str,
        body: bytes,
        conn_id: Any,
        writer: asyncio.StreamWriter,
        method: str = "GET",
    ) -> tuple[int | None, dict[str, str], bytes]:
        # Simulation d'une rupture brutale de socket (Deep Sleep de 60s)
        if self.force_disconnect_next_api:
            self.force_disconnect_next_api = False
            writer.close()
            return None, {}, b""

        # Simulation d'une expiration de session applicative
        if self.force_auth_error_next_api:
            self.force_auth_error_next_api = False
            return 400, {}, b"Session Expired"

        sess = self.verified_connections.get(conn_id)
        if not sess:
            return 400, {}, b"Unauthorized / Unverified Connection"

        server_read_key = sess["server_read_key"]
        server_write_key = sess["server_write_key"]

        req_data = None
        if body:
            pt = ChaCha20Poly1305(server_read_key).decrypt(API_NONCE, body, None)
            req_data = json.loads(pt.decode("utf-8"))
            self.last_api_request_data = req_data

        resp_obj: Any = {}
        if path == "/api/settings":
            if isinstance(req_data, dict):
                # Le vrai firmware refuse toute modification qui ne rappelle pas la configuration active
                if req_data.get("config_id") != self.config_id:
                    rejection = json.dumps({"code": 2075406, "message": "Configurations mismatch"}).encode()
                    return 400, {}, ChaCha20Poly1305(server_write_key).encrypt(API_NONCE, rejection, None)
                if isinstance(req_data.get("carousel_order"), list):
                    # Comme le vrai firmware : l'ordre est appliqué, le nom d'un écran reste celui de son appareil
                    names = {item.get("id"): item.get("name") for item in self.carousel_order}
                    self.carousel_order = [
                        {**item, "name": names[item.get("id")]} if item.get("id") in names else dict(item)
                        for item in req_data["carousel_order"]
                    ]
            sn = getattr(self, "serial_number", "a06fe048b48b260139")
            # Réponse du vrai firmware v0.76.4 : ni batterie, ni nom, ni modèle ; l'identité matérielle
            # est dans remotes[0]
            resp_obj = {
                "location": {"timezone": "CET-1CEST,M3.5.0/3,M10.5.0/3"},
                "av_scenes_order": [],
                "time_convention": "24-hour",
                "remotes": [
                    {
                        "serial_number": sn,
                        "id": self.remote_id,
                        "firmware_version": "v0.76.4",
                        "mac_address": "38:D7:CA:00:16:5E",
                    }
                ],
                "carousel_order": list(self.carousel_order),
                "home_scenes_order": [],
                "config_id": self.config_id,
                "units": {"temperature": "Farenheit"},
            }
        elif path == "/api/config":
            resp_obj = {"config_id": self.config_id, "config_name": self.config_name, "config_key": self.config_key}
        elif path == "/api/manifests":
            resp_obj = [
                {"id": "sevenhugs.control.webhooks", "name": "Webhooks"},
                {"id": "sevenhugs.control.philips_hue", "name": "Philips Hue"},
            ]
        elif path == "/api/devices" and method == "GET":
            # List<DeviceSummary> : appareils regroupés par catégorie
            by_category: dict[str, list[dict[str, Any]]] = {}
            for item in self.carousel_order:
                package_id, _, device_id = str(item.get("id", "")).partition(":")
                by_category.setdefault(str(item.get("category", "services")), []).append(
                    {
                        "package_id": package_id,
                        "device_id": device_id,
                        "ui_package_id": item.get("ui_package_id"),
                        "name": item.get("name"),
                    }
                )
            resp_obj = [{"category": cat, "devices_info": infos} for cat, infos in by_category.items()]
        elif path == "/api/devices" and method == "PUT":
            # Renommage d'un appareil : l'écran du carrousel prend le nouveau nom
            if isinstance(req_data, dict):
                item_id = f"{req_data.get('package_id')}:{req_data.get('device_id')}"
                self.renamed_devices.append(dict(req_data))
                for item in self.carousel_order:
                    if item.get("id") == item_id and isinstance(req_data.get("name"), str):
                        item["name"] = req_data["name"]
            resp_obj = {}
        elif path == "/api/devices" and method == "DELETE":
            # Suppression d'un appareil : son écran disparaît du carrousel
            if isinstance(req_data, dict):
                item_id = f"{req_data.get('package_id')}:{req_data.get('device_id')}"
                self.carousel_order = [item for item in self.carousel_order if item.get("id") != item_id]
            resp_obj = {}
        elif path == "/api/devices":
            resp_obj = {"url": "/api/devices/sevenhugs.control.webhooks/setup"}
        elif path == "/api/custom/widgets":
            resp_obj = [
                {"type": "button", "name": "Button", "width": 2, "height": 2, "controls": []},
                {"type": "volume_channel", "name": "Volume / Channel", "width": 6, "height": 6, "controls": []},
                {"type": "navigation", "name": "Navigation", "width": 6, "height": 6, "controls": []},
            ]
        elif path == "/api/custom/restore":
            if isinstance(req_data, dict):
                comp_id = f"{req_data.get('package_id', '')}:{req_data.get('device_id', '')}"
                self.restored_custom_ui_ids.append(comp_id)
                self.custom_ui_store.pop(comp_id, None)
            resp_obj = {"status": "restored"}
        elif path.startswith("/api/custom/") and path.endswith("/commands"):
            comp_id = path[len("/api/custom/") : -len("/commands")]
            pkg_id, _, dev_id = comp_id.partition(":")
            resp_obj = [
                {
                    "package_id": pkg_id,
                    "device_id": dev_id,
                    "commands": [
                        {"key": "power", "name": "Power"},
                        {"key": "mute", "name": "Mute"},
                        {"key": "vol_up", "name": "Vol up"},
                        {"key": "vol_down", "name": "Vol down"},
                        {"key": "ch_up", "name": "Ch up"},
                        {"key": "ch_down", "name": "Ch down"},
                        {"key": "play", "name": "Play"},
                        {"key": "stop", "name": "Stop"},
                    ],
                }
            ]
        elif path.startswith("/api/custom/"):
            comp_id = path[len("/api/custom/") :]
            pkg_id, _, dev_id = comp_id.partition(":")
            if isinstance(req_data, dict):
                self.custom_ui_store[comp_id] = req_data
            resp_obj = self.custom_ui_store.get(
                comp_id,
                {
                    "package_id": pkg_id,
                    "device_id": dev_id,
                    "customized": False,
                    "custom_limit_reached": False,
                    "layout": {
                        "top": {"id": "top_1", "type": "top", "icon": "speakers", "controls": []},
                        "fragments": [{"id": "main", "name": "Main screen", "screens": []}],
                    },
                },
            )
        else:
            return 404, {}, b"Not Found"

        raw_resp = json.dumps(resp_obj).encode("utf-8")
        enc_resp = ChaCha20Poly1305(server_write_key).encrypt(API_NONCE, raw_resp, None)
        return 200, {"Content-Type": "application/octet-stream"}, enc_resp

    async def _handle_lua_setup(
        self,
        method: str,
        body: bytes,
        headers: dict[str, str],
    ) -> tuple[int, dict[str, str], bytes]:
        if getattr(self, "lua_setup_unavailable", False):
            return 503, {}, b"Service Unavailable"
        if method == "GET":
            # Transmission du cookie 7HUGS_SID
            return 200, {"Set-Cookie": "7HUGS_SID=mock_sid_session_99; Path=/"}, b"OK"

        # POST : traitement de la machine à états Lua
        data = json.loads(body.decode("utf-8")) if body else {}
        state = data.get("state", "connect")
        self.lua_steps_called.append(state)
        if state == "post_advanced_add_edit":
            self.lua_webhook_buttons.append(
                {key: str(data.get(key, "")) for key in ("name", "url", "body")}
            )
        if state == "done":
            if not any(
                str(item.get("id", "")).startswith("sevenhugs.control.webhooks:")
                for item in self.carousel_order
            ):
                self.webhook_screens_created += 1
                self.carousel_order.append({
                    "hidden": False,
                    "ui_package_id": "sevenhugs.ui.webhooks",
                    "id": f"sevenhugs.control.webhooks:{self.webhook_screens_created}",
                    "category": "services",
                    "name": "Webhooks",
                })

        resp_data = {"status": "success", "state": state}
        return 200, {"Content-Type": "application/json"}, json.dumps(resp_data).encode("utf-8")
