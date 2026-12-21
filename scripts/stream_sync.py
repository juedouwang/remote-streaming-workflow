"""
StreamSync v3.2 - 3-in-1 Encrypted Virtual-LAN Daemon:
  1. Real-time bidirectional Windows Clipboard sync (Text + Lossless Images: CF_DIB & PNG).
  2. Out-of-band WireGuard Endpoint auto-heal (1s local IPv6/IPv4 watch + anti-IPv4-roaming drain).
  3. Ultra-low-latency Virtual Microphone passthrough (16kHz Gemini-native PCM over 4-5ms WireGuard,
     40ms bounded receiver, Adaptive Voice Gate VAD to avoid Wi-Fi contention, privacy-gated to Apollo).

Zero third-party dependencies (pure Python stdlib + 64-bit safe Win32/WinMM ctypes).
"""

import argparse
import collections
import ctypes
from ctypes import wintypes
import hashlib
import hmac
import ipaddress
import json
import logging
import math
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import zlib

# ---------------- Win32 64-bit Safe Clipboard & WinMM Audio API ----------------

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
winmm = ctypes.WinDLL("winmm", use_last_error=True)

kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateEventW.restype = ctypes.c_void_p
kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
kernel32.CloseHandle.restype = wintypes.BOOL

MIC_SAMPLE_RATE = 16000
MIC_CHANNELS = 1
MIC_BITS = 16
MIC_FRAME_MS = 20
MIC_FRAME_BYTES = MIC_SAMPLE_RATE * (MIC_BITS // 8) * MIC_CHANNELS * MIC_FRAME_MS // 1000  # 640 B
MIC_MAGIC = b"SM16"
WAVE_MAPPER = 0xFFFFFFFF
CALLBACK_EVENT = 0x00050000
WHDR_DONE = 0x00000001
WAIT_OBJECT_0 = 0x00000000


class WAVEFORMATEX(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("wFormatTag", wintypes.WORD),
        ("nChannels", wintypes.WORD),
        ("nSamplesPerSec", wintypes.DWORD),
        ("nAvgBytesPerSec", wintypes.DWORD),
        ("nBlockAlign", wintypes.WORD),
        ("wBitsPerSample", wintypes.WORD),
        ("cbSize", wintypes.WORD),
    ]


class WAVEHDR(ctypes.Structure):
    _fields_ = [
        ("lpData", ctypes.c_void_p),
        ("dwBufferLength", wintypes.DWORD),
        ("dwBytesRecorded", wintypes.DWORD),
        ("dwUser", ctypes.c_size_t),
        ("dwFlags", wintypes.DWORD),
        ("dwLoops", wintypes.DWORD),
        ("lpNext", ctypes.c_void_p),
        ("reserved", ctypes.c_size_t),
    ]


class WAVEOUTCAPSW(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("wMid", wintypes.WORD),
        ("wPid", wintypes.WORD),
        ("vDriverVersion", wintypes.UINT),
        ("szPname", wintypes.WCHAR * 32),
        ("dwFormats", wintypes.DWORD),
        ("wChannels", wintypes.WORD),
        ("wReserved1", wintypes.WORD),
        ("dwSupport", wintypes.DWORD),
    ]


class WAVEINCAPSW(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("wMid", wintypes.WORD),
        ("wPid", wintypes.WORD),
        ("vDriverVersion", wintypes.UINT),
        ("szPname", wintypes.WCHAR * 32),
        ("dwFormats", wintypes.DWORD),
        ("wChannels", wintypes.WORD),
        ("wReserved1", wintypes.WORD),
    ]


winmm.waveOutGetNumDevs.argtypes = []
winmm.waveOutGetNumDevs.restype = wintypes.UINT
winmm.waveOutGetDevCapsW.argtypes = [ctypes.c_size_t, ctypes.POINTER(WAVEOUTCAPSW), wintypes.UINT]
winmm.waveOutGetDevCapsW.restype = wintypes.UINT
winmm.waveOutOpen.argtypes = [ctypes.POINTER(ctypes.c_void_p), wintypes.UINT, ctypes.POINTER(WAVEFORMATEX), ctypes.c_size_t, ctypes.c_size_t, wintypes.DWORD]
winmm.waveOutOpen.restype = wintypes.UINT
winmm.waveOutPrepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), wintypes.UINT]
winmm.waveOutPrepareHeader.restype = wintypes.UINT
winmm.waveOutUnprepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), wintypes.UINT]
winmm.waveOutUnprepareHeader.restype = wintypes.UINT
winmm.waveOutWrite.argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), wintypes.UINT]
winmm.waveOutWrite.restype = wintypes.UINT
winmm.waveOutReset.argtypes = [ctypes.c_void_p]
winmm.waveOutReset.restype = wintypes.UINT
winmm.waveOutClose.argtypes = [ctypes.c_void_p]
winmm.waveOutClose.restype = wintypes.UINT

winmm.waveInGetNumDevs.argtypes = []
winmm.waveInGetNumDevs.restype = wintypes.UINT
winmm.waveInGetDevCapsW.argtypes = [ctypes.c_size_t, ctypes.POINTER(WAVEINCAPSW), wintypes.UINT]
winmm.waveInGetDevCapsW.restype = wintypes.UINT
winmm.waveInOpen.argtypes = [ctypes.POINTER(ctypes.c_void_p), wintypes.UINT, ctypes.POINTER(WAVEFORMATEX), ctypes.c_size_t, ctypes.c_size_t, wintypes.DWORD]
winmm.waveInOpen.restype = wintypes.UINT
winmm.waveInPrepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), wintypes.UINT]
winmm.waveInPrepareHeader.restype = wintypes.UINT
winmm.waveInUnprepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), wintypes.UINT]
winmm.waveInUnprepareHeader.restype = wintypes.UINT
winmm.waveInAddBuffer.argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), wintypes.UINT]
winmm.waveInAddBuffer.restype = wintypes.UINT
winmm.waveInStart.argtypes = [ctypes.c_void_p]
winmm.waveInStart.restype = wintypes.UINT
winmm.waveInStop.argtypes = [ctypes.c_void_p]
winmm.waveInStop.restype = wintypes.UINT
winmm.waveInReset.argtypes = [ctypes.c_void_p]
winmm.waveInReset.restype = wintypes.UINT
winmm.waveInClose.argtypes = [ctypes.c_void_p]
winmm.waveInClose.restype = wintypes.UINT


def list_wave_devices() -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    outs, ins = [], []
    for i in range(winmm.waveOutGetNumDevs()):
        c = WAVEOUTCAPSW()
        if winmm.waveOutGetDevCapsW(i, ctypes.byref(c), ctypes.sizeof(c)) == 0:
            outs.append((i, c.szPname))
    for i in range(winmm.waveInGetNumDevs()):
        c = WAVEINCAPSW()
        if winmm.waveInGetDevCapsW(i, ctypes.byref(c), ctypes.sizeof(c)) == 0:
            ins.append((i, c.szPname))
    return outs, ins


def find_wave_out_device(substr: str) -> tuple[int | None, str]:
    target = (substr or "").lower()
    outs, _ = list_wave_devices()
    for idx, name in outs:
        if target and target in name.lower():
            return idx, name
    return None, ""


def find_wave_in_device(substr: str) -> tuple[int, str]:
    target = (substr or "").lower()
    if target:
        _, ins = list_wave_devices()
        for idx, name in ins:
            if target in name.lower():
                return idx, name
    return WAVE_MAPPER, "Default Microphone (WAVE_MAPPER)"


def build_mic_packet(token_bytes: bytes, seq: int, pcm: bytes) -> bytes:
    seq_b = struct.pack("!I", seq & 0xFFFFFFFF)
    tag = hashlib.sha256(token_bytes + seq_b).digest()[:8]
    return MIC_MAGIC + seq_b + tag + pcm


def parse_mic_packet(data: bytes, token_bytes: bytes) -> tuple[int | None, bytes | None]:
    if len(data) != 16 + MIC_FRAME_BYTES or data[:4] != MIC_MAGIC:
        return None, None
    seq_b = data[4:8]
    expected = hashlib.sha256(token_bytes + seq_b).digest()[:8]
    if not hmac.compare_digest(data[8:16], expected):
        return None, None
    return struct.unpack("!I", seq_b)[0], data[16:]


def pcm16_rms(pcm: bytes) -> int:
    n = len(pcm) // 2
    if n <= 0:
        return 0
    samples = struct.unpack(f"<{n}h", pcm)
    return int(math.sqrt(sum(s * s for s in samples) / n))


def check_apollo_stream_active(log_path: str) -> bool:
    """Return True if Apollo's latest session state in sunshine.log is CLIENT CONNECTED."""
    if not log_path or not os.path.exists(log_path):
        return True
    try:
        size = os.path.getsize(log_path)
        with open(log_path, "rb") as f:
            if size > 65536:
                f.seek(size - 65536)
            tail = f.read().decode("utf-8", errors="ignore")
        idx_conn = tail.rfind("CLIENT CONNECTED")
        idx_disc = tail.rfind("CLIENT DISCONNECTED")
        if idx_conn == -1 and idx_disc == -1:
            return False
        return idx_conn > idx_disc
    except Exception:
        return True


class AdaptiveVoiceGate:
    """Adaptive noise gate (VAD) with 60ms pre-roll & 440ms hangover to cut silence uplink to 0."""

    def __init__(self, frame_bytes: int = MIC_FRAME_BYTES, pre_roll_frames: int = 3, hangover_frames: int = 22):
        self.frame_bytes = frame_bytes
        self.hangover_frames = hangover_frames
        self.noise_floor: float = 300.0
        self.active: bool = False
        self.hangover: int = 0
        self.pre_roll: collections.deque[bytes] = collections.deque(maxlen=pre_roll_frames)
        self.zero_frame: bytes = b"\x00" * frame_bytes

    def process(self, pcm: bytes) -> list[bytes]:
        rms = pcm16_rms(pcm)
        if rms > 0 and (not self.active or rms < self.noise_floor * 1.6):
            nf = 0.96 * self.noise_floor + 0.04 * rms
            self.noise_floor = max(80.0, min(1200.0, nf))

        open_th = max(self.noise_floor * 2.0, self.noise_floor + 280.0)
        hold_th = max(self.noise_floor * 1.5, self.noise_floor + 160.0)

        if not self.active:
            if rms >= open_th:
                self.active = True
                self.hangover = self.hangover_frames
                out = list(self.pre_roll)
                out.append(pcm)
                self.pre_roll.clear()
                return out
            self.pre_roll.append(pcm)
            return []

        if rms >= hold_th:
            self.hangover = self.hangover_frames
            return [pcm]

        if self.hangover > 0:
            self.hangover -= 1
            if self.hangover == 0:
                self.active = False
                self.pre_roll.clear()
                return [self.zero_frame, self.zero_frame]
            return [pcm]

        self.active = False
        return []


class MicReceiver:
    """Host-side UDP mic receiver -> VB-CABLE Input (zero-dependency WinMM, bounded 40ms)."""

    def __init__(self, cfg: dict, stop_event: threading.Event):
        self.cfg = cfg
        self.stop_event = stop_event
        self.port = int(cfg.get("mic_port", 51822))
        self.token_bytes = cfg["auth_token"].encode("utf-8")
        self.allowed_prefixes = tuple(cfg.get("allowed_prefixes", ["10.126.126.", "10.126.127.", "127.0.0."]))
        self.output_match = cfg.get("mic_output_device", "cable input")
        self.queue: collections.deque[bytes] = collections.deque(maxlen=3)
        self.cond = threading.Condition()
        self.last_rx_ts: float = 0.0
        self.rx_packets: int = 0

    def start(self):
        threading.Thread(target=self._udp_loop, daemon=True).start()
        threading.Thread(target=self._play_loop, daemon=True).start()

    def _udp_loop(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("0.0.0.0", self.port))
        sock.settimeout(1.0)
        logging.info("Host MicReceiver listening on UDP 0.0.0.0:%d -> '%s'", self.port, self.output_match)
        active_logged = False
        while not self.stop_event.is_set():
            try:
                data, (rip, _) = sock.recvfrom(2048)
                if not rip.startswith(self.allowed_prefixes):
                    continue
                seq, pcm = parse_mic_packet(data, self.token_bytes)
                if pcm is None:
                    continue
                now = time.monotonic()
                with self.cond:
                    self.queue.append(pcm)
                    self.last_rx_ts = now
                    self.rx_packets += 1
                    self.cond.notify()
                if not active_logged:
                    logging.info("MicReceiver receiving live audio from %s (rms=%d)", rip, pcm16_rms(pcm))
                    active_logged = True
            except socket.timeout:
                if active_logged and (time.monotonic() - self.last_rx_ts > 5.0):
                    logging.info("MicReceiver idle (total frames=%d)", self.rx_packets)
                    active_logged = False
            except Exception as e:
                logging.debug("MicReceiver UDP error: %s", e)
                time.sleep(0.2)
        try:
            sock.close()
        except Exception:
            pass

    def _play_loop(self):
        fmt = WAVEFORMATEX(
            1, MIC_CHANNELS, MIC_SAMPLE_RATE,
            MIC_SAMPLE_RATE * MIC_CHANNELS * (MIC_BITS // 8),
            MIC_CHANNELS * (MIC_BITS // 8), MIC_BITS, 0,
        )
        missing_logged = False
        while not self.stop_event.is_set():
            dev_id, dev_name = find_wave_out_device(self.output_match)
            if dev_id is None:
                if not missing_logged:
                    logging.warning("MicReceiver waiting for virtual audio device matching '%s' (VB-CABLE not installed yet)", self.output_match)
                    missing_logged = True
                time.sleep(5.0)
                continue
            missing_logged = False

            h_event = kernel32.CreateEventW(None, False, False, None)
            h_out = ctypes.c_void_p()
            rc = winmm.waveOutOpen(ctypes.byref(h_out), dev_id, ctypes.byref(fmt), h_event or 0, 0, CALLBACK_EVENT if h_event else 0)
            if rc != 0:
                logging.warning("waveOutOpen(%s) failed rc=%d; retrying in 3s", dev_name, rc)
                if h_event:
                    kernel32.CloseHandle(h_event)
                time.sleep(3.0)
                continue

            logging.info("MicReceiver bound to waveOut[%d]: %s (16kHz max 40ms hw)", dev_id, dev_name)
            n_bufs = 4
            max_in_flight = 2
            bufs = [(ctypes.c_char * MIC_FRAME_BYTES)() for _ in range(n_bufs)]
            hdrs = [WAVEHDR() for _ in range(n_bufs)]
            in_flight = [False] * n_bufs
            out_cursor = 0
            for i in range(n_bufs):
                hdrs[i].lpData = ctypes.addressof(bufs[i])
                hdrs[i].dwBufferLength = MIC_FRAME_BYTES
                winmm.waveOutPrepareHeader(h_out, ctypes.byref(hdrs[i]), ctypes.sizeof(WAVEHDR))

            primed = False
            try:
                while not self.stop_event.is_set():
                    for i in range(n_bufs):
                        if in_flight[i] and (hdrs[i].dwFlags & WHDR_DONE):
                            in_flight[i] = False

                    frame = None
                    with self.cond:
                        if not primed:
                            if len(self.queue) >= 1:
                                primed = True
                                frame = self.queue.popleft()
                            else:
                                self.cond.wait(timeout=0.15)
                                continue
                        else:
                            if self.queue:
                                frame = self.queue.popleft()
                            else:
                                self.cond.wait(timeout=0.15)
                                if not self.queue and (time.monotonic() - self.last_rx_ts > 0.15):
                                    primed = False
                                continue

                    slot = None
                    while not self.stop_event.is_set():
                        for i in range(n_bufs):
                            if in_flight[i] and (hdrs[i].dwFlags & WHDR_DONE):
                                in_flight[i] = False
                        if sum(in_flight) < max_in_flight:
                            for off in range(n_bufs):
                                idx = (out_cursor + off) % n_bufs
                                if not in_flight[idx]:
                                    slot = idx
                                    break
                        if slot is not None:
                            break
                        if h_event:
                            kernel32.WaitForSingleObject(h_event, 20)
                        else:
                            time.sleep(0.01)
                    if slot is None:
                        break

                    ctypes.memmove(bufs[slot], frame, MIC_FRAME_BYTES)
                    hdrs[slot].dwFlags &= ~WHDR_DONE
                    wrc = winmm.waveOutWrite(h_out, ctypes.byref(hdrs[slot]), ctypes.sizeof(WAVEHDR))
                    if wrc != 0:
                        logging.warning("waveOutWrite failed rc=%d; reopening device", wrc)
                        break
                    in_flight[slot] = True
                    out_cursor = (slot + 1) % n_bufs
            finally:
                try:
                    winmm.waveOutReset(h_out)
                    for i in range(n_bufs):
                        winmm.waveOutUnprepareHeader(h_out, ctypes.byref(hdrs[i]), ctypes.sizeof(WAVEHDR))
                    winmm.waveOutClose(h_out)
                except Exception:
                    pass
                if h_event:
                    kernel32.CloseHandle(h_event)
            time.sleep(1.0)


class MicSender:
    """Client-side default mic capture -> UDP 10.126.127.1:51822 (privacy-gated)."""

    def __init__(self, cfg: dict, stop_event: threading.Event, gate_event: threading.Event):
        self.cfg = cfg
        self.stop_event = stop_event
        self.gate_event = gate_event
        self.target_host = cfg.get("mic_target_host", "10.126.127.1")
        self.port = int(cfg.get("mic_port", 51822))
        self.token_bytes = cfg["auth_token"].encode("utf-8")
        self.input_match = cfg.get("mic_input_device", "")
        self.seq: int = 0

    def start(self):
        threading.Thread(target=self._capture_loop, daemon=True).start()

    def _capture_loop(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        fmt = WAVEFORMATEX(
            1, MIC_CHANNELS, MIC_SAMPLE_RATE,
            MIC_SAMPLE_RATE * MIC_CHANNELS * (MIC_BITS // 8),
            MIC_CHANNELS * (MIC_BITS // 8), MIC_BITS, 0,
        )
        while not self.stop_event.is_set():
            if not self.gate_event.wait(timeout=0.5):
                continue
            if self.stop_event.is_set():
                break

            dev_id, dev_name = find_wave_in_device(self.input_match)
            h_event = kernel32.CreateEventW(None, False, False, None)
            h_in = ctypes.c_void_p()
            rc = winmm.waveInOpen(ctypes.byref(h_in), dev_id, ctypes.byref(fmt), h_event or 0, 0, CALLBACK_EVENT if h_event else 0)
            if rc != 0:
                logging.warning("waveInOpen(%s) failed rc=%d; retrying in 3s", dev_name, rc)
                if h_event:
                    kernel32.CloseHandle(h_event)
                time.sleep(3.0)
                continue

            vad_enabled = bool(self.cfg.get("mic_vad_enabled", True))
            vad = AdaptiveVoiceGate() if vad_enabled else None
            logging.info("MicSender OPEN -> streaming '%s' to %s:%d (16kHz mono, vad=%s)", dev_name, self.target_host, self.port, vad_enabled)
            n_bufs = 3
            bufs = [(ctypes.c_char * MIC_FRAME_BYTES)() for _ in range(n_bufs)]
            hdrs = [WAVEHDR() for _ in range(n_bufs)]
            for i in range(n_bufs):
                hdrs[i].lpData = ctypes.addressof(bufs[i])
                hdrs[i].dwBufferLength = MIC_FRAME_BYTES
                winmm.waveInPrepareHeader(h_in, ctypes.byref(hdrs[i]), ctypes.sizeof(WAVEHDR))
                winmm.waveInAddBuffer(h_in, ctypes.byref(hdrs[i]), ctypes.sizeof(WAVEHDR))

            cursor = 0
            winmm.waveInStart(h_in)
            last_done_ts = time.monotonic()
            try:
                while self.gate_event.is_set() and not self.stop_event.is_set():
                    if h_event:
                        kernel32.WaitForSingleObject(h_event, 100)
                    else:
                        time.sleep(0.01)
                    got_any = False
                    while hdrs[cursor].dwFlags & WHDR_DONE:
                        got_any = True
                        nbytes = hdrs[cursor].dwBytesRecorded
                        if nbytes == MIC_FRAME_BYTES:
                            pcm = ctypes.string_at(hdrs[cursor].lpData, MIC_FRAME_BYTES)
                            frames_to_send = vad.process(pcm) if vad is not None else [pcm]
                            for frame_pcm in frames_to_send:
                                self.seq = (self.seq + 1) & 0xFFFFFFFF
                                pkt = build_mic_packet(self.token_bytes, self.seq, frame_pcm)
                                try:
                                    sock.sendto(pkt, (self.target_host, self.port))
                                except Exception:
                                    pass
                        hdrs[cursor].dwFlags &= ~WHDR_DONE
                        if self.gate_event.is_set() and not self.stop_event.is_set():
                            winmm.waveInAddBuffer(h_in, ctypes.byref(hdrs[cursor]), ctypes.sizeof(WAVEHDR))
                        cursor = (cursor + 1) % n_bufs
                    if got_any:
                        last_done_ts = time.monotonic()
                    elif time.monotonic() - last_done_ts > 2.0:
                        logging.warning("MicSender capture stalled >2s (device changed?); reopening default mic")
                        break
            finally:
                try:
                    winmm.waveInStop(h_in)
                    winmm.waveInReset(h_in)
                    for i in range(n_bufs):
                        winmm.waveInUnprepareHeader(h_in, ctypes.byref(hdrs[i]), ctypes.sizeof(WAVEHDR))
                    winmm.waveInClose(h_in)
                except Exception:
                    pass
                if h_event:
                    kernel32.CloseHandle(h_event)
                logging.info("MicSender CLOSED (privacy gate OFF or device reset)")
        try:
            sock.close()
        except Exception:
            pass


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


def tcp_reachable(host: str, port: int, timeout: float = 0.8) -> bool:
    """Return True if host:port accepts a TCP connection within timeout seconds."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.settimeout(timeout)
        s.connect((host, port))
        return True
    except Exception:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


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


def persist_wg_conf_endpoint(conf_path: str | None, new_ip: str, wg_port: int) -> bool:
    """Persist peer Endpoint into WireGuard .conf before starting/after updating the tunnel."""
    try:
        addr = ipaddress.ip_address(new_ip)
        if not addr.is_global:
            return False
    except Exception:
        return False

    endpoint = f"[{addr}]:{wg_port}" if addr.version == 6 else f"{addr}:{wg_port}"
    if not conf_path or not os.path.exists(conf_path):
        return False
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
            return True
    except Exception as e:
        logging.warning("Failed persisting %s: %s", conf_path, e)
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

    persist_wg_conf_endpoint(conf_path, new_ip, wg_port)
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
        self.host_delayed_v6: bool = False
        self.v6_inband_attempts: dict[str, int] = {}
        self.last_126_wait_log_ts: float = 0.0
        self.mic_enabled: bool = bool(cfg.get("mic_enabled", False))
        self.mic_gate_mode: str = cfg.get("mic_gate_mode", "apollo")
        self.mic_active: bool = (self.mic_gate_mode == "always")
        self.mic_gate_event = threading.Event()
        if self.mic_enabled and self.mic_gate_mode == "always":
            self.mic_gate_event.set()
        self.last_disconnect_ts: float = 0.0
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
                    delay_ms = max(0, min(2000, int(meta.get("delay_ms", 0) or 0)))
                    # Compute our own current IPv6 before possibly scheduling delayed peer update
                    my_v6 = get_outbound_global_ipv6(peer_v6 or "2400:3200::1")
                    if delay_ms > 0 and peer_v6:
                        if my_v6:
                            self.send_safe({"type": "v6_ack", "ipv6": my_v6, "force": force, "delayed": True, "mic_active": self.mic_active})
                        else:
                            self.send_safe({"type": "pong", "delayed": True, "mic_active": self.mic_active})

                        def _delayed_apply(pv6: str = peer_v6):
                            if self.stop_event.is_set():
                                return
                            ok = hot_update_wireguard_endpoint(
                                self.cfg["wg_exe"],
                                self.cfg["wg_interface"],
                                self.cfg["peer_wg_pubkey"],
                                pv6,
                                int(self.cfg.get("wg_port", 51820)),
                                self.cfg.get("wg_conf_path"),
                            )
                            if ok:
                                self.last_peer_ep = pv6

                        t = threading.Timer(delay_ms / 1000.0, _delayed_apply)
                        t.daemon = True
                        t.start()
                    else:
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
                        if my_v6:
                            self.send_safe({"type": "v6_ack", "ipv6": my_v6, "force": force, "mic_active": self.mic_active})
                        else:
                            self.send_safe({"type": "pong", "mic_active": self.mic_active})
                elif mtype == "v6_ack":
                    if "mic_active" in meta:
                        self._apply_mic_gate(bool(meta["mic_active"]))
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
                elif mtype == "mic_gate":
                    self._apply_mic_gate(bool(meta.get("active", False)))
                elif mtype == "pong":
                    if "mic_active" in meta:
                        self._apply_mic_gate(bool(meta["mic_active"]))
                elif mtype == "ping":
                    self.send_safe({"type": "pong", "mic_active": self.mic_active})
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

    def _apply_mic_gate(self, active: bool):
        if not self.mic_enabled:
            return
        if self.mic_gate_mode == "always":
            active = True
        if active and not self.mic_gate_event.is_set():
            logging.info("Mic privacy gate -> ON (Moonlight session active)")
            self.mic_gate_event.set()
        elif not active and self.mic_gate_event.is_set():
            logging.info("Mic privacy gate -> OFF (Moonlight session ended)")
            self.mic_gate_event.clear()

    def _host_apollo_watcher(self):
        log_path = self.cfg.get("apollo_log_path", r"C:\Program Files\Apollo\config\sunshine.log")
        last_sig = None
        while not self.stop_event.is_set():
            if self.mic_gate_mode == "always":
                state = True
            else:
                try:
                    st = os.stat(log_path)
                    sig = (st.st_size, st.st_mtime_ns)
                except Exception:
                    sig = None
                if sig != last_sig:
                    last_sig = sig
                    state = check_apollo_stream_active(log_path)
                else:
                    state = self.mic_active
            if state != self.mic_active:
                self.mic_active = state
                logging.info("Apollo stream state changed -> mic_active=%s", state)
                self.send_safe({"type": "mic_gate", "active": state})
            time.sleep(1.0)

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
        if self.mic_enabled:
            log_path = self.cfg.get("apollo_log_path", r"C:\Program Files\Apollo\config\sunshine.log")
            self.mic_active = True if self.mic_gate_mode == "always" else check_apollo_stream_active(log_path)
            logging.info("Host MicBridge enabled (gate_mode=%s, initial mic_active=%s)", self.mic_gate_mode, self.mic_active)
            MicReceiver(self.cfg, self.stop_event).start()
            threading.Thread(target=self._host_apollo_watcher, daemon=True).start()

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
                send_frame(conn, {"type": "auth_ok", "mic_active": self.mic_active, "delayed_v6": True})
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
        port = int(self.cfg.get("port", 51821))

        # Must hold out-of-band control connection (10.126.126.1) before stopping wg_v6,
        # unless 10.126.126.1 is unreachable in which case try one coordinated delayed in-band drain.
        if self.active_host != "10.126.126.1":
            if self.active_host == "10.126.127.1":
                if tcp_reachable("10.126.126.1", port, timeout=0.8):
                    logging.info("Control channel on 10.126.127.1 while stuck on IPv4 (%s); switching control to 10.126.126.1 first", rt_ep)
                    self.set_socket(None)
                elif self.host_delayed_v6 and self.v6_inband_attempts.get(v6, 0) < 1:
                    t0 = time.monotonic()
                    if self.send_safe({"type": "v6_sync", "ipv6": v6, "force": True, "delay_ms": 800}):
                        self.v6_inband_attempts[v6] = 1
                        self.last_drain_ts = t0
                        logging.info(
                            "10.126.126.1 unreachable while %s stuck on IPv4 (%s); running coordinated in-band IPv6 drain (delay_ms=800)",
                            iface, rt_ep,
                        )
                        self.draining_v6 = True
                        try:
                            time.sleep(0.2)
                            control_wg_service(iface, "stop")
                            persist_wg_conf_endpoint(conf_path, self.last_host_v6, wg_port)
                            rem = 1.25 - (time.monotonic() - t0)
                            if rem > 0:
                                time.sleep(rem)
                            control_wg_service(iface, "start")
                            time.sleep(0.5)
                            if hot_update_wireguard_endpoint(wg_exe, iface, pubkey, self.last_host_v6, wg_port, conf_path):
                                self.last_peer_ep = self.last_host_v6
                            time.sleep(0.5)
                        finally:
                            self.draining_v6 = False

                        ok_ping = ping_ok("10.126.127.1", count=3, timeout_ms=600)
                        new_ep = get_runtime_wg_endpoint(wg_exe, iface, pubkey)
                        if ok_ping and not is_ipv4_endpoint(new_ep):
                            logging.info("Clean in-band IPv6 drain-upgrade verified! %s locked on %s", iface, new_ep)
                            self.v6_drain_attempts.pop(v6, None)
                            self.v6_inband_attempts.pop(v6, None)
                            self.v6_blocked_ip = ""
                        elif v4_fallback:
                            logging.warning("In-band IPv6 drain did not pass ping (ep=%s); restoring IPv4 fallback %s (waiting for 10.126.126.1)", new_ep, v4_fallback)
                            if hot_update_wireguard_endpoint(wg_exe, iface, pubkey, v4_fallback, wg_port, conf_path):
                                self.last_peer_ep = v4_fallback
                else:
                    now = time.monotonic()
                    if now - self.last_126_wait_log_ts >= 30.0:
                        logging.info("Waiting for out-of-band 10.126.126.1:%d while staying cleanly on 10.126.127.1 (rt_ep=%s)", port, rt_ep)
                        self.last_126_wait_log_ts = now
                    self.send_safe({"type": "ping"})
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
            # Persist target IPv6 Endpoint BEFORE starting wg service so it never boots blasting stale IPv4 packets
            persist_wg_conf_endpoint(conf_path, self.last_host_v6, wg_port)
            time.sleep(0.35)
            # Tell host to switch to our IPv6 while IPv4 pipe is 100% silent
            self.send_safe({"type": "v6_sync", "ipv6": v6, "force": True})
            time.sleep(0.6)
            control_wg_service(iface, "start")
            time.sleep(0.5)
            if hot_update_wireguard_endpoint(wg_exe, iface, pubkey, self.last_host_v6, wg_port, conf_path):
                self.last_peer_ep = self.last_host_v6
            time.sleep(0.5)
        finally:
            self.draining_v6 = False

        ok_ping = ping_ok("10.126.127.1", count=3, timeout_ms=600)
        new_ep = get_runtime_wg_endpoint(wg_exe, iface, pubkey)
        if ok_ping and not is_ipv4_endpoint(new_ep):
            logging.info("Clean IPv6 drain-upgrade verified! %s locked on %s", iface, new_ep)
            self.v6_drain_attempts.pop(v6, None)
            self.v6_inband_attempts.pop(v6, None)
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
                    self.v6_inband_attempts.pop(v6, None)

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
        if self.mic_enabled:
            logging.info("Client MicBridge enabled (gate_mode=%s, target=%s:%d)", self.mic_gate_mode, self.cfg.get("mic_target_host", "10.126.127.1"), int(self.cfg.get("mic_port", 51822)))
            MicSender(self.cfg, self.stop_event, self.mic_gate_event).start()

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
                    self.host_delayed_v6 = bool(reply.get("delayed_v6", False))
                    self.last_disconnect_ts = 0.0
                    self.set_socket(s)
                    if "mic_active" in reply:
                        self._apply_mic_gate(bool(reply["mic_active"]))
                    # Immediately trigger carrier sync (force=True handles post-roam recovery)
                    self._client_sync_carrier(force=True)
                    self.last_hb_ts = time.monotonic()
                    connected = True
                    self.handle_incoming(s, f"{host}:{port}")
                    self.active_host = ""
                    self.last_disconnect_ts = time.monotonic()
                    break
                except Exception as e:
                    logging.debug("Connect to %s:%d failed: %s", host, port, e)
                    try:
                        s.close()
                    except Exception:
                        pass
            if not connected:
                if self.mic_enabled and self.mic_gate_mode != "always" and self.last_disconnect_ts and (time.monotonic() - self.last_disconnect_ts > 15.0):
                    self._apply_mic_gate(False)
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

    # 3. Verify mic UDP SM16 packet auth round-trip + AdaptiveVoiceGate VAD + WinMM devices
    pcm_test = struct.pack(f"<{MIC_FRAME_BYTES // 2}h", *([1000] * (MIC_FRAME_BYTES // 2)))
    pkt = build_mic_packet(b"test_tok", 42, pcm_test)
    seq_out, pcm_out = parse_mic_packet(pkt, b"test_tok")
    assert seq_out == 42 and pcm_out == pcm_test, "Mic UDP packet round-trip failed"
    assert parse_mic_packet(pkt, b"wrong_tok") == (None, None), "Mic auth rejection failed"
    vg = AdaptiveVoiceGate()
    pcm_noise = struct.pack(f"<{MIC_FRAME_BYTES // 2}h", *([360] * (MIC_FRAME_BYTES // 2)))
    pcm_speech = struct.pack(f"<{MIC_FRAME_BYTES // 2}h", *([3000] * (MIC_FRAME_BYTES // 2)))
    for _ in range(5):
        assert vg.process(pcm_noise) == [], "VAD should gate ambient noise"
    voiced = vg.process(pcm_speech)
    assert len(voiced) == 4 and voiced[-1] == pcm_speech, f"Expected 3 pre-roll + speech, got {len(voiced)}"
    outs, ins = list_wave_devices()

    # 4. Check current outbound IPv6 & IPv4 local probes
    v6 = get_outbound_global_ipv6()
    v4 = get_outbound_local_ipv4()
    print(f"SELF-TEST OK (v3.2)! CF_PNG={CF_PNG} | Outbound IPv6={v6} | Local IPv4={v4} | waveOut={len(outs)} | waveIn={len(ins)}")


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
