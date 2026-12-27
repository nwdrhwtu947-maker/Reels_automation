import os
import re
import json
import math
import random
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
        "-c:v", "libx264", "-crf", "16", "-preset", "fast",
        "-c:a", "aac", "-ar", "44100", out_vid
    ])


def _extract_caption_cards(wav_path):
    """Word-level Whisper timestamps -> 3-6 word editorial cards in clean Roman Hinglish."""
    model = WhisperModel("small", device="cpu", compute_type="int8")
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

    # Outer glow layer
    glow_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow_layer)
    gd.text((x, y), text, font=font, fill=glow_rgba)
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(glow_radius))
    canvas.alpha_composite(glow_layer)

    # Crisp drop shadow + main text
    d.text((x + 3, y + 4), text, font=font, fill=(0, 0, 0, 210))
    d.text((x, y), text, font=font, fill=fill_rgba)
    canvas.alpha_composite(tmp)
    return th


def _render_caption_card_rgba(words, template, box_w=1000, box_h=380):
    """Generates a 3-layer multi-font glowing caption RGBA image (cached once per phrase)."""
    img = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    cx = box_w // 2

    if template == "3layer_stack":
        # Top: small cursive | Middle: HUGE glowing bold | Bottom: small clean italic serif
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
        # Top: Bold Glowing Gold ALL CAPS | Bottom: Crisp White Cursive
        mid = max(1, (len(words) + 1) // 2)
        top_txt = " ".join(words[:mid]).upper()
        bot_txt = " ".join(words[mid:]).title()
        y = 55
        y += _draw_glow_text(img, top_txt, cx, y, _load_font("heavy", 80), (255, 214, 64, 255), (255, 175, 0, 185), 14) + 16
        if bot_txt:
            _draw_glow_text(img, bot_txt, cx, y, _load_font("cursive", 76), (255, 255, 255, 255), (255, 255, 255, 130), 8)

    elif template == "calligraphy_hero":
        # Normal words in crisp white sans + 1 longest power word in HUGE glowing gold calligraphy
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

    else:  # rounded_card minimal editorial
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
    if MP_DET
