"""Climate platform for Synxgen Local LAN IR Air Conditioners."""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SynxgenDataUpdateCoordinator
from .entity import build_parent_device_info
from .ir import build_ac_codeset_ir_body, extract_codeset_dict, is_ac_remote

_KIOT_TO_HA_MODE: dict[str, HVACMode] = {
    "COOL": HVACMode.COOL,
    "HEAT": HVACMode.HEAT,
    "DRY": HVACMode.DRY,
    "DEHUMIDIFY": HVACMode.DRY,
    "FAN": HVACMode.FAN_ONLY,
    "FAN_ONLY": HVACMode.FAN_ONLY,
    "FAN ONLY": HVACMode.FAN_ONLY,
    "AUTO": HVACMode.AUTO,
}

_HA_TO_KIOT_MODE: dict[HVACMode, str] = {
    HVACMode.COOL: "COOL",
    HVACMode.HEAT: "HEAT",
    HVACMode.DRY: "DRY",
    HVACMode.FAN_ONLY: "FAN",
    HVACMode.AUTO: "AUTO",
}

DEFAULT_FAN_MODES: list[str] = ["AUTO", "LOW", "MID", "HIGH"]

_FAN_MODE_ALIASES: dict[str, tuple[str, ...]] = {
    "HIGH": ("HI", "MAX"),
    "HI": ("HIGH", "MAX"),
    "MED": ("MID", "MEDIUM"),
    "MEDIUM": ("MID", "MED"),
    "MID": ("MED", "MEDIUM"),
    "LOW": ("MIN",),
    "MIN": ("LOW",),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Synxgen IR Air Conditioner climate entities."""
    coordinator: SynxgenDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    dev_reg = dr.async_get(hass)
    entities: list[SynxgenIrClimate] = []

    for dev in coordinator.devices:
        parent = None
        kd_id: str = dev["kd_id"]
        room = dev.get("room") or "Home"
        for idx, remote_cfg in enumerate(dev.get("ir_remotes", [])):
            if isinstance(remote_cfg, dict) and is_ac_remote(remote_cfg):
                if parent is None:
                    parent = dev_reg.async_get_or_create(
                        config_entry_id=entry.entry_id,
                        **build_parent_device_info(dev),
                    )
                remote_id = str(
                    remote_cfg.get("id") or remote_cfg.get("_id") or f"ac_{idx}"
                )
                rem_name = (
                    remote_cfg.get("name")
                    or remote_cfg.get("type")
                    or "Air Conditioner"
                ).strip()
                brand = remote_cfg.get("brand") or "Synxgen / KIOT"
                dev_reg.async_get_or_create(
                    config_entry_id=entry.entry_id,
                    identifiers={(DOMAIN, f"{kd_id}_ir_{remote_id}")},
                    via_device_id=parent.id,
                    name=f"{rem_name} ({room})",
                    manufacturer=brand,
                    model="IR Air Conditioner",
                    suggested_area=room,
                )
                entities.append(
                    SynxgenIrClimate(coordinator, dev, remote_cfg, idx)
                )

    async_add_entities(entities)


class SynxgenIrClimate(
    CoordinatorEntity[SynxgenDataUpdateCoordinator], ClimateEntity
):
    """ClimateEntity representing an IR-controlled Air Conditioner."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 1.0
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.FAN_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    _enable_turn_on_off_backwards_compatibility = False

    def __init__(
        self,
        coordinator: SynxgenDataUpdateCoordinator,
        device: dict[str, Any],
        remote_cfg: dict[str, Any],
        index: int = 0,
    ) -> None:
        """Initialize the IR Air Conditioner climate entity."""
        super().__init__(coordinator)
        self._device = device
        self._remote = remote_cfg
        self._kd_id: str = device["kd_id"]
        self._remote_id = str(
            remote_cfg.get("id") or remote_cfg.get("_id") or f"ac_{index}"
        )
        self._attr_unique_id = f"synxgen_{self._kd_id}_climate_{self._remote_id}"

        room = device.get("room") or "Home"
        rem_name = (
            remote_cfg.get("name") or remote_cfg.get("type") or "Air Conditioner"
        ).strip()
        brand = remote_cfg.get("brand") or "Synxgen / KIOT"

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{self._kd_id}_ir_{self._remote_id}")},
            name=f"{rem_name} ({room})",
            manufacturer=brand,
            model="IR Air Conditioner",
            suggested_area=room,
        )

        cs = extract_codeset_dict(remote_cfg)
        constraints = cs.get("constraints") if isinstance(cs.get("constraints"), dict) else {}
        keys = cs.get("keys") if isinstance(cs.get("keys"), list) else []

        # Determine supported HVAC modes
        hvac_modes: list[HVACMode] = [HVACMode.OFF]
        raw_modes: list[str] = []
        if isinstance(constraints.get("modes"), list):
            raw_modes = [str(m).strip().upper() for m in constraints["modes"]]
        elif keys:
            for item in keys:
                if isinstance(item, dict) and item.get("mode_set"):
                    m_str = str(item["mode_set"]).strip().upper()
                    if m_str not in raw_modes:
                        raw_modes.append(m_str)

        for rm in raw_modes:
            mapped = _KIOT_TO_HA_MODE.get(rm)
            if mapped and mapped not in hvac_modes:
                hvac_modes.append(mapped)

        if len(hvac_modes) == 1:
            hvac_modes.extend(
                [
                    HVACMode.COOL,
                    HVACMode.HEAT,
                    HVACMode.DRY,
                    HVACMode.FAN_ONLY,
                    HVACMode.AUTO,
                ]
            )
        self._attr_hvac_modes = hvac_modes

        # Determine min/max temperatures from constraints or keys
        temps: list[int] = []
        if constraints.get("min_temp") is not None and constraints.get("max_temp") is not None:
            temps = [int(constraints["min_temp"]), int(constraints["max_temp"])]
        elif isinstance(constraints.get("temps"), list) and constraints["temps"]:
            for t in constraints["temps"]:
                try:
                    temps.append(int(t))
                except (ValueError, TypeError):
                    pass
        if not temps and keys:
            for item in keys:
                if isinstance(item, dict) and item.get("temp_set") not in (None, ""):
                    try:
                        temps.append(int(float(str(item["temp_set"]))))
                    except (ValueError, TypeError):
                        pass

        self._attr_min_temp = float(min(temps)) if temps else 16.0
        self._attr_max_temp = float(max(temps)) if temps else 30.0

        # Determine supported fan modes
        fan_modes: list[str] = []
        if isinstance(constraints.get("fan_speeds"), list) and constraints["fan_speeds"]:
            for f in constraints["fan_speeds"]:
                f_up = str(f).strip().upper()
                if f_up and f_up not in fan_modes:
                    fan_modes.append(f_up)
        elif keys:
            for item in keys:
                if isinstance(item, dict) and item.get("fan_set"):
                    f_up = str(item["fan_set"]).strip().upper()
                    if f_up and f_up not in fan_modes:
                        fan_modes.append(f_up)
        if not fan_modes:
            fan_modes = list(DEFAULT_FAN_MODES)
        self._attr_fan_modes = fan_modes

        # Optimistic local AC state
        self._hvac_mode: HVACMode = HVACMode.OFF
        self._last_on_mode: HVACMode = (
            HVACMode.COOL
            if HVACMode.COOL in hvac_modes
            else next((m for m in hvac_modes if m != HVACMode.OFF), HVACMode.COOL)
        )
        default_temp = max(self._attr_min_temp, min(self._attr_max_temp, 24.0))
        self._target_temperature: float = default_temp
        self._fan_mode: str = "AUTO" if "AUTO" in fan_modes else fan_modes[0]

    @property
    def available(self) -> bool:
        """Return True if the parent IR blaster is reachable on the local LAN."""
        if not self.coordinator.last_update_success:
            return False
        dev_state = (self.coordinator.data or {}).get(self._kd_id, {})
        return bool(dev_state.get("online", False))

    @property
    def hvac_mode(self) -> HVACMode:
        """Return current HVAC mode."""
        return self._hvac_mode

    @property
    def native_target_temperature(self) -> float:
        """Return target temperature in Celsius."""
        return self._target_temperature

    @property
    def fan_mode(self) -> str:
        """Return current fan speed mode."""
        return self._fan_mode

    async def _async_transmit_state(self) -> None:
        """Encode current AC state and transmit via coordinator.async_send_ir_body."""
        power = "OFF" if self._hvac_mode == HVACMode.OFF else "ON"
        active_mode = (
            self._last_on_mode
            if self._hvac_mode == HVACMode.OFF
            else self._hvac_mode
        )
        kiot_mode = _HA_TO_KIOT_MODE.get(active_mode, "COOL")
        try:
            body = build_ac_codeset_ir_body(
                self._remote,
                power=power,
                temp=int(round(self._target_temperature)),
                mode=kiot_mode,
                fan=self._fan_mode,
            )
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err

        ok = await self.coordinator.async_send_ir_body(self._kd_id, body)
        if not ok:
            raise HomeAssistantError(
                f"Failed to transmit IR AC state for {self._remote.get('name')}"
            )

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set new target HVAC mode."""
        if hvac_mode not in self._attr_hvac_modes:
            raise HomeAssistantError(f"Unsupported HVAC mode: {hvac_mode}")
        self._hvac_mode = hvac_mode
        if hvac_mode != HVACMode.OFF:
            self._last_on_mode = hvac_mode
        await self._async_transmit_state()
        self.async_write_ha_state()

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set new target temperature (and optional HVAC mode)."""
        if ATTR_HVAC_MODE in kwargs and kwargs[ATTR_HVAC_MODE] is not None:
            new_mode = kwargs[ATTR_HVAC_MODE]
            self._hvac_mode = new_mode
            if new_mode != HVACMode.OFF:
                self._last_on_mode = new_mode

        temp = kwargs.get(ATTR_TEMPERATURE)
        if temp is not None:
            clamped = max(self._attr_min_temp, min(self._attr_max_temp, float(temp)))
            self._target_temperature = float(round(clamped))

        await self._async_transmit_state()
        self.async_write_ha_state()

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        """Set new fan mode."""
        norm_fan = fan_mode.strip().upper()
        if norm_fan not in self._attr_fan_modes:
            for alias in _FAN_MODE_ALIASES.get(norm_fan, ()):
                if alias in self._attr_fan_modes:
                    norm_fan = alias
                    break
        if norm_fan not in self._attr_fan_modes:
            raise HomeAssistantError(f"Unsupported fan mode: {fan_mode}")
        self._fan_mode = norm_fan
        await self._async_transmit_state()
        self.async_write_ha_state()

    async def async_turn_on(self) -> None:
        """Turn the AC on to its last active HVAC mode."""
        self._hvac_mode = self._last_on_mode
        await self._async_transmit_state()
        self.async_write_ha_state()

    async def async_turn_off(self) -> None:
        """Turn the AC off."""
        self._hvac_mode = HVACMode.OFF
        await self._async_transmit_state()
        self.async_write_ha_state()
