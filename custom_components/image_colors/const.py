"""Constants."""

DOMAIN = "image_colors"

CONF_SOURCE_TYPE = "source_type"
SOURCE_TV = "tv"
SOURCE_FOLDER = "folder"
SOURCE_PC = "pc"

# Data of a TV source.
CONF_TV_ENTITY = "tv_entity"
CONF_FINGERPRINT = "fingerprint"

# Data of a PC source; only hashes of the code and the key are stored.
CONF_KEY_HASH = "key_hash"
CONF_PAIRING_HASH = "pairing_hash"
CONF_PAIRING_EXPIRES = "pairing_expires"

# Data of a folder source.
CONF_FOLDER_ID = "folder_id"

# Options.
CONF_INTERVAL = "interval"
CONF_MODE = "mode"
CONF_MARGIN_TOP = "margin_top"
CONF_MARGIN_RIGHT = "margin_right"
CONF_MARGIN_BOTTOM = "margin_bottom"
CONF_MARGIN_LEFT = "margin_left"
MARGIN_KEYS = (
    CONF_MARGIN_TOP,
    CONF_MARGIN_RIGHT,
    CONF_MARGIN_BOTTOM,
    CONF_MARGIN_LEFT,
)

TV_INTERVAL_DEFAULT = 30
TV_INTERVAL_MIN = 1
TV_INTERVAL_MAX = 3600
# The range of the number entity; the dialog allows longer intervals.
TV_INTERVAL_ENTITY_MAX = 60

PC_INTERVAL_DEFAULT = 2

FOLDER_INTERVAL_DEFAULT = 15
FOLDER_INTERVAL_MIN = 5
FOLDER_INTERVAL_MAX = 86400

MODE_LOOP = "loop"
MODE_ONCE = "once"

WEBOSTV_DOMAIN = "webostv"
CAPTURE_COMMAND = "tv/executeOneShot"
CAPTURE_PORT = 3001
CAPTURE_TIMEOUT = 10
CAPTURE_MAX_BYTES = 5 * 1024 * 1024
