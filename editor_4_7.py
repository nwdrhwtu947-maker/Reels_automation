import os
import json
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


def _run(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def _has_existing_captions(video_path):
    api_key = os.environ.get("GEMINI_API_KEY", "")
    if not api_key:
        return False
    dur_cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", video_path
    ]
    dur = float(subprocess.check_output(dur_cmd).decode().strip() or 10)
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
    prompt = "Do these video frames already have burned-in subtitles or captions on screen? Reply ONLY YES or NO."
    res = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=parts + [prompt]
    )
    ans = (res.text or "").strip().upper()
    print(f"Existing caption check: {ans}")
    return "YES" in ans


def _to_hinglish_words(words):
    api_key = os.environ.get("GEMINI_API_KEY", "")
    if not api_key or not words:
        return words
    text = " ".join(w["word"] for w in words)
    client = genai.Client(api_key=api_key)
    prompt = (
        f"Convert this Hindi/English speech into natural Roman Hinglish (English letters ONLY, no Devanagari). "
        f"Return EXACTLY {len(words)} space-separated words matching the input word count.\nText: {text}"
    )
    try:
        res = client.models.generate_content(model="gemini-3.5-flash-lite", contents=prompt)
        mapped = (res.text or "").strip().split()
        if len(mapped) == len(words):
            for i, w in enumerate(words):
                w["word"] = mapped[i]
    except Exception as e:
        print("Hinglish map fallback:", e)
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
Style: Default,DejaVu Sans,58,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,2,40,40,90,1
Style: Hook,DejaVu Sans,62,&H0000FFFF,&H00FFFFFF,&H00000000,&HB0000000,-1,0,0,0,100,100,0,0,3,5,0,8,40,40,55,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    if hook_banner:
        lines.append(f"Dialogue: 1,0:00:00.00,0:00:03.20,Hook,,0,0,0,,{hook_banner.upper()}")

    if not skip_captions and words:
        for i in range(0, len(words), 4):
            chunk = words[i:i + 4]
            c_start = chunk[0]["start"]
            c_end = chunk[-1]["end"]
            for idx, active in enumerate(chunk):
                s_t = _fmt_ass_time(active["start"])
                e_t = _fmt_ass_time(chunk[idx + 1]["start"] if idx + 1 < len(chunk) else c_end)
                styled = []
                for j, w in enumerate(chunk):
                    txt = w["word"].replace("{", "").replace("}", "")
                    if j == idx:
                        styled.append(f"{{\\c&H0000FFFF&\\fscx112\\fscy112}}{txt}{{\\r}}")
                    else:
                        styled.append(txt)
                lines.append(f"Dialogue: 0,{s_t},{e_t},Default,,0,0,0,,{' '.join(styled)}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return ass_path


def _dynamic_4_3_crop(in_vid, out_vid):
    cap = cv2.VideoCapture(in_vid)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    writer = cv2.VideoWriter(out_vid, cv2.VideoWriter_fourcc(*"mp4v"), fps, (OUT_W, OUT_H))

    crop_w = min(w, int(h * (OUT_W / OUT_H)))
    prev_gray = None
    mode = "single"
    cx = w // 2
    f_idx = 0

    while True:
        ret, frame = cap.read()
        if not ret:
            break
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        scene_cut = False
        if prev_gray is not None:
            diff = np.mean(cv2.absdiff(gray, prev_gray))
            if diff > 22.0:
                scene_cut = True
        prev_gray = gray

        if FACE_CASCADE is not None and (f_idx % 12 == 0 or scene_cut):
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
                target_x = int((faces[0][0] + faces[0][2] / 2) * 2)
                cx = target_x if scene_cut else int(0.8 * cx + 0.2 * target_x)

        if mode == "split":
            half_w = min(w // 2, int(h * (OUT_W / 2) / OUT_H))
            x1 = max(0, min(w - half_w, lx - half_w // 2))
            x2 = max(0, min(w - half_w, rx - half_w // 2))
            left = cv2.resize(frame[:, x1:x1 + half_w], (OUT_W // 2, OUT_H))
            right = cv2.resize(frame[:, x2:x2 + half_w], (OUT_W // 2, OUT_H))
            out_frame = np.hstack([left, right])
        else:
            x1 = max(0, min(w - crop_w, cx - crop_w // 2))
            out_frame = cv2.resize(frame[:, x1:x1 + crop_w], (OUT_W, OUT_H))

        writer.write(out_frame)
        f_idx += 1

    cap.release()
    writer.release()


def _make_sfx(hook_len):
    _run(["ffmpeg", "-y", "-f", "lavfi", "-i", "aevalsrc=0.12*sin(2*PI*300*t)*exp(-4*t):d=0.4", "_sfx_whoosh.wav"])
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
            url = files[0]["link"]
            vid_bytes = requests.get(url, timeout=15).content
            with open("_broll.mp4", "wb") as f:
                f.write(vid_bytes)
            return "_broll.mp4"
    except Exception:
        pass
    return None


def process_clip_pro(raw_path, hook_s, hook_e, body_s, body_e, hook_banner, broll_kw):
    parts = []
    if hook_e > hook_s and abs(hook_s - body_s) > 3:
        _run(["ffmpeg", "-y", "-ss", str(hook_s), "-to", str(hook_e), "-i", raw_path, "-c:v", "libx264", "-preset", "fast", "_p1.mp4"])
        parts.append("_p1.mp4")
    _run(["ffmpeg", "-y", "-ss", str(body_s), "-to", str(body_e), "-i", raw_path, "-c:v", "libx264", "-preset", "fast", "_p2.mp4"])
    parts.append("_p2.mp4")

    if len(parts) == 2:
        with open("_concat.txt", "w") as f:
            f.write("file '_p1.mp4'\nfile '_p2.mp4'\n")
        _run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "_concat.txt", "-c", "copy", "_stitched.mp4"])
    else:
        os.rename("_p2.mp4", "_stitched.mp4")

    # Dead-air silence cut + Loudnorm audio
    _run([
        "ffmpeg", "-y", "-i", "_stitched.mp4",
        "-af", "silenceremove=stop_periods=-1:stop_duration=0.6:stop_threshold=-35dB,loudnorm=I=-14:TP=-1.5:LRA=11",
        "-c:v", "copy", "_clean.mp4"
    ])

    skip_captions = _has_existing_captions("_clean.mp4")
    _dynamic_4_3_crop("_clean.mp4", "_cropped.mp4")

    # Transcribe clean audio for word-level Hinglish captions
    words = []
    if not skip_captions:
        _run(["ffmpeg", "-y", "-i", "_clean.mp4", "-ar", "16000", "-ac", "1", "_clean.wav"])
        model = WhisperModel("small", device="cpu", compute_type="int8")
        segs, _ = model.transcribe("_clean.wav", word_timestamps=True)
        for seg in segs:
            for w in (seg.words or []):
                words.append({"word": w.word.strip(), "start": w.start, "end": w.end})
        words = _to_hinglish_words(words)

    ass_file = _build_ass(words, hook_banner, skip_captions)
    sfx_file = _make_sfx(max(0, hook_e - hook_s))
    broll = _fetch_broll(broll_kw)

    final_out = "final_reel.mp4"
    if broll:
        _run([
            "ffmpeg", "-y", "-i", "_cropped.mp4", "-i", "_clean.mp4", "-i", sfx_file, "-i", broll,
            "-filter_complex",
            f"[0:v][3:v]overlay=0:0:enable='between(t,8,10.5)'[ov];[ov]ass={ass_file}[v];[1:a][2:a]amix=inputs=2:duration=first[a]",
            "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-crf", "22", "-preset", "medium", "-c:a", "aac", "-b:a", "192k", final_out
        ])
    else:
        _run([
            "ffmpeg", "-y", "-i", "_cropped.mp4", "-i", "_clean.mp4", "-i", sfx_file,
            "-filter_complex", f"[0:v]ass={ass_file}[v];[1:a][2:a]amix=inputs=2:duration=first[a]",
            "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-crf", "22", "-preset", "medium", "-c:a", "aac", "-b:a", "192k", final_out
        ])

    for tmp in ["_p1.mp4", "_p2.mp4", "_concat.txt", "_stitched.mp4", "_clean.mp4", "_cropped.mp4", "_clean.wav", "_sfx_whoosh.wav", "_broll.mp4", "captions.ass"]:
        if os.path.exists(tmp):
            os.remove(tmp)
    return final_out
