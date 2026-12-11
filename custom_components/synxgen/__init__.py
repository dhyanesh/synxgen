"""The Synxgen Smart Home (Local LAN) integration."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

try:
    from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import area_registry as ar
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    from .api import SynxgenLocalClient, load_bundled_devices
    from .const import (
        CONF_DEVICES,
        CONF_MODE,
        CONF_SCAN_INTERVAL,
        DEFAULT_SCAN_INTERVAL,
        DOMAIN,
        MODE_LOCAL_FILE,
        PLATFORMS,
    )
    from .coordinator import SynxgenDataUpdateCoordinator

    _HAS_HA = True
except ImportError:  # Allows importing submodules like custom_components.synxgen.ir outside HA
    _HAS_HA = False
    if TYPE_CHECKING:
        from homeassistant.config_entries import ConfigEntry
        from homeassistant.core import HomeAssistant

if _HAS_HA:

    async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
        """Set up Synxgen Smart Home from configuration.yaml via SOURCE_IMPORT."""
        if DOMAIN in config and not hass.config_entries.async_entries(DOMAIN):
            hass.async_create_task(
                hass.config_entries.flow.async_init(
                    DOMAIN,
                    context={"source": SOURCE_IMPORT},
                    data=config[DOMAIN] or {},
                )
            )
        return True

    async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
        """Set up Synxgen Smart Home from a config entry."""
        if entry.data.get(CONF_MODE, MODE_LOCAL_FILE) == MODE_LOCAL_FILE:
            bundled = await hass.async_add_executor_job(load_bundled_devices)
            devices = bundled if bundled else (entry.data.get(CONF_DEVICES) or [])
        else:
            devices = entry.data.get(CONF_DEVICES)
            if not devices:
                devices = await hass.async_add_executor_job(load_bundled_devices)

        scan_interval = int(
            entry.options.get(
                CONF_SCAN_INTERVAL,
                entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            )
        )

        # Ensure all room names exist in Home Assistant's Area Registry
        area_reg = ar.async_get(hass)
        existing_areas = {a.name.lower() for a in area_reg.async_list_areas()}
        for dev in devices:
            room_name = (dev.get("room") or "").strip()
            if room_name and room_name.lower() not in existing_areas:
                area_reg.async_create(room_name)
                existing_areas.add(room_name.lower())

        session = async_get_clientsession(hass)
        client = SynxgenLocalClient(session)
        coordinator = SynxgenDataUpdateCoordinator(
            hass=hass,
            client=client,
            devices=devices,
            scan_interval=scan_interval,
        )

        await coordinator.async_config_entry_first_refresh()

        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        entry.async_on_unload(entry.add_update_listener(async_reload_entry))
        return True

    async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
        """Unload a config entry."""
        unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
        if unload_ok:
            hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
        return unload_ok

    async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Reload config entry when options change."""
        await hass.config_entries.async_reload(entry.entry_id)
