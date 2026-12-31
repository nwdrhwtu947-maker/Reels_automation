"""Optional backup from creator-supplied GitHub Release assets."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from functools import lru_cache

TAG = "podcast-inbox"
PREFIX = "inbox_"


@lru_cache(maxsize=1)
def _cache():
    return tempfile.TemporaryDirectory()


def _assets():
    result = subprocess.run(
        ["gh", "release", "view", TAG, "--json", "assets"],
        capture_output=True, text=True, timeout=30,
    )
    if result.returncode:
        print("No accessible podcast-inbox release.")
        return []
    return [a for a in json.loads(result.stdout)["assets"]
            if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*\.mp4", a["name"], re.I)]


def _file(name):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*\.mp4", name, re.I):
        raise ValueError("Invalid inbox name")
    path = Path(_cache().name) / name
    if not path.exists():
        part = path.with_suffix(".part")
        subprocess.run(["gh", "release", "download", TAG, "--pattern", name,
                        "--output", str(part), "--clobber"],
                       check=True, capture_output=True, timeout=300)
        part.replace(path)
    return str(path)


def extract(path, start, duration, output):
    subprocess.run([
        "ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-ss", str(start),
        "-protocol_whitelist", "file", "-f", "mov", "-i", path, "-t", str(duration),
        "-map", "0:v:0", "-map", "0:a:0", "-c:v", "libx264", "-preset", "veryfast",
        "-c:a", "aac", output,
    ], check=True, timeout=300)


def section(video_id, start, end, output):
    extract(_file(video_id[len(PREFIX):]), start, end-start, output)
    return start


def backup(posted, mood, transcribe):
    if not (os.getenv("GITHUB_ACTIONS") and os.getenv("GH_TOKEN")):
        return []
    try:
        assets = _assets()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print("Inbox lookup failed:", type(exc).__name__)
        return []
    attempts = 0
    for asset in assets:
        name = asset["name"]
        vid = PREFIX + name
        used = [p.split(":", 1)[1] for p in posted if p.startswith(vid + ":")]
        if vid in posted or len(used) >= 5:
            continue
        attempts += 1
        try:
            audio = str(Path(_cache().name) / "speech.wav")
            subprocess.run([
                "ffmpeg", "-nostdin", "-loglevel", "error", "-y",
                "-protocol_whitelist", "file", "-f", "mov", "-i", _file(name),
                "-t", "360", "-vn", "-ar", "16000", "-ac", "1", audio,
            ], check=True, timeout=120)
            transcript = transcribe(audio)
            if len(transcript) > 1000:
                print("Using podcast-inbox MP4 with Whisper")
                creator, _, title = Path(name).stem.partition("--")
                return [dict(creator=creator.replace("_", " "), video_id=vid,
                             title=(title or creator).replace("_", " "),
                             transcript=transcript, used_ts=used, target_mood=mood)]
            print("Inbox speech too short")
        except Exception as exc:
            print("Inbox processing failed:", type(exc).__name__)
        if attempts >= 3:
            break
    return []
