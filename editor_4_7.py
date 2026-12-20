import os
import re
import json
import glob
import random
import subprocess
import requests
import numpy as np
import cv2
from faster_whisper import WhisperModel
from google import genai
from google.genai import types

OUT_W, OUT_H = 1440, 1080  # 4:3 Landscape

try:
    FACE_CASCADE = cv2.CascadeClassifier(
        cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    )
except Exception:
    FACE_CASCADE = None

TSCAPS_STYLES = [
    {"name": "Cleo",   "font": "DejaVu Serif", "size": 50, "primary": "&H00F5F5F5&", "accent": "&H00A8E6CF&", "outline": 3, "shadow": 3, "upper": False, "anim": "settle"},
    {"name": "Hugo",   "font": "DejaVu Sans",  "size": 52, "primary": "&H00FFFFFF&", "accent": "&H0000EAFF&", "outline": 4, "shadow": 0, "upper": True,  "anim": "flash"},
    {"name": "Pastor", "font": "DejaVu Sans",  "size": 48, "primary": "&H0047D6E6&", "accent": "&H00FFFFFF&", "outline": 3, "shadow": 3, "upper": False, "anim": "rise"},
    {"name": "Enzo",   "font": "DejaVu Sans",  "size": 54, "primary": "&H00FFFFFF&", "accent": "&H0000D4FF&", "outline": 6, "shadow": 2, "upper": True,  "anim": "pop"},
    {"name": "Sara",   "font": "DejaVu Serif", "size": 52, "primary": "&H00FAF3E0&", "accent": "&H0047D6E6&", "outline": 3, "shadow": 2, "upper": False, "anim": "fade"},
    {"name": "Milo",   "font": "DejaVu Sans",  "size": 52, "primary": "&H00FFFFFF&", "accent": "&H0000FF9D&", "outline": 6, "shadow": 3, "upper": True,  "anim": "pop"},
    {"name": "Noor",   "font": "DejaVu Sans",  "size": 50, "primary": "&H00F0FFF4&", "accent": "&H0098FB98&", "outline": 4, "shadow": 2, "upper": False, "anim": "flash"},
    {"name": "Vera",   "font": "DejaVu Serif", "size": 48, "primary": "&H00FFFFFF&", "accent": "&H00FFE082&", "outline": 4, "shadow": 3, "upper": False, "anim": "fade"},
]


def _run(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def _get_duration(path):
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", path
    ]
    return float(subprocess.check_output(cmd).decode().strip() or 10)


def _has_existing_captions(video_path):
    api_key = os.environ.get("GEMINI_API_KEY", "")
    if not api_key:
        return False
    dur = _get_duration(video_path)
    parts = []
    for i, pct in enumerate((0.2, 0.5, 0.8)):
        img = f"_chk_{i}.jpg"
        _run(["ffmpeg", "-y", "-ss", f"{dur * pct:.2f}", "-i", video_path, "-vframes", "1", img])
        if os.path.exists(img):
            with open(img, "rb") as f:
                parts.append(types.Part.from_bytes(data=f.read(), mime_type="image/jpeg"))
            os.remove(img)
    if not parts:
        return False
    client = genai.Client(api_key=api_key)
    res = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=parts + ["Do these frames already have burned-in subtitles/captions? Reply ONLY YES or NO."]
    )
    return "YES" in (res.text or "").strip().upper()


def _segments_to_dual_phrases(segs):
    """Creates dual-language phrases: Hinglish (Roman) + English translation."""
    raw_list = [{"s": round(s.start, 2), "e": round(s.end, 2), "t": s.text.strip()} for s in segs if s.text.strip()]
    if not raw_list:
        return []

    api_key = os.environ.get("GEMINI_API_KEY", "")
    if api_key:
        client = genai.Client(api_key=api_key)
        prompt = (
            "For every object in this JSON list, add two fields using ONLY English A-Z letters "
            "(NO Devanagari/Hindi script, NO emojis):\n"
            "- 'hi': natural Roman Hinglish version of 't'\n"
            "- 'en': clear, concise English translation of 't'\n"
            "Keep 's' and 'e' unchanged. Return ONLY valid JSON array:\n"
            + json.dumps(raw_list, ensure_ascii=False)
        )
        try:
            res = client.models.generate_content(model="gemini-3.5-flash-lite", contents=prompt)
            txt = (res.text or "").strip().strip("`")
            if txt.startswith("json"):
                txt = txt[4:].strip()
            parsed = json.loads(txt)
            if isinstance(parsed, list) and len(parsed) == len(raw_list):
                raw_list = parsed
        except Exception as e:
            print("Dual caption fallback:", e)

    phrases = []
    for item in raw_list:
        hi_clean = re.sub(r"[^A-Za-z0-9'?!., -]", "", str(item.get("hi") or item.get("t", ""))).strip()
        en_clean = re.sub(r"[^A-Za-z0-9'?!., -]", "", str(item.get("en") or "")).strip()
        hi_tokens = [w for w in hi_clean.split() if w]
        en_tokens = [w for w in en_clean.split() if w]
        if not hi_tokens:
            continue

        s_t, e_t = float(item["s"]), float(item["e"])
        chunk_size = 6
        total_chunks = max(1, (len(hi_tokens) + chunk_size - 1) // chunk_size)
        dur_per_chunk = (e_t - s_t) / total_chunks
        en_per_chunk = max(1, (len(en_tokens) + total_chunks - 1) // total_chunks) if en_tokens else 0

        for c_idx in range(total_chunks):
            hi_sub = hi_tokens[c_idx * chunk_size:(c_idx + 1) * chunk_size]
            en_sub = en_tokens[c_idx * en_per_chunk:(c_idx + 1) * en_per_chunk] if en_per_chunk else []
            cs = s_t + c_idx * dur_per_chunk
            ce = min(e_t, cs + dur_per_chunk)
            phrases.append({
                "hi_words": hi_sub,
                "en_text": " ".join(en_sub),
                "start": cs,
                "end": ce
            })
    return phrases


def _fmt_ass_time(sec):
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int((sec - int(sec)) * 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _build_dual_tscaps_ass(phrases, hook_banner, skip_captions, ass_path="captions.ass"):
    st = random.choice(TSCAPS_STYLES)
    print(f"Using dual tscaps style: {st['name']}")

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {OUT_W}
PlayResY: {OUT_H}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Hinglish,{st['font']},{st['size']},{st['primary']},{st['accent']},&H00000000,&HC0000000,-1,0,0,0,100,100,1,0,1,{st['outline']},{st['shadow']},2,70,70,118,1
Style: English,DejaVu Sans,34,&H00E8E8E8&,&H00FFFFFF&,&H00000000,&HB0000000,0,1,0,0,100,100,0,0,1,3,1,2,80,80,58,1
Style: Hook,DejaVu Sans,54,&H0000EAFF,&H00FFFFFF,&H00000000,&HD0000000,-1,0,0,0,100,100,1,0,3,10,0,8,60,60,52,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    if hook_banner:
        clean_hook = re.sub(r"[^A-Za-z0-9'?!., -]", "", hook_banner).upper().strip()
        if clean_hook:
            lines.append(f"Dialogue: 2,0:00:00.00,0:00:03.20,Hook,,0,0,0,,  {clean_hook}  ")

    if not skip_captions and phrases:
        cx, cy = OUT_W // 2, OUT_H - 130
        for ph in phrases:
            words = ph["hi_words"]
            if st["upper"]:
                words = [w.upper() for w in words]

            key_idx = max(range(len(words)), key=lambda k: len(words[k])) if words else 0
            styled_parts = [
                f"{{\\c{st['accent']}}}{item}{{\\c{st['primary']}}}" if idx == key_idx else item
                for idx, item in enumerate(words)
            ]
            hi_body = " ".join(styled_parts)

            if st["anim"] in ("settle", "rise"):
                anim_tag = f"{{\\move({cx},{cy+16},{cx},{cy},0,140)\\fad(120,60)}}"
            elif st["anim"] == "flash":
                anim_tag = "{\\blur4\\t(0,110,\\blur0)\\fad(60,40)}"
            elif st["anim"] == "pop":
                anim_tag = "{\\fscx92\\fscy92\\t(0,90,\\fscx104\\fscy104)\\t(90,180,\\fscx100\\fscy100)}"
            else:
                anim_tag = "{\\fad(140,80)}"

            s_t = _fmt_ass_time(ph["start"])
            e_t = _fmt_ass_time(ph["end"])
            lines.append(f"Dialogue: 1,{s_t},{e_t},Hinglish,,0,0,0,,{anim_tag}{hi_body}")

            en_text = ph.get("en_text", "").strip()
            if en_text and en_text.lower() != " ".join(ph["hi_words"]).lower():
                lines.append(f"Dialogue: 0,{s_t},{e_t},English,,0,0,0,,{{\\fad(120,60)}}{en_text}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return ass_path


def _dynamic_pro_crop(in_vid, out_vid):
    cap = cv2.VideoCapture(in_vid)
    fps = 30.0
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    writer = cv2.VideoWriter(out_vid, cv2.VideoWriter_fourcc(*"mp4v"), fps, (OUT_W, OUT_H))

    base_crop_w = min(w, int(h * (OUT_W / OUT_H)))
    prev_gray = None
    mode, cx, lx, rx = "single", w // 2, w // 4, (3 * w) // 4
    f_idx = 0

    while True:
        ret, frame = cap.read()
        if not ret:
            break
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        scene_cut = prev_gray is not None and np.mean(cv2.absdiff(gray, prev_gray)) > 20.0
        prev_gray = gray

        if FACE_CASCADE is not None and (f_idx % 10 == 0 or scene_cut):
            small = cv2.resize(gray, (0, 0), fx=0.5, fy=0.5)
            faces = FACE_CASCADE.detectMultiScale(small, 1.15, 5, minSize=(30, 30))
            if len(faces) >= 2:
                faces = sorted(faces, key=lambda b: b[0])
                f1, f2 = faces[0], faces[-1]
                if abs((f2[0] - f1[0]) * 2) > w * 0.28:
                    mode = "split"
                    lx = int((f1[0] + f1[2] / 2) * 2)
                    rx = int((f2[0] + f2[2] / 2) * 2)
                else:
                    mode = "single"
                    cx = int((f1[0] + f1[2] / 2) * 2)
            elif len(faces) == 1:
                mode = "single"
                tx = int((faces[0][0] + faces[0][2] / 2) * 2)
                cx = tx if scene_cut else int(0.85 * cx + 0.15 * tx)

        cycle = (f_idx % int(fps * 8)) / (fps * 8)
        zoom = 1.0 + 0.06 * (cycle * 2 if cycle < 0.5 else (1 - cycle) * 2)

        if mode == "split":
            half_w = min(w // 2, int(h * (OUT_W / 2) / OUT_H))
            x1 = max(0, min(w - half_w, lx - half_w // 2))
            x2 = max(0, min(w - half_w, rx - half_w // 2))
            left = cv2.resize(frame[:, x1:x1 + half_w], (OUT_W // 2, OUT_H), interpolation=cv2.INTER_LANCZOS4)
            right = cv2.resize(frame[:, x2:x2 + half_w], (OUT_W // 2, OUT_H), interpolation=cv2.INTER_LANCZOS4)
            out_frame = np.hstack([left, right])
            cv2.line(out_frame, (OUT_W // 2, 0), (OUT_W // 2, OUT_H), (20, 20, 20), 4)
        else:
            cw = int(base_crop_w / zoom)
            ch = int(h / zoom)
            y1 = max(0, (h - ch) // 3)
            x1 = max(0, min(w - cw, cx - cw // 2))
            out_frame = cv2.resize(frame[y1:y1 + ch, x1:x1 + cw], (OUT_W, OUT_H), interpolation=cv2.INTER_LANCZOS4)

        writer.write(out_frame)
        f_idx += 1

    cap.release()
    writer.release()


def _make_whoosh():
    _run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", "anoisesrc=d=0.45:c=pink:r=44100,lowpass=f=1400,afade=t=in:ss=0:d=0.2,afade=t=out:st=0.2:d=0.25,volume=0.45",
        "_sfx_whoosh.wav"
    ])
    return "_sfx_whoosh.wav"


def _get_or_make_bgm(duration):
    """Uses assets/bgm/*.mp3 if available, otherwise generates a soft cinematic ambient pad."""
    local_tracks = glob.glob("assets/bgm/*.mp3") + glob.glob("assets/bgm/*.wav")
    if local_tracks:
        track = random.choice(local_tracks)
        _run([
            "ffmpeg", "-y", "-stream_loop", "-1", "-i", track,
            "-t", f"{duration:.2f}", "-af", "volume=0.10,afade=t=in:d=1.2,afade=t=out:st=" + f"{max(0, duration-2):.2f}:d=2",
            "_bgm.wav"
        ])
        return "_bgm.wav"

    # Built-in warm ambient drone (royalty-free, zero copyright)
    _run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", f"aevalsrc=0.03*sin(2*PI*110*t)+0.02*sin(2*PI*164.81*t)+0.015*sin(2*PI*220*t):d={duration:.2f}:s=44100",
        "-af", f"lowpass=f=420,afade=t=in:d=1.5,afade=t=out:st={max(0, duration-2):.2f}:d=2",
        "_bgm.wav"
    ])
    return "_bgm.wav"


def _fetch_broll(keyword):
    key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not key or not keyword:
        return None
    try:
        r = requests.get(
            f"https://api.pexels.com/videos/search?query={keyword}&per_page=1",
            headers={"Authorization": key}, timeout=10
        ).json()
        files = r.get("videos", [{}])[0].get("video_files", [])
        if files:
            with open("_broll.mp4", "wb") as f:
                f.write(requests.get(files[0]["link"], timeout=15).content)
            return "_broll.mp4"
    except Exception:
        pass
    return None


def process_clip_pro(raw_path, hook_s, hook_e, body_s, body_e, hook_banner, broll_kw):
    hook_dur = 0.0
    use_hook = hook_e > hook_s and abs(hook_s - body_s) > 3

    _run(["ffmpeg", "-y", "-ss", str(body_s), "-to", str(body_e), "-i", raw_path, "-r", "30", "-vsync", "cfr", "-c:v", "libx264", "-crf", "16", "-preset", "fast", "-c:a", "aac", "-ar", "44100", "_p2.mp4"])

    if use_hook:
        _run(["ffmpeg", "-y", "-ss", str(hook_s), "-to", str(hook_e), "-i", raw_path, "-r", "30", "-vsync", "cfr", "-c:v", "libx264", "-crf", "16", "-preset", "fast", "-c:a", "aac", "-ar", "44100", "_p1.mp4"])
        hook_dur = _get_duration("_p1.mp4")
        offset = max(0.0, hook_dur - 0.35)
        # Smooth crossfade transition + audio crossfade at hook-to-body cut
        _run([
            "ffmpeg", "-y", "-i", "_p1.mp4", "-i", "_p2.mp4",
            "-filter_complex",
            f"[0:v][1:v]xfade=transition=smoothleft:duration=0.35:offset={offset:.2f}[v];"
            f"[0:a][1:a]acrossfade=d=0.35:c1=tri:c2=tri[a]",
            "-map", "[v]", "-map", "[a]", "-r", "30",
            "-c:v", "libx264", "-crf", "16", "-preset", "fast", "-c:a", "aac", "-ar", "44100",
            "_stitched.mp4"
        ])
    else:
        os.rename("_p2.mp4", "_stitched.mp4")

    _run([
        "ffmpeg", "-y", "-i", "_stitched.mp4",
        "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
        "-c:v", "copy", "_clean.mp4"
    ])

    total_dur = _get_duration("_clean.mp4")
    skip_captions = _has_existing_captions("_clean.mp4")
    _dynamic_pro_crop("_clean.mp4", "_cropped.mp4")

    phrases = []
    if not skip_captions:
        _run(["ffmpeg", "-y", "-i", "_clean.mp4", "-ar", "16000", "-ac", "1", "_clean.wav"])
        model = WhisperModel("small", device="cpu", compute_type="int8")
        segs, _ = model.transcribe("_clean.wav")
        phrases = _segments_to_dual_phrases(list(segs))

    ass_file = _build_dual_tscaps_ass(phrases, hook_banner, skip_captions)
    sfx_file = _make_whoosh()
    bgm_file = _get_or_make_bgm(total_dur)
    broll = _fetch_broll(broll_kw)

    grade = "eq=contrast=1.08:saturation=1.18:brightness=0.01,unsharp=5:5:0.7:5:5:0.0"
    flash = f",eq=brightness=0.28:enable='between(t,{max(0, hook_dur-0.18):.2f},{hook_dur+0.05:.2f})'" if hook_dur > 0.5 else ""
    fade = (
        ",drawbox=x=0:y=ih*0.68:w=iw:h=ih*0.10:color=black@0.15:t=fill"
        ",drawbox=x=0:y=ih*0.78:w=iw:h=ih*0.11:color=black@0.38:t=fill"
        ",drawbox=x=0:y=ih*0.89:w=iw:h=ih*0.11:color=black@0.62:t=fill"
    )

    sfx_delay_ms = int(max(0, hook_dur - 0.35) * 1000)
    final_out = "final_reel.mp4"
    audio_mix = f"[2:a]adelay={sfx_delay_ms}|{sfx_delay_ms}[sfx];[1:a][sfx][3:a]amix=inputs=3:duration=first:weights=1 0.8 0.25[a]"

    if broll:
        vf = f"[0:v][4:v]overlay=0:0:enable='between(t,8,10.5)'[ov];[ov]{grade}{flash}{fade},ass={ass_file}[v];{audio_mix}"
        inputs = ["-i", "_cropped.mp4", "-i", "_clean.mp4", "-i", sfx_file, "-i", bgm_file, "-i", broll]
    else:
        vf = f"[0:v]{grade}{flash}{fade},ass={ass_file}[v];{audio_mix}"
        inputs = ["-i", "_cropped.mp4", "-i", "_clean.mp4", "-i", sfx_file, "-i", bgm_file]

    _run([
        "ffmpeg", "-y", *inputs, "-filter_complex", vf,
        "-map", "[v]", "-map", "[a]", "-r", "30", "-shortest",
        "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-c:a", "aac", "-b:a", "256k", final_out
    ])

    if os.path.exists(final_out) and os.path.getsize(final_out) > 48 * 1024 * 1024:
        _run(["ffmpeg", "-y", "-i", final_out, "-c:v", "libx264", "-crf", "24", "-preset", "medium", "-c:a", "copy", "_small.mp4"])
        os.replace("_small.mp4", final_out)

    for tmp in ["_p1.mp4", "_p2.mp4", "_stitched.mp4", "_clean.mp4", "_cropped.mp4", "_clean.wav", "_sfx_whoosh.wav", "_bgm.wav", "_broll.mp4", "captions.ass"]:
        if os.path.exists(tmp):
            os.remove(tmp)
    return final_out
    
