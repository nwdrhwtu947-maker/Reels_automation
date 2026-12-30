"""REEL_RIGHTS_FILE points to a private JSON file, keyed by YouTube video ID.
Each entry covers the full original video including audio, editing, hosting and
commercial redistribution. Confirm the underlying rights before listing a video.
Example entry (replace placeholders):
{"VIDEO_ID":{"proof":"private agreement reference","all_tracks":true,
"edit":true,"public_hosting":true,"commercial":true,"platforms":["instagram"],
"until":"2027-12-31"}}
Never put confidential agreements in GitHub. Missing/expired entries fail closed.
"""
import json
import os
import re
from datetime import date, datetime, timezone


def cleared(vid, platforms=("instagram",)):
    if not isinstance(vid, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{11}", vid):
        return False
    try:
        with open(os.environ["REEL_RIGHTS_FILE"], encoding="utf-8") as f:
            entry = json.load(f)[vid]
        return (isinstance(entry["proof"], str) and bool(entry["proof"].strip())
                and all(entry[k] is True for k in ("all_tracks","edit","public_hosting","commercial"))
                and isinstance(entry["platforms"], list)
                and set(platforms).issubset(entry["platforms"])
                and date.fromisoformat(entry["until"]) >= datetime.now(timezone.utc).date())
    except (KeyError, ValueError, TypeError, OSError):
        return False


def require_rights(vid, platforms=("instagram",)):
    if not cleared(vid, platforms):
        raise PermissionError("Source rights missing or expired")


def check_item(item, platforms=("instagram",)):
    vid = item.get("meta", {}).get("video_id")
    require_rights(vid, platforms)
    if item.get("source_only") is not True or not item["clip_key"].startswith(vid + ":"):
        raise PermissionError("Unverified legacy render")


def encode_args(master, social):
    # Input is SDR BGR. Convert with a declared Rec.709 matrix, limited range.
    grade = ("scale=out_color_matrix=bt709:out_range=tv,format=yuv444p,"
             "curves=master='0/0 0.20/0.19 0.5/0.51 0.8/0.81 1/1',"
             "eq=saturation=1.025,unsharp=5:5:0.22:3:3:0,format=yuv420p")
    graph = ("[0:v]"+grade+",split=2[uhd][base];"
             "[base]scale=1080:1920:flags=lanczos,setsar=1[ig]")
    options = ["-filter_complex", graph]
    for label, path, crf, level in [("[uhd]",master,"15","5.1"),("[ig]",social,"16","4.2")]:
        options += ["-map",label,"-map","1:a:0?","-c:v","libx264","-threads","4",
                    "-preset","medium","-crf",crf,"-profile:v","high","-level:v",level,
                    "-pix_fmt","yuv420p","-colorspace","bt709","-color_primaries","bt709",
                    "-color_trc","bt709","-color_range","tv","-c:a","aac","-ar","48000",
                    "-b:a","128k","-movflags","+faststart","-shortest"]
        if label == "[ig]":
            options += ["-maxrate","18M","-bufsize","24M"]
        options.append(path)
    return options
