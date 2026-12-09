"""Giọng đọc VieNeu-TTS (mã nguồn mở, Apache 2.0, chạy trên CPU) và mã hoá MP3.

Bản sao của pipeline/voice.py trong kho tin-moi (riêng tư). Sửa ở đó thì chép sang đây.
Thư viện nặng (onnxruntime...) nên KHÔNG nằm trong requirements.txt: chỉ cài
(requirements-tts.txt) khi thật sự cần tạo giọng, để các lần chạy khác không chậm.
"""
from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)

REQ_FILE = Path(__file__).resolve().parent.parent / "requirements-tts.txt"
MODEL_SR = 48_000   # VieNeu v3 Turbo xuất 48 kHz
OUT_SR = 24_000     # MP3 24 kHz mono 48 kbps: đủ rõ cho giọng nói, file nhỏ
KBPS = 48

_engine = None


def ensure_installed() -> None:
    try:
        import lameenc  # noqa: F401
        import vieneu  # noqa: F401
    except ImportError:
        log.info("  cài thư viện giọng đọc (%s)...", REQ_FILE.name)
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", str(REQ_FILE)], check=True)


def engine():
    """Nạp mô hình một lần (~10 giây, tự tải từ Hugging Face lần đầu)."""
    global _engine
    if _engine is None:
        ensure_installed()
        from vieneu import Vieneu

        _engine = Vieneu()
    return _engine


class Mp3Stream:
    """Mã hoá dần từng đoạn âm thanh float32 48 kHz thành MP3 (để phát trực tuyến)."""

    def __init__(self):
        import lameenc

        self.enc = lameenc.Encoder()
        self.enc.set_bit_rate(KBPS)
        self.enc.set_in_sample_rate(OUT_SR)
        self.enc.set_channels(1)
        self.enc.set_quality(2)

    def feed(self, wav) -> bytes:
        import numpy as np
        import soxr

        if wav is None or len(wav) == 0:
            return b""
        pcm = soxr.resample(np.asarray(wav, dtype=np.float32), MODEL_SR, OUT_SR)
        pcm = (np.clip(pcm, -1.0, 1.0) * 32767).astype("<i2").tobytes()
        return bytes(self.enc.encode(pcm))

    def close(self) -> bytes:
        return bytes(self.enc.flush())


def silence(seconds: float):
    import numpy as np

    return np.zeros(int(MODEL_SR * seconds), dtype=np.float32)


def synth_mp3(segments: list[str], voice: str, pause_s: float = 0.6) -> bytes:
    """Đọc các đoạn văn liên tiếp (nghỉ pause_s giữa các đoạn) → một file MP3."""
    tts = engine()
    mp3 = Mp3Stream()
    out = bytearray()
    for i, text in enumerate(segments):
        if i:
            out += mp3.feed(silence(pause_s))
        out += mp3.feed(tts.infer(text, voice=voice))
    out += mp3.close()
    return bytes(out)
