"""Constantes pour l'intégration Smart Remote Rebirth."""

from __future__ import annotations

DOMAIN = "smart_remote_rebirth"

# Clés de configuration de la ConfigEntry
CONF_HOST = "host"
CONF_PORT = "port"
CONF_SERIAL_NUMBER = "serial_number"
CONF_CONTROLLER_ID = "controller_id"
CONF_CLIENT_PRIVATE_KEY = "client_private_key"
CONF_CLIENT_PUBLIC_KEY = "client_public_key"
CONF_SECRET_KEY = "client_private_key"
CONF_PUBLIC_KEY = "client_public_key"
CONF_REMOTE_ID = "remote_id"
CONF_REMOTE_PUBLIC_KEY = "remote_public_key"
CONF_SESSION_WRITE_KEY = "session_write_key"
CONF_SESSION_READ_KEY = "session_read_key"
CONF_API_VERSION = "api_version"
CONF_MIN_API_VERSION = "min_api_version"
CONF_KEYS = "keys"

# Versions d'API HTTP par défaut (firmware 0.76.4) — négociées dynamiquement si différent
DEFAULT_API_VERSION = "31"
DEFAULT_MIN_API_VERSION = "24"

# Clés et valeurs par défaut pour les options (R1 : nominal 60s)
CONF_POLLING_INTERVAL = "polling_interval"
DEFAULT_POLLING_INTERVAL = 60
MIN_POLLING_INTERVAL = 15
MAX_POLLING_INTERVAL = 300

# Résilience veille/réveil (R1 : tolérance de 3 échecs consécutifs)
SLEEP_CONSECUTIVE_FAILURES_THRESHOLD = 3

CONF_AUTO_SYNC_WEBHOOKS = "auto_sync_webhooks"
DEFAULT_AUTO_SYNC_WEBHOOKS = True

CONF_TIMEOUT = "timeout"
DEFAULT_TIMEOUT = 10

# Écrans Home Assistant : liste de {"id", "name", "entities"} dans les options. Chaque écran est un
# appareil Webhooks de la télécommande, recréé sous un nouvel identifiant à chaque envoi de ses boutons.
CONF_SCREENS = "screens"
DEFAULT_WEBHOOK_SCREEN_NAME = "Home Assistant"
# Ordre du carrousel : identifiants d'appareils de la télécommande et, pour les écrans Home Assistant,
# HA_SCREEN_TOKEN suivi de l'identifiant de l'écran (stable, contrairement à celui de l'appareil)
CONF_CAROUSEL_ORDER = "carousel_order"
HA_SCREEN_TOKEN = "home_assistant:"
CONF_DELETE_DEVICES = "delete_devices"
CONF_TRIGGER_RESYNC = "trigger_resync"
# Paramètre du service set_carousel_order : place les écrans Home Assistant en tête du carrousel
CONF_PIN_HA_FIRST = "pin_ha_first"
# Options d'avant la 0.13 (un seul écran Home Assistant), converties par async_migrate_entry
CONF_ENTITIES = "entities"
CONF_WEBHOOK_SCREEN_NAME = "webhook_screen_name"

# Services Home Assistant (Jalon v0.6)
SERVICE_SET_CAROUSEL_ORDER = "set_carousel_order"
SERVICE_RESTORE_SCREENS = "restore_screens"
DEFAULT_EXPOSED_DOMAINS: list[str] = [
    "light",
    "switch",
    "scene",
    "script",
    "button",
    "cover",
    "fan",
    "media_player",
    "input_boolean",
    "automation",
]
DEFAULT_TRIGGER_RESYNC: bool = False


# Webhooks et événements (Phase 4 / R1 & R2)
EVENT_BUTTON_PRESSED = "smart_remote_button_pressed"
WEBHOOK_ID_PREFIX = "smart_remote_"
# Identifiant secret du webhook (préfixe + entry_id + jeton aléatoire), persisté dans entry.data
CONF_WEBHOOK_ID = "webhook_id"
# Ancien webhook devinable (smart_remote_<entry_id>) maintenu actif tant que les boutons déjà poussés
# sur la télécommande n'ont pas été re-provisionnés avec l'URL secrète (première synchronisation réussie)
CONF_LEGACY_WEBHOOK_PENDING = "legacy_webhook_pending"
# Écrans Home Assistant présents sur la télécommande, dans entry.data : pour chaque écran, l'appareil
# Webhooks créé par le dernier envoi réussi et l'empreinte de ses boutons. Des boutons inchangés ne sont
# pas renvoyés, ce qui recréerait l'écran sous un nouvel identifiant.
CONF_PUSHED_SCREENS = "pushed_screens"
# Empreinte de l'ordre et des noms appliqués au carrousel lors de la dernière synchronisation réussie
CONF_LAST_SYNC_FINGERPRINT = "last_sync_fingerprint"

# Ports et services réseau
DEFAULT_PORT = 80
ZEROCONF_SERVICE_TYPE = "_smart_remote._tcp.local."

# Délais et temporisations réseau
TIMEOUT_CONNECT_CHECK = 3.0       # Test préliminaire port 80 / GET /api/hello
TIMEOUT_PAIR_SETUP_M1 = 60.0      # Délai de calcul matériel SRP-6a (~16s)
TIMEOUT_PAIR_SETUP_FINISH = 30.0  # Échange M3-M6
TIMEOUT_PAIR_VERIFY = 15.0        # Handshake Pair-Verify Keep-Alive
TIMEOUT_HTTP_REQUEST = 15.0       # Requêtes HTTP chiffrées standard

# Informations matérielles & Device Registry
MANUFACTURER = "Sevenhugs"
MODEL_SR1A = "SR1A"
MODEL = "SR1A"
DEFAULT_MODEL = "SR1A"
HARDWARE_VERSION = "FCC ID: 2AEVC-SR1A"
DEFAULT_NAME = "Smart Remote"

# Codes d'erreurs du Config Flow
ERROR_CANNOT_CONNECT = "cannot_connect"
ERROR_TIMEOUT_CONNECT = "timeout_connect"
ERROR_REMOTE_BUSY = "remote_busy"
ERROR_INVALID_PIN = "invalid_pin"
ERROR_PAIRING_FAILED = "pairing_failed"
ERROR_ALREADY_CONFIGURED = "already_configured"
ERROR_UNKNOWN = "unknown"

