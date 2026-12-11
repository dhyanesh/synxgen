"""Base entities for Synxgen Local LAN switchboards and IR blasters."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import (
    CONNECTION_NETWORK_MAC,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SynxgenDataUpdateCoordinator


def build_parent_device_info(device: dict[str, Any]) -> DeviceInfo:
    """Build DeviceInfo for a physical Synxgen switchboard or IR blaster."""
    kd_id: str = device["kd_id"]
    room = device.get("room") or "Home"
    dev_name = (device.get("name") or "Switchboard").strip()
    mac_raw = device.get("mac") or kd_id
    local_ip = device.get("local_ip")

    connections = set()
    if mac_raw and len(mac_raw.replace(":", "")) == 12:
        connections.add((CONNECTION_NETWORK_MAC, format_mac(mac_raw)))

    config_url = (
        f"http://{local_ip}/"
        if local_ip and local_ip != "Unknown"
        else None
    )

    return DeviceInfo(
        identifiers={(DOMAIN, kd_id)},
        connections=connections,
        name=f"{dev_name} ({room})",
        manufacturer="Synxgen / KIOT",
        model=device.get("device_type", "Smart Switchboard"),
        sw_version="KIOT 4.1.7",
        suggested_area=room,
        configuration_url=config_url,
    )


class SynxgenDeviceEntity(CoordinatorEntity[SynxgenDataUpdateCoordinator]):
    """Base representation of a device-level Synxgen entity (such as IR_BLASTER)."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: SynxgenDataUpdateCoordinator,
        device: dict[str, Any],
    ) -> None:
        """Initialize the device-level Synxgen entity."""
        super().__init__(coordinator)
        self._device = device
        self._kd_id: str = device["kd_id"]
        self._attr_device_info = build_parent_device_info(device)

    @property
    def available(self) -> bool:
        """Return True if the device is reachable on the local LAN."""
        if not self.coordinator.last_update_success:
            return False
        dev_state = (self.coordinator.data or {}).get(self._kd_id, {})
        return bool(dev_state.get("online", False))


class SynxgenEntity(SynxgenDeviceEntity):
    """Base representation of a Synxgen switch, light, or fan gang entity."""

    def __init__(
        self,
        coordinator: SynxgenDataUpdateCoordinator,
        device: dict[str, Any],
        switch: dict[str, Any],
    ) -> None:
        """Initialize the Synxgen gang entity."""
        super().__init__(coordinator, device)
        self._switch = switch
        self._switch_no: int = int(switch["switch_no"])
        self._attr_name = (switch.get("name") or f"Switch {self._switch_no}").strip()
        self._attr_unique_id = f"synxgen_{self._kd_id}_{self._switch_no}"

    @property
    def _is_relay_on(self) -> bool:
        """Return True if this specific gang relay is ON."""
        dev_state = (self.coordinator.data or {}).get(self._kd_id, {})
        relays = dev_state.get("relays", [])
        if len(relays) >= self._switch_no:
            return bool(relays[self._switch_no - 1])
        return False
