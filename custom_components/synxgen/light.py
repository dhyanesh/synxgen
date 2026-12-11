"""Light platform for Synxgen Local LAN integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import ColorMode, LightEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, classify_switch
from .coordinator import SynxgenDataUpdateCoordinator
from .entity import SynxgenEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Synxgen lights from a config entry."""
    coordinator: SynxgenDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[SynxgenLight] = []

    for dev in coordinator.devices:
        for sw in dev.get("switches", []):
            if classify_switch(dev, sw) == "light":
                entities.append(SynxgenLight(coordinator, dev, sw))

    async_add_entities(entities)


class SynxgenLight(SynxgenEntity, LightEntity):
    """Representation of a Synxgen Light switch."""

    _attr_supported_color_modes = {ColorMode.ONOFF}
    _attr_color_mode = ColorMode.ONOFF

    @property
    def is_on(self) -> bool:
        """Return True if the light is on."""
        return self._is_relay_on

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the light on."""
        await self.coordinator.async_set_switch_state(
            self._kd_id, self._switch_no, True
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the light off."""
        await self.coordinator.async_set_switch_state(
            self._kd_id, self._switch_no, False
        )
