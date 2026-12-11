#!/usr/bin/env python3
"""
Automated Installer for the Synxgen Home Assistant Custom Integration into HAOS VM.
Connects via `virsh --connect qemu:///system console HAOS --force` attached to a local PTY,
uploads custom_components/synxgen, ensures `synxgen:` is in configuration.yaml for automatic
SOURCE_IMPORT setup, restarts Home Assistant Core, and verifies startup logs.
"""

from __future__ import annotations

import argparse
import base64
import fcntl
import http.server
import io
import json
import os
import pty
import re
import subprocess
import tarfile
import threading
import time

_TOP_LEVEL_SYNXGEN_RE = re.compile(
    r'^(?:synxgen|"synxgen"|\'synxgen\')[ \t]*:(?:[ \t].*|$)$'
)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
COMP_DIR = os.path.join(SCRIPT_DIR, "custom_components", "synxgen")

VIRSH_CONSOLE_CMD = ["virsh", "--connect", "qemu:///system", "console", "HAOS", "--force"]
HOST_HTTP_IP = "192.168.122.1"
SERIAL_CHUNK_SIZE = 180
SERIAL_CHUNK_WAIT = 0.12
SUB_WRITE_SIZE = 64
SUB_WRITE_PAUSE = 0.01
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def strip_ansi(text: str) -> str:
    """Remove ANSI escape sequences from console output."""
    return ANSI_RE.sub("", text)


def build_tar_gz() -> bytes:
    """Create a compressed tar.gz of custom_components/synxgen as raw bytes."""

    def _exclude_bytecode(tarinfo: tarfile.TarInfo) -> tarfile.TarInfo | None:
        parts = tarinfo.name.split("/")
        if "__pycache__" in parts or tarinfo.name.endswith((".pyc", ".pyo")):
            return None
        return tarinfo

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        tar.add(COMP_DIR, arcname="synxgen", filter=_exclude_bytecode)
    return buf.getvalue()


def build_tar_b64() -> str:
    """Create a compressed tar.gz of custom_components/synxgen encoded as base64."""
    return base64.b64encode(build_tar_gz()).decode("ascii")


def start_bytes_http_server(
    payload: bytes,
    url_path: str = "/payload.bin",
    content_type: str = "application/octet-stream",
    bind_ip: str | None = None,
) -> tuple[http.server.HTTPServer, int] | None:
    """Start a temporary in-memory HTTPServer on (bind_ip, 0) in a daemon thread if bindable."""
    host_ip = HOST_HTTP_IP if bind_ip is None else bind_ip
    norm_path = url_path if url_path.startswith("/") else f"/{url_path}"

    class _BytesRequestHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path.split("?", 1)[0] != norm_path:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, fmt: str, *args: object) -> None:
            return

    try:
        httpd = http.server.HTTPServer((host_ip, 0), _BytesRequestHandler)
    except OSError as exc:
        print(f"[*] Could not bind {host_ip} for HTTP fast path ({exc}); skipping to serial fallback.")
        return None

    port = int(httpd.server_address[1])
    thread = threading.Thread(target=httpd.serve_forever, name="synxgen-bytes-http", daemon=True)
    thread.start()
    return httpd, port


def start_tar_http_server(
    tar_bytes: bytes, bind_ip: str | None = None
) -> tuple[http.server.HTTPServer, int] | None:
    """Start a temporary in-memory HTTPServer on (bind_ip, 0) serving /synxgen.tar.gz."""
    return start_bytes_http_server(
        tar_bytes,
        url_path="/synxgen.tar.gz",
        content_type="application/gzip",
        bind_ip=bind_ip,
    )


def open_haos_console() -> tuple[int, subprocess.Popen[bytes]]:
    """Spawn `virsh console HAOS --force` attached to a non-blocking PTY pair."""
    master_fd, slave_fd = pty.openpty()
    try:
        flags = fcntl.fcntl(master_fd, fcntl.F_GETFL)
        fcntl.fcntl(master_fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)
        proc = subprocess.Popen(
            VIRSH_CONSOLE_CMD,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            close_fds=True,
            start_new_session=True,
        )
    except Exception:
        os.close(master_fd)
        raise
    finally:
        os.close(slave_fd)
    return master_fd, proc


def close_haos_console(master_fd: int, proc: subprocess.Popen[bytes]) -> None:
    """Send Ctrl-] (`\\x1d`) to exit virsh console cleanly, then terminate child and close PTY."""
    try:
        os.write(master_fd, b"\x1d")
    except OSError:
        pass

    try:
        proc.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    try:
        os.close(master_fd)
    except OSError:
        pass


def read_available_bytes(fd: int, wait: float = 0.5) -> bytes:
    """Sleep briefly and read all currently buffered raw bytes from the PTY master."""
    if wait > 0:
        time.sleep(wait)
    chunks: list[bytes] = []
    while True:
        try:
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            chunks.append(chunk)
        except BlockingIOError:
            break
        except OSError:
            break
    return b"".join(chunks)


def read_available(fd: int, wait: float = 0.5) -> str:
    """Sleep briefly and read all currently buffered output from the PTY master."""
    return read_available_bytes(fd, wait=wait).decode("utf-8", errors="replace")


def write_paced(
    fd: int,
    data: bytes,
    sub_size: int = SUB_WRITE_SIZE,
    pause: float = SUB_WRITE_PAUSE,
) -> None:
    """Write bytes to PTY in <=64-byte sub-writes with brief pauses so 16550 UART FIFO never drops bytes."""
    total = len(data)
    for offset in range(0, total, sub_size):
        sub = data[offset : offset + sub_size]
        sent = 0
        while sent < len(sub):
            try:
                written = os.write(fd, sub[sent:])
                if written <= 0:
                    time.sleep(pause)
                    continue
                sent += written
            except BlockingIOError:
                time.sleep(pause)
        if offset + sub_size < total and pause > 0:
            time.sleep(pause)


def send_and_read(fd: int, cmd: str, wait: float = 1.0) -> str:
    """Write a line to the PTY (paced in 64-byte sub-writes) and read back available output."""
    write_paced(fd, (cmd + "\r\n").encode("utf-8"))
    return read_available(fd, wait=wait)


def _needs_root_login(clean_out: str) -> bool:
    """Return True if the console output shows a login prompt."""
    return bool(
        re.search(r"(?im)(?:^|\s)(?:haos\s+)?login:\s*$", clean_out.strip())
        or ("login:" in clean_out.lower() and "last login:" not in clean_out.lower() and "#" not in clean_out)
    )


def connect_haos_root_shell() -> tuple[int, subprocess.Popen[bytes]]:
    """Connect to HAOS serial console and ensure we are at the root host shell (#)."""
    print(f"[*] Connecting to HAOS serial console via: {' '.join(VIRSH_CONSOLE_CMD)}")
    master_fd, proc = open_haos_console()
    try:
        # Wait for initial `Connected to domain` banner
        banner = ""
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            banner += read_available(master_fd, wait=0.4)
            if "Connected to domain" in banner or "Escape character is" in banner:
                break
            if proc.poll() is not None:
                raise RuntimeError(
                    f"virsh console exited prematurely (code {proc.returncode}): {strip_ansi(banner).strip()}"
                )

        # Wake console prompt (send Ctrl-C so a lingering ash `>` continuation prompt resets to `#`)
        write_paced(master_fd, b"\x03\r\n")
        out = read_available(master_fd, wait=1.0)
        if not strip_ansi(out).replace("^C", "").replace("\x03", "").strip():
            write_paced(master_fd, b"\x03\r\n")
            out = read_available(master_fd, wait=1.0)

        clean = strip_ansi(out)
        if _needs_root_login(clean):
            print("[*] Logging in as root on HAOS console...")
            out = send_and_read(master_fd, "root", wait=2.0)
            clean = strip_ansi(out)

        if "ha >" in clean:
            print("[*] Dropping from HA CLI into host shell ('login')...")
            out = send_and_read(master_fd, "login", wait=1.5)
            clean = strip_ansi(out)

        # Verify we are in the root shell (#)
        out = send_and_read(master_fd, "id", wait=0.8)
        clean = strip_ansi(out)
        if "uid=0" not in clean:
            if clean.rstrip().endswith(">") and "ha >" not in clean:
                write_paced(master_fd, b"\x03\r\n")
                out = read_available(master_fd, wait=0.8)
                clean = strip_ansi(out)
            if _needs_root_login(clean):
                out = send_and_read(master_fd, "root", wait=2.0)
                clean = strip_ansi(out)
            if "ha >" in clean:
                out = send_and_read(master_fd, "login", wait=1.5)
            out = send_and_read(master_fd, "id", wait=0.8)
            if "uid=0" not in strip_ansi(out):
                raise RuntimeError(f"Failed to reach HAOS root shell (#): {strip_ansi(out)!r}")
    except Exception:
        close_haos_console(master_fd, proc)
        raise
    return master_fd, proc


def load_device_ips(devices_path: str | None = None) -> list[str]:
    """Load unique valid local_ip addresses in order from custom_components/synxgen/devices.json."""
    path = os.path.join(COMP_DIR, "devices.json") if devices_path is None else devices_path
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fp:
        devices = json.load(fp)
    seen: set[str] = set()
    ips: list[str] = []
    for dev in devices:
        if not isinstance(dev, dict):
            continue
        ip = str(dev.get("local_ip") or "").strip()
        if ip and ip.lower() != "unknown" and ip not in seen:
            seen.add(ip)
            ips.append(ip)
    return ips


def ensure_configuration_yaml_synxgen(cfg_yaml_text: str) -> str:
    """Purely and idempotently ensure top-level ``synxgen:`` is present in configuration.yaml."""
    has_synxgen = any(
        _TOP_LEVEL_SYNXGEN_RE.match(line.rstrip("\r\n"))
        for line in cfg_yaml_text.splitlines()
    )
    if has_synxgen:
        return cfg_yaml_text
    newline = "\r\n" if "\r\n" in cfg_yaml_text else "\n"
    if not cfg_yaml_text.strip():
        return f"synxgen:{newline}"
    if cfg_yaml_text.endswith(("\r\n", "\n")):
        lines = cfg_yaml_text.splitlines()
        sep = "" if (lines and lines[-1].strip() == "") else newline
        return f"{cfg_yaml_text}{sep}synxgen:{newline}"
    return f"{cfg_yaml_text}{newline}{newline}synxgen:{newline}"


def _read_marked_text_from_console(
    master_fd: int,
    read_cmd: str,
    prefix: str,
    description: str,
) -> str:
    """Execute `read_cmd` on HAOS console and return decoded text between `<prefix>_BEGIN` and `<prefix>_END`."""
    begin_tag = f"{prefix}_BEGIN"
    end_tag = f"{prefix}_END"
    pattern = re.compile(
        rf"{re.escape(begin_tag)}(?:\r\n|\n)(.*?)(?:\r\n|\n){re.escape(end_tag)}",
        re.DOTALL,
    )

    write_paced(master_fd, (read_cmd + "\r\n").encode("utf-8"))
    raw_read = bytearray(read_available_bytes(master_fd, wait=1.0))
    read_deadline = time.monotonic() + 30.0
    while time.monotonic() < read_deadline:
        decoded_so_far = strip_ansi(raw_read.decode("utf-8", errors="replace"))
        if pattern.search(decoded_so_far):
            break
        raw_read.extend(read_available_bytes(master_fd, wait=0.5))

    clean_read = strip_ansi(raw_read.decode("utf-8", errors="replace"))
    text_match = pattern.search(clean_read)
    if not text_match:
        raise RuntimeError(
            f"Failed to read {description} between {begin_tag}/{end_tag} markers: {clean_read!r}"
        )
    return text_match.group(1).replace("\r\n", "\n")


def _upload_bytes_to_tmp(
    master_fd: int,
    *,
    tmp_new: str,
    tmp_b64: str,
    url_path: str,
    content_type: str,
    payload_bytes: bytes,
    tag: str,
    label: str,
) -> None:
    """Upload `payload_bytes` to `tmp_new` via HTTP fast path or serial base64 fallback."""
    expected_len = len(payload_bytes)
    uploaded_via_http = False
    srv_info = start_bytes_http_server(
        payload_bytes,
        url_path=url_path,
        content_type=content_type,
    )
    if srv_info is not None:
        httpd, port = srv_info
        try:
            norm_url_path = url_path if url_path.startswith("/") else f"/{url_path}"
            url = f"http://{HOST_HTTP_IP}:{port}{norm_url_path}"
            print(f"[*] Downloading {label} via HTTP fast path ({url})...")
            curl_cmd = (
                f"curl -fsSL --connect-timeout 3 {url} -o {tmp_new} "
                f'&& printf "{tag}_CURL_SIZE=%d\\n" "$(wc -c < {tmp_new})"'
            )
            curl_out = send_and_read(master_fd, curl_cmd, wait=1.0)
            curl_deadline = time.monotonic() + 4.5
            curl_re = re.compile(rf"{re.escape(tag)}_CURL_SIZE=(\d+)")
            while (
                not curl_re.search(strip_ansi(curl_out))
                and not strip_ansi(curl_out).rstrip().endswith("#")
                and time.monotonic() < curl_deadline
            ):
                curl_out += read_available(master_fd, wait=0.5)

            curl_match = curl_re.search(strip_ansi(curl_out))
            if curl_match and int(curl_match.group(1)) == expected_len:
                print(f"[*] Verified {tmp_new} HTTP download size ({expected_len} bytes).")
                uploaded_via_http = True
            else:
                print(
                    f"[!] HTTP fast path failed or size mismatch for {label} "
                    f"(expected {expected_len} bytes, output: {strip_ansi(curl_out).strip()!r}); "
                    f"falling back to serial base64 chunks..."
                )
        finally:
            httpd.shutdown()
            httpd.server_close()

    if not uploaded_via_http:
        b64_payload = base64.b64encode(payload_bytes).decode("ascii")
        expected_b64_len = len(b64_payload)
        chunk_size = SERIAL_CHUNK_SIZE
        print(
            f"[*] Uploading {label} via serial fallback ({expected_b64_len} bytes base64 "
            f"in {chunk_size}-byte chunks)..."
        )
        if srv_info is not None:
            send_and_read(master_fd, f"rm -f {tmp_b64} {tmp_new}", wait=0.4)

        for i in range(0, expected_b64_len, chunk_size):
            chunk = b64_payload[i : i + chunk_size]
            send_and_read(
                master_fd,
                f'printf "%s" "{chunk}" >> {tmp_b64}',
                wait=SERIAL_CHUNK_WAIT,
            )

        b64_re = re.compile(rf"{re.escape(tag)}_B64_SIZE=(\d+)")
        size_out = send_and_read(
            master_fd,
            f'printf "{tag}_B64_SIZE=%d\\n" "$(wc -c < {tmp_b64})"',
            wait=0.8,
        )
        b64_match = b64_re.search(strip_ansi(size_out))
        if not b64_match:
            size_out += read_available(master_fd, wait=1.0)
            b64_match = b64_re.search(strip_ansi(size_out))
        if not b64_match:
            raise RuntimeError(
                f"Could not determine uploaded {tmp_b64} byte length: {strip_ansi(size_out)!r}"
            )
        actual_b64_len = int(b64_match.group(1))
        if actual_b64_len != expected_b64_len:
            raise RuntimeError(
                f"Uploaded {tmp_b64} byte length mismatch: expected {expected_b64_len}, got {actual_b64_len}"
            )

        dec_sentinel = f"{tag}_B64_DEC_OK"
        dec_out = send_and_read(
            master_fd,
            f'base64 -d {tmp_b64} > {tmp_new} && rm -f {tmp_b64} && printf "{tag}_B64_DEC_%s\\n" "OK"',
            wait=0.8,
        )
        if dec_sentinel not in strip_ansi(dec_out):
            dec_out += read_available(master_fd, wait=1.0)
            if dec_sentinel not in strip_ansi(dec_out):
                raise RuntimeError(
                    f"Failed to decode {tmp_b64} to {tmp_new}: {strip_ansi(dec_out)!r}"
                )


def _ensure_haos_configuration_yaml_synxgen(
    master_fd: int,
    ha_config_dir: str = "/mnt/data/supervisor/homeassistant",
) -> None:
    """Ensure top-level ``synxgen:`` exists in HAOS configuration.yaml (all commands < 500 chars)."""
    cfg_path = f"{ha_config_dir}/configuration.yaml"
    cfg_bak_path = f"{ha_config_dir}/configuration.yaml.bak"
    cfg_tmp_new = "/tmp/configuration.yaml.new"
    cfg_tmp_b64 = "/tmp/configuration.yaml.b64"

    print(f"[*] Reading {cfg_path} from HAOS...")
    cfg_read_cmd = (
        f'printf "CFG_YAML_%s\\n" "BEGIN" '
        f"&& (if [ -f {cfg_path} ]; then cat {cfg_path}; fi) "
        f'&& printf "\\n" '
        f'&& printf "CFG_YAML_%s\\n" "END"'
    )
    current_cfg = _read_marked_text_from_console(
        master_fd, cfg_read_cmd, "CFG_YAML", cfg_path
    )
    updated_cfg = ensure_configuration_yaml_synxgen(current_cfg)
    if updated_cfg == current_cfg:
        print(f"[*] {cfg_path} already defines `synxgen:`; no update needed.")
        return

    updated_cfg_bytes = updated_cfg.encode("utf-8")
    expected_cfg_len = len(updated_cfg_bytes)
    print(f"[*] Backing up {cfg_path} to {cfg_bak_path}...")
    cfg_bak_cmd = (
        f"if [ -f {cfg_path} ]; then cp -p {cfg_path} {cfg_bak_path}; fi "
        f"&& rm -f {cfg_tmp_new} {cfg_tmp_b64} "
        f'&& printf "CFG_BAK_%s\\n" "OK"'
    )
    cfg_bak_out = send_and_read(master_fd, cfg_bak_cmd, wait=0.8)
    cfg_bak_deadline = time.monotonic() + 5.0
    while "CFG_BAK_OK" not in strip_ansi(cfg_bak_out) and time.monotonic() < cfg_bak_deadline:
        cfg_bak_out += read_available(master_fd, wait=0.5)
    if "CFG_BAK_OK" not in strip_ansi(cfg_bak_out):
        raise RuntimeError(
            f"Failed to back up {cfg_path} to {cfg_bak_path}: {strip_ansi(cfg_bak_out)!r}"
        )

    _upload_bytes_to_tmp(
        master_fd,
        tmp_new=cfg_tmp_new,
        tmp_b64=cfg_tmp_b64,
        url_path="/configuration.yaml",
        content_type="text/yaml; charset=utf-8",
        payload_bytes=updated_cfg_bytes,
        tag="CFG",
        label="configuration.yaml",
    )

    cfg_inst_re = re.compile(r"CFG_INSTALLED_SIZE=(\d+)")
    cfg_inst_cmd = (
        f"mv {cfg_tmp_new} {cfg_path} "
        f'&& printf "CFG_INSTALLED_SIZE=%d\\n" "$(wc -c < {cfg_path})"'
    )
    cfg_inst_out = send_and_read(master_fd, cfg_inst_cmd, wait=1.0)
    cfg_inst_deadline = time.monotonic() + 5.0
    while (
        not cfg_inst_re.search(strip_ansi(cfg_inst_out))
        and time.monotonic() < cfg_inst_deadline
    ):
        cfg_inst_out += read_available(master_fd, wait=0.5)

    cfg_inst_match = cfg_inst_re.search(strip_ansi(cfg_inst_out))
    if not cfg_inst_match or int(cfg_inst_match.group(1)) != expected_cfg_len:
        send_and_read(
            master_fd,
            f"if [ -f {cfg_bak_path} ]; then cp -p {cfg_bak_path} {cfg_path}; fi || true",
            wait=0.6,
        )
        raise RuntimeError(
            f"Failed to verify {cfg_path} byte length ({expected_cfg_len}): "
            f"{strip_ansi(cfg_inst_out)!r}"
        )
    print(f"[*] Installed updated {cfg_path} ({expected_cfg_len} bytes; `synxgen:` ensured).")


def build_verify_commands(
    ha_config_dir: str = "/mnt/data/supervisor/homeassistant",
    devices_path: str | None = None,
) -> list[tuple[str, float]]:
    """Build clean non-secret HAOS verification commands ending with a split VERIFY_DONE sentinel."""
    storage_dir = f"{ha_config_dir}/.storage"
    cfg_entries = f"{storage_dir}/core.config_entries"
    area_reg = f"{storage_dir}/core.area_registry"
    dev_reg = f"{storage_dir}/core.device_registry"
    ent_reg = f"{storage_dir}/core.entity_registry"

    cmds: list[tuple[str, float]] = [
        ('ha core info | grep -E "version:|state:|boot:" || true', 1.5),
        (
            f'if command -v jq >/dev/null 2>&1; then '
            f'jq -c \'[.data.entries[] | select(.domain=="synxgen") | {{title,domain,source}}]\' {cfg_entries} 2>/dev/null || true; '
            f'else grep -E \'"(title|domain|source)"[[:space:]]*:\' {cfg_entries} 2>/dev/null | grep -vE \'apikey|apiSecret\' || true; fi',
            0.6,
        ),
        (
            f'if command -v jq >/dev/null 2>&1; then '
            f'jq -c \'[.data.areas[].name]\' {area_reg} 2>/dev/null || true; '
            f'else grep -E \'"name"[[:space:]]*:\' {area_reg} 2>/dev/null | grep -vE \'apikey|apiSecret\' || true; fi',
            0.6,
        ),
        (
            f'command -v jq >/dev/null 2>&1 && '
            f'jq -c \'[.data.devices[]|select(any(.identifiers[]?;.[0]=="synxgen"))]|'
            f'{{synxgen_device_count:length,names:[.[]|.name_by_user//.name],'
            f'with_area_id:([.[]|select(.area_id!=null)]|length),'
            f'with_via_device_id:([.[]|select(.via_device_id!=null)]|length),'
            f'devices:[.[]|{{name:(.name_by_user//.name),area_id,via_device_id}}]}}\' '
            f'{dev_reg} 2>/dev/null || true',
            0.6,
        ),
        (
            f"command -v jq >/dev/null 2>&1 || {{ f='{dev_reg}'; "
            f'printf "synxgen_device_count=%s\\n" "$(grep -Ec \'"synxgen"\' "$f" 2>/dev/null || true)"; '
            f'grep -E \'"(name|area_id|via_device_id)"[[:space:]]*:\' "$f" 2>/dev/null '
            f'| grep -vE \'apikey|apiSecret\' || true; }}',
            0.6,
        ),
        (
            f'command -v jq >/dev/null 2>&1 && '
            f'jq -c \'[.data.entities[]|select(.platform=="synxgen")|.entity_id]|'
            f'{{synxgen_entity_count:length,entity_ids:.}}\' {ent_reg} 2>/dev/null || true',
            0.6,
        ),
        (
            f"command -v jq >/dev/null 2>&1 || {{ f='{ent_reg}'; "
            f'printf "synxgen_entity_count=%s\\n" '
            f'"$(grep -Ec \'"platform"[[:space:]]*:[[:space:]]*"synxgen"\' "$f" 2>/dev/null || true)"; '
            f'grep -E \'"entity_id"[[:space:]]*:\' "$f" 2>/dev/null '
            f'| grep -vE \'apikey|apiSecret\' || true; }}',
            0.6,
        ),
    ]
    for ip in load_device_ips(devices_path):
        cmds.append(
            (
                f'curl -s -o /dev/null -w "{ip}=%{{http_code}}\\n" --connect-timeout 2 http://{ip}/api/switch || true',
                2.5,
            )
        )
    cmds.extend(
        [
            ('ha core logs -n 120 | grep -iE "synxgen|Setup of domain synxgen" || true', 1.5),
            ('ha core logs -n 120 | grep -iE "WARNING.*synxgen|ERROR.*synxgen|Traceback" || true', 1.5),
            ('printf "VERIFY_%s\\n" "DONE"', 0.8),
        ]
    )
    return cmds


def verify_haos_deployment(
    master_fd: int,
    ha_config_dir: str = "/mnt/data/supervisor/homeassistant",
    devices_path: str | None = None,
) -> str:
    """Run non-secret HAOS verification commands and wait until VERIFY_DONE is printed."""
    print("[*] Running HAOS state, registry, and log verification...")
    verify_out = ""
    for cmd, wait_s in build_verify_commands(ha_config_dir, devices_path):
        verify_out += send_and_read(master_fd, cmd, wait=wait_s)

    verify_deadline = time.monotonic() + 30.0
    while "VERIFY_DONE" not in strip_ansi(verify_out) and time.monotonic() < verify_deadline:
        verify_out += read_available(master_fd, wait=1.0)

    cleaned = strip_ansi(verify_out).strip()
    print(cleaned)
    return cleaned


def deploy_via_console(verify_only: bool = False) -> None:
    """Deploy or verify custom_components/synxgen on HAOS via `virsh console HAOS --force`."""
    tar_bytes = b""
    tar_len = 0
    if not verify_only:
        tar_bytes = build_tar_gz()
        tar_len = len(tar_bytes)
        print(f"[*] Packaged custom_components/synxgen ({tar_len} bytes tar.gz)")

    ha_config_dir = "/mnt/data/supervisor/homeassistant"
    master_fd, proc = connect_haos_root_shell()
    try:
        if not verify_only:
            target_dir = f"{ha_config_dir}/custom_components"
            comp_target = f"{target_dir}/synxgen"

            print(f"[*] Cleaning {comp_target} and preparing {target_dir}...")
            send_and_read(
                master_fd,
                f"rm -rf {comp_target} && mkdir -p {target_dir} && rm -f /tmp/synxgen.b64 /tmp/synxgen.tar.gz",
                wait=0.6,
            )

            # 1. Primary fast path: temporary in-memory HTTP server on 192.168.122.1:<port>
            extracted_via_http = False
            srv_info = start_tar_http_server(tar_bytes)
            if srv_info is not None:
                httpd, port = srv_info
                try:
                    url = f"http://{HOST_HTTP_IP}:{port}/synxgen.tar.gz"
                    print(f"[*] Downloading archive via HTTP fast path ({url})...")
                    curl_cmd = (
                        f"curl -fsSL --connect-timeout 3 {url} -o /tmp/synxgen.tar.gz "
                        f'&& printf "CURL_SIZE=%d\\n" "$(wc -c < /tmp/synxgen.tar.gz)"'
                    )
                    curl_out = send_and_read(master_fd, curl_cmd, wait=1.0)
                    curl_deadline = time.monotonic() + 4.5
                    while (
                        not re.search(r"CURL_SIZE=\d+", strip_ansi(curl_out))
                        and not strip_ansi(curl_out).rstrip().endswith("#")
                        and time.monotonic() < curl_deadline
                    ):
                        curl_out += read_available(master_fd, wait=0.5)

                    curl_match = re.search(r"CURL_SIZE=(\d+)", strip_ansi(curl_out))
                    if curl_match and int(curl_match.group(1)) == tar_len:
                        print(
                            f"[*] Verified /tmp/synxgen.tar.gz size ({tar_len} bytes). "
                            f"Extracting to {target_dir}..."
                        )
                        extract_http_cmd = (
                            f"tar -xzf /tmp/synxgen.tar.gz -C {target_dir} && rm -f /tmp/synxgen.tar.gz"
                        )
                        res = send_and_read(master_fd, extract_http_cmd, wait=1.5)
                        ls_res = send_and_read(master_fd, f"ls -la {comp_target}", wait=0.8)
                        print(strip_ansi(res + ls_res).strip())
                        extracted_via_http = True
                    else:
                        print(
                            f"[!] HTTP fast path failed or size mismatch "
                            f"(expected {tar_len} bytes, output: {strip_ansi(curl_out).strip()!r}); "
                            f"falling back to serial chunks..."
                        )
                finally:
                    httpd.shutdown()
                    httpd.server_close()

            # 2. Serial chunk fallback (180-byte chunks, 64-byte paced sub-writes)
            if not extracted_via_http:
                b64_payload = build_tar_b64()
                expected_len = len(b64_payload)
                chunk_size = SERIAL_CHUNK_SIZE
                print(
                    f"[*] Uploading archive via serial fallback ({expected_len} bytes base64 "
                    f"in {chunk_size}-byte chunks)..."
                )
                if srv_info is not None:
                    send_and_read(master_fd, "rm -f /tmp/synxgen.b64 /tmp/synxgen.tar.gz", wait=0.4)

                for i in range(0, expected_len, chunk_size):
                    chunk = b64_payload[i : i + chunk_size]
                    send_and_read(
                        master_fd,
                        f'printf "%s" "{chunk}" >> /tmp/synxgen.b64',
                        wait=SERIAL_CHUNK_WAIT,
                    )

                # Verify uploaded base64 byte length before extracting
                size_out = send_and_read(
                    master_fd,
                    'printf "B64_SIZE=%d\\n" "$(wc -c < /tmp/synxgen.b64)"',
                    wait=0.8,
                )
                match = re.search(r"B64_SIZE=(\d+)", strip_ansi(size_out))
                if not match:
                    size_out += read_available(master_fd, wait=1.0)
                    match = re.search(r"B64_SIZE=(\d+)", strip_ansi(size_out))
                if not match:
                    raise RuntimeError(
                        f"Could not determine uploaded /tmp/synxgen.b64 byte length: {strip_ansi(size_out)!r}"
                    )
                actual_len = int(match.group(1))
                if actual_len != expected_len:
                    raise RuntimeError(
                        f"Uploaded /tmp/synxgen.b64 byte length mismatch: expected {expected_len}, got {actual_len}"
                    )
                print(f"[*] Verified /tmp/synxgen.b64 size ({actual_len} bytes). Extracting to {target_dir}...")

                extract_cmd = (
                    f"base64 -d /tmp/synxgen.b64 | tar -xzf - -C {target_dir} "
                    f"&& rm -f /tmp/synxgen.b64 && ls -la {comp_target}"
                )
                res = send_and_read(master_fd, extract_cmd, wait=1.5)
                print(strip_ansi(res).strip())

            _ensure_haos_configuration_yaml_synxgen(master_fd, ha_config_dir)

            print("[*] Restarting Home Assistant Core (`ha core restart`)...")
            restart_out = send_and_read(
                master_fd,
                'ha core restart && printf "HA_RESTART_%s\\n" "CMD_OK"',
                wait=2.0,
            )
            poll_deadline = time.monotonic() + 60.0
            while "HA_RESTART_CMD_OK" not in strip_ansi(restart_out) and time.monotonic() < poll_deadline:
                restart_out += read_available(master_fd, wait=2.0)

            print("[*] Waiting for Home Assistant Core to finish starting (polling up to 60s)...")
            started = False
            while time.monotonic() < poll_deadline:
                check_out = send_and_read(
                    master_fd,
                    'ha core info >/dev/null 2>&1 && ha core logs -n 100 2>/dev/null | grep -E "Home Assistant initialized|Setup of domain synxgen" && printf "HA_BOOT_%s\\n" "READY"',
                    wait=2.5,
                )
                if "HA_BOOT_READY" in strip_ansi(check_out):
                    started = True
                    break

            if not started:
                print("[!] Warning: Timed out waiting for full startup confirmation; fetching latest logs...")

            verify_haos_deployment(master_fd, ha_config_dir)
            print("[+] Deployment complete!")
        else:
            verify_haos_deployment(master_fd, ha_config_dir)
            print("[+] Verification complete!")
    finally:
        close_haos_console(master_fd, proc)


def build_arg_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for install_haos.py."""
    parser = argparse.ArgumentParser(
        description="Deploy or verify the Synxgen Home Assistant custom integration on HAOS."
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Only connect to HAOS root shell and run non-secret verification checks.",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    """CLI entry point."""
    args = build_arg_parser().parse_args(argv)
    deploy_via_console(verify_only=args.verify_only)


if __name__ == "__main__":
    main()
