import os
import re
import json
import math
import random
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
    if MP_DETECTOR is not None:
        try:
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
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
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            faces = FACE_CASCADE.detectMultiScale(
                gray, scaleFactor=1.15, minNeighbors=5, minSize=(40, 40)
            )
            for (fx, fy, fw, fh) in faces:
                centers.append(max(0, min(w, int(fx + fw * 0.5))))
        except Exception:
            pass

    return centers


def _make_bottom_gradient(w=OUT_W, h=680, max_alpha=185):
    grad = np.zeros((h, w, 4), dtype=np.uint8)
    ramp = np.linspace(0, max_alpha, h, dtype=np.uint8)[:, None]
    grad[:, :, 3] = ramp
    return grad


def _crop_to_vertical(frame, target_cx):
    h, w = frame.shape[:2]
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


def process_clip_pro(in_vid=None, out_vid=None, *args, **kwargs):
    """
    Full editorial 9:16 Reel processor:
    dead-air trim -> active face tracking -> glowing multi-font captions -> mood color grade + BGM mix.
    """
    in_vid = in_vid or kwargs.get("in_path") or kwargs.get("input_path") or kwargs.get("clip_path") or kwargs.get("src")
    out_vid = out_vid or kwargs.get("out_path") or kwargs.get("output_path") or kwargs.get("dst")
    if not in_vid or not out_vid:
        raise ValueError("process_clip_pro requires input and output video paths.")

    meta = {}
    for arg in args:
        if isinstance(arg, dict):
            meta.update(arg)
        elif isinstance(arg, str):
            if arg in MOOD_GRADES and "mood" not in meta:
                meta["mood"] = arg
            elif arg in TEMPLATES and "template" not in meta:
                meta["template"] = arg
            elif "hook" not in meta:
                meta["hook"] = arg
            elif "watermark" not in meta:
                meta["watermark"] = arg
    meta.update(kwargs)

    mood = meta.get("mood") or "deep_motivation"
    if mood not in MOOD_GRADES:
        mood = "deep_motivation"

    template = meta.get("template") or meta.get("style") or random.choice(TEMPLATES)
    if template not in TEMPLATES:
        template = random.choice(TEMPLATES)

    hook_text = (meta.get("hook") or meta.get("hook_text") or meta.get("title") or "").strip()
    watermark = (meta.get("watermark") or meta.get("handle") or meta.get("brand") or "@EditMasterLife").strip()
    bgm_path = meta.get("bgm_path")

    os.makedirs(os.path.dirname(os.path.abspath(out_vid)), exist_ok=True)

    with tempfile.TemporaryDirectory() as tmpdir:
        trimmed_vid = os.path.join(tmpdir, "trimmed.mp4")
        wav_path = os.path.join(tmpdir, "audio.wav")
        raw_vid = os.path.join(tmpdir, "rendered_raw.mp4")

        # 1. Dead-air trim
        try:
            _trim_dead_air(in_vid, trimmed_vid)
        except Exception as e:
            print("Trim fallback:", e)
            _run(["ffmpeg", "-y", "-i", in_vid, "-c", "copy", trimmed_vid])

        # 2. Extract audio & word-level Hinglish caption cards
        cards = []
        try:
            _run([
                "ffmpeg", "-y", "-i", trimmed_vid,
                "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav_path
            ])
            cards = _extract_caption_cards(wav_path)
        except Exception as e:
            print("Caption extraction fallback:", e)

        # Pre-render caption overlays
        rendered_cards = []
        for c in cards:
            try:
                rgba = _render_caption_card_rgba(c["words"], template)
                rendered_cards.append((c["start"], c["end"], rgba))
            except Exception as e:
                print("Card render skip:", e)

        hook_badge = None
        if hook_text:
            clean_hook = re.sub(r"[^A-Za-z0-9'?!., -]", "", hook_text).strip()[:42]
            if clean_hook:
                hook_badge = _render_badge_rgba(
                    clean_hook.upper(), "heavy", 52,
                    fill=(255, 255, 255, 245), glow=(255, 195, 40, 180)
                )

        wm_badge = None
        if watermark:
            wm_badge = _render_badge_rgba(
                watermark, "serif", 36,
                fill=(255, 255, 255, 165), glow=(0, 0, 0, 140), box_w=700, box_h=90
            )

        grad_rgba = _make_bottom_gradient()

        # 3. Optional BGM fetch
        if not bgm_path:
            try:
                fetched = fetch_online_bgm(mood)
                if isinstance(fetched, str) and os.path.exists(fetched):
                    bgm_path = fetched
            except Exception as e:
                print("BGM fetch skipped:", e)
                bgm_path = None

        # 4. Frame-by-frame active face crop + editorial overlays
        cap = cv2.VideoCapture(trimmed_vid)
        if not cap.isOpened():
            raise RuntimeError(f"Could not open video: {trimmed_vid}")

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

        try:
            while True:
                ret, frame = cap.read()
                if not ret:
                    break

                t = frame_idx / fps

                if frame_idx % 8 == 0:
                    centers = _detect_faces(frame, src_w, src_h)
                    if centers:
                        target_cx = sum(centers) / len(centers)

                smooth_cx = smooth_cx * 0.88 + target_cx * 0.12
                out_frame = _crop_to_vertical(frame, smooth_cx)

                # Bottom editorial vignette for caption readability
                _alpha_blit(out_frame, grad_rgba, 0, OUT_H - grad_rgba.shape[0], opacity=1.0)

                # Hook badge for first 3.5 seconds
                if hook_badge is not None and t <= 3.5:
                    op = min(1.0, t / 0.25) * min(1.0, (3.5 - t) / 0.35)
                    _alpha_blit(out_frame, hook_badge, (OUT_W - hook_badge.shape[1]) // 2, 160, opacity=max(0.0, op))

                # Active caption card
                while card_idx < len(rendered_cards) and t > rendered_cards[card_idx][1]:
                    card_idx += 1
                if card_idx < len(rendered_cards):
                    cs, ce, card_rgba = rendered_cards[card_idx]
                    if cs <= t <= ce:
                        fade_in = min(1.0, (t - cs) / 0.10) if (t - cs) < 0.10 else 1.0
                        fade_out = min(1.0, (ce - t) / 0.10) if (ce - t) < 0.10 else 1.0
                        _alpha_blit(
                            out_frame, card_rgba,
                            (OUT_W - card_rgba.shape[1]) // 2, 1280,
                            opacity=max(0.0, min(fade_in, fade_out))
                        )

                # Subtle watermark
                if wm_badge is not None:
                    _alpha_blit(out_frame, wm_badge, (OUT_W - wm_badge.shape[1]) // 2, 1740, opacity=0.85)

                writer.write(out_frame)
                frame_idx += 1
        finally:
            cap.release()
            writer.release()

        # 5. Final FFmpeg color grade + audio/BGM mix (Instagram/FB compatible H.264 yuv420p)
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
                    "-i", trimmed_vid,
                    "-stream_loop", "-1", "-i", bgm_path,
                    "-filter_complex", fc,
                    "-map", "[vout]", "-map", "[aout]",
                    "-c:v", "libx264", "-preset", "fast", "-crf", "20",
                    "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
                    "-movflags", "+faststart", "-shortest", out_vid
                ])
            else:
                _run([
                    "ffmpeg", "-y",
                    "-i", raw_vid,
                    "-i", trimmed_vid,
                    "-vf", f"{grade},format=yuv420p",
                    "-map", "0:v:0", "-map", "1:a:0?",
                    "-c:v", "libx264", "-preset", "fast", "-crf", "20",
                    "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
                    "-movflags", "+faststart", "-shortest", out_vid
                ])
        except Exception as e:
            print("Final mux with BGM failed, falling back to voice-only:", e)
            _run([
                "ffmpeg", "-y",
                "-i", raw_vid,
                "-i", trimmed_vid,
                "-vf", f"{grade},format=yuv420p",
                "-map", "0:v:0", "-map", "1:a:0?",
                "-c:v", "libx264", "-preset", "fast", "-crf", "20",
                "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
                "-movflags", "+faststart", "-shortest", out_vid
            ])

    return out_vid
