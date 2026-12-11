"""Constants for the Synxgen Smart Home Local LAN integration."""

from __future__ import annotations

from enum import StrEnum

try:
    from homeassistant.const import Platform
except ImportError:

    class Platform(StrEnum):  # type: ignore[no-redef]
        """Fallback Platform enum when imported outside Home Assistant."""

        LIGHT = "light"
        FAN = "fan"
        SWITCH = "switch"
        REMOTE = "remote"
        CLIMATE = "climate"


DOMAIN = "synxgen"

PLATFORMS: list[Platform] = [
    Platform.LIGHT,
    Platform.FAN,
    Platform.SWITCH,
    Platform.REMOTE,
    Platform.CLIMATE,
]

CONF_MODE = "setup_mode"
MODE_LOCAL_FILE = "local_file"
MODE_CLOUD_SYNC = "cloud_sync"

CONF_DEVICES = "devices"
CONF_SCAN_INTERVAL = "scan_interval"
DEFAULT_SCAN_INTERVAL = 5

USER_AGENT = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36"

PARTNER_ID = "5fbcb65eef712f30dafafd5f"
AUTH_URL = "https://api.kiot.io/user/authenticate_v2"
BASE_URL = "https://api.kiot.io/api/v1"

LIGHT_KEYWORDS: tuple[str, ...] = (
    "light",
    "led",
    "lamp",
    "diamond",
    "disco",
    "reading",
    "backlight",
    "castle",
    "main",
    "spot",
)


def is_ir_blaster(device: dict) -> bool:
    """Return True if the device is an IR blaster or has synced IR remotes."""
    dev_type = (device.get("device_type") or "").strip().upper()
    wifi_local_name = (device.get("wifi_local_name") or "").strip().lower()
    return (
        dev_type == "IR_BLASTER"
        or "ir_blaster" in wifi_local_name
        or bool(device.get("ir_remotes"))
    )


def classify_switch(device: dict, switch: dict) -> str:
    """Classify a switch entry into 'fan', 'light', or 'switch'."""
    sw_name = (switch.get("name") or "").strip().lower()
    sw_type = (switch.get("type") or "toggle").lower()
    dev_name = (device.get("name") or "").strip().lower()

    if sw_type == "regulator" or "fan" in sw_name:
        return "fan"

    if "unused" in sw_name or "socket" in sw_name or "plug" in sw_name or "geyser" in sw_name:
        return "switch"

    if any(k in sw_name for k in LIGHT_KEYWORDS) or any(k in dev_name for k in ("light", "led")):
        return "light"

    return "switch"
