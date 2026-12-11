"""Fan platform for Synxgen Local LAN integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.fan import FanEntity, FanEntityFeature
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
    """Set up Synxgen fans (regulators) from a config entry."""
    coordinator: SynxgenDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[SynxgenFan] = []

    for dev in coordinator.devices:
        for sw in dev.get("switches", []):
            if classify_switch(dev, sw) == "fan":
                entities.append(SynxgenFan(coordinator, dev, sw))

    async_add_entities(entities)


class SynxgenFan(SynxgenEntity, FanEntity):
    """Representation of a Synxgen Ceiling Fan with 5-step regulator."""

    _attr_supported_features = (
        FanEntityFeature.SET_SPEED
        | FanEntityFeature.TURN_ON
        | FanEntityFeature.TURN_OFF
    )
    _attr_speed_count = 5

    @property
    def is_on(self) -> bool:
        """Return True if the fan relay is on."""
        return self._is_relay_on

    @property
    def percentage(self) -> int | None:
        """Return the current fan speed percentage (0-100)."""
        if not self._is_relay_on:
            return 0
        dev_state = (self.coordinator.data or {}).get(self._kd_id, {})
        dimmer = dev_state.get("dimmer", 0)
        return int(dimmer) if dimmer else 100

    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs: Any,
    ) -> None:
        """Turn on the fan (and optionally set speed percentage)."""
        if percentage is not None:
            await self.coordinator.async_set_fan_percentage(
                self._kd_id, self._switch_no, percentage
            )
        else:
            await self.coordinator.async_set_switch_state(
                self._kd_id, self._switch_no, True
            )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off the fan."""
        await self.coordinator.async_set_switch_state(
            self._kd_id, self._switch_no, False
        )

    async def async_set_percentage(self, percentage: int) -> None:
        """Set the speed percentage of the fan."""
        await self.coordinator.async_set_fan_percentage(
            self._kd_id, self._switch_no, percentage
        )
