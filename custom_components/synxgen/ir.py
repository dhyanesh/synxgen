"""Local LAN IR protocol encoder and codeset helpers for Synxgen / KIOT devices.

This module intentionally has zero Home Assistant dependencies so it can be
shared across the Home Assistant integration, CLI (`synxgen_ctl.py`),
MQTT bridge (`synxgen_bridge.py`), cloud sync (`synxgen_sync.py`), and tests.
"""

from __future__ import annotations

import json
import re
from typing import Any

# Exact KIOT firmware protocol mapping extracted from apk/www/assets/www/main.34d89fef3c2b96f2.js
KIOT_PROTOCOLS: dict[str, int] = {
    "NEC": 2,
    "RC5": 3,
    "RC6": 4,
    "RCMM": 5,
    "XMP1": 6,
    "NEC_SHORT": 8,
    "SONY": 9,
    "PANASONIC": 10,
    "JVC": 11,
    "RCA": 15,
    "DENON": 16,
    "COOLIX": 101,
    "LG": 107,
    "WHYNTER": 113,
    "SAMSUNG": 114,
    "SHERWOOD": 115,
    "SANYOLC7461": 117,
    "DISH": 118,
    "MITSUBISHI": 119,
    "MITSUBISHI2": 120,
    "NIKAI": 121,
    "MIDEA": 122,
    "MAGI_QUEST": 123,
    "CARRIER_AC": 124,
    "GI_CABLE": 125,
    "SHARP_RAW": 126,
    "AIWARCT501": 127,
    "GREE": 128,
    "LASTERTAG": 129,
    "SAMSUNG36": 130,
    "SAMSUNG_AC": 131,
    "SHARP_AC": 132,
    "KELVINATOR": 133,
    "MITSUBISHI_AC": 134,
    "MITSUBISHI136": 135,
    "MITSUBISHI112": 136,
    "FUJITSU_AC": 137,
    "INAX": 138,
    "DAIKIN": 139,
    "GLOBALCACHE": 140,
    "GOODWEATHER": 141,
    "PRONTO": 142,
    "ARGO": 143,
    "TROTEC": 144,
    "TOSHIBA_AC": 145,
    "HAIER_AC": 146,
    "HITACHI_AC": 147,
    "HITACHI_AC1": 148,
    "HITACHI_AC2": 149,
    "HAIER_AC_YRW02": 150,
    "WHIRLPOOL_AC": 151,
    "LUTRON": 152,
    "ELECTRA_AC": 153,
    "PANASONIC_AC": 154,
    "MWM": 155,
    "PIONEER": 156,
    "DAIKIN2": 157,
    "VESTEL_AC": 158,
    "TECO": 159,
    "TCL112AC": 160,
    "LEGOPF": 161,
    "MITSUBISHIHEAVY88": 162,
    "MITSUBISHIHEAVY152": 163,
    "DAIKIN216": 164,
    "DAIKIN160": 165,
    "NEOCLIMA": 166,
    "DAIKIN176": 167,
    "DAIKIN128": 168,
    "AMCOR": 169,
    "DAIKIN152": 170,
    "HITACHI_AC424": 171,
    "EPSON": 172,
    "EPSON (Repeat)": 172,
    "SYMPHONY": 173,
    "SONY38K": 174,
    "HITACHI_AC3": 175,
    "DAIKIN64": 176,
    "AIRWELL": 177,
    "RC5M": 178,
    "LG2": 179,
    "CARRIER_AC40": 180,
    "CARRIER_AC64": 181,
    "CORONA_AC": 182,
    "DELONGHI_AC": 183,
    "DOSHISHA": 184,
    "HITACHI_AC344": 185,
    "MIDEA24": 186,
    "ZEPEAL": 187,
    "MULTIBRACKETS": 188,
    "VOLTAS": 189,
    "SANYO_AC": 190,
    "TECHNIBEL_AC": 191,
    "TRANSCOLD": 192,
    "METZ": 193,
    "MIRAGE": 194,
    "ELITESCREENS": 195,
    "PANASONIC_AC32": 196,
    "MILESTAG2": 197,
    "ECOCLIM": 198,
    "XMP": 199,
    "TRUMA": 200,
    "HAIER_AC176": 201,
    "TEKNOPOINT": 202,
    "KELON": 203,
    "TROTEC_3550": 204,
    "SANYO_AC88": 205,
    "BOSE": 206,
    "ARRIS": 207,
    "RHOSS": 208,
    "AIRTON": 209,
    "COOLIX48": 210,
    "HITACHI_AC264": 211,
    "KELON168": 212,
    "HITACHI_AC296": 213,
    "BOSCH144": 214,
    "CARRIER_AC84": 215,
    "CARRIER_AC128": 216,
    "CLIMABUTLER": 217,
    "DAIKIN200": 218,
    "DAIKIN312": 219,
    "GORENJE": 220,
    "HAIER_AC160": 221,
    "SANYO_AC152": 222,
    "TCL96AC": 223,
    "TOTO": 224,
    "WOWWEE": 225,
    "YORK": 226,
}

_PROTOCOLS_UPPER: dict[str, int] = {k.upper(): v for k, v in KIOT_PROTOCOLS.items()}

DEFAULT_PROTOCOL_LENGTHS: dict[int, int] = {
    2: 32,    # NEC
    3: 12,    # RC5
    4: 20,    # RC6
    5: 32,    # RCMM
    6: 32,    # XMP1
    8: 16,    # NEC_SHORT
    9: 12,    # SONY
    10: 48,   # PANASONIC
    11: 16,   # JVC
    15: 24,   # RCA
    16: 15,   # DENON
    107: 28,  # LG
    113: 32,  # WHYNTER
    114: 32,  # SAMSUNG
    115: 32,  # SHERWOOD
    130: 36,  # SAMSUNG36
    178: 12,  # RC5M
    179: 28,  # LG2
}

_HEX_RE = re.compile(r"^(?:0x)?[0-9a-fA-F]+$")
_RAW_TIMING_RE = re.compile(r"^\d+(?:\s*,\s*\d+)+$")
_IPV4_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")
_MAC_SUFFIX_RE = re.compile(r"([0-9a-f]{12})(?:\.local)?$")


def get_protocol(proto: str | int) -> int:
    """Resolve a KIOT protocol name or numeric ID to its firmware integer ID."""
    if isinstance(proto, bool):
        raise ValueError(f"Invalid IR protocol: {proto!r}")
    if isinstance(proto, int):
        return proto
    if isinstance(proto, str):
        cleaned = proto.strip()
        if not cleaned:
            raise ValueError("Empty IR protocol")
        if cleaned in KIOT_PROTOCOLS:
            return KIOT_PROTOCOLS[cleaned]
        upper = cleaned.upper()
        if upper in _PROTOCOLS_UPPER:
            return _PROTOCOLS_UPPER[upper]
        if upper.startswith("PROTO_") and upper[6:] in _PROTOCOLS_UPPER:
            return _PROTOCOLS_UPPER[upper[6:]]
        if cleaned.isdigit():
            return int(cleaned)
    raise ValueError(f"Unknown KIOT IR protocol: {proto!r}")


def xor_hex_code(code: str | int, mask: str | int) -> str:
    """XOR two hex IR codes (RC5/RC6 toggle bit alternation), matching KIOT XORStrings."""
    def _to_int(val: str | int) -> int:
        if isinstance(val, int) and not isinstance(val, bool):
            return val
        if isinstance(val, str):
            s = val.strip()
            if not _HEX_RE.match(s):
                raise ValueError(f"Invalid hex value: {val!r}")
            hex_body = s[2:] if s.lower().startswith("0x") else s
            return int(hex_body, 16)
        raise ValueError(f"Invalid hex value: {val!r}")

    c_int = _to_int(code)
    m_int = _to_int(mask)
    return f"0x{c_int ^ m_int:x}"


class MaskToggleTracker:
    """Tracks alternating RC5/RC6 toggle bit states per IR appliance/key."""

    def __init__(self) -> None:
        self._state: dict[str, bool] = {}

    def apply(self, code: str, mask: str | None, key: str = "default") -> str:
        """Apply alternating XOR mask matching KIOT maskToggleOffline."""
        if not mask:
            return code
        should_xor = self._state.get(key, False)
        if should_xor:
            self._state[key] = False
            return xor_hex_code(code, mask)
        self._state[key] = True
        return code


_DEFAULT_MASK_TRACKER = MaskToggleTracker()


def _normalize_hex_code(code: str | int) -> str:
    """Ensure a protocol code is formatted as a hex string with 0x prefix."""
    if isinstance(code, int) and not isinstance(code, bool):
        return f"0x{code:X}"
    s = str(code).strip()
    if not s:
        raise ValueError("Empty IR code")
    if s.lower().startswith("0x"):
        return "0x" + s[2:]
    if _HEX_RE.match(s):
        return f"0x{s}"
    return s


def build_protocol_ir_body(
    proto: str | int,
    codes: str | list[str],
    length: int | None = None,
    repeat: int = 1,
    *,
    mask: str | None = None,
    toggle: bool | None = None,
    toggle_key: str | None = None,
    mask_tracker: MaskToggleTracker | None = None,
) -> str:
    """Build Type 1 Protocol IR POST body for /custom/ir."""
    proto_id = get_protocol(proto)

    if isinstance(codes, str):
        raw_codes = [c.strip() for c in codes.split(",") if c.strip()]
    else:
        raw_codes = [str(c).strip() for c in codes if str(c).strip()]

    if not raw_codes:
        raise ValueError("At least one IR code is required for protocol transmission")

    norm_codes = [_normalize_hex_code(c) for c in raw_codes]

    if mask:
        tracker = mask_tracker or _DEFAULT_MASK_TRACKER
        applied: list[str] = []
        for c in norm_codes:
            if toggle is True:
                applied.append(xor_hex_code(c, mask))
            elif toggle is False:
                applied.append(c)
            else:
                applied.append(tracker.apply(c, mask, key=toggle_key or "default"))
        norm_codes = applied

    if length is None:
        length = DEFAULT_PROTOCOL_LENGTHS.get(proto_id, 32)

    irdata = json.dumps(
        {
            "codes": norm_codes,
            "proto": proto_id,
            "length": int(length),
            "repeat": int(repeat) if repeat else 1,
        },
        separators=(",", ":"),
    )
    return f"type=protocol&irdata={irdata}"


def get_type_two_string(
    code: str | list[int],
    *,
    first_seq_len: int | None = None,
    sec_seq_len: int = 0,
    total_len: int | None = None,
    freq: int = 38,
    rpt_cnt: int = 1,
) -> tuple[str, int]:
    """Build KIOT getTypeTwoString rawStr and total_len."""
    if isinstance(code, (list, tuple)):
        pulses = [str(int(x)) for x in code]
        code_str = ",".join(pulses)
        pulse_count = len(pulses)
    else:
        pulses = [p.strip() for p in str(code).split(",") if p.strip()]
        if not pulses:
            raise ValueError("Empty raw IR timing sequence")
        code_str = ",".join(pulses)
        pulse_count = len(pulses)

    sec_int = int(sec_seq_len or 0)
    if first_seq_len is not None:
        first_int = int(first_seq_len)
    elif sec_int > 0:
        first_int = 0
    else:
        first_int = pulse_count
    if total_len is not None:
        total_int = int(total_len)
    elif first_int + sec_int > 0:
        total_int = first_int + sec_int
    else:
        total_int = pulse_count

    rpt_int = int(rpt_cnt) if rpt_cnt else 1
    freq_int = int(freq) if freq else 38

    raw_str = (
        f"{rpt_int:02d}:{total_int:04d}:{first_int:03d}:{sec_int:03d}:{freq_int:02d}:{code_str}"
    )
    return raw_str, total_int


def build_raw_ir_body(
    code: str | list[int],
    *,
    first_seq_len: int | None = None,
    sec_seq_len: int = 0,
    total_len: int | None = None,
    freq: int = 38,
    rpt_cnt: int = 1,
) -> str:
    """Build Type 2 Raw Timing IR POST body for /custom/ir."""
    raw_str, total_int = get_type_two_string(
        code,
        first_seq_len=first_seq_len,
        sec_seq_len=sec_seq_len,
        total_len=total_len,
        freq=freq,
        rpt_cnt=rpt_cnt,
    )
    return f"type=ircustom&rawlen={total_int}&rawStr={raw_str}&raw=anything"


def build_ac_protocol_ir_body(
    proto: str | int,
    *,
    power: str | bool = "ON",
    temp: int = 24,
    mode: str = "COOL",
    fan: str = "AUTO",
) -> str:
    """Build Type 3 AC Protocol IR POST body for /custom/ir."""
    proto_id = get_protocol(proto)
    if isinstance(power, bool):
        p_str = "ON" if power else "OFF"
    else:
        p_str = "OFF" if str(power).strip().upper() == "OFF" else "ON"

    irdata = json.dumps(
        {
            "proto": proto_id,
            "t": int(temp),
            "f": str(fan).strip().upper() or "AUTO",
            "p": p_str,
            "m": str(mode).strip().upper() or "COOL",
            "pAc": 1,
            "codes": ["x"],
        },
        separators=(",", ":"),
    )
    return f"type=protocol&irdata={irdata}"


_MODE_ALIASES: dict[str, tuple[str, ...]] = {
    "COOL": ("COOL",),
    "HEAT": ("HEAT",),
    "DRY": ("DRY", "DEHUMIDIFY"),
    "FAN": ("FAN", "FAN_ONLY", "FAN ONLY"),
    "FAN_ONLY": ("FAN", "FAN_ONLY", "FAN ONLY"),
    "AUTO": ("AUTO", "AUTOMATIC"),
}

_FAN_ALIASES: dict[str, tuple[str, ...]] = {
    "AUTO": ("AUTO", "FAN_AUTO"),
    "LOW": ("LOW", "MIN", "QUIET", "FAN_LOW", "1"),
    "MID": ("MID", "MED", "MEDIUM", "FAN_MID", "FAN_MED", "2"),
    "HIGH": ("HIGH", "HI", "MAX", "TURBO", "FAN_HIGH", "3"),
}


def match_ac_key_tuple(
    keys: list[dict[str, Any]],
    *,
    power: str = "ON",
    mode: str = "COOL",
    temp: int = 24,
    fan: str = "AUTO",
) -> dict[str, Any] | None:
    """Find the closest state tuple in a Type 2 AC codeset keys list."""
    candidates = [k for k in keys if isinstance(k, dict) and k.get("code")]
    if not candidates:
        return None

    target_power = "OFF" if str(power).strip().upper() == "OFF" else "ON"
    target_mode = str(mode).strip().upper()
    target_fan = str(fan).strip().upper()
    target_temp = int(temp)

    mode_set_matches = _MODE_ALIASES.get(target_mode, (target_mode,))
    fan_set_matches = _FAN_ALIASES.get(target_fan, (target_fan,))

    def _score(entry: dict[str, Any]) -> tuple[int, int, int, int]:
        e_pow = str(entry.get("power_set") or "").strip().upper()
        e_func = str(entry.get("func") or "").strip().upper()
        e_mode = str(entry.get("mode_set") or "").strip().upper()
        e_fan = str(entry.get("fan_set") or "").strip().upper()
        e_temp_raw = entry.get("temp_set")

        if target_power == "OFF":
            is_off = e_pow == "OFF" or e_func in ("POWER OFF", "OFF")
            pow_penalty = 0 if is_off else 10
        else:
            is_on = e_pow in ("ON", "") and e_func not in ("POWER OFF", "OFF")
            pow_penalty = 0 if is_on else 10

        mode_penalty = 0 if e_mode in mode_set_matches else (1 if not e_mode else 2)

        temp_penalty = 0
        if e_temp_raw not in (None, ""):
            try:
                temp_penalty = abs(int(float(str(e_temp_raw))) - target_temp)
            except (ValueError, TypeError):
                temp_penalty = 5

        fan_penalty = 0 if e_fan in fan_set_matches else (1 if not e_fan else 2)
        return (pow_penalty, mode_penalty, temp_penalty, fan_penalty)

    return min(candidates, key=_score)


def extract_codeset_dict(remote: dict[str, Any]) -> dict[str, Any]:
    """Extract the normalized codeset dictionary from a synced remote entry."""
    cs = remote.get("codeset")
    if isinstance(cs, list):
        return cs[0] if cs and isinstance(cs[0], dict) else {}
    if isinstance(cs, dict):
        return cs
    cs_data = remote.get("codeset_data")
    if isinstance(cs_data, list):
        return cs_data[0] if cs_data and isinstance(cs_data[0], dict) else {}
    if isinstance(cs_data, dict):
        return cs_data
    return {}


def is_ac_remote(remote: dict[str, Any]) -> bool:
    """Return True if a synced ir_remotes entry represents an Air Conditioner."""
    rtype = (remote.get("type") or "").strip().lower()
    if rtype in ("air conditioner", "ac"):
        return True
    cs = extract_codeset_dict(remote)
    return bool(cs.get("is_ac"))


def build_ac_codeset_ir_body(
    remote: dict[str, Any],
    *,
    power: str = "ON",
    temp: int = 24,
    mode: str = "COOL",
    fan: str = "AUTO",
) -> str:
    """Build local IR POST body for an AC remote (supports both Type 3 and Type 2 AC codesets)."""
    cs = extract_codeset_dict(remote)
    cs_type = cs.get("type")
    keys = cs.get("keys")

    if cs_type == 2 or (
        cs_type != 3
        and isinstance(keys, list)
        and keys
        and isinstance(keys[0], dict)
        and "code" in keys[0]
        and ("power_set" in keys[0] or "temp_set" in keys[0] or "mode_set" in keys[0])
    ):
        matched = match_ac_key_tuple(
            keys if isinstance(keys, list) else [],
            power=power,
            mode=mode,
            temp=temp,
            fan=fan,
        )
        if not matched:
            raise ValueError(f"No matching AC state tuple in codeset for {remote.get('name')}")
        raw_first_len = matched.get("first_seq_len")
        first_len = int(raw_first_len) if raw_first_len not in (None, "") else None
        sec_len = int(matched.get("sec_seq_len") or 0)
        total_len = matched.get("len")
        return build_raw_ir_body(
            matched["code"],
            first_seq_len=first_len,
            sec_seq_len=sec_len,
            total_len=int(total_len) if total_len not in (None, "") else None,
            freq=int(matched.get("freq") or cs.get("freq") or 38),
            rpt_cnt=int(matched.get("rpt_cnt") or cs.get("rpt_cnt") or 1),
        )

    proto = cs.get("protocol") or cs.get("proto_name") or remote.get("protocol")
    if proto is None:
        raise ValueError(f"Missing AC protocol in codeset for {remote.get('name')}")
    return build_ac_protocol_ir_body(
        proto,
        power=power,
        temp=temp,
        mode=mode,
        fan=fan,
    )


def _is_placeholder_button(btn_name: str, val: Any, cs_type: Any = None) -> bool:
    """Return True if a button entry only holds its own button name instead of an IR code."""
    norm_name = btn_name.strip().upper()
    if isinstance(val, dict):
        if "power_set" in val or "temp_set" in val or "mode_set" in val:
            return False
        if val.get("codes"):
            return False
        raw_code = val.get("code")
        if raw_code is None:
            return True
        if isinstance(raw_code, str):
            c = raw_code.strip()
            if not c:
                return True
            if c.upper() == norm_name:
                if _RAW_TIMING_RE.match(c):
                    return False
                if "first_seq_len" in val or "sec_seq_len" in val or cs_type == 2:
                    if not c.isdigit():
                        return True
                    seq_sum = int(val.get("first_seq_len") or 0) + int(
                        val.get("sec_seq_len") or 0
                    )
                    if seq_sum > 1:
                        return True
                if not c.isdigit() and not _HEX_RE.match(c):
                    return True
        return False

    if isinstance(val, str):
        c = val.strip()
        if not c:
            return True
        if c.upper() == norm_name:
            if _RAW_TIMING_RE.match(c):
                return False
            if cs_type == 2 and not c.isdigit():
                return True
            if not c.isdigit() and not _HEX_RE.match(c):
                return True
    return False


def get_remote_buttons(remote: dict[str, Any]) -> dict[str, Any]:
    """Collect all named button definitions from keys, decode_fail_keys, decoded_keys, and extra_keys."""
    buttons: dict[str, Any] = {}
    cs = extract_codeset_dict(remote)
    cs_type = cs.get("type")
    keys = cs.get("keys")

    if isinstance(keys, dict):
        buttons.update(keys)
    elif isinstance(keys, list):
        for item in keys:
            if not isinstance(item, dict):
                continue
            if "power_set" in item or "temp_set" in item or "mode_set" in item:
                if item.get("func"):
                    buttons.setdefault(str(item["func"]), item)
                continue
            if "name" in item and ("code" in item or "codes" in item):
                buttons[str(item["name"])] = item
            else:
                buttons.update(item)

    decode_fail = cs.get("decode_fail_keys")
    if isinstance(decode_fail, dict):
        for k, v in decode_fail.items():
            if not _is_placeholder_button(str(k), v, cs_type):
                buttons[str(k)] = v

    decoded = cs.get("decoded_keys")
    if isinstance(decoded, dict):
        for k, v in decoded.items():
            if not _is_placeholder_button(str(k), v, cs_type):
                buttons[str(k)] = v

    extra = remote.get("extra_keys")
    if isinstance(extra, dict):
        inner = extra.get("extra_keys") or extra.get("keys")
        if isinstance(inner, dict):
            buttons.update(inner)
        elif isinstance(inner, list):
            for item in inner:
                if isinstance(item, dict):
                    if "name" in item and ("code" in item or "codes" in item):
                        buttons[str(item["name"])] = item
                    else:
                        buttons.update(item)
        else:
            for k, v in extra.items():
                if k not in ("_id", "ir_appliance_id"):
                    buttons[k] = v
    elif isinstance(extra, list):
        for item in extra:
            if isinstance(item, dict):
                if "name" in item and ("code" in item or "codes" in item):
                    buttons[str(item["name"])] = item
                else:
                    buttons.update(item)

    return {
        k: v
        for k, v in buttons.items()
        if not _is_placeholder_button(str(k), v, cs_type)
    }


def _normalize_btn_key(name: str) -> str:
    return re.sub(r"[\s_-]+", " ", name.strip().upper())


def build_remote_button_ir_body(
    remote: dict[str, Any],
    button_name: str,
    *,
    mask_tracker: MaskToggleTracker | None = None,
) -> str | None:
    """Build local IR POST body for a named button on a paired remote."""
    buttons = get_remote_buttons(remote)
    cs = extract_codeset_dict(remote)

    target_val: Any = None
    if button_name in buttons:
        target_val = buttons[button_name]
    else:
        norm_target = _normalize_btn_key(button_name)
        for k, v in buttons.items():
            if _normalize_btn_key(k) == norm_target:
                target_val = v
                break

    if target_val is None:
        if is_ac_remote(remote):
            norm_btn = _normalize_btn_key(button_name)
            if norm_btn in ("POWER ON", "ON", "POWER"):
                return build_ac_codeset_ir_body(remote, power="ON")
            if norm_btn in ("POWER OFF", "OFF"):
                return build_ac_codeset_ir_body(remote, power="OFF")
        return None

    remote_key = str(remote.get("id") or remote.get("_id") or remote.get("name") or "default")
    cs_type = cs.get("type", 1)

    if isinstance(target_val, dict):
        if "power_set" in target_val or "temp_set" in target_val:
            return build_ac_codeset_ir_body(
                remote,
                power=str(target_val.get("power_set") or "ON"),
                temp=int(target_val.get("temp_set") or 24),
                mode=str(target_val.get("mode_set") or "COOL"),
                fan=str(target_val.get("fan_set") or "AUTO"),
            )
        if "first_seq_len" in target_val or "sec_seq_len" in target_val or cs_type == 2:
            raw_f_len = target_val.get("first_seq_len")
            f_len = int(raw_f_len) if raw_f_len not in (None, "") else None
            s_len = int(target_val.get("sec_seq_len") or 0)
            t_len = target_val.get("len")
            return build_raw_ir_body(
                target_val["code"],
                first_seq_len=f_len,
                sec_seq_len=s_len,
                total_len=int(t_len) if t_len not in (None, "") else None,
                freq=int(target_val.get("freq") or cs.get("freq") or 38),
                rpt_cnt=int(target_val.get("rpt_cnt") or cs.get("rpt_cnt") or 1),
            )
        proto = (
            target_val.get("protocol")
            or target_val.get("proto")
            or cs.get("protocol")
            or cs.get("proto_name")
        )
        codes = target_val.get("codes") or target_val.get("code")
        bit_len = (
            target_val.get("length")
            or target_val.get("len")
            or cs.get("len")
            or cs.get("bit_toggle")
        )
        rpt = target_val.get("repeat") or target_val.get("rpt_cnt") or cs.get("rpt_cnt") or 1
        mask = target_val.get("mask") or cs.get("mask")
        return build_protocol_ir_body(
            proto,
            codes,
            length=int(bit_len) if bit_len else None,
            repeat=int(rpt),
            mask=mask,
            toggle_key=remote_key,
            mask_tracker=mask_tracker,
        )

    if cs_type == 2:
        return build_raw_ir_body(
            str(target_val),
            freq=int(cs.get("freq") or 38),
            rpt_cnt=int(cs.get("rpt_cnt") or 1),
        )

    proto = cs.get("protocol") or cs.get("proto_name")
    if proto is None:
        raise ValueError(f"Missing protocol in codeset for {remote.get('name')}")
    bit_len = cs.get("len") or cs.get("bit_toggle")
    return build_protocol_ir_body(
        proto,
        str(target_val),
        length=int(bit_len) if bit_len else None,
        repeat=int(cs.get("rpt_cnt") or 1),
        mask=cs.get("mask"),
        toggle_key=remote_key,
        mask_tracker=mask_tracker,
    )


def _match_remote_by_name(remotes: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    norm_q = _normalize_btn_key(query)
    exact = [
        r
        for r in remotes
        if _normalize_btn_key(str(r.get("name") or "")) == norm_q
        or str(r.get("id") or "").lower() == query.strip().lower()
    ]
    if exact:
        return exact
    return [r for r in remotes if norm_q in _normalize_btn_key(str(r.get("name") or ""))]


def parse_ir_command(
    command: str,
    *,
    paired_remotes: list[dict[str, Any]] | None = None,
    target_device: str | None = None,
    mask_tracker: MaskToggleTracker | None = None,
) -> str:
    """Parse any supported IR command specification into a KIOT /custom/ir POST body."""
    cmd = str(command).strip()
    if not cmd:
        raise ValueError("IR command cannot be empty")

    # 1. Pre-encoded KIOT body
    if cmd.startswith(("type=protocol&irdata=", "type=ircustom&")):
        return cmd

    remotes = paired_remotes or []

    # 2. JSON object payload
    if cmd.startswith("{"):
        payload = json.loads(cmd)
        if not isinstance(payload, dict):
            raise ValueError("JSON IR command must be an object")
        if "raw" in payload or payload.get("type") in (2, "ircustom"):
            raw_code = payload.get("raw") or payload.get("code")
            if not raw_code:
                raise ValueError("JSON raw IR command requires 'raw' or 'code'")
            raw_f_len = payload.get("first_seq_len")
            raw_t_len = (
                payload.get("total_len")
                if payload.get("total_len") is not None
                else payload.get("len")
            )
            return build_raw_ir_body(
                raw_code,
                first_seq_len=int(raw_f_len) if raw_f_len not in (None, "") else None,
                sec_seq_len=int(payload.get("sec_seq_len") or 0),
                total_len=int(raw_t_len) if raw_t_len not in (None, "") else None,
                freq=int(payload.get("freq") or 38),
                rpt_cnt=int(payload.get("repeat") or payload.get("rpt_cnt") or 1),
            )
        if payload.get("pAc") or payload.get("ac") or ("p" in payload and "t" in payload):
            proto = payload.get("proto") or payload.get("protocol")
            return build_ac_protocol_ir_body(
                proto,
                power=payload.get("power") or payload.get("p") or "ON",
                temp=int(payload.get("temp") or payload.get("t") or 24),
                mode=str(payload.get("mode") or payload.get("m") or "COOL"),
                fan=str(payload.get("fan") or payload.get("f") or "AUTO"),
            )
        proto = payload.get("proto") or payload.get("protocol")
        codes = payload.get("codes") or payload.get("code")
        if proto is None or codes is None:
            raise ValueError("JSON protocol IR command requires 'proto' and 'code'/'codes'")
        return build_protocol_ir_body(
            proto,
            codes,
            length=payload.get("length") or payload.get("len"),
            repeat=int(payload.get("repeat") or payload.get("rpt_cnt") or 1),
            mask=payload.get("mask"),
            toggle=payload.get("toggle"),
            toggle_key=payload.get("toggle_key"),
            mask_tracker=mask_tracker,
        )

    # 3. If target_device (ATTR_DEVICE) is explicitly passed, check paired remote first
    if target_device and remotes:
        matched_rems = _match_remote_by_name(remotes, target_device)
        for rem in matched_rems:
            body = build_remote_button_ir_body(rem, cmd, mask_tracker=mask_tracker)
            if body:
                return body

    # 4. Raw timing string: "raw:38:9000,4500,..." or "raw:9000,4500,..."
    if cmd.lower().startswith("raw:"):
        rest = cmd[4:].strip()
        parts = rest.split(":")
        if len(parts) == 1:
            return build_raw_ir_body(parts[0], freq=38, rpt_cnt=1)
        if len(parts) == 2 and "," not in parts[0]:
            return build_raw_ir_body(parts[1], freq=int(parts[0]), rpt_cnt=1)
        if len(parts) == 3 and "," not in parts[0] and "," not in parts[1]:
            return build_raw_ir_body(
                parts[2], freq=int(parts[0]), rpt_cnt=int(parts[1])
            )
        if len(parts) == 6:
            return build_raw_ir_body(
                parts[5],
                rpt_cnt=int(parts[0]),
                total_len=int(parts[1]),
                first_seq_len=int(parts[2]),
                sec_seq_len=int(parts[3]),
                freq=int(parts[4]),
            )
        raise ValueError(f"Invalid raw IR format: {command!r}")

    # 5. AC protocol string: "AC:COOLIX:ON:24:COOL:AUTO" or "AC:COOLIX:OFF"
    if cmd.upper().startswith("AC:"):
        parts = [p.strip() for p in cmd.split(":")]
        if len(parts) < 3:
            raise ValueError(f"Invalid AC IR command format: {command!r}")
        proto_or_remote = parts[1]
        power = parts[2].upper()
        temp = int(parts[3]) if len(parts) >= 4 and parts[3] else 24
        mode = parts[4].upper() if len(parts) >= 5 and parts[4] else "COOL"
        fan = parts[5].upper() if len(parts) >= 6 and parts[5] else "AUTO"
        if remotes:
            ac_rems = [
                r for r in _match_remote_by_name(remotes, proto_or_remote) if is_ac_remote(r)
            ]
            if ac_rems:
                return build_ac_codeset_ir_body(
                    ac_rems[0], power=power, temp=temp, mode=mode, fan=fan
                )
        return build_ac_protocol_ir_body(
            proto_or_remote, power=power, temp=temp, mode=mode, fan=fan
        )

    # 6. Colon-delimited "<remote_name>:<button>" or "<PROTO>:<HEX_CODE>[:<LEN>[:<REPEAT>[:<MASK>]]]"
    if ":" in cmd:
        prefix, remainder = cmd.split(":", 1)
        if remotes:
            matched_rems = _match_remote_by_name(remotes, prefix)
            for rem in matched_rems:
                body = build_remote_button_ir_body(
                    rem, remainder.strip(), mask_tracker=mask_tracker
                )
                if body:
                    return body

        parts = [p.strip() for p in cmd.split(":")]
        if len(parts) >= 2:
            try:
                proto_id = get_protocol(parts[0])
            except ValueError:
                proto_id = None
            if proto_id is not None:
                code_part = parts[1]
                bit_len = int(parts[2]) if len(parts) >= 3 and parts[2] else None
                repeat = int(parts[3]) if len(parts) >= 4 and parts[3] else 1
                mask = parts[4] if len(parts) >= 5 and parts[4] else None
                return build_protocol_ir_body(
                    proto_id,
                    code_part,
                    length=bit_len,
                    repeat=repeat,
                    mask=mask,
                    mask_tracker=mask_tracker,
                )

    # 7. Named button across paired remotes
    for rem in remotes:
        body = build_remote_button_ir_body(rem, cmd, mask_tracker=mask_tracker)
        if body:
            return body

    raise ValueError(f"Unrecognized IR command or unknown button: {command!r}")


def parse_cloud_ips(payload: Any) -> dict[str, str]:
    """Normalize the response from /userdevices/get_ips into a lookup dict."""
    result: dict[str, str] = {}

    def _record(key: Any, ip_val: Any) -> None:
        if not key or not isinstance(ip_val, str):
            return
        ip_clean = ip_val.strip()
        if not _IPV4_RE.match(ip_clean):
            return
        k_str = str(key).strip().lower()
        result[k_str] = ip_clean
        result[k_str.replace(":", "")] = ip_clean
        if k_str.endswith(".local"):
            result[k_str[:-6]] = ip_clean
        m = _MAC_SUFFIX_RE.search(k_str.replace(":", ""))
        if m:
            result[m.group(1)] = ip_clean

    if isinstance(payload, dict):
        for k, v in payload.items():
            if isinstance(v, str):
                _record(k, v)
            elif isinstance(v, dict):
                ip_v = v.get("ip") or v.get("local_ip") or v.get("device_ip")
                _record(k, ip_v)
                _record(v.get("kd_id"), ip_v)
                _record(v.get("mac"), ip_v)
                _record(v.get("wifi_local_name"), ip_v)
            elif isinstance(v, list):
                for item in v:
                    if isinstance(item, dict):
                        ip_v = item.get("ip") or item.get("local_ip") or item.get("device_ip")
                        _record(item.get("kd_id"), ip_v)
                        _record(item.get("mac"), ip_v)
                        _record(item.get("wifi_local_name"), ip_v)
    elif isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict):
                ip_v = item.get("ip") or item.get("local_ip") or item.get("device_ip")
                _record(item.get("kd_id"), ip_v)
                _record(item.get("mac"), ip_v)
                _record(item.get("wifi_local_name"), ip_v)

    return result
