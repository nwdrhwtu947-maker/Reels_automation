from speech_audio import pcm16k
import os
import re
import json
import glob
import random
import sys
import podcast_inbox
from importlib.metadata import version, PackageNotFoundError
import math
import tempfile
from collections import Counter
from functools import lru_cache
import subprocess
from datetime import datetime, timezone, timedelta

CHANNELS = [
    ("Raj Shamani", "https://www.youtube.com/@rajshamani/videos"),
    ("BeerBiceps", "https://www.youtube.com/@BeerBiceps/videos"),
    ("Ranveer Allahbadia", "https://www.youtube.com/@RanveerAllahbadia/videos"),
    ("Nikhil Kamath", "https://www.youtube.com/@nikhil.kamath/videos"),
    ("Dostcast", "https://www.youtube.com/@Dostcast/videos"),
    ("Prakhar Ke Pravachan", "https://www.youtube.com/@PrakharKePravachan/videos"),
    ("RealHit", "https://www.youtube.com/@RealHitVideos/videos"),
    ("Think School", "https://www.youtube.com/@ThinkSchool/videos"),
    ("Abhi and Niyu", "https://www.youtube.com/@AbhiandNiyu/videos"),
]

DAILY_MOODS = [
    "money_business",
    "deep_motivation",
    "sad_betrayal",
    "hustle_attitude",
    "funny_roast",
]

POSTED_FILE = "posted_history.json"
DAILY_STATE_FILE = "daily_state.json"
_cookie_dir = tempfile.TemporaryDirectory()
COOKIES_FILE = os.path.join(_cookie_dir.name, "cookies.txt")
_public_ids = set()


def _today_ist():
    ist = timezone(timedelta(hours=5, minutes=30))
    return datetime.now(ist).strftime("%Y-%m-%d")


def load_posted():
    items = set()
    for fname in (POSTED_FILE, "posted.json"):
        if os.path.exists(fname):
            try:
                with open(fname, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, list):
                        items.update(str(x) for x in data)
            except Exception:
                pass
    return sorted(items)


def save_posted(clip_key):
    posted = set(load_posted())
    posted.add(clip_key)
    with open(POSTED_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(posted), f, indent=2)


def load_daily_state():
    today = _today_ist()
    if os.path.exists(DAILY_STATE_FILE):
        try:
            with open(DAILY_STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if data.get("date") == today:
                    return data
        except Exception:
            pass
    return {"date": today, "creators": [], "moods": []}


def save_daily_usage(creator, mood):
    state = load_daily_state()
    if creator not in state["creators"]:
        state["creators"].append(creator)
    if mood not in state["moods"]:
        state["moods"].append(mood)
    with open(DAILY_STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def _setup_cookies():
    raw = os.environ.get("YT_COOKIES", "").strip()
    if not raw:
        print("Public sources: no cookie file configured")
        return False
    raw = raw.lstrip("\ufeff").replace("\r\n", "\n")
    if "\n" not in raw and r"\n" in raw:
        raw = raw.replace(r"\n", "\n").replace(r"\t", "\t")
    if not raw.startswith(("# Netscape HTTP Cookie File", "# HTTP Cookie File")) or not any(
            len(line.split("\t")) == 7 for line in raw.splitlines()):
        print("YT_COOKIES is not Netscape format. Using public sources only.")
        return False
    with open(COOKIES_FILE, "w", encoding="utf-8") as f:
        f.write(raw + "\n")
    return True


def _yt_cmd(has_cookies):
    cmd = [sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-progress"]
    if has_cookies and os.path.exists(COOKIES_FILE):
        cmd += ["--cookies", COOKIES_FILE]
    return cmd


def _fetch_channel_videos(channel_url, limit=10):
    cmd = _yt_cmd(False) + [
        "--flat-playlist", "--dump-single-json",
        "--playlist-end", str(limit), channel_url
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    if res.returncode != 0:
        return []
    data = json.loads(res.stdout)
    from strategy import rank_episodes
    entries = [e for e in data.get("entries", []) if e and e.get("id") and (e.get("duration") or 0)>=600]
    return [(e["id"],e.get("title") or "Podcast") for e in rank_episodes(entries)]


def _ts_to_sec(ts):
    parts = ts.replace(",", ".").split(":")
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    return int(parts[0]) * 60 + float(parts[1])


def _parse_vtt(vtt_path):
    with open(vtt_path, "r", encoding="utf-8", errors="ignore") as f:
        content = f.read()

    lines, last_text = [], ""
    for blk in re.split(r"\n\s*\n", content):
        m = re.search(r"(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3})\s*-->\s*(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3})", blk)
        if not m:
            continue
        s, e = int(_ts_to_sec(m.group(1))), int(_ts_to_sec(m.group(2)))
        raw_text = " ".join(
            l for l in blk.splitlines()
            if "-->" not in l and not l.strip().isdigit() and not l.startswith("WEBVTT")
        )
        clean = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", raw_text)).strip()
        if clean and clean != last_text:
            lines.append(f"[{s}-{e}] {clean}")
            last_text = clean
    return "\n".join(lines)


def _reason(stderr):
    # Never print raw downloader output, signed URLs, or cookie contents.
    detail = (stderr or "").lower()
    for marker, label in (
        ("http error 429", "rate limited"), ("too many requests", "rate limited"),
        ("sign in", "authentication required"), ("cookie file", "cookie error"), ("cookies are no longer valid", "cookie error"),
        ("http error 403", "access denied"), ("private video", "access denied"),
        ("no such option", "incompatible downloader"),
        ("invalid remote component", "incompatible downloader"),
        ("challenge solving failed", "JS challenge failed"),
        ("signature solving failed", "JS signature failed"),
        ("po token", "source token required"),
        ("requested format", "format unavailable"),
        ("no video formats", "no video formats"),
        ("unable to download subtitles", "subtitle request failed"),
        ("video unavailable", "unavailable"),
        ("certificate verify", "TLS validation failed"),
        ("blocking requests", "source blocked request"),
        ("isn't available", "unavailable"),
        ("unable to download api", "API request failed"),
        ("name resolution", "DNS failure"),
        ("not available", "unavailable"), ("timed out", "timeout"),
        ("javascript runtime", "missing JS runtime"),
    ):
        if marker in detail:
            return label
    code = re.search(r"http error (\d{3})\b", detail)
    if code:
        return "HTTP " + code[1]
    for marker in ("extractorerror", "typeerror", "valueerror", "keyerror",
                   "permissionerror", "modulenotfounderror", "ffmpeg", "traceback"):
        if marker in detail:
            return marker
    return "download failed"


class TranscriptUnavailable(Exception):
    pass


def _fetch_transcript_fast(video_id, has_cookies):
    url = f"https://www.youtube.com/watch?v={video_id}"
    with tempfile.TemporaryDirectory() as folder:
        cmd = _yt_cmd(has_cookies) + [
            "--skip-download", "--write-subs", "--write-auto-subs",
            "--sub-langs", "hi-orig,en-orig,hi,en,hi-IN,en-IN,en-US,en-GB",
            "--sub-format", "vtt/best", "--convert-subs", "vtt",
            "--retries", "1", "--extractor-retries", "1",
            "-o", os.path.join(folder, "podcast.%(ext)s"), url,
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        # Some languages can fail after an earlier track was already written.
        best = ""
        for track in sorted(glob.glob(os.path.join(folder, "*.vtt")),
                            key=lambda p: ("-orig." not in p, ".hi" not in p)):
            transcript = _parse_vtt(track)
            if len(transcript) > 1000:
                return transcript
            if len(transcript) > len(best):
                best = transcript
        if not best and result.returncode:
            raise TranscriptUnavailable(_reason(result.stderr))
        return best


@lru_cache(maxsize=1)
def _speech_model():
    from faster_whisper import WhisperModel
    return WhisperModel("base", device="cpu", compute_type="int8")


def _speech_transcript(video_id, has_cookies):
    # Start at zero so timestamps stay relative to the original video.
    with tempfile.TemporaryDirectory() as folder:
        output = os.path.join(folder, "sample.%(ext)s")
        cmd = _yt_cmd(has_cookies) + [
            "--no-playlist", "--download-sections", "*0-360",
            "-f", "bestaudio/best", "--retries", "1", "--extractor-retries", "1",
            "-o", output, f"https://www.youtube.com/watch?v={video_id}",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        files = [f for f in glob.glob(os.path.join(folder, "sample.*"))
                 if not f.endswith((".part", ".ytdl", ".temp"))]
        if proc.returncode or not files:
            raise TranscriptUnavailable(_reason(proc.stderr))
        return _transcribe(files[0])


def _transcribe(path):
    segments, _ = _speech_model().transcribe(
        pcm16k(path), task="transcribe", beam_size=1, vad_filter=True,
    )
    lines = []
    for seg in segments:
        if seg.start >= 360:
            break
        if seg.text.strip():
            lines.append(f"[{int(seg.start)}-{min(360, math.ceil(seg.end))}] {seg.text.strip()}")
    return "\n".join(lines)


def candidate_for_video(video_id):
    """One explicitly requested episode, using the same authorized source pipeline."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}",video_id):
        raise ValueError("Invalid YouTube video ID")
    cookies = _setup_cookies()
    url = f"https://www.youtube.com/watch?v={video_id}"
    meta = {}
    try:
        result = subprocess.run(_yt_cmd(cookies)+["--no-playlist","--skip-download","--dump-single-json",
                                "--ignore-no-formats-error","--retries","1",url],
                                capture_output=True,text=True,timeout=45)
        if not result.returncode: meta=json.loads(result.stdout)
    except (ValueError,subprocess.SubprocessError):
        pass
    errors=[]
    for fetch in (_fetch_transcript_fast,_speech_transcript):
        try:
            transcript=fetch(video_id,cookies)
            if len(transcript)>1000:
                return dict(video_id=video_id,creator=meta.get("channel") or meta.get("uploader") or "YouTube",
                            title=meta.get("title") or "Requested podcast",transcript=transcript,
                            used_ts=[],target_mood="money_business")
            errors.append("transcript too short")
        except TranscriptUnavailable as exc:
            errors.append(str(exc))
            if str(exc) in ("rate limited","authentication required","access denied"):
                break
        except (subprocess.TimeoutExpired,ValueError):
            errors.append("source unavailable")
    raise TranscriptUnavailable("; ".join(errors))


def find_podcast_candidates(max_candidates=3):
    """Roz alag creator + mood pick karke top podcast transcripts return karta hai."""
    has_cookies = _setup_cookies()
    for dependency in ("yt-dlp", "yt-dlp-ejs"):
        try:
            print(dependency, version(dependency))
        except PackageNotFoundError:
            print(dependency, "missing")
    posted = load_posted()
    daily = load_daily_state()

    unused_moods = [m for m in DAILY_MOODS if m not in daily["moods"]]
    target_mood = random.choice(unused_moods or DAILY_MOODS)

    fresh_channels = [c for c in CHANNELS if c[0] not in daily["creators"]]
    rest_channels = [c for c in CHANNELS if c[0] in daily["creators"]]
    random.shuffle(fresh_channels)
    random.shuffle(rest_channels)

    candidates = []
    failures = Counter()
    fallback_left = 3
    seen = set()
    public_probe_done = False
    checked_backup = False
    for creator, ch_url in (fresh_channels + rest_channels):
        try:
            videos = _fetch_channel_videos(ch_url, limit=8)
        except (subprocess.TimeoutExpired, ValueError) as exc:
            failures[type(exc).__name__] += 1
            continue
        if not videos:
            failures["empty channel"] += 1
        for vid, title in videos:
            vid_clips = [p for p in posted if p == vid or p.startswith(f"{vid}:")]
            if vid in seen or vid in posted or len(vid_clips) >= 5:
                continue
            if len(seen) >= 6 and not candidates and not checked_backup:
                checked_backup = True
                backup = podcast_inbox.backup(posted, target_mood, _transcribe)
                if backup:
                    return backup
            seen.add(vid)
            print(f"Scanning [{creator}] {vid} | {title}", flush=True)
            for source, fetch in (("subtitles", _fetch_transcript_fast), ("speech", _speech_transcript)):
                if source == "speech":
                    if not fallback_left or vid_clips:
                        continue
                    fallback_left -= 1
                reason = None
                try:
                    try:
                        transcript = fetch(vid, has_cookies and vid not in _public_ids)
                    except TranscriptUnavailable as error:
                        if public_probe_done or not has_cookies or str(error) not in (
                                "cookie error", "download failed", "format unavailable"):
                            raise
                        # Public channel entries can work without a broken session.
                        public_probe_done = True
                        _public_ids.add(vid)
                        print(f"{vid} checking public source without cookie file")
                        transcript = fetch(vid, False)
                        if transcript:
                            has_cookies = False
                    if len(transcript) <= 1000:
                        reason = "too short" if transcript else "empty"
                except TranscriptUnavailable as exc:
                    reason = str(exc)
                except subprocess.TimeoutExpired:
                    reason = "timeout"
                except Exception as exc:
                    reason = type(exc).__name__
                if reason:
                    failures[f"{source} {reason}"] += 1
                    print(f"{vid} {source}: {reason}", flush=True)
                    if reason == "rate limited":
                        if candidates:
                            return candidates
                        backup = [] if checked_backup else podcast_inbox.backup(posted, target_mood, _transcribe)
                        if backup:
                            return backup
                        raise RuntimeError("YouTube rate limited requests (429). Pause before a new run.")
                    if reason in ("authentication required", "cookie error", "access denied"):
                        break
                    continue
                if not has_cookies:
                    _public_ids.add(vid)
                print(f"{vid} selected via {source} ({len(transcript)} characters)", flush=True)
                candidates.append({
                    "creator": creator,
                    "video_id": vid,
                    "title": title,
                    "transcript": transcript,
                    "used_ts": [p.split(":")[1] for p in vid_clips if ":" in p],
                    "target_mood": target_mood,
                })
                break
            if candidates and candidates[-1]["creator"] == creator:
                break
        if len(candidates) >= max_candidates:
            break

    if not candidates:
        backup = [] if checked_backup else podcast_inbox.backup(posted, target_mood, _transcribe)
        if backup:
            return backup
        raise RuntimeError(f"No usable podcast transcript across {len(seen)} videos. "
                           f"Diagnostics: {dict(failures)}. See SOURCE_RECOVERY.md for runner checks and MP4 backup.")
    return candidates


def download_section(video_id, start_sec, end_sec, out_path):
    has_cookies = video_id not in _public_ids and _setup_cookies()
    buf_start = max(0, int(start_sec) - 3)
    buf_end = int(end_sec) + 3
    if video_id.startswith(podcast_inbox.PREFIX) and video_id.lower().endswith(".mp4"):
        return podcast_inbox.section(video_id, buf_start, buf_end, out_path)
    url = f"https://www.youtube.com/watch?v={video_id}"

    cmd = _yt_cmd(has_cookies) + [
        "--download-sections", f"*{buf_start}-{buf_end}",
        "--force-keyframes-at-cuts",
        "-f", "bv*[height<=1440][ext=mp4]+ba[ext=m4a]/bv*[height<=1440]+ba/b",
        "--merge-output-format", "mp4",
        "-o", out_path, "--force-overwrites", url
    ]
    if os.path.exists(out_path):
        os.remove(out_path)
    for attempt in range(3):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
            if not r.returncode and os.path.isfile(out_path) and os.path.getsize(out_path):
                break
            reason = _reason(r.stderr)
        except subprocess.TimeoutExpired:
            reason = "timeout"
        if attempt == 2 or reason not in ("timeout", "download failed"):
            raise RuntimeError(f"Section download failed: {reason}")
    return buf_start

