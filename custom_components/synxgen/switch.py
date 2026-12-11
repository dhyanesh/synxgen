"""Switch platform for Synxgen Local LAN integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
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
    """Set up Synxgen switches from a config entry."""
    coordinator: SynxgenDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[SynxgenSwitch] = []

    for dev in coordinator.devices:
        for sw in dev.get("switches", []):
            if classify_switch(dev, sw) == "switch":
                entities.append(SynxgenSwitch(coordinator, dev, sw))

    async_add_entities(entities)


class SynxgenSwitch(SynxgenEntity, SwitchEntity):
    """Representation of a Synxgen relay switch."""

    def __init__(
        self,
        coordinator: SynxgenDataUpdateCoordinator,
        device: dict[str, Any],
        switch: dict[str, Any],
    ) -> None:
        """Initialize the Synxgen relay switch."""
        super().__init__(coordinator, device, switch)
        if "unused" in str(switch.get("name") or "").lower():
            self._attr_entity_registry_enabled_default = False

    @property
    def is_on(self) -> bool:
        """Return True if the switch is on."""
        return self._is_relay_on

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the switch on."""
        await self.coordinator.async_set_switch_state(
            self._kd_id, self._switch_no, True
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the switch off."""
        await self.coordinator.async_set_switch_state(
            self._kd_id, self._switch_no, False
        )
