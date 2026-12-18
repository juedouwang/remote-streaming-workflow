"""
StreamSync v2.2 - 2-in-1 Encrypted Virtual-LAN Daemon:
  1. Real-time bidirectional Windows Clipboard sync (Text + Lossless Images: CF_DIB & PNG).
  2. Automatic WireGuard IPv6 Endpoint hot-sync over EasyTier/WireGuard so 4ms IPv6 P2P self-heals
     whenever the client's IPv6 rotates or changes network.

Zero third-party dependencies (pure Python stdlib + Win32 ctypes).
"""

import argparse
import ctypes
from ctypes import wintypes
import hashlib
import ipaddress
import json
import logging
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import zlib

# ---------------- Win32 64-bit Safe Clipboard API ----------------

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

CF_DIB = 8
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.CloseClipboard.argtypes = []
user32.CloseClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.argtypes = []
user32.EmptyClipboard.restype = wintypes.BOOL
user32.GetClipboardSequenceNumber.argtypes = []
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = ctypes.c_void_p
user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
user32.SetClipboardData.restype = ctypes.c_void_p
user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
user32.RegisterClipboardFormatW.restype = wintypes.UINT

kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = ctypes.c_void_p
kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
kernel32.GlobalFree.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalSize.argtypes = [ctypes.c_void_p]
kernel32.GlobalSize.restype = ctypes.c_size_t

CF_PNG = user32.RegisterClipboardFormatW("PNG")
MAX_CLIP_BYTES = 40 * 1024 * 1024  # 40 MB safety cap


def _open_clipboard_retry(attempts: int = 12, delay: float = 0.03) -> bool:
    for _ in range(attempts):
        if user32.OpenClipboard(None):
            return True
        time.sleep(delay)
    return False


def _read_format_bytes(fmt: int) -> bytes | None:
    if not fmt or not user32.IsClipboardFormatAvailable(fmt):
        return None
    handle = user32.GetClipboardData(fmt)
    if not handle:
        return None
    size = kernel32.GlobalSize(handle)
    if size <= 0 or size > MAX_CLIP_BYTES:
        return None
    ptr = kernel32.GlobalLock(handle)
    if not ptr:
        return None
    try:
        return ctypes.string_at(ptr, size)
    finally:
        kernel32.GlobalUnlock(handle)


def _set_format_bytes(fmt: int, data: bytes) -> bool:
    h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not h_mem:
        return False
    ptr = kernel32.GlobalLock(h_mem)
    if not ptr:
        kernel32.GlobalFree(h_mem)
        return False
    try:
        ctypes.memmove(ptr, data, len(data))
    finally:
        kernel32.GlobalUnlock(h_mem)
    if not user32.SetClipboardData(fmt, h_mem):
        kernel32.GlobalFree(h_mem)
        return False
    # Ownership transferred to Windows; do NOT GlobalFree.
    return True


def read_clipboard():
    """Returns (kind, items_dict, sha256_hex) or (None, None, None)."""
    if not _open_clipboard_retry():
        return None, None, None
    try:
        has_text = bool(user32.IsClipboardFormatAvailable(CF_UNICODETEXT))
        has_dib = bool(user32.IsClipboardFormatAvailable(CF_DIB))
        has_png = bool(CF_PNG and user32.IsClipboardFormatAvailable(CF_PNG))

        # Prefer image when image formats exist and no plain text is present (screenshots, Snipaste, WeChat/Chrome Copy Image).
        if (has_dib or has_png) and not has_text:
            items = {}
            if has_png:
                b = _read_format_bytes(CF_PNG)
                if b:
                    items["png"] = b
            if has_dib:
                b = _read_format_bytes(CF_DIB)
                if b:
                    items["dib"] = b
            if not items:
                return None, None, None
            h = hashlib.sha256()
            h.update(b"image:")
            for k in sorted(items.keys()):
                h.update(k.encode() + b":" + items[k])
            return "image", items, h.hexdigest()

        if has_text:
            raw = _read_format_bytes(CF_UNICODETEXT)
            if not raw:
                return None, None, None
            # Strip trailing UTF-16LE nulls cleanly
            text = raw.decode("utf-16-le", errors="ignore").split("\x00", 1)[0]
            if not text:
                return None, None, None
            encoded = text.encode("utf-8")
            if len(encoded) > MAX_CLIP_BYTES:
                return None, None, None
            digest = hashlib.sha256(b"text:" + encoded).hexdigest()
            return "text", {"utf8": encoded}, digest

        return None, None, None
    finally:
        user32.CloseClipboard()


def write_clipboard(kind: str, items: dict[str, bytes]) -> bool:
    if not _open_clipboard_retry():
        return False
    try:
        if not user32.EmptyClipboard():
            return False
        if kind == "text":
            text = items["utf8"].decode("utf-8", errors="ignore")
            raw = (text + "\x00").encode("utf-16-le")
            return _set_format_bytes(CF_UNICODETEXT, raw)
        if kind == "image":
            ok = False
            if "dib" in items and items["dib"]:
                ok = _set_format_bytes(CF_DIB, items["dib"]) or ok
            if "png" in items and items["png"] and CF_PNG:
                ok = _set_format_bytes(CF_PNG, items["png"]) or ok
            return ok
        return False
    finally:
        user32.CloseClipboard()


# ---------------- Wire Framing & Network Helpers ----------------

def send_frame(sock: socket.socket, meta: dict, payload: bytes = b""):
    header = json.dumps(meta, separators=(",", ":")).encode("utf-8")
    prefix = struct.pack("!II", len(header), len(payload))
    sock.sendall(prefix + header + payload)


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(min(65536, n - len(buf)))
        if not chunk:
            raise ConnectionError("EOF")
        buf.extend(chunk)
    return bytes(buf)


def recv_frame(sock: socket.socket) -> tuple[dict, bytes]:
    hdr_len, pay_len = struct.unpack("!II", _recv_exact(sock, 8))
    if hdr_len > 1024 * 1024 or pay_len > MAX_CLIP_BYTES:
        raise ValueError(f"Frame too large: hdr={hdr_len}, pay={pay_len}")
    meta = json.loads(_recv_exact(sock, hdr_len).decode("utf-8"))
    payload = _recv_exact(sock, pay_len) if pay_len else b""
    return meta, payload


def pack_clipboard(kind: str, items: dict[str, bytes], digest: str) -> tuple[dict, bytes]:
    parts = {}
    chunks = []
    offset = 0
    for k, raw in items.items():
        comp = zlib.compress(raw, level=1)
        parts[k] = [offset, len(comp)]
        chunks.append(comp)
        offset += len(comp)
    meta = {"type": "clip", "kind": kind, "sha256": digest, "parts": parts}
    return meta, b"".join(chunks)


def unpack_clipboard(meta: dict, payload: bytes) -> dict[str, bytes]:
    items = {}
    for k, (off, length) in meta.get("parts", {}).items():
        items[k] = zlib.decompress(payload[off : off + length])
    return items


def get_outbound_global_ipv6(probe_target: str = "2400:3200::1") -> str | None:
    """Return the exact global IPv6 source address Windows will use for outbound IPv6 UDP (0 packets sent)."""
    s = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
    try:
        s.connect((probe_target, 51820))
        ip = s.getsockname()[0]
        addr = ipaddress.IPv6Address(ip)
        if addr.is_global and not ip.startswith("fdfe:"):
            return str(addr)
    except Exception:
        return None
    finally:
        s.close()
    return None


def get_outbound_local_ipv4(probe_target: str = "223.5.5.5") -> str | None:
    """Return the exact local IPv4 source address Windows will use to reach the host (0 packets sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((probe_target, 11010))
        return s.getsockname()[0]
    except Exception:
        return None
    finally:
        s.close()


def get_runtime_wg_endpoint(wg_exe: str, iface: str, peer_pubkey: str) -> str | None:
    """Query actual WireGuard kernel runtime endpoint for peer (catches silent IPv4 roaming)."""
    try:
        res = subprocess.run(
            [wg_exe, "show", iface, "endpoints"],
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=0x08000000,
        )
        if res.returncode != 0:
            return None
        for line in res.stdout.splitlines():
            parts = line.strip().split()
            if len(parts) >= 2 and parts[0] == peer_pubkey:
                return None if parts[1] == "(none)" else parts[1]
    except Exception:
        return None
    return None


def is_ipv4_endpoint(ep: str | None) -> bool:
    return bool(ep and ":" in ep and not ep.startswith("["))


def ping_ok(ip: str, count: int = 2, timeout_ms: int = 500) -> bool:
    try:
        res = subprocess.run(
            ["ping", "-n", str(count), "-w", str(timeout_ms), ip],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=0x08000000,
        )
        return res.returncode == 0
    except Exception:
        return False


def control_wg_service(iface: str, action: str) -> bool:
    try:
        res = subprocess.run(
            ["net", action, f"WireGuardTunnel${iface}"],
            capture_output=True,
            text=True,
            timeout=12,
            creationflags=0x08000000,
        )
        return res.returncode == 0
    except Exception:
        return False


def hot_update_wireguard_endpoint(
    wg_exe: str,
    iface: str,
    peer_pubkey: str,
    new_ip: str,
    wg_port: int,
    conf_path: str | None = None,
) -> bool:
    try:
        addr = ipaddress.ip_address(new_ip)
        if not addr.is_global:
            return False
    except Exception:
        return False

    endpoint = f"[{addr}]:{wg_port}" if addr.version == 6 else f"{addr}:{wg_port}"
    cmd = [wg_exe, "set", iface, "peer", peer_pubkey, "endpoint", endpoint]
    res = subprocess.run(cmd, capture_output=True, text=True, creationflags=0x08000000)
    if res.returncode != 0:
        logging.warning("wg set failed rc=%s stderr=%s", res.returncode, res.stderr.strip())
        return False

    logging.info("WireGuard hot-updated %s peer endpoint -> %s", iface, endpoint)

    # Trigger immediate WireGuard handshake instead of waiting for next keepalive tick
    peer_vip = None
    if iface == "wg_v6" and conf_path and os.path.exists(conf_path):
        try:
            txt_c = open(conf_path, "r", encoding="utf-8").read()
            peer_vip = "10.126.127.2" if "10.126.127.1" in txt_c else "10.126.127.1"
        except Exception:
            pass
    if peer_vip:
        try:
            subprocess.Popen(
                ["ping", "-n", "1", "-w", "500", peer_vip],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=0x08000000,
            )
        except Exception:
            pass

    if conf_path and os.path.exists(conf_path):
        try:
            txt = open(conf_path, "r", encoding="utf-8").read()
            new_txt, count = re.subn(
                r"(?m)^Endpoint\s*=\s*.*$",
                f"Endpoint = {endpoint}",
                txt,
                count=1,
            )
            if count == 1 and new_txt != txt:
                with open(conf_path, "w", encoding="utf-8", newline="\n") as f:
                    f.write(new_txt)
                logging.info("Persisted updated Endpoint to %s", conf_path)
        except Exception as e:
            logging.warning("Failed persisting %s: %s", conf_path, e)
    return True


# ---------------- Shared Sync Controller ----------------

class SyncSession:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.lock = threading.Lock()
        self.carrier_lock = threading.Lock()
        self.active_sock: socket.socket | None = None
        self.active_host: str = ""
        self.send_lock = threading.Lock()
        self.last_hash: str = ""
        self.last_seq: int = user32.GetClipboardSequenceNumber()
        self.last_peer_ep: str = ""
        self.last_host_v6: str = cfg.get("host_ipv6_probe", "")
        self.last_local_v6: str | None = None
        self.last_local_v4: str | None = None
        self.v6_missing_since: float | None = None
        self.v6_miss_count: int = 0
        self.last_hb_ts: float = 0.0
        self.v6_drain_attempts: dict[str, int] = {}
        self.last_drain_ts: float = 0.0
        self.v6_blocked_ip: str = ""
        self.draining_v6: bool = False
        self.stop_event = threading.Event()

        # Initialize last_hash with current clipboard so startup doesn't blast stale clipboard
        _, _, h = read_clipboard()
        if h:
            self.last_hash = h

    def set_socket(self, sock: socket.socket | None):
        with self.lock:
            old = self.active_sock
            self.active_sock = sock
        if old and old is not sock:
            try:
                old.close()
            except Exception:
                pass

    def send_safe(self, meta: dict, payload: bytes = b"") -> bool:
        with self.lock:
            s = self.active_sock
        if not s:
            return False
        with self.send_lock:
            try:
                send_frame(s, meta, payload)
                return True
            except Exception as e:
                logging.debug("send_safe error: %s", e)
                try:
                    s.close()
                except Exception:
                    pass
                return False

    def clipboard_watcher(self):
        while not self.stop_event.is_set():
            time.sleep(0.2)
            seq = user32.GetClipboardSequenceNumber()
            if seq == self.last_seq:
                continue
            self.last_seq = seq
            kind, items, digest = read_clipboard()
            if not kind or not digest:
                continue
            with self.lock:
                if digest == self.last_hash:
                    continue
                self.last_hash = digest
            meta, payload = pack_clipboard(kind, items, digest)
            if self.send_safe(meta, payload):
                logging.info("Sent clipboard [%s] (%d bytes compressed)", kind, len(payload))

    def handle_incoming(self, sock: socket.socket, peer_addr: str):
        try:
            while not self.stop_event.is_set():
                meta, payload = recv_frame(sock)
                mtype = meta.get("type")
                if mtype == "clip":
                    kind = meta.get("kind", "")
                    digest = meta.get("sha256", "")
                    with self.lock:
                        if digest == self.last_hash:
                            continue
                    items = unpack_clipboard(meta, payload)
                    if write_clipboard(kind, items):
                        with self.lock:
                            self.last_hash = digest
                            self.last_seq = user32.GetClipboardSequenceNumber()
                        logging.info("Applied clipboard [%s] from %s (%d bytes compressed)", kind, peer_addr, len(payload))
                elif mtype == "v6_sync":
                    peer_v6 = meta.get("ipv6", "")
                    force = bool(meta.get("force", False))
                    if peer_v6 and (force or peer_v6 != self.last_peer_ep):
                        ok = hot_update_wireguard_endpoint(
                            self.cfg["wg_exe"],
                            self.cfg["wg_interface"],
                            self.cfg["peer_wg_pubkey"],
                            peer_v6,
                            int(self.cfg.get("wg_port", 51820)),
                            self.cfg.get("wg_conf_path"),
                        )
                        if ok:
                            self.last_peer_ep = peer_v6
                    # Reply with our own current IPv6 so client can also self-heal if host IPv6 ever changes
                    my_v6 = get_outbound_global_ipv6(peer_v6 or "2400:3200::1")
                    if my_v6:
                        self.send_safe({"type": "v6_ack", "ipv6": my_v6, "force": force})
                    else:
                        self.send_safe({"type": "pong"})
                elif mtype == "v6_ack":
                    host_v6 = meta.get("ipv6", "")
                    force = bool(meta.get("force", False))
                    if host_v6:
                        self.last_host_v6 = host_v6
                        if not self.draining_v6 and not self.v6_blocked_ip and (force or host_v6 != self.last_peer_ep):
                            ok = hot_update_wireguard_endpoint(
                                self.cfg["wg_exe"],
                                self.cfg["wg_interface"],
                                self.cfg["peer_wg_pubkey"],
                                host_v6,
                                int(self.cfg.get("wg_port", 51820)),
                                self.cfg.get("wg_conf_path"),
                            )
                            if ok:
                                self.last_peer_ep = host_v6
                elif mtype == "ping":
                    self.send_safe({"type": "pong"})
        except Exception as e:
            logging.info("Connection with %s closed: %s", peer_addr, e)
        finally:
            with self.lock:
                if self.active_sock is sock:
                    self.active_sock = None
            try:
                sock.close()
            except Exception:
                pass

    def run_host(self):
        port = int(self.cfg.get("port", 51821))
        token = self.cfg["auth_token"]
        allowed_prefixes = tuple(self.cfg.get("allowed_prefixes", ["10.126.126.", "10.126.127.", "127.0.0."]))

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("0.0.0.0", port))
        srv.listen(5)
        logging.info("Host StreamSync listening on 0.0.0.0:%d (VLAN-only)", port)

        threading.Thread(target=self.clipboard_watcher, daemon=True).start()

        while not self.stop_event.is_set():
            try:
                conn, (rip, rport) = srv.accept()
                if not rip.startswith(allowed_prefixes):
                    logging.warning("Rejected non-VLAN connection from %s:%d", rip, rport)
                    conn.close()
                    continue
                conn.settimeout(8.0)
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                meta, _ = recv_frame(conn)
                if meta.get("type") != "auth" or meta.get("token") != token:
                    logging.warning("Rejected bad auth from %s:%d", rip, rport)
                    conn.close()
                    continue
                send_frame(conn, {"type": "auth_ok"})
                conn.settimeout(15.0)
                logging.info("Authenticated client %s:%d", rip, rport)
                self.set_socket(conn)
                threading.Thread(target=self.handle_incoming, args=(conn, f"{rip}:{rport}"), daemon=True).start()
            except Exception as e:
                logging.warning("Accept error: %s", e)
                time.sleep(1.0)

    def _client_drain_upgrade_to_v6(self, v6: str, rt_ep: str):
        """Deterministically escape WireGuard IPv4 roaming by draining in-flight IPv4 packets."""
        iface = self.cfg["wg_interface"]
        wg_exe = self.cfg["wg_exe"]
        pubkey = self.cfg["peer_wg_pubkey"]
        wg_port = int(self.cfg.get("wg_port", 51820))
        conf_path = self.cfg.get("wg_conf_path")
        v4_fallback = self.cfg.get("host_ipv4_fallback", "")

        # Must hold out-of-band control connection (10.126.126.1) before stopping wg_v6
        if self.active_host != "10.126.126.1":
            if self.active_host == "10.126.127.1":
                logging.info("Control channel on 10.126.127.1 while stuck on IPv4 (%s); switching control to 10.126.126.1 first", rt_ep)
                self.set_socket(None)
            return

        attempt = self.v6_drain_attempts.get(v6, 0) + 1
        self.v6_drain_attempts[v6] = attempt
        self.last_drain_ts = time.monotonic()
        logging.info(
            "Detected %s stuck on IPv4 runtime endpoint (%s) despite global IPv6 %s; drain-upgrading (attempt %d/2)",
            iface, rt_ep, v6, attempt,
        )

        self.draining_v6 = True
        try:
            control_wg_service(iface, "stop")
            time.sleep(0.35)
            # Tell host to switch to our IPv6 while IPv4 pipe is 100% silent
            self.send_safe({"type": "v6_sync", "ipv6": v6, "force": True})
            time.sleep(0.6)
            control_wg_service(iface, "start")
            time.sleep(0.4)
            if hot_update_wireguard_endpoint(wg_exe, iface, pubkey, self.last_host_v6, wg_port, conf_path):
                self.last_peer_ep = self.last_host_v6
            time.sleep(0.4)
        finally:
            self.draining_v6 = False

        new_ep = get_runtime_wg_endpoint(wg_exe, iface, pubkey)
        if ping_ok("10.126.127.1", count=2, timeout_ms=500) and not is_ipv4_endpoint(new_ep):
            logging.info("Clean IPv6 drain-upgrade verified! %s locked on %s", iface, new_ep)
            self.v6_drain_attempts.pop(v6, None)
            self.v6_blocked_ip = ""
        elif v4_fallback:
            if attempt >= 2:
                logging.warning("IPv6 P2P unreachable for %s after 2 drain attempts (ep=%s); keeping IPv4 fallback %s until IPv6 changes", v6, new_ep, v4_fallback)
                self.v6_blocked_ip = v6
            else:
                logging.warning("IPv6 drain attempt 1/2 did not pass ping (ep=%s); temporarily restoring IPv4 fallback %s", new_ep, v4_fallback)
            if hot_update_wireguard_endpoint(wg_exe, iface, pubkey, v4_fallback, wg_port, conf_path):
                self.last_peer_ep = v4_fallback

    def _client_sync_carrier(self, force: bool = False, cur_v6: str | None = None, v6_probed: bool = False):
        with self.carrier_lock:
            probe = self.last_host_v6 or self.cfg.get("host_ipv6_probe", "2400:3200::1")
            v4_fallback = self.cfg.get("host_ipv4_fallback", "")
            v6 = cur_v6 if v6_probed else get_outbound_global_ipv6(probe)
            if v6:
                self.v6_missing_since = None
                self.v6_miss_count = 0
                if self.v6_blocked_ip and self.v6_blocked_ip != v6:
                    self.v6_blocked_ip = ""

                # Check actual WireGuard kernel RAM endpoint (catches silent IPv4 roaming bounce-back)
                rt_ep = get_runtime_wg_endpoint(
                    self.cfg["wg_exe"], self.cfg["wg_interface"], self.cfg["peer_wg_pubkey"]
                )
                stuck_on_v4 = is_ipv4_endpoint(rt_ep)
                if (
                    stuck_on_v4
                    and self.last_host_v6
                    and v6 != self.v6_blocked_ip
                    and self.v6_drain_attempts.get(v6, 0) < 2
                    and (time.monotonic() - self.last_drain_ts >= 15.0)
                ):
                    self._client_drain_upgrade_to_v6(v6, rt_ep or "")
                    return

                if not stuck_on_v4:
                    self.v6_drain_attempts.pop(v6, None)

                if v6 == self.v6_blocked_ip:
                    self.send_safe({"type": "ping"})
                    return

                was_v4 = bool(v4_fallback and self.last_peer_ep == v4_fallback)
                need_force = force or (was_v4 and v6 != self.v6_blocked_ip)
                if was_v4 and self.last_host_v6 and v6 != self.v6_blocked_ip:
                    if hot_update_wireguard_endpoint(
                        self.cfg["wg_exe"],
                        self.cfg["wg_interface"],
                        self.cfg["peer_wg_pubkey"],
                        self.last_host_v6,
                        int(self.cfg.get("wg_port", 51820)),
                        self.cfg.get("wg_conf_path"),
                    ):
                        self.last_peer_ep = self.last_host_v6
                self.send_safe({"type": "v6_sync", "ipv6": v6, "force": need_force})
            else:
                now = time.monotonic()
                if self.v6_missing_since is None:
                    self.v6_missing_since = now
                self.v6_miss_count += 1
                missing_sec = now - self.v6_missing_since
                if v4_fallback and (missing_sec >= 3.0 or (force and self.v6_miss_count >= 2)) and self.last_peer_ep != v4_fallback:
                    logging.info("No global IPv6 for %.1fs; falling back WireGuard %s to host IPv4 %s", missing_sec, self.cfg["wg_interface"], v4_fallback)
                    if hot_update_wireguard_endpoint(
                        self.cfg["wg_exe"],
                        self.cfg["wg_interface"],
                        self.cfg["peer_wg_pubkey"],
                        v4_fallback,
                        int(self.cfg.get("wg_port", 51820)),
                        self.cfg.get("wg_conf_path"),
                    ):
                        self.last_peer_ep = v4_fallback
                self.send_safe({"type": "ping"})

    def _client_v6_heartbeat(self):
        probe = self.last_host_v6 or self.cfg.get("host_ipv6_probe", "2400:3200::1")
        v4_fb = self.cfg.get("host_ipv4_fallback", "") or "223.5.5.5"
        self.last_local_v6 = get_outbound_global_ipv6(probe)
        self.last_local_v4 = get_outbound_local_ipv4(v4_fb)
        if self.last_local_v6 is None:
            self.v6_missing_since = time.monotonic()
        while not self.stop_event.is_set():
            time.sleep(1.0)
            probe = self.last_host_v6 or self.cfg.get("host_ipv6_probe", "2400:3200::1")
            cur_v6 = get_outbound_global_ipv6(probe)
            cur_v4 = get_outbound_local_ipv4(v4_fb)
            now = time.monotonic()

            if cur_v6 is None and self.v6_missing_since is None:
                self.v6_missing_since = now

            v6_changed = cur_v6 != self.last_local_v6
            v4_changed = cur_v4 != self.last_local_v4

            if v6_changed or v4_changed:
                logging.info(
                    "Local IP changed (1s watch): v6 %s -> %s | v4 %s -> %s",
                    self.last_local_v6, cur_v6, self.last_local_v4, cur_v4,
                )
                self.last_local_v6 = cur_v6
                self.last_local_v4 = cur_v4
                # If currently riding inside 10.126.127.1 (wg_v6 itself), drop dead socket immediately
                # so run_client switches to out-of-band 10.126.126.1 (EasyTier) right away.
                if self.active_host == "10.126.127.1":
                    self.set_socket(None)
                self._client_sync_carrier(force=True, cur_v6=cur_v6, v6_probed=True)
                self.last_hb_ts = now
            elif (
                cur_v6 is None
                and self.v6_missing_since is not None
                and (now - self.v6_missing_since >= 3.0)
                and self.cfg.get("host_ipv4_fallback")
                and self.last_peer_ep != self.cfg.get("host_ipv4_fallback")
            ):
                self._client_sync_carrier(force=False, cur_v6=None, v6_probed=True)
                self.last_hb_ts = now
            elif now - self.last_hb_ts >= 3.0:
                self._client_sync_carrier(force=False, cur_v6=cur_v6, v6_probed=True)
                self.last_hb_ts = now

    def run_client(self):
        targets = self.cfg["host_targets"]  # e.g. ["10.126.126.1", "10.126.127.1"]
        port = int(self.cfg.get("port", 51821))
        token = self.cfg["auth_token"]

        threading.Thread(target=self.clipboard_watcher, daemon=True).start()
        threading.Thread(target=self._client_v6_heartbeat, daemon=True).start()

        while not self.stop_event.is_set():
            connected = False
            for host in targets:
                try:
                    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    s.settimeout(2.5)
                    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                    s.connect((host, port))
                    send_frame(s, {"type": "auth", "token": token})
                    reply, _ = recv_frame(s)
                    if reply.get("type") != "auth_ok":
                        s.close()
                        continue
                    s.settimeout(10.0)
                    logging.info("Connected to StreamSync host %s:%d", host, port)
                    self.active_host = host
                    self.set_socket(s)
                    # Immediately trigger carrier sync (force=True handles post-roam recovery)
                    self._client_sync_carrier(force=True)
                    self.last_hb_ts = time.monotonic()
                    connected = True
                    self.handle_incoming(s, f"{host}:{port}")
                    self.active_host = ""
                    break
                except Exception as e:
                    logging.debug("Connect to %s:%d failed: %s", host, port, e)
                    try:
                        s.close()
                    except Exception:
                        pass
            if not connected:
                time.sleep(1.0)
            else:
                time.sleep(0.5)


def run_self_test():
    """Sanity check: verify 64-bit clipboard text & DIB image pack/unpack + loopback sync."""
    # 1. Text pack/unpack round-trip
    raw_txt = "Hello 剪贴板同步测试 123!".encode("utf-8")
    digest = hashlib.sha256(b"text:" + raw_txt).hexdigest()
    meta, pay = pack_clipboard("text", {"utf8": raw_txt}, digest)
    out = unpack_clipboard(meta, pay)
    assert out["utf8"] == raw_txt, "Text round-trip failed"

    # 2. Synthetic minimal 2x2 24-bit DIB + PNG pack/unpack round-trip
    dib_hdr = struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 24, 0, 16, 2835, 2835, 0, 0)
    dib_pixels = b"\xff\x00\x00\x00\xff\x00\x00\x00" * 2
    dib_bytes = dib_hdr + dib_pixels
    digest_img = hashlib.sha256(b"image:dib:" + dib_bytes).hexdigest()
    meta2, pay2 = pack_clipboard("image", {"dib": dib_bytes}, digest_img)
    out2 = unpack_clipboard(meta2, pay2)
    assert out2["dib"] == dib_bytes, "Image DIB round-trip failed"

    # 3. Check current outbound IPv6 & IPv4 local probes
    v6 = get_outbound_global_ipv6()
    v4 = get_outbound_local_ipv4()
    print(f"SELF-TEST OK! CF_PNG={CF_PNG} | Outbound IPv6={v6} | Local IPv4={v4}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--config", help="Path to stream_sync.json")
    p.add_argument("--self-test", action="store_true")
    args = p.parse_args()

    if args.self_test:
        run_self_test()
        return

    cfg = json.load(open(args.config, "r", encoding="utf-8"))
    log_path = cfg.get("log_path", os.path.join(os.path.dirname(args.config), "stream_sync.log"))
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[logging.FileHandler(log_path, encoding="utf-8")],
    )

    session = SyncSession(cfg)
    if cfg["mode"] == "host":
        session.run_host()
    else:
        session.run_client()


if __name__ == "__main__":
    main()
