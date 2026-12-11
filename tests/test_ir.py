"""Unit tests for custom_components.synxgen.ir (zero HA dependency)."""

from __future__ import annotations

import os
import sys
import unittest

WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if WORKSPACE not in sys.path:
    sys.path.insert(0, WORKSPACE)

from custom_components.synxgen.ir import (
    KIOT_PROTOCOLS,
    MaskToggleTracker,
    build_ac_codeset_ir_body,
    build_ac_protocol_ir_body,
    build_protocol_ir_body,
    build_raw_ir_body,
    build_remote_button_ir_body,
    get_protocol,
    get_remote_buttons,
    get_type_two_string,
    parse_cloud_ips,
    parse_ir_command,
    xor_hex_code,
)
from tests.fixtures import build_synthetic_ten_device_inventory


class TestKiotIrProtocol(unittest.TestCase):
    """Verify KIOT firmware IR encoding matches main.34d89fef3c2b96f2.js."""

    def test_protocol_lookup_table_complete(self) -> None:
        self.assertEqual(get_protocol("NEC"), 2)
        self.assertEqual(get_protocol("RC5"), 3)
        self.assertEqual(get_protocol("RC6"), 4)
        self.assertEqual(get_protocol("RCMM"), 5)
        self.assertEqual(get_protocol("XMP1"), 6)
        self.assertEqual(get_protocol("NEC_SHORT"), 8)
        self.assertEqual(get_protocol("SONY"), 9)
        self.assertEqual(get_protocol("PANASONIC"), 10)
        self.assertEqual(get_protocol("JVC"), 11)
        self.assertEqual(get_protocol("RCA"), 15)
        self.assertEqual(get_protocol("DENON"), 16)
        self.assertEqual(get_protocol("COOLIX"), 101)
        self.assertEqual(get_protocol("LG"), 107)
        self.assertEqual(get_protocol("WHYNTER"), 113)
        self.assertEqual(get_protocol("SAMSUNG"), 114)
        self.assertEqual(get_protocol("SHERWOOD"), 115)
        self.assertEqual(get_protocol("SANYOLC7461"), 117)
        self.assertEqual(get_protocol("EPSON (Repeat)"), 172)
        self.assertEqual(get_protocol("YORK"), 226)
        # Case-insensitive & numeric IDs
        self.assertEqual(get_protocol("nec"), 2)
        self.assertEqual(get_protocol("114"), 114)
        self.assertEqual(get_protocol(101), 101)
        self.assertGreaterEqual(len(KIOT_PROTOCOLS), 120)

    def test_type_1_protocol_ir_exact_format(self) -> None:
        body = build_protocol_ir_body("NEC", "0x20DF10EF", length=32, repeat=1)
        self.assertEqual(
            body,
            'type=protocol&irdata={"codes":["0x20DF10EF"],"proto":2,"length":32,"repeat":1}',
        )

    def test_rc5_xor_mask_toggle_alternation(self) -> None:
        self.assertEqual(xor_hex_code("0x100C", "0x800"), "0x180c")
        tracker = MaskToggleTracker()
        first = build_protocol_ir_body(
            "RC5",
            "0x100C",
            length=12,
            mask="0x800",
            toggle_key="tv1",
            mask_tracker=tracker,
        )
        second = build_protocol_ir_body(
            "RC5",
            "0x100C",
            length=12,
            mask="0x800",
            toggle_key="tv1",
            mask_tracker=tracker,
        )
        third = build_protocol_ir_body(
            "RC5",
            "0x100C",
            length=12,
            mask="0x800",
            toggle_key="tv1",
            mask_tracker=tracker,
        )
        self.assertEqual(
            first,
            'type=protocol&irdata={"codes":["0x100C"],"proto":3,"length":12,"repeat":1}',
        )
        self.assertEqual(
            second,
            'type=protocol&irdata={"codes":["0x180c"],"proto":3,"length":12,"repeat":1}',
        )
        self.assertEqual(first, third)

    def test_type_2_raw_timing_ir_exact_format(self) -> None:
        code = "9000,4500,560,560,560,1690"
        raw_str, total_len = get_type_two_string(
            code, first_seq_len=6, sec_seq_len=0, total_len=6, freq=38, rpt_cnt=1
        )
        self.assertEqual(total_len, 6)
        self.assertEqual(raw_str, "01:0006:006:000:38:9000,4500,560,560,560,1690")

        body = build_raw_ir_body(
            code, first_seq_len=6, sec_seq_len=0, total_len=6, freq=38, rpt_cnt=1
        )
        self.assertEqual(
            body,
            "type=ircustom&rawlen=6&rawStr=01:0006:006:000:38:9000,4500,560,560,560,1690&raw=anything",
        )

    def test_type_3_ac_protocol_ir_exact_format(self) -> None:
        body = build_ac_protocol_ir_body(
            "COOLIX", power="ON", temp=24, mode="COOL", fan="AUTO"
        )
        self.assertEqual(
            body,
            'type=protocol&irdata={"proto":101,"t":24,"f":"AUTO","p":"ON","m":"COOL","pAc":1,"codes":["x"]}',
        )

    def test_type_2_ac_codeset_tuple_matching(self) -> None:
        ac_remote = {
            "id": "ac_type2",
            "name": "Bedroom AC",
            "type": "Air Conditioner",
            "codeset": {
                "type": 2,
                "freq": 38,
                "rpt_cnt": 1,
                "keys": [
                    {
                        "power_set": "OFF",
                        "mode_set": "COOL",
                        "temp_set": "24",
                        "fan_set": "AUTO",
                        "first_seq_len": 4,
                        "sec_seq_len": 0,
                        "code": "3000,1500,500,500",
                    },
                    {
                        "power_set": "ON",
                        "mode_set": "COOL",
                        "temp_set": "22",
                        "fan_set": "LOW",
                        "first_seq_len": 4,
                        "sec_seq_len": 2,
                        "code": "3000,1500,500,1500,500,500",
                    },
                    {
                        "power_set": "ON",
                        "mode_set": "COOL",
                        "temp_set": "25",
                        "fan_set": "HIGH",
                        "first_seq_len": 4,
                        "sec_seq_len": 0,
                        "code": "3000,1500,1500,1500",
                    },
                ],
            },
        }
        # Closest match to ON, COOL, 23C, LOW -> 22C LOW (total_len = 4 + 2 = 6)
        body_on = build_ac_codeset_ir_body(
            ac_remote, power="ON", temp=23, mode="COOL", fan="LOW"
        )
        self.assertEqual(
            body_on,
            "type=ircustom&rawlen=6&rawStr=01:0006:004:002:38:3000,1500,500,1500,500,500&raw=anything",
        )
        body_off = build_ac_codeset_ir_body(
            ac_remote, power="OFF", temp=24, mode="COOL", fan="AUTO"
        )
        self.assertEqual(
            body_off,
            "type=ircustom&rawlen=4&rawStr=01:0004:004:000:38:3000,1500,500,500&raw=anything",
        )

    def test_parse_ir_command_variants_and_paired_remotes(self) -> None:
        paired = [
            {
                "id": "tv_1",
                "name": "Hall TV",
                "type": "TV",
                "codeset": {
                    "type": 1,
                    "protocol": "NEC",
                    "len": 32,
                    "rpt_cnt": 1,
                    "keys": [{"POWER": "0x20DF10EF", "VOL UP": "0x20DF40BF"}],
                },
                "extra_keys": {"HDMI 1": "0x20DF738C"},
            }
        ]
        # Protocol strings
        self.assertEqual(
            parse_ir_command("NEC:0x20DF10EF"),
            'type=protocol&irdata={"codes":["0x20DF10EF"],"proto":2,"length":32,"repeat":1}',
        )
        self.assertEqual(
            parse_ir_command("SAMSUNG:0xE0E040BF:32:1"),
            'type=protocol&irdata={"codes":["0xE0E040BF"],"proto":114,"length":32,"repeat":1}',
        )
        # Raw strings
        self.assertEqual(
            parse_ir_command("raw:38:9000,4500,560,560"),
            "type=ircustom&rawlen=4&rawStr=01:0004:004:000:38:9000,4500,560,560&raw=anything",
        )
        self.assertEqual(
            parse_ir_command("raw:9000,4500,560,560"),
            "type=ircustom&rawlen=4&rawStr=01:0004:004:000:38:9000,4500,560,560&raw=anything",
        )
        # AC strings
        self.assertEqual(
            parse_ir_command("AC:COOLIX:ON:24:COOL:AUTO"),
            'type=protocol&irdata={"proto":101,"t":24,"f":"AUTO","p":"ON","m":"COOL","pAc":1,"codes":["x"]}',
        )
        self.assertEqual(
            parse_ir_command("AC:COOLIX:OFF"),
            'type=protocol&irdata={"proto":101,"t":24,"f":"AUTO","p":"OFF","m":"COOL","pAc":1,"codes":["x"]}',
        )
        # JSON strings
        self.assertEqual(
            parse_ir_command('{"proto":"NEC","code":"0x20DF10EF","length":32}'),
            'type=protocol&irdata={"codes":["0x20DF10EF"],"proto":2,"length":32,"repeat":1}',
        )
        self.assertEqual(
            parse_ir_command('{"raw":"9000,4500,560,560","freq":38}'),
            "type=ircustom&rawlen=4&rawStr=01:0004:004:000:38:9000,4500,560,560&raw=anything",
        )
        # Paired remote buttons (keys + extra_keys)
        self.assertEqual(
            parse_ir_command("Hall TV:VOL UP", paired_remotes=paired),
            'type=protocol&irdata={"codes":["0x20DF40BF"],"proto":2,"length":32,"repeat":1}',
        )
        self.assertEqual(
            parse_ir_command("HDMI 1", paired_remotes=paired, target_device="Hall TV"),
            'type=protocol&irdata={"codes":["0x20DF738C"],"proto":2,"length":32,"repeat":1}',
        )
        self.assertEqual(
            build_remote_button_ir_body(paired[0], "POWER"),
            'type=protocol&irdata={"codes":["0x20DF10EF"],"proto":2,"length":32,"repeat":1}',
        )

    def test_parse_cloud_ips(self) -> None:
        ips = parse_cloud_ips(
            {
                "ir_blaster_02aa00000008.local": "192.0.2.240",
                "other": {"kd_id": "aabbccddeeff", "ip": "192.0.2.241"},
            }
        )
        self.assertEqual(ips.get("02aa00000008"), "192.0.2.240")
        self.assertEqual(ips.get("ir_blaster_02aa00000008.local"), "192.0.2.240")
        self.assertEqual(ips.get("aabbccddeeff"), "192.0.2.241")

    def test_type_2_decoded_keys_overlay_placeholder_filtering_and_zero_first_seq_len(
        self,
    ) -> None:
        remote = {
            "id": "rem_t2",
            "name": "Test Projector",
            "type": "Projector",
            "codeset": {
                "type": 2,
                "freq": 39,
                "rpt_cnt": 2,
                "keys": [
                    {
                        "POWER ON": {
                            "code": "POWER ON",
                            "sec_seq_len": 6,
                            "first_seq_len": 0,
                        },
                        "SPECIAL": {
                            "code": "SPECIAL",
                            "sec_seq_len": 4,
                            "first_seq_len": 0,
                        },
                        "UNMAPPED PLACEHOLDER": {
                            "code": "UNMAPPED PLACEHOLDER",
                            "sec_seq_len": 6,
                            "first_seq_len": 0,
                        },
                    }
                ],
                "decode_fail_keys": {
                    "SPECIAL": {
                        "code": "3000,1500,500,500",
                        "sec_seq_len": 4,
                        "first_seq_len": 0,
                    }
                },
                "decoded_keys": {
                    "POWER ON": {
                        "code": "9019,4496,552,1682,552,41127",
                        "sec_seq_len": 6,
                        "first_seq_len": 0,
                        "decoded_code": "0xc1aa09f6",
                    }
                },
            },
        }
        buttons = get_remote_buttons(remote)
        self.assertIn("POWER ON", buttons)
        self.assertIn("SPECIAL", buttons)
        self.assertNotIn("UNMAPPED PLACEHOLDER", buttons)
        self.assertIsNone(build_remote_button_ir_body(remote, "UNMAPPED PLACEHOLDER"))

        power_body = build_remote_button_ir_body(remote, "POWER ON")
        self.assertEqual(
            power_body,
            "type=ircustom&rawlen=6&rawStr=02:0006:000:006:39:9019,4496,552,1682,552,41127&raw=anything",
        )
        special_body = build_remote_button_ir_body(remote, "SPECIAL")
        self.assertEqual(
            special_body,
            "type=ircustom&rawlen=4&rawStr=02:0004:000:004:39:3000,1500,500,500&raw=anything",
        )

        # Also verify sec_seq_len > 0 when first_seq_len is omitted/0 in AC Type 2 codeset
        ac_zero_first = {
            "id": "ac_t2_zero",
            "name": "Zero First AC",
            "type": "Air Conditioner",
            "codeset": {
                "type": 2,
                "freq": 38,
                "rpt_cnt": 1,
                "keys": [
                    {
                        "power_set": "ON",
                        "mode_set": "COOL",
                        "temp_set": "24",
                        "fan_set": "LOW",
                        "first_seq_len": 0,
                        "sec_seq_len": 4,
                        "code": "3000,1500,500,500",
                    }
                ],
            },
        }
        self.assertEqual(
            build_ac_codeset_ir_body(
                ac_zero_first, power="ON", temp=24, mode="COOL", fan="LOW"
            ),
            "type=ircustom&rawlen=4&rawStr=01:0004:000:004:38:3000,1500,500,500&raw=anything",
        )

    def test_synthetic_ten_device_ir_codesets(self) -> None:
        devices = build_synthetic_ten_device_inventory()

        blaster = next(d for d in devices if d["kd_id"] == "02aa00000008")
        remotes = {r["name"]: r for r in blaster["ir_remotes"]}
        self.assertEqual(set(remotes.keys()), {"Denon Speaker", "Ac", "Projector"})

        # Denon Speaker: 573 keys (564 decoded_keys + 9 decode_fail_keys), rpt_cnt=1, freq=39, sec_seq_len=64, first_seq_len=0
        denon = remotes["Denon Speaker"]
        denon_buttons = get_remote_buttons(denon)
        self.assertEqual(len(denon_buttons), 573)
        denon_power = build_remote_button_ir_body(denon, "POWER ON")
        self.assertIsNotNone(denon_power)
        assert denon_power is not None
        self.assertTrue(
            denon_power.startswith(
                "type=ircustom&rawlen=64&rawStr=01:0064:000:064:39:262,788,"
            ),
            denon_power,
        )
        self.assertTrue(denon_power.endswith("&raw=anything"))
        # Verify a decode_fail_keys button also resolves cleanly
        denon_xm = build_remote_button_ir_body(denon, "XM MEMORY")
        self.assertIsNotNone(denon_xm)
        assert denon_xm is not None
        self.assertTrue(
            denon_xm.startswith(
                "type=ircustom&rawlen=98&rawStr=01:0098:000:098:39:3361,416,"
            )
        )

        # Projector (Epson): 24 keys in decoded_keys, rpt_cnt=2, freq=39, sec_seq_len=68, first_seq_len=0
        projector = remotes["Projector"]
        proj_buttons = get_remote_buttons(projector)
        self.assertEqual(len(proj_buttons), 24)
        proj_power = build_remote_button_ir_body(projector, "POWER ON")
        self.assertIsNotNone(proj_power)
        assert proj_power is not None
        self.assertTrue(
            proj_power.startswith(
                "type=ircustom&rawlen=68&rawStr=02:0068:000:068:39:9019,4496,"
            ),
            proj_power,
        )
        self.assertTrue(proj_power.endswith("&raw=anything"))

        # Ac (Mitsubishi): protocol 135 (PROTO_MITSUBISHI136), Type 3 AC
        ac = remotes["Ac"]
        ac_body = build_ac_codeset_ir_body(
            ac, power="ON", temp=24, mode="COOL", fan="HI"
        )
        self.assertEqual(
            ac_body,
            'type=protocol&irdata={"proto":135,"t":24,"f":"HI","p":"ON","m":"COOL","pAc":1,"codes":["x"]}',
        )


if __name__ == "__main__":
    unittest.main()
