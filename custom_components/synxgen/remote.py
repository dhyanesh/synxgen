"""Remote platform for Synxgen Local LAN IR Blasters and IR Appliances."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from typing import Any

from homeassistant.components.remote import (
    ATTR_DELAY_SECS,
    ATTR_DEVICE,
    ATTR_NUM_REPEATS,
    DEFAULT_DELAY_SECS,
    DEFAULT_NUM_REPEATS,
    RemoteEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, is_ir_blaster
from .coordinator import SynxgenDataUpdateCoordinator
from .entity import SynxgenDeviceEntity, build_parent_device_info
from .ir import (
    build_remote_button_ir_body,
    get_remote_buttons,
    is_ac_remote,
    parse_ir_command,
)

MAX_AVAILABLE_BUTTONS = 100

_PRIORITY_EXACT_KEYS: tuple[str, ...] = (
    "POWER",
    "POWER ON",
    "POWER OFF",
    "VOLUME UP",
    "VOL UP",
    "VOLUME DOWN",
    "VOL DOWN",
    "MUTE",
    "INPUT",
    "UP",
    "DOWN",
    "LEFT",
    "RIGHT",
    "ENTER",
    "OK",
    "MENU",
)
_PRIORITY_EXACT_INDEX: dict[str, int] = {
    name: idx for idx, name in enumerate(_PRIORITY_EXACT_KEYS)
}
_PRIORITY_PREFIXES: tuple[str, ...] = ("INPUT", "HDMI")


PROJECTOR_POWER_OFF_DELAY_SECS = 1.2


def _is_projector_remote(remote_cfg: Mapping[str, Any]) -> bool:
    """Return True if a paired IR remote represents a projector."""
    for field in ("type", "name"):
        value = remote_cfg.get(field)
        if isinstance(value, str) and "projector" in value.lower():
            return True
    return False


def _button_priority_key(name: str) -> tuple[int, int, str]:
    """Sort common remote buttons first, then INPUT*/HDMI*, then alphabetical."""
    norm = " ".join(name.strip().upper().replace("_", " ").replace("-", " ").split())
    if norm in _PRIORITY_EXACT_INDEX:
        return (0, _PRIORITY_EXACT_INDEX[norm], name)
    for idx, prefix in enumerate(_PRIORITY_PREFIXES):
        if norm.startswith(prefix):
            return (1, idx, name)
    return (2, 0, name)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Synxgen IR blaster and paired non-AC appliance remote entities."""
    coordinator: SynxgenDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    dev_reg = dr.async_get(hass)
    entities: list[RemoteEntity] = []

    for dev in coordinator.devices:
        parent = None
        if is_ir_blaster(dev):
            parent = dev_reg.async_get_or_create(
                config_entry_id=entry.entry_id,
                **build_parent_device_info(dev),
            )
            entities.append(SynxgenBlasterRemote(coordinator, dev))

        kd_id: str = dev["kd_id"]
        room = dev.get("room") or "Home"
        for idx, remote_cfg in enumerate(dev.get("ir_remotes", [])):
            if isinstance(remote_cfg, dict) and not is_ac_remote(remote_cfg):
                if parent is None:
                    parent = dev_reg.async_get_or_create(
                        config_entry_id=entry.entry_id,
                        **build_parent_device_info(dev),
                    )
                remote_id = str(
                    remote_cfg.get("id")
                    or remote_cfg.get("_id")
                    or f"remote_{idx}"
                )
                rem_name = (
                    remote_cfg.get("name")
                    or remote_cfg.get("type")
                    or "IR Remote"
                ).strip()
                brand = remote_cfg.get("brand") or "Synxgen / KIOT"
                model = remote_cfg.get("type") or "IR Appliance"
                dev_reg.async_get_or_create(
                    config_entry_id=entry.entry_id,
                    identifiers={(DOMAIN, f"{kd_id}_ir_{remote_id}")},
                    via_device_id=parent.id,
                    name=f"{rem_name} ({room})",
                    manufacturer=brand,
                    model=model,
                    suggested_area=room,
                )
                entities.append(
                    SynxgenApplianceRemote(coordinator, dev, remote_cfg, idx)
                )

    async_add_entities(entities)


class SynxgenBlasterRemote(SynxgenDeviceEntity, RemoteEntity):
    """Device-level RemoteEntity representing a physical Synxgen IR_BLASTER."""

    def __init__(
        self,
        coordinator: SynxgenDataUpdateCoordinator,
        device: dict[str, Any],
    ) -> None:
        """Initialize the IR Blaster remote entity."""
        super().__init__(coordinator, device)
        self._attr_unique_id = f"synxgen_{self._kd_id}_ir_blaster"
        self._attr_name = "IR Blaster" if device.get("switches") else None
        self._is_on = True

    @property
    def is_on(self) -> bool:
        """Return True if the IR blaster transmitter is enabled."""
        return self._is_on

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return metadata about paired IR remotes and mDNS name."""
        remotes = self._device.get("ir_remotes", [])
        return {
            "wifi_local_name": self._device.get("wifi_local_name"),
            "paired_remotes": [
                r.get("name") for r in remotes if isinstance(r, dict) and r.get("name")
            ],
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable the IR blaster entity."""
        self._is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable the IR blaster entity."""
        self._is_on = False
        self.async_write_ha_state()

    async def async_send_command(self, command: Iterable[str], **kwargs: Any) -> None:
        """Transmit one or more IR commands over local LAN HTTP."""
        commands = [command] if isinstance(command, str) else list(command)
        if not commands:
            return

        target_device: str | None = kwargs.get(ATTR_DEVICE)
        num_repeats = max(1, int(kwargs.get(ATTR_NUM_REPEATS, DEFAULT_NUM_REPEATS) or 1))
        delay_secs = float(kwargs.get(ATTR_DELAY_SECS, DEFAULT_DELAY_SECS) or 0.0)
        paired_remotes = self._device.get("ir_remotes", [])

        total_transmissions = num_repeats * len(commands)
        sent = 0

        for _ in range(num_repeats):
            for single_cmd in commands:
                try:
                    body = parse_ir_command(
                        single_cmd,
                        paired_remotes=paired_remotes,
                        target_device=target_device,
                        mask_tracker=self.coordinator.mask_tracker,
                    )
                except ValueError as err:
                    raise HomeAssistantError(str(err)) from err

                ok = await self.coordinator.async_send_ir_body(self._kd_id, body)
                if not ok:
                    raise HomeAssistantError(
                        f"Failed to send local IR command to {self._device.get('name')}"
                    )
                sent += 1
                if delay_secs > 0 and sent < total_transmissions:
                    await asyncio.sleep(delay_secs)


class SynxgenApplianceRemote(
    CoordinatorEntity[SynxgenDataUpdateCoordinator], RemoteEntity
):
    """RemoteEntity for a paired non-AC IR appliance (TV, Set Top Box, Fan, etc.)."""

    _attr_has_entity_name = True
    _attr_name = None

    def __init__(
        self,
        coordinator: SynxgenDataUpdateCoordinator,
        device: dict[str, Any],
        remote_cfg: dict[str, Any],
        index: int = 0,
    ) -> None:
        """Initialize the paired IR appliance remote entity."""
        super().__init__(coordinator)
        self._device = device
        self._remote = remote_cfg
        self._kd_id: str = device["kd_id"]
        self._remote_id = str(
            remote_cfg.get("id") or remote_cfg.get("_id") or f"remote_{index}"
        )
        self._attr_unique_id = f"synxgen_{self._kd_id}_remote_{self._remote_id}"
        self._is_on = False

        room = device.get("room") or "Home"
        rem_name = (remote_cfg.get("name") or remote_cfg.get("type") or "IR Remote").strip()
        brand = remote_cfg.get("brand") or "Synxgen / KIOT"
        model = remote_cfg.get("type") or "IR Appliance"

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{self._kd_id}_ir_{self._remote_id}")},
            name=f"{rem_name} ({room})",
            manufacturer=brand,
            model=model,
            suggested_area=room,
        )

    @property
    def available(self) -> bool:
        """Return True if the parent IR blaster is reachable on the local LAN."""
        if not self.coordinator.last_update_success:
            return False
        dev_state = (self.coordinator.data or {}).get(self._kd_id, {})
        return bool(dev_state.get("online", False))

    @property
    def is_on(self) -> bool:
        """Return optimistic power state of the appliance."""
        return self._is_on

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose synced button count and up to 100 prioritized button names."""
        buttons = get_remote_buttons(self._remote)
        available = sorted(buttons.keys(), key=_button_priority_key)[
            :MAX_AVAILABLE_BUTTONS
        ]
        return {
            "appliance_type": self._remote.get("type"),
            "brand": self._remote.get("brand"),
            "total_buttons": len(buttons),
            "available_buttons": available,
        }

    async def _async_trigger_button(
        self,
        candidates: tuple[str, ...],
        *,
        num_repeats: int = 1,
        delay_secs: float = 0.0,
    ) -> bool:
        """Find the first matching button among candidates and transmit its IR code."""
        matched_btn: str | None = None
        first_body: str | None = None
        for btn in candidates:
            body = build_remote_button_ir_body(
                self._remote, btn, mask_tracker=self.coordinator.mask_tracker
            )
            if body:
                matched_btn = btn
                first_body = body
                break

        if matched_btn is None or first_body is None:
            return False

        repeats = max(1, num_repeats)
        for attempt in range(repeats):
            body = (
                first_body
                if attempt == 0
                else build_remote_button_ir_body(
                    self._remote,
                    matched_btn,
                    mask_tracker=self.coordinator.mask_tracker,
                )
            )
            if not body:
                return False
            ok = await self.coordinator.async_send_ir_body(self._kd_id, body)
            if not ok:
                return False
            if delay_secs > 0 and attempt + 1 < repeats:
                await asyncio.sleep(delay_secs)
        return True

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Send POWER ON (or POWER) to the appliance."""
        ok = await self._async_trigger_button(("POWER ON", "POWER", "ON"))
        if not ok:
            raise HomeAssistantError(
                f"No POWER ON/POWER key found or IR send failed for {self._remote.get('name')}"
            )
        self._is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Send POWER OFF (or POWER) to the appliance.

        Projector remotes (e.g. Epson) transmit POWER OFF twice with a short
        delay between presses to dismiss the confirmation OSD and power down.
        """
        if _is_projector_remote(self._remote):
            raw_delay = kwargs.get(ATTR_DELAY_SECS)
            delay_secs = (
                PROJECTOR_POWER_OFF_DELAY_SECS
                if raw_delay is None
                else max(0.0, float(raw_delay))
            )
            ok = await self._async_trigger_button(
                ("POWER OFF", "POWER", "OFF"),
                num_repeats=2,
                delay_secs=delay_secs,
            )
        else:
            ok = await self._async_trigger_button(("POWER OFF", "POWER", "OFF"))
        if not ok:
            raise HomeAssistantError(
                f"No POWER OFF/POWER key found or IR send failed for {self._remote.get('name')}"
            )
        self._is_on = False
        self.async_write_ha_state()

    async def async_send_command(self, command: Iterable[str], **kwargs: Any) -> None:
        """Send one or more button commands from the appliance's codeset/extra_keys."""
        commands = [command] if isinstance(command, str) else list(command)
        if not commands:
            return

        num_repeats = max(1, int(kwargs.get(ATTR_NUM_REPEATS, DEFAULT_NUM_REPEATS) or 1))
        delay_secs = float(kwargs.get(ATTR_DELAY_SECS, DEFAULT_DELAY_SECS) or 0.0)
        total = num_repeats * len(commands)
        sent = 0

        for _ in range(num_repeats):
            for single_cmd in commands:
                body = build_remote_button_ir_body(
                    self._remote,
                    single_cmd,
                    mask_tracker=self.coordinator.mask_tracker,
                )
                if not body:
                    try:
                        body = parse_ir_command(
                            single_cmd,
                            paired_remotes=[self._remote],
                            mask_tracker=self.coordinator.mask_tracker,
                        )
                    except ValueError as err:
                        raise HomeAssistantError(
                            f"Unknown button {single_cmd!r} for {self._remote.get('name')}"
                        ) from err

                ok = await self.coordinator.async_send_ir_body(self._kd_id, body)
                if not ok:
                    raise HomeAssistantError(
                        f"Failed to send IR button {single_cmd!r} for {self._remote.get('name')}"
                    )

                upper_cmd = single_cmd.strip().upper()
                if upper_cmd == "POWER ON":
                    self._is_on = True
                elif upper_cmd == "POWER OFF":
                    self._is_on = False
                elif upper_cmd == "POWER":
                    self._is_on = not self._is_on

                sent += 1
                if delay_secs > 0 and sent < total:
                    await asyncio.sleep(delay_secs)

        self.async_write_ha_state()
