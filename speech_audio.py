"""Decode speech with FFmpeg instead of PyAV's version-sensitive audio API."""
import subprocess
import numpy as np


def pcm16k(path):
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-vn",
         "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"],
        capture_output=True, timeout=180,
    )
    if result.returncode or not result.stdout or len(result.stdout) % 2:
        raise RuntimeError("FFmpeg could not decode the source speech")
    return np.frombuffer(result.stdout, dtype="<i2").astype(np.float32) / 32768.0
