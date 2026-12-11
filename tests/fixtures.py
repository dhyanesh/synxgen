"""Synthetic 10-device test fixture (zero real secrets, zero gitignored file dependencies)."""

from __future__ import annotations

from typing import Any


def _build_denon_remote() -> dict[str, Any]:
    """Build synthetic Denon Speaker Type 2 IR remote (564 decoded_keys + 9 decode_fail_keys = 573)."""
    priority_buttons = [
        ("POWER ON", "0x2278"),
        ("POWER OFF", "0x2178"),
        ("VOLUME UP", "0x223c"),
        ("VOLUME DOWN", "0x213c"),
        ("MUTE", "0x203c"),
        ("UP", "0x1b14"),
        ("DOWN", "0x1894"),
        ("LEFT", "0x1bf8"),
        ("RIGHT", "0x22ec"),
        ("ENTER", "0x201c"),
        ("INPUT DVD", "0x231c"),
        ("INPUT HDMI 1", "0x2301"),
        ("INPUT HDMI 2", "0x2302"),
        ("INPUT HDMI 3", "0x2303"),
        ("INPUT NET USB", "0x2304"),
    ]
    pulse_64 = ",".join(["262", "788", "262", "1840"] * 16)
    decoded_keys: dict[str, dict[str, Any]] = {}
    for btn_name, dec_hex in priority_buttons:
        decoded_keys[btn_name] = {
            "code": pulse_64,
            "sec_seq_len": 64,
            "first_seq_len": 0,
            "decoded_code": dec_hex,
        }
    for idx in range(len(decoded_keys), 564):
        btn_name = f"SYNTHETIC_AVR_CMD_{idx:03d}"
        decoded_keys[btn_name] = {
            "code": pulse_64,
            "sec_seq_len": 64,
            "first_seq_len": 0,
            "decoded_code": f"0x{0x3000 + idx:04x}",
        }

    pulse_98 = ",".join(["3361", "416"] + ["416", "1276"] * 48)
    fail_names = [
        "XM MEMORY",
        "DYNAMIC VOLUME MIDNIGHT",
        "DYNAMIC VOLUME EVE",
        "DYNAMIC EQ 0 GB",
        "DYNAMIC EQ 15 DB",
        "AUDYSSEY DYNAMIC EQ 0DB",
        "AUDYSSEY DYNAMIC EQ 15DB",
        "AUDYSSEY DYNAMIC VOLUME MID",
        "AUDYSSEY DYNAMIC VOLUME EVE",
    ]
    decode_fail_keys: dict[str, dict[str, Any]] = {
        name: {
            "code": pulse_98,
            "sec_seq_len": 98,
            "first_seq_len": 0,
        }
        for name in fail_names
    }

    placeholder_keys: dict[str, dict[str, Any]] = {
        name: {"code": name, "sec_seq_len": 64, "first_seq_len": 0}
        for name in (*decoded_keys.keys(), *decode_fail_keys.keys())
    }

    return {
        "id": "rem_denon_01",
        "name": "Denon Speaker",
        "type": "AV Receiver",
        "brand": "DENON",
        "room_id": "room_hall",
        "remote_codeset": "cs_denon_01",
        "codeset": {
            "type": 2,
            "is_ac": False,
            "freq": 39,
            "rpt_cnt": 1,
            "keys": [placeholder_keys],
            "decoded_keys": decoded_keys,
            "decode_fail_keys": decode_fail_keys,
        },
        "extra_keys": [],
    }


def _build_mitsubishi_ac_remote() -> dict[str, Any]:
    """Build synthetic Mitsubishi AC Type 3 IR remote (protocol 135 / PROTO_MITSUBISHI136)."""
    return {
        "id": "rem_ac_01",
        "name": "Ac",
        "type": "Air Conditioner",
        "brand": "MITSUBISHI",
        "room_id": "room_hall",
        "remote_codeset": "cs_ac_135",
        "codeset": {
            "type": 3,
            "is_ac": True,
            "protocol": 135,
            "proto_name": "PROTO_MITSUBISHI136",
            "constraints": {
                "min_temp": 17,
                "max_temp": 30,
                "modes": ["COOL", "AUTO", "HEAT", "DRY", "FAN"],
                "fan_speeds": ["LOW", "MID", "HI"],
            },
            "keys": [],
        },
        "extra_keys": [],
    }


def _build_epson_projector_remote() -> dict[str, Any]:
    """Build synthetic Epson Projector Type 2 IR remote (24 decoded_keys, rpt_cnt=2, freq=39)."""
    proj_button_names = [
        "POWER ON",
        "POWER OFF",
        "VOLUME UP",
        "VOLUME DOWN",
        "MUTE",
        "INPUT",
        "HDMI1",
        "HDMI2",
        "UP",
        "DOWN",
        "LEFT",
        "RIGHT",
        "ENTER",
        "MENU",
        "PLAY",
        "PAUSE",
        "STOP",
        "REV",
        "FWD",
        "ASPECT",
        "PIP",
        "PC",
        "AUTO",
        "ESC",
    ]
    pulse_68 = ",".join(["9019", "4496"] + ["552", "1682"] * 33)
    placeholder_keys = {
        btn: {"code": btn, "sec_seq_len": 68, "first_seq_len": 0}
        for btn in proj_button_names
    }
    decoded_keys = {
        btn: {
            "code": pulse_68,
            "sec_seq_len": 68,
            "first_seq_len": 0,
            "decoded_code": f"0xc1aa{idx:04x}",
        }
        for idx, btn in enumerate(proj_button_names)
    }
    return {
        "id": "rem_projector_01",
        "name": "Projector",
        "type": "Projector",
        "brand": "EPSON",
        "room_id": "room_hall",
        "remote_codeset": "cs_projector_01",
        "codeset": {
            "type": 2,
            "is_ac": False,
            "freq": 39,
            "rpt_cnt": 2,
            "keys": [placeholder_keys],
            "decoded_keys": decoded_keys,
            "decode_fail_keys": {},
        },
        "extra_keys": [],
    }


def build_synthetic_ten_device_inventory() -> list[dict[str, Any]]:
    """Return a fresh 10-device synthetic inventory (9 switchboards + 1 Hall IR_BLASTER)."""
    return [
        {
            "room": "Master Bedroom",
            "room_id": "room_master_bedroom",
            "name": "Ceiling lights and fan",
            "device_type": "SW_2_PLUS_1",
            "kd_id": "02aa00000001",
            "mac": "02aa00000001",
            "local_ip": "192.0.2.101",
            "wifi_local_name": "sw_2_plus_1_02aa00000001.local",
            "apikey": "test_apikey_0001",
            "apiSecret": "test_secret_0001",
            "switches": [
                {
                    "id": "sw_mb_01",
                    "name": "Bedroom main",
                    "type": "toggle",
                    "switch_no": 1,
                    "dimmable": True,
                },
                {
                    "id": "sw_mb_02",
                    "name": "Unused",
                    "type": "toggle",
                    "switch_no": 2,
                    "dimmable": True,
                },
                {
                    "id": "sw_mb_03",
                    "name": "Bedroom fan",
                    "type": "regulator",
                    "switch_no": 3,
                    "dimmable": True,
                },
            ],
        },
        {
            "room": "Master Bedroom",
            "room_id": "room_master_bedroom",
            "name": "Design Light",
            "device_type": "SW_1_NODE",
            "kd_id": "02aa00000002",
            "mac": "02aa00000002",
            "local_ip": "192.0.2.102",
            "wifi_local_name": "sw_1_node_02aa00000002.local",
            "apikey": "test_apikey_0002",
            "apiSecret": "test_secret_0002",
            "switches": [
                {
                    "id": "sw_mb_04",
                    "name": "Diamond",
                    "type": "toggle",
                    "switch_no": 1,
                    "dimmable": True,
                }
            ],
        },
        {
            "room": "Master Bedroom",
            "room_id": "room_master_bedroom",
            "name": "Led",
            "device_type": "SW_2_NODE",
            "kd_id": "02aa00000003",
            "mac": "02aa00000003",
            "local_ip": "192.0.2.103",
            "wifi_local_name": "light_cct_02aa00000003.local",
            "apikey": "test_apikey_0003",
            "apiSecret": "test_secret_0003",
            "switches": [
                {
                    "id": "sw_mb_05",
                    "name": "LED",
                    "type": "toggle",
                    "switch_no": 1,
                    "dimmable": True,
                },
                {
                    "id": "sw_mb_06",
                    "name": "Disco",
                    "type": "toggle",
                    "switch_no": 2,
                    "dimmable": True,
                },
            ],
        },
        {
            "room": "Office",
            "room_id": "room_office",
            "name": "Spot Light",
            "device_type": "SW_1_PLUS_1",
            "kd_id": "02aa00000004",
            "mac": "02aa00000004",
            "local_ip": "192.0.2.104",
            "wifi_local_name": "sw_1_plus_1_02aa00000004.local",
            "apikey": "test_apikey_0004",
            "apiSecret": "test_secret_0004",
            "switches": [
                {
                    "id": "sw_of_01",
                    "name": "Reading ",
                    "type": "toggle",
                    "switch_no": 1,
                    "dimmable": True,
                },
                {
                    "id": "sw_of_02",
                    "name": "Office fan",
                    "type": "regulator",
                    "switch_no": 2,
                    "dimmable": True,
                },
            ],
        },
        {
            "room": "Hall",
            "room_id": "room_hall",
            "name": "Ceiling Light",
            "device_type": "SW_2_NODE",
            "kd_id": "02aa00000005",
            "mac": "02aa00000005",
            "local_ip": "192.0.2.105",
            "wifi_local_name": "sw_2_node_02aa00000005.local",
            "apikey": "test_apikey_0005",
            "apiSecret": "test_secret_0005",
            "switches": [
                {
                    "id": "sw_ha_01",
                    "name": "Hall main",
                    "type": "toggle",
                    "switch_no": 1,
                    "dimmable": True,
                },
                {
                    "id": "sw_ha_02",
                    "name": "Unused",
                    "type": "toggle",
                    "switch_no": 2,
                    "dimmable": True,
                },
            ],
        },
        {
            "room": "Hall",
            "room_id": "room_hall",
            "name": "Design Light",
            "device_type": "SW_1_NODE",
            "kd_id": "02aa00000006",
            "mac": "02aa00000006",
            "local_ip": "192.0.2.106",
            "wifi_local_name": "sw_1_node_02aa00000006.local",
            "apikey": "test_apikey_0006",
            "apiSecret": "test_secret_0006",
            "switches": [
                {
                    "id": "sw_ha_03",
                    "name": "Design light",
                    "type": "toggle",
                    "switch_no": 1,
                    "dimmable": True,
                }
            ],
        },
        {
            "room": "Hall",
            "room_id": "room_hall",
            "name": "TV Light",
            "device_type": "SW_1_NODE",
            "kd_id": "02aa00000007",
            "mac": "02aa00000007",
            "local_ip": "192.0.2.107",
            "wifi_local_name": "sw_1_node_02aa00000007.local",
            "apikey": "test_apikey_0007",
            "apiSecret": "test_secret_0007",
            "switches": [
                {
                    "id": "sw_ha_04",
                    "name": "Backlight",
                    "type": "toggle",
                    "switch_no": 1,
                    "dimmable": True,
                }
            ],
        },
        {
            "room": "Hall",
            "room_id": "room_hall",
            "name": "IR blaster",
            "device_type": "IR_BLASTER",
            "kd_id": "02aa00000008",
            "mac": "02aa00000008",
            "local_ip": "192.0.2.108",
            "wifi_local_name": "ir_blaster_02aa00000008.local",
            "apikey": "test_apikey_0008",
            "apiSecret": "test_secret_0008",
            "switches": [],
            "ir_remotes": [
                _build_denon_remote(),
                _build_mitsubishi_ac_remote(),
                _build_epson_projector_remote(),
            ],
        },
        {
            "room": "Kids Room",
            "room_id": "room_kids",
            "name": "Light and Fan",
            "device_type": "SW_1_PLUS_1",
            "kd_id": "02aa00000009",
            "mac": "02aa00000009",
            "local_ip": "192.0.2.109",
            "wifi_local_name": "sw_1_plus_1_02aa00000009.local",
            "apikey": "test_apikey_0009",
            "apiSecret": "test_secret_0009",
            "switches": [
                {
                    "id": "sw_kr_01",
                    "name": "Castle",
                    "type": "toggle",
                    "switch_no": 1,
                    "dimmable": True,
                },
                {
                    "id": "sw_kr_02",
                    "name": "Kids fan",
                    "type": "regulator",
                    "switch_no": 2,
                    "dimmable": True,
                },
            ],
        },
        {
            "room": "Kids Room",
            "room_id": "room_kids",
            "name": "Ceiling light",
            "device_type": "SW_1_NODE",
            "kd_id": "02aa0000000a",
            "mac": "02aa0000000a",
            "local_ip": "192.0.2.110",
            "wifi_local_name": "sw_1_node_02aa0000000a.local",
            "apikey": "test_apikey_0010",
            "apiSecret": "test_secret_0010",
            "switches": [
                {
                    "id": "sw_kr_03",
                    "name": "Kids main",
                    "type": "toggle",
                    "switch_no": 1,
                    "dimmable": True,
                }
            ],
        },
    ]
