import os
import re
import json
import time
import math
import random
import inspect
import tempfile
import subprocess
import requests
import numpy as np
import cv2
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from faster_whisper import WhisperModel
from google import genai
from agent1_finder import fetch_online_bgm, fetch_online_broll

OUT_W, OUT_H = 1080, 1920
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
MAX_TG_MB = 42  # Strictly below Telegram Bot API 50 MB limit

TEMPLATES = ["3layer_stack", "gold_cursive_pair", "calligraphy_hero", "rounded_card"]

MOOD_GRADES = {
    "sad_betrayal":    "eq=contrast=1.08:saturation=0.78:brightness=-0.03,colorbalance=bs=0.06:bm=0.04",
    "hustle_attitude": "eq=contrast=1.14:saturation=0.92:brightness=-0.02,colorbalance=rs=0.04:bs=0.05",
    "money_business":  "eq=contrast=1.12:saturation=1.05:brightness=-0.01",
    "deep_motivation": "eq=contrast=1.09:saturation=1.10:brightness=0.00,colorbalance=rm=0.03:gm=0.01",
    "funny_roast":     "eq=contrast=1.06:saturation=1.18:brightness=0.02",
}

MP_DETECTOR = None
try:
    import mediapipe as mp
    MP_DETECTOR = mp.solutions.face_detection.FaceDetection(
        model_selection=1, min_detection_confidence=0.55
    )
except Exception:
    MP_DETECTOR = None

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


def _load_font(kind, size):
    paths = {
        "bold":    ["assets/fonts/Anton-Regular.ttf", "assets/fonts/Montserrat-Black.ttf"],
        "heavy":   ["assets/fonts/Montserrat-Black.ttf", "assets/fonts/Anton-Regular.ttf"],
        "cursive": ["assets/fonts/GreatVibes-Regular.ttf", "assets/fonts/PlayfairDisplay-Italic.ttf"],
        "serif":   ["assets/fonts/PlayfairDisplay-Italic.ttf", "assets/fonts/Montserrat-Black.ttf"],
    }
    fallbacks = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf",
    ]
    for p in paths.get(kind, []) + fallbacks:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _trim_dead_air(in_vid, out_vid):
    dur = _get_duration(in_vid)
    res = subprocess.run(
        ["ffmpeg", "-i", in_vid, "-af", "silencedetect=noise=-32dB:d=0.45", "-f", "null", "-"],
        capture_output=True, text=True
    )
    starts = [float(x) for x in re.findall(r"silence_start:\s*([0-9.]+)", res.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([0-9.]+)", res.stderr)]

    if not starts or len(starts) > 40:
        _run(["ffmpeg", "-y", "-i", in_vid, "-c", "copy", out_vid])
        return

    keep, cur, pad = [], 0.0, 0.08
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else dur
        seg_end = min(dur, s + pad)
        if seg_end - cur > 0.15:
            keep.append((cur, seg_end))
        cur = max(cur, e - pad)
    if dur - cur > 0.15:
        keep.append((cur, dur))

    total_kept = sum(b - a for a, b in keep)
    if len(keep) <= 1 or (dur - total_kept) < 1.2 or total_kept < 42:
        _run(["ffmpeg", "-y", "-i", in_vid, "-c", "copy", out_vid])
        return

    parts, concat_in = [], ""
    for idx, (a, b) in enumerate(keep):
        parts.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{idx}]")
        parts.append(f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{idx}]")
        concat_in += f"[v{idx}][a{idx}]"
    fc = ";".join(parts) + f";{concat_in}concat=n={len(keep)}:v=1:a=1[v][a]"
    _run([
        "ffmpeg", "-y", "-i", in_vid, "-filter_complex", fc,
        "-map", "[v]", "-map", "[a]", "-r", "30",
        "-c:v", "libx264", "-crf", "18", "-preset", "veryfast",
        "-c:a", "aac", "-ar", "44100", out_vid
    ])


def _extract_caption_cards(wav_path):
    """Word-level Whisper timestamps -> 3-6 word editorial cards in clean Roman Hinglish."""
    model = WhisperModel("base", device="cpu", compute_type="int8")
    segs, _ = model.transcribe(wav_path, word_timestamps=True)

    raw_words = []
    for s in segs:
        for w in (s.words or []):
            tok = w.word.strip()
            if tok:
                raw_words.append({"w": tok, "s": round(w.start, 2), "e": round(w.end, 2)})

    if not raw_words:
        return []

    groups, cur = [], []
    for rw in raw_words:
        if cur:
            gap = rw["s"] - cur[-1]["e"]
            if len(cur) >= 5 or gap > 0.35 or sum(len(x["w"]) for x in cur) > 26:
                groups.append(cur)
                cur = []
        cur.append(rw)
    if cur:
        groups.append(cur)

    raw_phrases = [" ".join(x["w"] for x in g) for g in groups]
    clean_phrases = list(raw_phrases)

    api_key = os.environ.get("GEMINI_API_KEY", "")
    if api_key and raw_phrases:
        try:
            client = genai.Client(api_key=api_key)
            prompt = (
                "Convert each short Hindi/Hinglish phrase in this JSON array into crisp, emotional Roman Hinglish "
                "(ONLY English A-Z letters & numbers, NO Devanagari, NO emojis). "
                "Return ONLY a JSON array of strings of the EXACT same length:\n"
                + json.dumps(raw_phrases, ensure_ascii=False)
            )
            res = client.models.generate_content(model=GEMINI_MODEL, contents=prompt)
            txt = (res.text or "").strip().strip("`")
            if txt.startswith("json"):
                txt = txt[4:].strip()
            parsed = json.loads(txt)
            if isinstance(parsed, list) and len(parsed) == len(raw_phrases):
                clean_phrases = [str(x) for x in parsed]
        except Exception as e:
            print("Caption Hinglish fallback:", e)

    cards = []
    for g, txt in zip(groups, clean_phrases):
        clean = re.sub(r"[^A-Za-z0-9'?!., -]", "", txt).strip()
        words = [w for w in clean.split() if w]
        if not words:
            continue
        cards.append({
            "words": words,
            "start": g[0]["s"],
            "end": max(g[-1]["e"], g[0]["s"] + 0.35),
        })
    return cards


def _draw_glow_text(canvas, text, cx, y, font, fill_rgba, glow_rgba, glow_radius=12):
    """Renders text with real After-Effects style soft outer glow + crisp shadow."""
    w, h = canvas.size
    tmp = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(tmp)
    bbox = d.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x = int(cx - tw / 2)

    glow_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow_layer)
    gd.text((x, y), text, font=font, fill=glow_rgba)
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(glow_radius))
    canvas.alpha_composite(glow_layer)

    d.text((x + 3, y + 4), text, font=font, fill=(0, 0, 0, 210))
    d.text((x, y), text, font=font, fill=fill_rgba)
    canvas.alpha_composite(tmp)
    return th


def _render_caption_card_rgba(words, template, box_w=1000, box_h=380):
    """Generates a 3-layer multi-font glowing caption RGBA image (cached once per phrase)."""
    img = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    cx = box_w // 2

    if template == "3layer_stack":
        if len(words) >= 4:
            top_txt = " ".join(words[:2]).title()
            mid_txt = " ".join(words[2:-1]).upper()
            bot_txt = words[-1].lower()
        elif len(words) == 3:
            top_txt, mid_txt, bot_txt = words[0].title(), words[1].upper(), words[2].lower()
        elif len(words) == 2:
            top_txt, mid_txt, bot_txt = words[0].title(), words[1].upper(), ""
        else:
            top_txt, mid_txt, bot_txt = "", words[0].upper(), ""

        y = 25
        if top_txt:
            y += _draw_glow_text(img, top_txt, cx, y, _load_font("cursive", 58), (245, 245, 245, 255), (255, 255, 255, 110), 6) + 8
        y += _draw_glow_text(img, mid_txt, cx, y, _load_font("bold", 104), (255, 216, 77, 255), (255, 180, 0, 190), 16) + 12
        if bot_txt:
            _draw_glow_text(img, bot_txt, cx, y, _load_font("serif", 46), (235, 235, 235, 245), (0, 0, 0, 150), 5)

    elif template == "gold_cursive_pair":
        mid = max(1, (len(words) + 1) // 2)
        top_txt = " ".join(words[:mid]).upper()
        bot_txt = " ".join(words[mid:]).title()
        y = 55
        y += _draw_glow_text(img, top_txt, cx, y, _load_font("heavy", 80), (255, 214, 64, 255), (255, 175, 0, 185), 14) + 16
        if bot_txt:
            _draw_glow_text(img, bot_txt, cx, y, _load_font("cursive", 76), (255, 255, 255, 255), (255, 255, 255, 130), 8)

    elif template == "calligraphy_hero":
        hero_idx = max(range(len(words)), key=lambda i: len(words[i]))
        hero = words[hero_idx].title()
        before = " ".join(words[:hero_idx]).upper()
        after = " ".join(words[hero_idx + 1:]).upper()
        y = 22
        if before:
            y += _draw_glow_text(img, before, cx, y, _load_font("heavy", 44), (245, 245, 245, 255), (255, 255, 255, 90), 5) + 4
        y += _draw_glow_text(img, hero, cx, y, _load_font("cursive", 122), (255, 215, 70, 255), (255, 170, 0, 200), 16) + 6
        if after:
            _draw_glow_text(img, after, cx, y, _load_font("serif", 44), (230, 230, 230, 245), (0, 0, 0, 140), 5)

    else:
        mid = max(1, len(words) // 2)
        line1 = " ".join(words[:mid]).upper()
        line2 = " ".join(words[mid:]).title()
        y = 50
        y += _draw_glow_text(img, line1, cx, y, _load_font("heavy", 68), (255, 255, 255, 255), (255, 255, 255, 120), 10) + 14
        if line2:
            _draw_glow_text(img, line2, cx, y, _load_font("serif", 64), (255, 215, 80, 255), (255, 180, 0, 160), 12)

    return np.array(img)


def _render_badge_rgba(text, font_kind, size, fill=(255, 255, 255, 195), glow=(255, 215, 70, 140), box_w=960, box_h=150):
    img = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    _draw_glow_text(img, text, box_w // 2, 22, _load_font(font_kind, size), fill, glow, 10)
    return np.array(img)


def _alpha_blit(frame_bgr, overlay_rgba, x, y, opacity=1.0):
    """Fast localized alpha blend (BGR frame + RGBA overlay)."""
    if opacity <= 0.01:
        return
    oh, ow = overlay_rgba.shape[:2]
    fh, fw = frame_bgr.shape[:2]
    x1, y1 = max(0, x), max(0, y)
    x2, y2 = min(fw, x + ow), min(fh, y + oh)
    if x2 <= x1 or y2 <= y1:
        return

    ov = overlay_rgba[y1 - y:y2 - y, x1 - x:x2 - x]
    alpha = (ov[:, :, 3:4].astype(np.float32) / 255.0) * opacity
    ov_bgr = ov[:, :, [2, 1, 0]].astype(np.float32)
    roi = frame_bgr[y1:y2, x1:x2].astype(np.float32)
    frame_bgr[y1:y2, x1:x2] = (ov_bgr * alpha + roi * (1.0 - alpha)).astype(np.uint8)


def _detect_faces(frame, w, h):
    centers = []
    # Downscale for 4x faster face detection on CPU
    scale = 360.0 / max(w, 1)
    small = cv2.resize(frame, (max(2, int(w * scale)), max(2, int(h * scale)))) if scale < 1.0 else frame
    sw, sh = small.shape[1], small.shape[0]

    if MP_DETECTOR is not None:
        try:
            rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
            res = MP_DETECTOR.process(rgb)
            if res and res.detections:
                for det in res.detections:
                    bb = det.location_data.relative_bounding_box
                    cx = int((bb.xmin + bb.width * 0.5) * w)
                    centers.append(max(0, min(w, cx)))
        except Exception:
            pass

    if not centers and FACE_CASCADE is not None:
        try:
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            faces = FACE_CASCADE.detectMultiScale(
                gray, scaleFactor=1.15, minNeighbors=5, minSize=(24, 24)
            )
            for (fx, fy, fw, fh) in faces:
                cx = int(((fx + fw * 0.5) / max(sw, 1)) * w)
                centers.append(max(0, min(w, cx)))
        except Exception:
            pass

    return centers


def _make_bottom_gradient(w=OUT_W, h=720, max_alpha=195):
    grad = np.zeros((h, w, 4), dtype=np.uint8)
    grad[:, :, 3] = np.linspace(0, max_alpha, h, dtype=np.uint8)[:, None]
    return grad


def _crop_to_vertical(frame, target_cx=None):
    h, w = frame.shape[:2]
    if target_cx is None:
        target_cx = w / 2.0
    target_ratio = OUT_W / OUT_H
    if (w / h) > target_ratio:
        crop_w = max(2, int(h * target_ratio))
        x1 = int(target_cx - crop_w / 2)
        x1 = max(0, min(w - crop_w, x1))
        cropped = frame[:, x1:x1 + crop_w]
    else:
        crop_h = max(2, int(w / target_ratio))
        y1 = max(0, (h - crop_h) // 2)
        cropped = frame[y1:y1 + crop_h, :]
    return cv2.resize(cropped, (OUT_W, OUT_H), interpolation=cv2.INTER_LINEAR)


def _cut_segment(src_path, start_s, end_s, out_path):
    dur = _get_duration(src_path)
    s = max(0.0, min(float(start_s), max(0.0, dur - 1.0)))
    e = min(dur, float(end_s))
    if e - s < 0.8:
        e = min(dur, s + 5.0)
    _run([
        "ffmpeg", "-y",
        "-ss", f"{s:.3f}", "-to", f"{e:.3f}", "-i", src_path,
        "-r", "30", "-c:v", "libx264", "-crf", "18", "-preset", "veryfast",
        "-c:a", "aac", "-ar", "44100", "-ac", "2",
        out_path
    ])


def _concat_hook_body(hook_vid, body_vid, out_vid):
    cap = cv2.VideoCapture(body_vid)
    bw = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1920)
    bh = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1080)
    cap.release()

    fc = (
        f"[0:v]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},setsar=1,fps=30[v0];"
        f"[1:v]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},setsar=1,fps=30[v1];"
        f"[0:a]aresample=44100,aformat=channel_layouts=stereo[a0];"
        f"[1:a]aresample=44100,aformat=channel_layouts=stereo[a1];"
        f"[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]"
    )
    _run([
        "ffmpeg", "-y", "-i", hook_vid, "-i", body_vid,
        "-filter_complex", fc,
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-crf", "18", "-preset", "veryfast",
        "-c:a", "aac", "-ar", "44100", out_vid
    ])


def _safe_fetch_bgm(query, out_path):
    if not query:
        return None
    try:
        sig = inspect.signature(fetch_online_bgm)
        req = [p for p in sig.parameters.values() if p.default is inspect.Parameter.empty]
        res = fetch_online_bgm(query, out_path) if len(req) >= 2 else fetch_online_bgm(query)
        if isinstance(res, str) and os.path.exists(res):
            return res
        if os.path.exists(out_path):
            return out_path
    except Exception as e:
        print("BGM fetch skipped:", e)
    return None


def _safe_fetch_broll(query, out_path, duration=3):
    if not query:
        return None
    try:
        sig = inspect.signature(fetch_online_broll)
        params = list(sig.parameters.values())
        req = [p for p in params if p.default is inspect.Parameter.empty]
        if len(req) >= 3:
            res = fetch_online_broll(query, duration, out_path)
        elif len(req) == 2:
            p2 = params[1].name.lower()
            if any(k in p2 for k in ("dur", "sec", "len", "time")):
                res = fetch_online_broll(query, duration)
            else:
                res = fetch_online_broll(query, out_path)
        else:
            res = fetch_online_broll(query)
        if isinstance(res, str) and os.path.exists(res):
            return res
        if os.path.exists(out_path):
            return out_path
    except Exception as e:
        print("B-roll fetch skipped:", e)
    return None


def _save_cover_image(frame_bgr, cover_hook, watermark, cover_path):
    base = Image.fromarray(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)).convert("RGBA")

    overlay = Image.new("RGBA", (OUT_W, OUT_H), (0, 0, 0, 75))
    base.alpha_composite(overlay)

    grad = _make_bottom_gradient(OUT_W, 950, max_alpha=220)
    grad_img = Image.fromarray(grad, mode="RGBA")
    base.alpha_composite(grad_img, (0, OUT_H - 950))

    clean_hook = re.sub(r"[^A-Za-z0-9'?!., -]", "", (cover_hook or "")).strip().upper()
    if clean_hook:
        words = clean_hook.split()
        if len(words) >= 3:
            mid = len(words) // 2
            lines = [" ".join(words[:mid]), " ".join(words[mid:])]
        else:
            lines = [clean_hook]

        y = 1160
        for idx, line in enumerate(lines):
            color = (255, 215, 70, 255) if idx == len(lines) - 1 else (255, 255, 255, 255)
            glow = (255, 175, 0, 200) if idx == len(lines) - 1 else (255, 255, 255, 120)
            y += _draw_glow_text(base, line, OUT_W // 2, y, _load_font("bold", 118), color, glow, 16) + 18

    if watermark:
        _draw_glow_text(
            base, watermark, OUT_W // 2, 1720,
            _load_font("serif", 42), (255, 255, 255, 190), (0, 0, 0, 160), 8
        )

    base.convert("RGB").save(cover_path, "JPEG", quality=92)
    return cover_path


def _ensure_under_telegram_limit(video_path, max_mb=46):
    """Hard safety guarantee: if output exceeds Telegram 50 MB limit, re-encode strictly under max_mb."""
    if not os.path.exists(video_path):
        return
    size_mb = os.path.getsize(video_path) / (1024 * 1024)
    print(f"Rendered video size: {size_mb:.2f} MB")
    if size_mb <= max_mb:
        return

    dur = max(_get_duration(video_path), 1.0)
    target_kbps = max(650, int(((max_mb - 6) * 8192) / dur - 96))
    shrunk = video_path + ".shrunk.mp4"
    print(f"Video > {max_mb} MB ({size_mb:.1f} MB) -> compressing to ~{target_kbps}k for Telegram...")
    _run([
        "ffmpeg", "-y", "-i", video_path,
        "-vf", "scale=720:1280:flags=lanczos,format=yuv420p",
        "-c:v", "libx264", "-preset", "veryfast",
        "-b:v", f"{target_kbps}k", "-maxrate", f"{target_kbps}k", "-bufsize", f"{target_kbps * 2}k",
        "-c:a", "aac", "-b:a", "96k", "-ar", "44100",
        "-movflags", "+faststart", shrunk
    ])
    os.replace(shrunk, video_path)
    print(f"Compressed size: {os.path.getsize(video_path) / (1024 * 1024):.2f} MB")


def process_clip_pro(
    body_raw,
    body_s=0,
    body_e=60,
    hook_raw=None,
    hook_s=0,
    hook_e=0,
    mood="deep_motivation",
    bgm_query="",
    hook_text="",
    cover_hook="",
    broll_moments=None,
    watermark="GL",
    template_override=None,
):
    """
    Full editorial 9:16 Reel processor compatible with agent2_editor.py.
    Guaranteed < 46 MB for Telegram Bot API + fast CPU rendering.
    Returns (video_path, cover_path).
    """
    if mood not in MOOD_GRADES:
        mood = "deep_motivation"

    template = template_override if template_override in TEMPLATES else random.choice(TEMPLATES)
    broll_moments = broll_moments or []

    out_dir = "output"
    os.makedirs(out_dir, exist_ok=True)
    ts = int(time.time())
    video_path = os.path.join(out_dir, f"reel_{ts}.mp4")
    cover_path = os.path.join(out_dir, f"cover_{ts}.jpg")

    with tempfile.TemporaryDirectory() as tmpdir:
        body_cut = os.path.join(tmpdir, "body_cut.mp4")
        body_trim = os.path.join(tmpdir, "body_trim.mp4")
        assembled_vid = os.path.join(tmpdir, "assembled.mp4")
        wav_path = os.path.join(tmpdir, "audio.wav")
        raw_vid = os.path.join(tmpdir, "rendered_raw.mp4")

        _cut_segment(body_raw, body_s, body_e, body_cut)
        try:
            _trim_dead_air(body_cut, body_trim)
        except Exception as e:
            print("Trim fallback:", e)
            _run(["ffmpeg", "-y", "-i", body_cut, "-c", "copy", body_trim])

        hook_dur = 0.0
        if hook_raw and os.path.exists(hook_raw) and (float(hook_e) - float(hook_s) >= 1.5):
            try:
                hook_cut = os.path.join(tmpdir, "hook_cut.mp4")
                _cut_segment(hook_raw, hook_s, hook_e, hook_cut)
                hook_dur = _get_duration(hook_cut)
                _concat_hook_body(hook_cut, body_trim, assembled_vid)
            except Exception as e:
                print("Hook concat fallback:", e)
                hook_dur = 0.0
                assembled_vid = body_trim
        else:
            assembled_vid = body_trim

        cards = []
        try:
            _run([
                "ffmpeg", "-y", "-i", assembled_vid,
                "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav_path
            ])
            cards = _extract_caption_cards(wav_path)
        except Exception as e:
            print("Caption extraction fallback:", e)

        rendered_cards = []
        for c in cards:
            try:
                rgba = _render_caption_card_rgba(c["words"], template)
                rendered_cards.append((c["start"], c["end"], rgba))
            except Exception as e:
                print("Card render skip:", e)

        hook_badge = None
        clean_hook = re.sub(r"[^A-Za-z0-9'?!., -]", "", (hook_text or "")).strip()[:44]
        if clean_hook:
            hook_badge = _render_badge_rgba(
                clean_hook.upper(), "heavy", 54,
                fill=(255, 255, 255, 245), glow=(255, 195, 40, 185)
            )

        wm_badge = None
        if watermark:
            wm_badge = _render_badge_rgba(
                watermark, "serif", 38,
                fill=(255, 255, 255, 170), glow=(0, 0, 0, 150), box_w=700, box_h=95
            )

        grad_rgba = _make_bottom_gradient()
        bgm_path = _safe_fetch_bgm(bgm_query, os.path.join(tmpdir, "bgm.mp3"))

        broll_clips = []
        for idx, bm in enumerate(broll_moments[:4]):
            try:
                q = bm.get("query", "")
                off = float(bm.get("offset", 0)) + hook_dur
                dur = max(1.5, min(5.0, float(bm.get("duration", 3))))
                b_out = os.path.join(tmpdir, f"broll_{idx}.mp4")
                b_path = _safe_fetch_broll(q, b_out, duration=dur)
                if b_path and os.path.exists(b_path):
                    b_cap = cv2.VideoCapture(b_path)
                    if b_cap.isOpened():
                        broll_clips.append((off, off + dur, b_cap))
                    else:
                        b_cap.release()
            except Exception as e:
                print("B-roll load skip:", e)

        cap = cv2.VideoCapture(assembled_vid)
        if not cap.isOpened():
            raise RuntimeError(f"Could not open video: {assembled_vid}")

        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        if fps <= 1 or fps > 120:
            fps = 30.0
        src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1920)
        src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1080)

        writer = cv2.VideoWriter(
            raw_vid, cv2.VideoWriter_fourcc(*"mp4v"), fps, (OUT_W, OUT_H)
        )

        smooth_cx = src_w / 2.0
        target_cx = src_w / 2.0
        frame_idx = 0
        card_idx = 0
        cover_frame = None

        try:
            while True:
                ret, frame = cap.read()
                if not ret:
                    break

                t = frame_idx / fps

                if frame_idx % 12 == 0:
                    centers = _detect_faces(frame, src_w, src_h)
                    if centers:
                        target_cx = sum(centers) / len(centers)

                smooth_cx = smooth_cx * 0.88 + target_cx * 0.12
                out_frame = _crop_to_vertical(frame, smooth_cx)

                if cover_frame is None or (abs(t - (hook_dur + 2.5)) < (1.0 / fps)):
                    cover_frame = out_frame.copy()

                for bs_t, be_t, b_cap in broll_clips:
                    if bs_t <= t <= be_t:
                        bret, bframe = b_cap.read()
                        if not bret:
                            b_cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                            bret, bframe = b_cap.read()
                        if bret and bframe is not None:
                            out_frame = _crop_to_vertical(bframe)
                        break

                _alpha_blit(out_frame, grad_rgba, 0, OUT_H - grad_rgba.shape[0], opacity=1.0)

                if hook_badge is not None and t <= 3.5:
                    op = min(1.0, t / 0.25) * min(1.0, (3.5 - t) / 0.35)
                    _alpha_blit(out_frame, hook_badge, (OUT_W - hook_badge.shape[1]) // 2, 165, opacity=max(0.0, op))

                while card_idx < len(rendered_cards) and t > rendered_cards[card_idx][1]:
                    card_idx += 1
                if card_idx < len(rendered_cards):
                    cs, ce, card_rgba = rendered_cards[card_idx]
                    if cs <= t <= ce:
                        fade_in = min(1.0, (t - cs) / 0.10) if (t - cs) < 0.10 else 1.0
                        fade_out = min(1.0, (ce - t) / 0.10) if (ce - t) < 0.10 else 1.0
                        _alpha_blit(
                            out_frame, card_rgba,
                            (OUT_W - card_rgba.shape[1]) // 2, 1270,
                            opacity=max(0.0, min(fade_in, fade_out))
                        )

                if wm_badge is not None:
                    _alpha_blit(out_frame, wm_badge, (OUT_W - wm_badge.shape[1]) // 2, 1740, opacity=0.85)

                writer.write(out_frame)
                frame_idx += 1
        finally:
            cap.release()
            writer.release()
            for _, _, b_cap in broll_clips:
                try:
                    b_cap.release()
                except Exception:
                    pass

        if cover_frame is None:
            cover_frame = np.zeros((OUT_H, OUT_W, 3), dtype=np.uint8)
        _save_cover_image(cover_frame, cover_hook or hook_text, watermark, cover_path)

        # Smart bitrate cap so final MP4 stays strictly under Telegram 50 MB limit
        final_dur = max(_get_duration(assembled_vid), 1.0)
        max_v_kbps = max(850, min(3200, int((MAX_TG_MB * 8192) / final_dur - 128)))
        v_enc_opts = [
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-maxrate", f"{max_v_kbps}k", "-bufsize", f"{max_v_kbps * 2}k",
            "-c:a", "aac", "-b:a", "112k", "-ar", "44100",
            "-movflags", "+faststart", "-shortest", video_path
        ]

        grade = MOOD_GRADES[mood]
        try:
            if bgm_path and os.path.exists(bgm_path):
                fc = (
                    f"[0:v]{grade},format=yuv420p[vout];"
                    f"[1:a]volume=1.15[voice];"
                    f"[2:a]volume=0.14[bgm];"
                    f"[voice][bgm]amix=inputs=2:duration=first:dropout_transition=2[aout]"
                )
                _run([
                    "ffmpeg", "-y",
                    "-i", raw_vid,
                    "-i", assembled_vid,
                    "-stream_loop", "-1", "-i", bgm_path,
                    "-filter_complex", fc,
                    "-map", "[vout]", "-map", "[aout]",
                    *v_enc_opts
                ])
            else:
                _run([
                    "ffmpeg", "-y",
                    "-i", raw_vid,
                    "-i", assembled_vid,
                    "-vf", f"{grade},format=yuv420p",
                    "-map", "0:v:0", "-map", "1:a:0?",
                    *v_enc_opts
                ])
        except Exception as e:
            print("Final mux fallback (voice only):", e)
            _run([
                "ffmpeg", "-y",
                "-i", raw_vid,
                "-i", assembled_vid,
                "-vf", f"{grade},format=yuv420p",
                "-map", "0:v:0", "-map", "1:a:0?",
                *v_enc_opts
            ])

    _ensure_under_telegram_limit(video_path, max_mb=46)
    return video_path, cover_path
