import os
import re
import json
import subprocess
import requests
import numpy as np
import cv2
from faster_whisper import WhisperModel
from google import genai
from google.genai import types

OUT_W, OUT_H = 1440, 1080  # 9:16 ke liye: 1080, 1920 karein

try:
    FACE_CASCADE = cv2.CascadeClassifier(
        cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    )
except Exception:
    FACE_CASCADE = None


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


def _segments_to_1by1_hinglish(segs):
    """Converts Whisper segments to 100% ASCII Roman Hinglish and splits 1-by-1 word timings."""
    raw_list = [{"s": round(s.start, 2), "e": round(s.end, 2), "t": s.text.strip()} for s in segs if s.text.strip()]
    if not raw_list:
        return []

    api_key = os.environ.get("GEMINI_API_KEY", "")
    if api_key:
        client = genai.Client(api_key=api_key)
        prompt = (
            "Convert every 't' field in this JSON list into natural Roman Hinglish using ONLY English A-Z letters "
            "(NO Devanagari/Hindi script, NO emojis). Keep 's' and 'e' unchanged. Return ONLY valid JSON array:\n"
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
        except Exception:
            pass

    words = []
    for item in raw_list:
        clean_t = re.sub(r"[^A-Za-z0-9'?!., -]", "", str(item.get("t", ""))).strip()
        tokens = [w for w in clean_t.split() if w]
        if not tokens:
            continue
        s_t, e_t = float(item["s"]), float(item["e"])
        step = max(0.08, (e_t - s_t) / len(tokens))
        for idx, tok in enumerate(tokens):
            ws = s_t + idx * step
            we = min(e_t, ws + step)
            words.append({"word": tok, "start": ws, "end": we})
    return words


def _fmt_ass_time(sec):
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int((sec - int(sec)) * 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _build_ass(words, hook_banner, skip_captions, ass_path="captions.ass"):
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {OUT_W}
PlayResY: {OUT_H}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,DejaVu Sans,78,&H0000EAFF,&H00FFFFFF,&H00000000,&HC0000000,-1,0,0,0,100,100,2,0,1,7,3,2,50,50,95,1
Style: Hook,DejaVu Sans,58,&H0000EAFF,&H00FFFFFF,&H00000000,&HD0000000,-1,0,0,0,100,100,1,0,3,10,0,8,50,50,55,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    if hook_banner:
        clean_hook = re.sub(r"[^A-Za-z0-9'?!., -]", "", hook_banner).upper().strip()
        if clean_hook:
            lines.append(f"Dialogue: 1,0:00:00.00,0:00:03.20,Hook,,0,0,0,,  {clean_hook}  ")

    if not skip_captions and words:
        for idx, w in enumerate(words):
            s_t = _fmt_ass_time(w["start"])
            e_t = _fmt_ass_time(w["end"])
            color = "&H0000EAFF&" if idx % 2 == 0 else "&H00FFFFFF&"
            txt = w["word"].upper()
            lines.append(
                f"Dialogue: 0,{s_t},{e_t},Default,,0,0,0,,"
                f"{{\\c{color}\\fscx90\\fscy90\\t(0,65,\\fscx115\\fscy115)}}{txt}"
            )

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return ass_path


def _dynamic_pro_crop(in_vid, out_vid):
    cap = cv2.VideoCapture(in_vid)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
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
        zoom = 1.0 + 0.07 * (cycle * 2 if cycle < 0.5 else (1 - cycle) * 2)

        if mode == "split":
            half_w = min(w // 2, int(h * (OUT_W / 2) / OUT_H))
            x1 = max(0, min(w - half_w, lx - half_w // 2))
            x2 = max(0, min(w - half_w, rx - half_w // 2))
            left = cv2.resize(frame[:, x1:x1 + half_w], (OUT_W // 2, OUT_H))
            right = cv2.resize(frame[:, x2:x2 + half_w], (OUT_W // 2, OUT_H))
            out_frame = np.hstack([left, right])
            cv2.line(out_frame, (OUT_W // 2, 0), (OUT_W // 2, OUT_H), (20, 20, 20), 4)
        else:
            cw = int(base_crop_w / zoom)
            ch = int(h / zoom)
            y1 = max(0, (h - ch) // 3)
            x1 = max(0, min(w - cw, cx - cw // 2))
            out_frame = cv2.resize(frame[y1:y1 + ch, x1:x1 + cw], (OUT_W, OUT_H))

        writer.write(out_frame)
        f_idx += 1

    cap.release()
    writer.release()


def _make_whoosh():
    _run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", "anoisesrc=d=0.45:c=pink:r=44100,lowpass=f=1400,afade=t=in:ss=0:d=0.2,afade=t=out:st=0.2:d=0.25,volume=0.4",
        "_sfx_whoosh.wav"
    ])
    return "_sfx_whoosh.wav"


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
    parts, hook_dur = [], 0.0
    if hook_e > hook_s and abs(hook_s - body_s) > 3:
        _run(["ffmpeg", "-y", "-ss", str(hook_s), "-to", str(hook_e), "-i", raw_path, "-c:v", "libx264", "-preset", "fast", "_p1.mp4"])
        hook_dur = _get_duration("_p1.mp4")
        parts.append("_p1.mp4")

    _run(["ffmpeg", "-y", "-ss", str(body_s), "-to", str(body_e), "-i", raw_path, "-c:v", "libx264", "-preset", "fast", "_p2.mp4"])
    parts.append("_p2.mp4")

    if len(parts) == 2:
        with open("_concat.txt", "w") as f:
            f.write("file '_p1.mp4'\nfile '_p2.mp4'\n")
        _run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "_concat.txt", "-c", "copy", "_stitched.mp4"])
    else:
        os.rename("_p2.mp4", "_stitched.mp4")

    _run([
        "ffmpeg", "-y", "-i", "_stitched.mp4",
        "-af", "silenceremove=stop_periods=-1:stop_duration=0.55:stop_threshold=-35dB,loudnorm=I=-14:TP=-1.5:LRA=11",
        "-c:v", "copy", "_clean.mp4"
    ])

    skip_captions = _has_existing_captions("_clean.mp4")
    _dynamic_pro_crop("_clean.mp4", "_cropped.mp4")

    words = []
    if not skip_captions:
        _run(["ffmpeg", "-y", "-i", "_clean.mp4", "-ar", "16000", "-ac", "1", "_clean.wav"])
        model = WhisperModel("small", device="cpu", compute_type="int8")
        segs, _ = model.transcribe("_clean.wav")
        words = _segments_to_1by1_hinglish(list(segs))

    ass_file = _build_ass(words, hook_banner, skip_captions)
    sfx_file = _make_whoosh()
    broll = _fetch_broll(broll_kw)

    grade = "eq=contrast=1.08:saturation=1.18:brightness=0.01,unsharp=5:5:0.7:5:5:0.0"
    flash = f",eq=brightness=0.35:enable='between(t,{max(0, hook_dur-0.08):.2f},{hook_dur+0.08:.2f})'" if hook_dur > 0.5 else ""
    fade = (
        ",drawbox=x=0:y=ih*0.70:w=iw:h=ih*0.10:color=black@0.15:t=fill"
        ",drawbox=x=0:y=ih*0.80:w=iw:h=ih*0.10:color=black@0.35:t=fill"
        ",drawbox=x=0:y=ih*0.90:w=iw:h=ih*0.10:color=black@0.58:t=fill"
    )

    final_out = "final_reel.mp4"
    if broll:
        vf = f"[0:v][3:v]overlay=0:0:enable='between(t,8,10.5)'[ov];[ov]{grade}{flash}{fade},ass={ass_file}[v];[1:a][2:a]amix=inputs=2:duration=first[a]"
        inputs = ["-i", "_cropped.mp4", "-i", "_clean.mp4", "-i", sfx_file, "-i", broll]
    else:
        vf = f"[0:v]{grade}{flash}{fade},ass={ass_file}[v];[1:a][2:a]amix=inputs=2:duration=first[a]"
        inputs = ["-i", "_cropped.mp4", "-i", "_clean.mp4", "-i", sfx_file]

    _run([
        "ffmpeg", "-y", *inputs, "-filter_complex", vf,
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-crf", "23", "-preset", "medium", "-c:a", "aac", "-b:a", "160k", final_out
    ])

    # Telegram 50MB limit safety
    if os.path.exists(final_out) and os.path.getsize(final_out) > 47 * 1024 * 1024:
        _run(["ffmpeg", "-y", "-i", final_out, "-c:v", "libx264", "-crf", "28", "-preset", "fast", "-c:a", "copy", "_small.mp4"])
        os.replace("_small.mp4", final_out)

    for tmp in ["_p1.mp4", "_p2.mp4", "_concat.txt", "_stitched.mp4", "_clean.mp4", "_cropped.mp4", "_clean.wav", "_sfx_whoosh.wav", "_broll.mp4", "captions.ass"]:
        if os.path.exists(tmp):
            os.remove(tmp)
    return final_out
