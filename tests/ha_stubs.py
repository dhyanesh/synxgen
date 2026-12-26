"""Lightweight stubs for aiohttp, voluptuous, and homeassistant when running tests in minimal environments."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from enum import IntFlag, StrEnum
import os
import sys
import time
import types
from typing import Any


def install_stubs() -> None:
    """Install minimal aiohttp, voluptuous, and homeassistant module stubs if not installed."""
    if "aiohttp" not in sys.modules:
        try:
            import aiohttp  # noqa: F401
        except ImportError:
            aiohttp_mod = types.ModuleType("aiohttp")

            class ClientError(Exception):
                pass

            class ClientTimeout:
                def __init__(self, total: float | None = None) -> None:
                    self.total = total

            class ClientSession:
                pass

            aiohttp_mod.ClientError = ClientError  # type: ignore[attr-defined]
            aiohttp_mod.ClientTimeout = ClientTimeout  # type: ignore[attr-defined]
            aiohttp_mod.ClientSession = ClientSession  # type: ignore[attr-defined]
            sys.modules["aiohttp"] = aiohttp_mod

    if "voluptuous" not in sys.modules:
        try:
            import voluptuous  # noqa: F401
        except ImportError:
            vol_mod = types.ModuleType("voluptuous")

            class Schema:
                def __init__(self, schema: Any, extra: Any = None) -> None:
                    self.schema = schema
                    self.extra = extra

                def __call__(self, data: Any) -> Any:
                    return data

            class _Marker:
                def __init__(self, schema: Any, default: Any = None) -> None:
                    self.schema = schema
                    self.default = default

            vol_mod.Schema = Schema  # type: ignore[attr-defined]
            vol_mod.Required = _Marker  # type: ignore[attr-defined]
            vol_mod.Optional = _Marker  # type: ignore[attr-defined]
            sys.modules["voluptuous"] = vol_mod

    if "homeassistant" in sys.modules:
        return
    try:
        import homeassistant  # noqa: F401

        return
    except ImportError:
        pass

    def _make_pkg(name: str) -> types.ModuleType:
        mod = types.ModuleType(name)
        mod.__path__ = []  # type: ignore[attr-defined]
        sys.modules[name] = mod
        return mod

    _make_pkg("homeassistant")
    const_mod = _make_pkg("homeassistant.const")
    core_mod = _make_pkg("homeassistant.core")
    def_mod = _make_pkg("homeassistant.data_entry_flow")
    ce_mod = _make_pkg("homeassistant.config_entries")
    exc_mod = _make_pkg("homeassistant.exceptions")
    helpers_mod = _make_pkg("homeassistant.helpers")
    dr_mod = _make_pkg("homeassistant.helpers.device_registry")
    er_mod = _make_pkg("homeassistant.helpers.entity_registry")
    uc_mod = _make_pkg("homeassistant.helpers.update_coordinator")
    ep_mod = _make_pkg("homeassistant.helpers.entity_platform")
    ar_mod = _make_pkg("homeassistant.helpers.area_registry")
    ac_mod = _make_pkg("homeassistant.helpers.aiohttp_client")
    sel_mod = _make_pkg("homeassistant.helpers.selector")
    comp_mod = _make_pkg("homeassistant.components")
    light_mod = _make_pkg("homeassistant.components.light")
    fan_mod = _make_pkg("homeassistant.components.fan")
    switch_mod = _make_pkg("homeassistant.components.switch")
    remote_mod = _make_pkg("homeassistant.components.remote")
    climate_mod = _make_pkg("homeassistant.components.climate")

    class Platform(StrEnum):
        LIGHT = "light"
        FAN = "fan"
        SWITCH = "switch"
        REMOTE = "remote"
        CLIMATE = "climate"

    class UnitOfTemperature(StrEnum):
        CELSIUS = "°C"

    class EntityCategory(StrEnum):
        CONFIG = "config"
        DIAGNOSTIC = "diagnostic"

    const_mod.Platform = Platform  # type: ignore[attr-defined]
    const_mod.EntityCategory = EntityCategory  # type: ignore[attr-defined]
    const_mod.ATTR_TEMPERATURE = "temperature"  # type: ignore[attr-defined]
    const_mod.UnitOfTemperature = UnitOfTemperature  # type: ignore[attr-defined]
    const_mod.CONF_USERNAME = "username"  # type: ignore[attr-defined]
    const_mod.CONF_PASSWORD = "password"  # type: ignore[attr-defined]

    SOURCE_IMPORT = "import"
    SOURCE_USER = "user"

    class AbortFlow(Exception):
        def __init__(self, reason: str) -> None:
            super().__init__(reason)
            self.reason = reason

    def_mod.AbortFlow = AbortFlow  # type: ignore[attr-defined]
    def_mod.FlowResult = dict[str, Any]  # type: ignore[attr-defined]

    _FLOW_HANDLERS: dict[str, type[Any]] = {}

    class _BaseFlow:
        hass: Any = None
        context: dict[str, Any]

        def async_create_entry(
            self,
            *,
            title: str,
            data: Mapping[str, Any],
            description: str | None = None,
            description_placeholders: Mapping[str, str] | None = None,
            options: Mapping[str, Any] | None = None,
        ) -> dict[str, Any]:
            res: dict[str, Any] = {
                "type": "create_entry",
                "title": title,
                "data": dict(data),
            }
            if options is not None:
                res["options"] = dict(options)
            return res

        def async_abort(
            self,
            *,
            reason: str,
            description_placeholders: Mapping[str, str] | None = None,
        ) -> dict[str, Any]:
            return {"type": "abort", "reason": reason}

        def async_show_form(
            self,
            *,
            step_id: str,
            data_schema: Any = None,
            errors: dict[str, str] | None = None,
            description_placeholders: Mapping[str, str] | None = None,
            last_step: bool | None = None,
        ) -> dict[str, Any]:
            return {
                "type": "form",
                "step_id": step_id,
                "data_schema": data_schema,
                "errors": errors or {},
            }

    class ConfigFlow(_BaseFlow):
        domain: str | None = None

        def __init_subclass__(
            cls, *, domain: str | None = None, **kwargs: Any
        ) -> None:
            super().__init_subclass__(**kwargs)
            if domain is not None:
                cls.domain = domain
                _FLOW_HANDLERS[domain] = cls

        @property
        def unique_id(self) -> str | None:
            return getattr(self, "_unique_id", None)

        async def async_set_unique_id(
            self, unique_id: str | None = None, *, raise_on_progress: bool = True
        ) -> Any:
            self._unique_id = unique_id
            if self.hass is not None and self.domain is not None:
                for entry in self.hass.config_entries.async_entries(self.domain):
                    if getattr(entry, "unique_id", None) == unique_id:
                        return entry
            return None

        def _abort_if_unique_id_configured(
            self,
            updates: dict[str, Any] | None = None,
            reload_on_update: bool = True,
            *,
            error: str = "already_configured",
        ) -> None:
            if (
                self.hass is not None
                and self.domain is not None
                and self.unique_id is not None
            ):
                for entry in self.hass.config_entries.async_entries(self.domain):
                    if getattr(entry, "unique_id", None) == self.unique_id:
                        if updates is not None:
                            entry.data = {**entry.data, **updates}
                        raise AbortFlow(error)

    class OptionsFlow(_BaseFlow):
        handler: str = ""
        _config_entry: ConfigEntry | None = None

        @property
        def config_entry(self) -> ConfigEntry:
            if self._config_entry is not None:
                return self._config_entry
            if self.hass is not None and self.handler:
                return self.hass.config_entries.async_get_known_entry(self.handler)
            raise ValueError("Config entry is not bound on OptionsFlow")

        @config_entry.setter
        def config_entry(self, entry: ConfigEntry) -> None:
            self._config_entry = entry

    class ConfigEntry:
        def __init__(
            self,
            entry_id: str = "test_entry",
            data: dict[str, Any] | None = None,
            options: dict[str, Any] | None = None,
            *,
            domain: str = "synxgen",
            title: str = "Synxgen Smart Home (Local LAN)",
            source: str = SOURCE_USER,
            unique_id: str | None = None,
        ) -> None:
            self.entry_id = entry_id
            self.domain = domain
            self.title = title
            self.source = source
            self.unique_id = unique_id
            self.data = data or {}
            self.options = options or {}
            self._unload_callbacks: list[Any] = []
            self._update_listeners: list[Any] = []

        def add_update_listener(self, listener: Any) -> Any:
            self._update_listeners.append(listener)
            return lambda: None

        def async_on_unload(self, func: Any) -> None:
            self._unload_callbacks.append(func)

    class _DummyFlowManager:
        def __init__(self, hass: Any, config_entries: Any) -> None:
            self._hass = hass
            self._config_entries = config_entries
            self.init_calls: list[tuple[str, dict[str, Any] | None, Any]] = []

        async def async_init(
            self,
            handler: str,
            *,
            context: dict[str, Any] | None = None,
            data: Any = None,
        ) -> dict[str, Any]:
            self.init_calls.append((handler, context, data))
            flow_cls = _FLOW_HANDLERS.get(handler)
            if flow_cls is None:
                return {"type": "abort", "reason": "unknown_handler"}
            flow = flow_cls()
            flow.hass = self._hass
            flow.context = dict(context or {})
            source = flow.context.get("source", SOURCE_USER)
            step_fn = getattr(flow, f"async_step_{source}")
            try:
                result = await step_fn(data)
            except AbortFlow as err:
                return flow.async_abort(reason=err.reason)
            if result.get("type") == "create_entry":
                entry = ConfigEntry(
                    entry_id=f"entry_{len(self._config_entries._entries) + 1}",
                    data=result["data"],
                    options=result.get("options"),
                    domain=handler,
                    title=result["title"],
                    source=source,
                    unique_id=flow.unique_id,
                )
                self._config_entries._entries.append(entry)
                result["result"] = entry
            return result

    class _DummyOptionsFlowManager:
        def __init__(self, hass: Any, config_entries: Any) -> None:
            self._hass = hass
            self._config_entries = config_entries

        async def async_init(
            self,
            handler: str,
            *,
            context: dict[str, Any] | None = None,
            data: Any = None,
        ) -> dict[str, Any]:
            entry = self._config_entries.async_get_known_entry(handler)
            flow_cls = _FLOW_HANDLERS.get(entry.domain)
            if flow_cls is None:
                return {"type": "abort", "reason": "unknown_handler"}
            flow = flow_cls.async_get_options_flow(entry)
            flow.hass = self._hass
            flow.handler = entry.entry_id
            flow.context = dict(context or {})
            return await flow.async_step_init(data)

    class _DummyConfigEntries:
        def __init__(self, hass: Any = None) -> None:
            self._hass = hass
            self._entries: list[ConfigEntry] = []
            self.forwarded_platforms: list[tuple[Any, Any]] = []
            self.flow = _DummyFlowManager(hass, self)
            self.options = _DummyOptionsFlowManager(hass, self)

        def async_entries(self, domain: str | None = None) -> list[ConfigEntry]:
            if domain is None:
                return list(self._entries)
            return [e for e in self._entries if e.domain == domain]

        def async_get_entry(self, entry_id: str) -> ConfigEntry | None:
            for entry in self._entries:
                if entry.entry_id == entry_id:
                    return entry
            return None

        def async_get_known_entry(self, entry_id: str) -> ConfigEntry:
            entry = self.async_get_entry(entry_id)
            if entry is None:
                raise ValueError(f"Unknown config entry: {entry_id}")
            return entry

        async def async_forward_entry_setups(
            self, entry: Any, platforms: Any
        ) -> None:
            self.forwarded_platforms.append((entry, list(platforms)))

        async def async_unload_platforms(self, entry: Any, platforms: Any) -> bool:
            return True

        async def async_reload(self, entry_id: str) -> None:
            pass

    class Context:
        def __init__(self, user_id: str | None = None) -> None:
            self.user_id = user_id

    class Event:
        def __init__(
            self,
            event_type: str,
            data: Mapping[str, Any] | None = None,
            context: Context | None = None,
        ) -> None:
            self.event_type = event_type
            self.data: dict[str, Any] = dict(data or {})
            self.context = context or Context()
            self.time_fired_timestamp = time.time()

    class State:
        def __init__(
            self,
            entity_id: str,
            state: str,
            attributes: Mapping[str, Any] | None = None,
        ) -> None:
            self.entity_id = entity_id
            self.state = state
            self.attributes: dict[str, Any] = dict(attributes or {})
            self.domain, _, self.object_id = entity_id.partition(".")

    class _DummyBus:
        """Minimal synchronous `hass.bus` supporting listen / listen_once / fire."""

        def __init__(self) -> None:
            self._listeners: dict[str, list[list[Any]]] = {}

        def _add(self, event_type: str, listener: Any, once: bool) -> Any:
            entry = [listener, once]
            self._listeners.setdefault(event_type, []).append(entry)

            def _unsub() -> None:
                entries = self._listeners.get(event_type, [])
                if entry in entries:
                    entries.remove(entry)

            return _unsub

        def async_listen(self, event_type: str, listener: Any) -> Any:
            return self._add(event_type, listener, False)

        def async_listen_once(self, event_type: str, listener: Any) -> Any:
            return self._add(event_type, listener, True)

        def listener_count(self, event_type: str) -> int:
            return len(self._listeners.get(event_type, []))

        def async_fire(
            self,
            event_type: str,
            event_data: Mapping[str, Any] | None = None,
            context: Context | None = None,
        ) -> None:
            event = Event(event_type, event_data, context)
            for entry in list(self._listeners.get(event_type, [])):
                listener, once = entry
                if once:
                    self._listeners[event_type].remove(entry)
                listener(event)

    class _DummyServices:
        """Minimal `hass.services` registry."""

        def __init__(self) -> None:
            self._services: dict[str, dict[str, Any]] = {}

        def async_register(
            self, domain: str, service: str, service_func: Any, schema: Any = None, **kwargs: Any
        ) -> None:
            self._services.setdefault(domain, {})[service] = service_func

        def has_service(self, domain: str, service: str) -> bool:
            return service in self._services.get(domain, {})

        def async_remove(self, domain: str, service: str) -> None:
            self._services.get(domain, {}).pop(service, None)

        async def async_call(
            self,
            domain: str,
            service: str,
            service_data: Mapping[str, Any] | None = None,
            blocking: bool = True,
            context: Context | None = None,
        ) -> None:
            handler = self._services[domain][service]
            call = types.SimpleNamespace(
                domain=domain,
                service=service,
                data=dict(service_data or {}),
                context=context or Context(),
            )
            result = handler(call)
            if asyncio.iscoroutine(result):
                await result

    class _DummyConfig:
        def __init__(self, config_dir: str | None = None) -> None:
            self.config_dir = config_dir

        def path(self, *parts: str) -> str:
            if self.config_dir is None:
                raise HomeAssistantError("config_dir is not set")
            return os.path.join(self.config_dir, *parts)

    class _DummyStates:
        """Minimal `hass.states` machine firing `state_changed` like Home Assistant."""

        def __init__(self, bus: _DummyBus) -> None:
            self._bus = bus
            self._states: dict[str, State] = {}

        def async_all(self, domain_filter: Any = None) -> list[State]:
            return list(self._states.values())

        def get(self, entity_id: str) -> State | None:
            return self._states.get(entity_id)

        def async_set(
            self,
            entity_id: str,
            new_state: str,
            attributes: Mapping[str, Any] | None = None,
            context: Context | None = None,
        ) -> None:
            old = self._states.get(entity_id)
            new = State(entity_id, new_state, attributes)
            self._states[entity_id] = new
            self._bus.async_fire(
                "state_changed",
                {"entity_id": entity_id, "old_state": old, "new_state": new},
                context,
            )

    class HomeAssistant:
        def __init__(self) -> None:
            self.data: dict[str, Any] = {}
            self._tasks: list[asyncio.Task[Any]] = []
            self._background_tasks: list[asyncio.Task[Any]] = []
            self.config_entries = _DummyConfigEntries(self)
            self.bus = _DummyBus()
            self.services = _DummyServices()
            self.states = _DummyStates(self.bus)
            self.config = _DummyConfig()
            self.is_running = False

        def async_create_task(
            self, target: Any, name: str | None = None, eager_start: bool = True
        ) -> asyncio.Task[Any]:
            loop = asyncio.get_running_loop()
            task: asyncio.Task[Any] = asyncio.Task(
                target, loop=loop, name=name, eager_start=eager_start
            )
            self._tasks.append(task)
            return task

        def async_create_background_task(
            self, target: Any, name: str, eager_start: bool = True
        ) -> asyncio.Task[Any]:
            loop = asyncio.get_running_loop()
            task: asyncio.Task[Any] = asyncio.Task(
                target, loop=loop, name=name, eager_start=eager_start
            )
            self._background_tasks.append(task)
            return task

        async def async_block_till_done(self, wait_background_tasks: bool = False) -> None:
            while self._tasks or (wait_background_tasks and self._background_tasks):
                pending = list(self._tasks)
                self._tasks.clear()
                if wait_background_tasks:
                    pending.extend(self._background_tasks)
                    self._background_tasks.clear()
                await asyncio.gather(*pending, return_exceptions=wait_background_tasks)

        async def async_add_executor_job(
            self, target: Any, *args: Any
        ) -> Any:
            return target(*args)

    core_mod.HomeAssistant = HomeAssistant  # type: ignore[attr-defined]
    core_mod.callback = lambda fn: fn  # type: ignore[attr-defined]
    core_mod.Context = Context  # type: ignore[attr-defined]
    core_mod.Event = Event  # type: ignore[attr-defined]
    core_mod.State = State  # type: ignore[attr-defined]

    ce_mod.SOURCE_IMPORT = SOURCE_IMPORT  # type: ignore[attr-defined]
    ce_mod.SOURCE_USER = SOURCE_USER  # type: ignore[attr-defined]
    ce_mod.AbortFlow = AbortFlow  # type: ignore[attr-defined]
    ce_mod.ConfigEntry = ConfigEntry  # type: ignore[attr-defined]
    ce_mod.ConfigFlow = ConfigFlow  # type: ignore[attr-defined]
    ce_mod.ConfigFlowResult = dict[str, Any]  # type: ignore[attr-defined]
    ce_mod.OptionsFlow = OptionsFlow  # type: ignore[attr-defined]

    class NumberSelectorMode(StrEnum):
        BOX = "box"
        SLIDER = "slider"

    class SelectSelectorMode(StrEnum):
        LIST = "list"
        DROPDOWN = "dropdown"

    class TextSelectorType(StrEnum):
        TEXT = "text"
        PASSWORD = "password"

    class NumberSelectorConfig(dict):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs)

    class SelectSelectorConfig(dict):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs)

    class TextSelectorConfig(dict):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs)

    class NumberSelector:
        def __init__(self, config: Any = None) -> None:
            self.config = config

    class SelectSelector:
        def __init__(self, config: Any = None) -> None:
            self.config = config

    class TextSelector:
        def __init__(self, config: Any = None) -> None:
            self.config = config

    sel_mod.NumberSelector = NumberSelector  # type: ignore[attr-defined]
    sel_mod.NumberSelectorConfig = NumberSelectorConfig  # type: ignore[attr-defined]
    sel_mod.NumberSelectorMode = NumberSelectorMode  # type: ignore[attr-defined]
    sel_mod.SelectSelector = SelectSelector  # type: ignore[attr-defined]
    sel_mod.SelectSelectorConfig = SelectSelectorConfig  # type: ignore[attr-defined]
    sel_mod.SelectSelectorMode = SelectSelectorMode  # type: ignore[attr-defined]
    sel_mod.TextSelector = TextSelector  # type: ignore[attr-defined]
    sel_mod.TextSelectorConfig = TextSelectorConfig  # type: ignore[attr-defined]
    sel_mod.TextSelectorType = TextSelectorType  # type: ignore[attr-defined]
    helpers_mod.selector = sel_mod  # type: ignore[attr-defined]

    class HomeAssistantError(Exception):
        pass

    exc_mod.HomeAssistantError = HomeAssistantError  # type: ignore[attr-defined]

    CONNECTION_NETWORK_MAC = "mac"

    def format_mac(mac: str) -> str:
        clean = mac.lower().replace(":", "")
        return ":".join(clean[i : i + 2] for i in range(0, len(clean), 2))

    class DeviceInfo(dict):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs)

    class DeviceEntry:
        def __init__(
            self,
            *,
            id: str,
            config_entries: set[str],
            identifiers: set[tuple[str, str]],
            connections: set[tuple[str, str]],
            manufacturer: str | None = None,
            model: str | None = None,
            name: str | None = None,
            sw_version: str | None = None,
            suggested_area: str | None = None,
            configuration_url: str | None = None,
            via_device_id: str | None = None,
        ) -> None:
            self.id = id
            self.config_entries = config_entries
            self.identifiers = identifiers
            self.connections = connections
            self.manufacturer = manufacturer
            self.model = model
            self.name = name
            self.sw_version = sw_version
            self.suggested_area = suggested_area
            self.configuration_url = configuration_url
            self.via_device_id = via_device_id

    class _DummyDeviceRegistry:
        def __init__(self) -> None:
            self.devices: dict[str, DeviceEntry] = {}
            self._next_id = 1

        def async_get_device(
            self,
            identifiers: set[tuple[str, str]] | None = None,
            connections: set[tuple[str, str]] | None = None,
        ) -> DeviceEntry | None:
            ids = set(identifiers or ())
            conns = set(connections or ())
            for dev in self.devices.values():
                if (ids and (dev.identifiers & ids)) or (
                    conns and (dev.connections & conns)
                ):
                    return dev
            return None

        def async_get_or_create(
            self,
            *,
            config_entry_id: str | None = None,
            identifiers: set[tuple[str, str]] | None = None,
            connections: set[tuple[str, str]] | None = None,
            manufacturer: str | None = None,
            model: str | None = None,
            name: str | None = None,
            sw_version: str | None = None,
            suggested_area: str | None = None,
            configuration_url: str | None = None,
            via_device_id: str | None = None,
            **kwargs: Any,
        ) -> DeviceEntry:
            ids = set(identifiers or ())
            conns = set(connections or ())
            existing = self.async_get_device(identifiers=ids, connections=conns)
            if existing is not None:
                if config_entry_id:
                    existing.config_entries.add(config_entry_id)
                existing.identifiers |= ids
                existing.connections |= conns
                if manufacturer is not None:
                    existing.manufacturer = manufacturer
                if model is not None:
                    existing.model = model
                if name is not None:
                    existing.name = name
                if sw_version is not None:
                    existing.sw_version = sw_version
                if suggested_area is not None:
                    existing.suggested_area = suggested_area
                if configuration_url is not None:
                    existing.configuration_url = configuration_url
                if via_device_id is not None:
                    existing.via_device_id = via_device_id
                return existing

            dev_id = f"dev_{self._next_id}"
            self._next_id += 1
            entry = DeviceEntry(
                id=dev_id,
                config_entries={config_entry_id} if config_entry_id else set(),
                identifiers=ids,
                connections=conns,
                manufacturer=manufacturer,
                model=model,
                name=name,
                sw_version=sw_version,
                suggested_area=suggested_area,
                configuration_url=configuration_url,
                via_device_id=via_device_id,
            )
            self.devices[dev_id] = entry
            return entry

    _DEFAULT_DEV_REG = _DummyDeviceRegistry()

    def _async_get_dev_reg(hass: Any) -> _DummyDeviceRegistry:
        if hass is None:
            return _DEFAULT_DEV_REG
        reg = getattr(hass, "_device_registry", None)
        if reg is None:
            reg = _DummyDeviceRegistry()
            hass._device_registry = reg
        return reg

    dr_mod.CONNECTION_NETWORK_MAC = CONNECTION_NETWORK_MAC  # type: ignore[attr-defined]
    dr_mod.format_mac = format_mac  # type: ignore[attr-defined]
    dr_mod.DeviceInfo = DeviceInfo  # type: ignore[attr-defined]
    dr_mod.DeviceEntry = DeviceEntry  # type: ignore[attr-defined]
    dr_mod._DummyDeviceRegistry = _DummyDeviceRegistry  # type: ignore[attr-defined]
    dr_mod.async_get = _async_get_dev_reg  # type: ignore[attr-defined]
    helpers_mod.device_registry = dr_mod  # type: ignore[attr-defined]

    class RegistryEntry:
        def __init__(
            self,
            *,
            entity_id: str,
            platform: str | None = None,
            unique_id: str | None = None,
            config_entry_id: str | None = None,
            device_id: str | None = None,
            entity_category: Any = None,
            disabled_by: Any = None,
            hidden_by: Any = None,
            original_name: str | None = None,
            original_device_class: str | None = None,
        ) -> None:
            self.entity_id = entity_id
            self.platform = platform
            self.unique_id = unique_id
            self.config_entry_id = config_entry_id
            self.device_id = device_id
            self.entity_category = entity_category
            self.disabled_by = disabled_by
            self.hidden_by = hidden_by
            self.original_name = original_name
            self.original_device_class = original_device_class

    class _DummyEntityRegistry:
        def __init__(self) -> None:
            self.entities: dict[str, RegistryEntry] = {}

        def async_get(self, entity_id: str) -> RegistryEntry | None:
            return self.entities.get(entity_id)

        def async_get_entity_id(
            self, domain: str, platform: str, unique_id: str
        ) -> str | None:
            prefix = f"{domain}."
            for entry in self.entities.values():
                if (
                    entry.entity_id.startswith(prefix)
                    and entry.platform == platform
                    and entry.unique_id == unique_id
                ):
                    return entry.entity_id
            return None

        def async_get_or_create(
            self,
            domain: str,
            platform: str,
            unique_id: str,
            *,
            suggested_object_id: str | None = None,
            config_entry: Any = None,
            device_id: str | None = None,
            entity_category: Any = None,
            disabled_by: Any = None,
            hidden_by: Any = None,
            original_name: str | None = None,
            original_device_class: str | None = None,
            entity_id: str | None = None,
            **kwargs: Any,
        ) -> RegistryEntry:
            eid = entity_id or f"{domain}.{suggested_object_id or unique_id}"
            existing = self.entities.get(eid)
            if existing is not None:
                return existing
            entry = RegistryEntry(
                entity_id=eid,
                platform=platform,
                unique_id=unique_id,
                config_entry_id=getattr(config_entry, "entry_id", config_entry),
                device_id=device_id,
                entity_category=entity_category,
                disabled_by=disabled_by,
                hidden_by=hidden_by,
                original_name=original_name,
                original_device_class=original_device_class,
            )
            self.entities[eid] = entry
            return entry

    def _async_get_ent_reg(hass: Any) -> _DummyEntityRegistry:
        if hass is None:
            return _DummyEntityRegistry()
        reg = getattr(hass, "_entity_registry", None)
        if reg is None:
            reg = _DummyEntityRegistry()
            try:
                hass._entity_registry = reg
            except Exception:
                pass
        return reg

    er_mod.RegistryEntry = RegistryEntry  # type: ignore[attr-defined]
    er_mod._DummyEntityRegistry = _DummyEntityRegistry  # type: ignore[attr-defined]
    er_mod.async_get = _async_get_ent_reg  # type: ignore[attr-defined]
    helpers_mod.entity_registry = er_mod  # type: ignore[attr-defined]

    class DataUpdateCoordinator:
        def __class_getitem__(cls, item: Any) -> Any:
            return cls

        def __init__(
            self,
            hass: Any,
            logger: Any,
            *,
            name: str,
            update_interval: Any = None,
        ) -> None:
            self.hass = hass
            self.logger = logger
            self.name = name
            self.update_interval = update_interval
            self.data: Any = {}
            self.last_update_success: bool = True

        async def async_refresh(self) -> None:
            self.data = await self._async_update_data()
            self.last_update_success = True

        async def async_config_entry_first_refresh(self) -> None:
            await self.async_refresh()

        def async_set_updated_data(self, data: Any) -> None:
            self.data = data
            self.last_update_success = True

    class CoordinatorEntity:
        def __class_getitem__(cls, item: Any) -> Any:
            return cls

        def __init__(self, coordinator: Any) -> None:
            self.coordinator = coordinator

        def async_write_ha_state(self) -> None:
            pass

    uc_mod.DataUpdateCoordinator = DataUpdateCoordinator  # type: ignore[attr-defined]
    uc_mod.CoordinatorEntity = CoordinatorEntity  # type: ignore[attr-defined]

    ep_mod.AddEntitiesCallback = Any  # type: ignore[attr-defined]

    class _DummyAreaRegistry:
        def __init__(self) -> None:
            self.areas: list[Any] = []

        def async_list_areas(self) -> list[Any]:
            return self.areas

        def async_create(self, name: str) -> None:
            obj = types.SimpleNamespace(name=name)
            self.areas.append(obj)

    _AREA_REG = _DummyAreaRegistry()
    ar_mod.async_get = lambda hass: _AREA_REG  # type: ignore[attr-defined]
    ac_mod.async_get_clientsession = lambda hass: None  # type: ignore[attr-defined]
    helpers_mod.area_registry = ar_mod  # type: ignore[attr-defined]
    helpers_mod.aiohttp_client = ac_mod  # type: ignore[attr-defined]

    class BaseEntity:
        _attr_entity_registry_enabled_default: bool = True

        @property
        def entity_registry_enabled_default(self) -> bool:
            return bool(getattr(self, "_attr_entity_registry_enabled_default", True))

        @property
        def name(self) -> str | None:
            return getattr(self, "_attr_name", None)

        @property
        def unique_id(self) -> str | None:
            return getattr(self, "_attr_unique_id", None)

        @property
        def device_info(self) -> Any:
            return getattr(self, "_attr_device_info", None)

        def async_write_ha_state(self) -> None:
            pass

    class ColorMode(StrEnum):
        ONOFF = "onoff"

    class LightEntity(BaseEntity):
        pass

    light_mod.ColorMode = ColorMode  # type: ignore[attr-defined]
    light_mod.LightEntity = LightEntity  # type: ignore[attr-defined]

    class FanEntityFeature(IntFlag):
        SET_SPEED = 1
        TURN_OFF = 16
        TURN_ON = 32

    class FanEntity(BaseEntity):
        pass

    fan_mod.FanEntityFeature = FanEntityFeature  # type: ignore[attr-defined]
    fan_mod.FanEntity = FanEntity  # type: ignore[attr-defined]

    class SwitchEntity(BaseEntity):
        pass

    switch_mod.SwitchEntity = SwitchEntity  # type: ignore[attr-defined]

    class RemoteEntity(BaseEntity):
        pass

    remote_mod.RemoteEntity = RemoteEntity  # type: ignore[attr-defined]
    remote_mod.ATTR_DEVICE = "device"  # type: ignore[attr-defined]
    remote_mod.ATTR_NUM_REPEATS = "num_repeats"  # type: ignore[attr-defined]
    remote_mod.ATTR_DELAY_SECS = "delay_secs"  # type: ignore[attr-defined]
    remote_mod.DEFAULT_NUM_REPEATS = 1  # type: ignore[attr-defined]
    remote_mod.DEFAULT_DELAY_SECS = 0.0  # type: ignore[attr-defined]

    class HVACMode(StrEnum):
        OFF = "off"
        HEAT = "heat"
        COOL = "cool"
        AUTO = "auto"
        DRY = "dry"
        FAN_ONLY = "fan_only"

    class ClimateEntityFeature(IntFlag):
        TARGET_TEMPERATURE = 1
        FAN_MODE = 8
        TURN_OFF = 128
        TURN_ON = 256

    class ClimateEntity(BaseEntity):
        @property
        def native_temperature_unit(self) -> str | None:
            return getattr(self, "_attr_native_temperature_unit", None)

        @property
        def temperature_unit(self) -> str | None:
            return self.native_temperature_unit

        @property
        def native_target_temperature(self) -> float | None:
            return getattr(self, "_attr_target_temperature", None)

        @property
        def target_temperature(self) -> float | None:
            return self.native_target_temperature

        @property
        def target_temperature_step(self) -> float | None:
            return getattr(self, "_attr_target_temperature_step", None)

        @property
        def hvac_modes(self) -> list[HVACMode]:
            return getattr(self, "_attr_hvac_modes", [])

        @property
        def fan_modes(self) -> list[str]:
            return getattr(self, "_attr_fan_modes", [])

        @property
        def min_temp(self) -> float:
            return getattr(self, "_attr_min_temp", 16.0)

        @property
        def max_temp(self) -> float:
            return getattr(self, "_attr_max_temp", 30.0)

    climate_mod.HVACMode = HVACMode  # type: ignore[attr-defined]
    climate_mod.ClimateEntityFeature = ClimateEntityFeature  # type: ignore[attr-defined]
    climate_mod.ClimateEntity = ClimateEntity  # type: ignore[attr-defined]
    climate_mod.ATTR_HVAC_MODE = "hvac_mode"  # type: ignore[attr-defined]

    comp_mod.light = light_mod  # type: ignore[attr-defined]
    comp_mod.fan = fan_mod  # type: ignore[attr-defined]
    comp_mod.switch = switch_mod  # type: ignore[attr-defined]
    comp_mod.remote = remote_mod  # type: ignore[attr-defined]
    comp_mod.climate = climate_mod  # type: ignore[attr-defined]
