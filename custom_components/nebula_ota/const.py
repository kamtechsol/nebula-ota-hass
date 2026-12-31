"""Constants for the Nebula OTA integration."""

DOMAIN = "nebula_ota"

DATA_STORE = "store"
DATA_UNSUB = "unsub"
DATA_HTTP_REGISTERED = "_http_registered"
DATA_SENSOR_ADD = "sensor_add"
DATA_SENSOR_SEEN = "sensor_seen"

# Config-entry keys (stored in .data, editable via the options flow).
CONF_BUILDS_DIR = "builds_dir"
CONF_BASE_URL = "base_url"
CONF_TOKEN = "token"
CONF_CHANNEL = "channel"

# Default build library, relative to the HA config dir.
DEFAULT_BUILDS_DIR = "nebula_ota/builds"
DEFAULT_CHANNEL = "internal"

# HTTP routes. The LineageOS Updater hits these UNAUTHENTICATED, so the views
# are `requires_auth = False` and gated only by the optional `?token=` secret.
#   {device}     -> ro.lineage.device        (e.g. checkers)
#   {build_type} -> ro.lineage.releasetype   (lowercased; our channel)
#   {incr}       -> ro.build.version.incremental   (ignored; we serve full zips)
FEED_URL = "/api/nebula_ota/v1/{device}/{build_type}/{incr}"
FEED_URL_EXTRA = (
    "/api/nebula_ota/v1/{device}/{build_type}",
    "/api/nebula_ota/{device}",
)
DOWNLOAD_URL = "/api/nebula_ota/download/{device}/{filename}"

# Filename convention written by vendor/nebula/tools/publish-ota.sh:
#   nebula-cosmos-aether-<version>-<device>.zip
FILENAME_RE = r"^nebula-cosmos-aether-(?P<version>.+)-(?P<device>[a-z0-9_]+)\.zip$"

APP_FILENAME_RE = r"^nebula-panel-(?P<version>[0-9.]+)-(?P<code>\d+)\.apk$"

SCAN_INTERVAL = 300  # seconds between automatic library rescans
CACHE_FILE = ".nebula_ota_cache.json"  # sha256 cache inside builds_dir

SIGNAL_BUILDS_CHANGED = f"{DOMAIN}_builds_changed"

# --- Automatic downloads (fetch.py / signed.py) ---------------------------
DATA_FETCHER = "fetcher"
DATA_PANELS = "panels"
CONF_AUTO = "auto_download"
CONF_AUTO_CHANNEL = "auto_channel"
CONF_CHECK_HOURS = "check_hours"
CONF_DL_APP = "download_app"
CONF_DL_OS = "download_os"
CONF_KEEP = "keep"
DEFAULTS = {
    CONF_AUTO: True,
    CONF_AUTO_CHANNEL: "stable",
    CONF_CHECK_HOURS: "6",
    CONF_DL_APP: True,
    # Off until Nebula OS builds are signed with release keys.
    CONF_DL_OS: False,
    CONF_KEEP: "2",
}
CONF_CODE = "download_code"        # lets this home read the download site; safety comes from the signature
CONF_ALLOW_DEV = "allow_dev"       # accept builds sent to one panel by serial number
CONF_ALLOW_MANUAL = "allow_manual" # offer builds copied into the folder by hand (they skip every check)
CONF_SHARE_HEALTH = "share_health" # tell Nebula which versions the panels here run
DEFAULTS |= {CONF_CODE: "", CONF_ALLOW_DEV: False, CONF_ALLOW_MANUAL: False, CONF_SHARE_HEALTH: False}

# Where approved builds are published, and the public keys that must have signed the list.
# The second key is the spare: once a list signed by it is accepted, the first is no longer trusted.
SITE = "https://builds.kamtech.solutions"
PUBLIC_KEYS: list[str] = [
    "9fb932378abe3529ad895e82a71060e9786cc3a3667725efe954996dd5cad9d6",
    "3ebf21885621c918450609ebf7d6dd4f12dab0f35b532fc7b389838cc62bdd93",
]
MIN_LIST = 0  # never accept a list numbered below this
AUTO_FILE = ".nebula_ota_auto.json"  # which library files automatic downloads own
LIST_FILE = ".nebula_ota_list.json"  # the last accepted list, kept so a restart works offline
MIN_FREE = 1_000_000_000  # leave this much free after a download
RETRY_WAITS = (5, 15, 60, 300)
DEV_CHECK_MINUTES = 5  # homes that accept dev builds look this often, so a push arrives quickly
REPORT_URL = "/api/nebula_ota/report"
FORGET_URL = "/api/nebula_ota/forget"
FIRST_CHECK_DELAY = 90  # seconds after start-up
