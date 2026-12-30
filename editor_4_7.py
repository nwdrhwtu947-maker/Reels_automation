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

# Samsaam-inspired 3D Glow & Flow caption templates
TEMPLATES = ["aura_glow_flow", "shamani_3d_gold", "cyan_kinetic_flow", "editorial_glass_card"]

MOOD_GRADES = {
    "sad_betrayal":    "eq=contrast=1.08:saturation=0.80:brightness=-0.02,colorbalance=bs=0.05:bm=0.03",
    "hustle_attitude": "eq=contrast=1.13:saturation=0.94:brightness=-0.01,colorbalance=rs=0.03:bs=0.04",
    "money_business":  "eq=contrast=1.11:saturation=1.05:brightness=-0.01",
    "deep_motivation": "eq=contrast=1.08:saturation=1.08:brightness=0.00,colorbalance=rm=0.02:gm=0.01",
    "funny_roast":     "eq=contrast=1.05:saturation=1.15:brightness=0.02",
}

TEMPLATE_PALETTES = {
    "aura_glow_flow": {
        "active_fill": (255, 218, 68, 255),
        "active_glow": (255, 170, 0, 215),
        "normal_fill": (248, 248, 250, 255),
        "normal_glow": (255, 255, 255, 95),
        "depth_color": (18, 12, 0, 235),
        "font": "bold",
        "size": 86,
        "accent_font": "cursive",
    },
    "shamani_3d_gold": {
        "active_fill": (255, 205, 45, 255),
        "active_glow": (255, 145, 0, 225),
        "normal_fill": (255, 255, 255, 255),
        "normal_glow": (200, 220, 255, 85),
        "depth_color": (15, 10, 0, 240),
        "font": "heavy",
        "size": 80,
        "accent_font": "serif",
    },
    "cyan_kinetic_flow": {
        "active_fill": (80, 235, 255, 255),
        "active_glow": (0, 175, 255, 220),
        "normal_fill": (245, 250, 255, 255),
        "normal_glow": (180, 230, 255, 90),
        "depth_color": (0, 18, 32, 240),
        "font": "heavy",
        "size": 82,
        "accent_font": "bold",
    },
    "editorial_glass_card": {
        "active_fill": (255, 225, 95, 255),
        "active_glow": (255, 185, 20, 200),
        "normal_fill": (255, 255, 255, 255),
        "normal_glow": (255, 255, 255, 80),
        "depth_color": (10, 10, 14, 235),
        "font": "heavy",
        "size": 76,
        "accent_font": "serif",
    },
}

MP_DETECTOR = None
try:
    import mediapipe as mp
    MP_DETECTOR = mp.solutions.face_detection.FaceDetection(
        model_selection=1, min_detection_confidence=0.58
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


def _ease_out_cubic(p):
    p = max(0.0, min(1.0, p))
    return 1.0 - (1.0 - p) ** 3


def _trim_dead_air(in_vid, out_vid):
    """Gentle dead-air trim: only removes awkward pauses >= 0.65s so words/sentences never feel chopped."""
    dur = _get_duration(in_vid)
    res = subprocess.run(
        ["ffmpeg", "-i", in_vid, "-af", "silencedetect=noise=-34dB:d=0.65", "-f", "null", "-"],
        capture_output=True, text=True
    )
    starts = [float(x) for x in re.findall(r"silence_start:\s*([0-9.]+)", res.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([0-9.]+)", res.stderr)]

    if not starts or len(starts) > 35:
        _run(["ffmpeg", "-y", "-i", in_vid, "-c", "copy", out_vid])
        return

    keep, cur, pad = [], 0.0, 0.14
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else dur
        seg_end = min(dur, s + pad)
        if seg_end - cur > 0.25:
            keep.append((cur, seg_end))
        cur = max(cur, e - pad)
    if dur - cur > 0.25:
        keep.append((cur, dur))

    total_kept = sum(b - a for a, b in keep)
    if len(keep) <= 1 or (dur - total_kept) < 1.2 or total_kept < 40:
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
        "-c:v", "libx264", "-crf", "16", "-preset", "veryfast",
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100", out_vid
    ])


def _extract_word_cards_and_sentence_end(wav_path, target_dur=None):
    """
    Word-level Whisper timestamps -> 3-5 word flow cards with exact per-word start/end times,
    plus a clean sentence-end timestamp so the reel never cuts off mid-sentence.
    """
    model = WhisperModel("base", device="cpu", compute_type="int8")
    segs, _ = model.transcribe(wav_path, word_timestamps=True)

    raw_words = []
    for s in segs:
        for w in (s.words or []):
            tok = w.word.strip()
            if tok:
                raw_words.append({"w": tok, "s": round(w.start, 2), "e": round(w.end, 2)})

    if not raw_words:
        return [], None

    # Find clean sentence-end near target_dur (so we never crop mid-sentence)
    sentence_end = None
    if target_dur and target_dur > 20:
        min_end = max(25.0, target_dur - 8.0)
        max_end = target_dur + 4.5
        best_punct = None
        best_pause = None
        for idx, rw in enumerate(raw_words):
            t_end = rw["e"]
            if min_end <= t_end <= max_end:
                if re.search(r"[.?!।]$", rw["w"]):
                    best_punct = t_end + 0.25
                elif idx + 1 < len(raw_words) and (raw_words[idx + 1]["s"] - t_end) >= 0.45:
                    best_pause = t_end + 0.25
        sentence_end = best_punct or best_pause

    # Group into 2-3 word flow cards (breaking cleanly on punctuation or pauses)
    groups, cur = [], []
    for rw in raw_words:
        if cur:
            gap = rw["s"] - cur[-1]["e"]
            prev_punct = bool(re.search(r"[.?!।,]$", cur[-1]["w"]))
            if len(cur) >= 3 or gap > 0.38 or prev_punct or sum(len(x["w"]) for x in cur) > 22:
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
                "(ONLY English A-Z letters, numbers, and basic punctuation; NO Devanagari, NO emojis). "
                "Keep the word count very close to the original. "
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
        c_start = g[0]["s"]
        c_end = max(g[-1]["e"], c_start + 0.45)

        word_items = []
        if len(words) == len(g):
            for w_txt, orig in zip(words, g):
                word_items.append({"w": w_txt, "s": orig["s"], "e": max(orig["e"], orig["s"] + 0.12)})
        else:
            step = (c_end - c_start) / max(len(words), 1)
            for i, w_txt in enumerate(words):
                ws = round(c_start + i * step, 2)
                we = round(c_start + (i + 1) * step, 2)
                word_items.append({"w": w_txt, "s": ws, "e": max(we, ws + 0.12)})

        cards.append({
            "words": word_items,
            "start": c_start,
            "end": c_end,
        })
    return cards, sentence_end


def _render_3d_glow_word_sprite(text, font, fill_rgba, glow_rgba, depth_rgba, glow_radius=14):
    """
    Renders a single word with true 3D extruded depth + soft outer aura glow + crisp stroke.
    Returns an RGBA numpy array tightly padded around the word.
    """
    pad = glow_radius * 2 + 16
    dummy = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    dd = ImageDraw.Draw(dummy)
    bbox = dd.textbbox((0, 0), text, font=font, stroke_width=3)
    tw = max(4, bbox[2] - bbox[0])
    th = max(4, bbox[3] - bbox[1])
    w, h = tw + pad * 2, th + pad * 2
    ox, oy = pad - bbox[0], pad - bbox[1]

    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))

    # 1. Soft outer aura glow
    glow_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow_layer)
    gd.text((ox, oy), text, font=font, fill=glow_rgba)
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(glow_radius))
    canvas.alpha_composite(glow_layer)

    # 2. 3D Extruded depth layers (7-step diagonal extrusion for real 3D look)
    depth_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d3 = ImageDraw.Draw(depth_layer)
    for step in range(7, 0, -1):
        alpha_step = int(depth_rgba[3] * (0.45 + 0.55 * (1.0 - step / 8.0)))
        c3 = (depth_rgba[0], depth_rgba[1], depth_rgba[2], alpha_step)
        d3.text((ox + step, oy + step + 1), text, font=font, fill=c3, stroke_width=2, stroke_fill=c3)
    canvas.alpha_composite(depth_layer)

    # 3. Crisp foreground text with dark outline
    fg = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    fd = ImageDraw.Draw(fg)
    fd.text((ox, oy), text, font=font, fill=fill_rgba, stroke_width=3, stroke_fill=(0, 0, 0, 220))
    canvas.alpha_composite(fg)

    return np.array(canvas), tw, th, pad


def _build_flow_card_sprites(card, template):
    """
    Pre-renders per-word 3D glow sprites (normal + active) and computes clean 1-or-2 line layout
    so the frame loop can animate smooth Samsaam-style word-by-word flow at high speed.
    """
    pal = TEMPLATE_PALETTES.get(template, TEMPLATE_PALETTES["aura_glow_flow"])
    font = _load_font(pal["font"], pal["size"])
    word_items = card["words"]

    sprites = []
    for wi in word_items:
        txt = wi["w"].upper()
        norm_rgba, tw, th, pad = _render_3d_glow_word_sprite(
            txt, font, pal["normal_fill"], pal["normal_glow"], pal["depth_color"], glow_radius=10
        )
        act_rgba, _, _, _ = _render_3d_glow_word_sprite(
            txt, font, pal["active_fill"], pal["active_glow"], pal["depth_color"], glow_radius=16
        )
        sprites.append({
            "s": wi["s"],
            "e": wi["e"],
            "norm": norm_rgba,
            "act": act_rgba,
            "tw": tw,
            "th": th,
            "pad": pad,
        })

    # Split into 1 or 2 balanced lines within max_line_w = 880px
    gap_x = 24
    max_line_w = 880
    lines, cur_line, cur_w = [], [], 0
    for sp in sprites:
        add_w = sp["tw"] + (gap_x if cur_line else 0)
        if cur_line and (cur_w + add_w > max_line_w or len(cur_line) >= 3):
            lines.append((cur_line, cur_w))
            cur_line, cur_w = [sp], sp["tw"]
        else:
            cur_line.append(sp)
            cur_w += add_w
    if cur_line:
        lines.append((cur_line, cur_w))

    # Compute target (x, y) on 1080x1920 canvas (centered around y=1410)
    line_h = int(pal["size"] * 1.28)
    total_h = len(lines) * line_h
    base_y = 1410 - total_h // 2

    placed = []
    for li, (ln_items, ln_w) in enumerate(lines):
        cx = (OUT_W - ln_w) // 2
        cy = base_y + li * line_h
        for sp in ln_items:
            placed.append({
                "s": sp["s"],
                "e": sp["e"],
                "norm": sp["norm"],
                "act": sp["act"],
                "x": cx - sp["pad"],
                "y": cy - sp["pad"],
            })
            cx += sp["tw"] + gap_x

    # Optional subtle dark glass pill behind editorial_glass_card
    bg_pill = None
    if template == "editorial_glass_card" and lines:
        pw = min(960, max(w for _, w in lines) + 90)
        ph = total_h + 64
        pill_img = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
        pd = ImageDraw.Draw(pill_img)
        pd.rounded_rectangle([(0, 0), (pw - 1, ph - 1)], radius=34, fill=(10, 12, 18, 155), outline=(255, 255, 255, 55), width=2)
        bg_pill = (np.array(pill_img), (OUT_W - pw) // 2, base_y - 30)

    return {
        "start": card["start"],
        "end": card["end"],
        "words": placed,
        "bg_pill": bg_pill,
    }


def _render_badge_rgba(text, font_kind, size, fill=(255, 255, 255, 240), glow=(255, 200, 50, 180), box_w=960, box_h=150):
    img = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    font = _load_font(font_kind, size)
    d = ImageDraw.Draw(img)
    bbox = d.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    x = int((box_w - tw) / 2)
    y = 24

    glow_layer = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow_layer)
    gd.text((x, y), text, font=font, fill=glow)
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(12))
    img.alpha_composite(glow_layer)

    d.text((x + 3, y + 4), text, font=font, fill=(0, 0, 0, 220))
    d.text((x, y), text, font=font, fill=fill, stroke_width=2, stroke_fill=(0, 0, 0, 180))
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


def _detect_face_boxes(frame, w, h):
    """Returns list of face bounding boxes (cx, cy, fw, fh) in original frame coordinates."""
    boxes = []
    scale = 420.0 / max(w, 1)
    small = cv2.resize(frame, (max(2, int(w * scale)), max(2, int(h * scale)))) if scale < 1.0 else frame
    sw, sh = small.shape[1], small.shape[0]

    if MP_DETECTOR is not None:
        try:
            rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
            res = MP_DETECTOR.process(rgb)
            if res and res.detections:
                for det in res.detections:
                    bb = det.location_data.relative_bounding_box
                    fx = max(0.0, bb.xmin * w)
                    fy = max(0.0, bb.ymin * h)
                    fw = max(10.0, bb.width * w)
                    fh = max(10.0, bb.height * h)
                    boxes.append((fx + fw * 0.5, fy + fh * 0.5, fw, fh))
        except Exception:
            pass

    if not boxes and FACE_CASCADE is not None:
        try:
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            faces = FACE_CASCADE.detectMultiScale(
                gray, scaleFactor=1.15, minNeighbors=5, minSize=(26, 26)
            )
            for (fx, fy, fw, fh) in faces:
                ox = (fx / max(sw, 1)) * w
                oy = (fy / max(sh, 1)) * h
                ow = (fw / max(sw, 1)) * w
                oh = (fh / max(sh, 1)) * h
                boxes.append((ox + ow * 0.5, oy + oh * 0.5, ow, oh))
        except Exception:
            pass

    return boxes


def _build_zero_vibration_camera_track(vid_path, src_w, src_h, fps):
    """
    Two-pass scene-aware Face Lock & Zero-Vibration tracker:
    - Detects hard scene cuts via histogram difference.
    - Never averages 2 distant faces (which cuts both faces in half); locks onto dominant/primary face.
    - Within each scene, if face stays inside a deadzone, locks camera 100% steady (ZERO vibration).
    - Guarantees full face stays inside the 9:16 crop window with safe padding so face is never cut.
    """
    cap = cv2.VideoCapture(vid_path)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if total_frames <= 0:
        cap.release()
        return None

    target_ratio = OUT_W / OUT_H
    crop_w = max(2, int(src_h * target_ratio)) if (src_w / src_h) > target_ratio else src_w
    half_crop = crop_w / 2.0

    step = max(1, int(round(fps / 3.0)))
    samples = []
    prev_hist = None
    prev_cx = src_w / 2.0

    f_idx = 0
    while True:
        ret, frame = cap.read()
        if not ret:
            break
        if f_idx % step == 0:
            small = cv2.resize(frame, (160, 90))
            hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
            hist = cv2.calcHist([hsv], [0, 1], None, [16, 16], [0, 180, 0, 256])
            cv2.normalize(hist, hist)
            is_cut = False
            if prev_hist is not None:
                corr = cv2.compareHist(prev_hist, hist, cv2.HISTCMP_CORREL)
                if corr < 0.72:
                    is_cut = True
            prev_hist = hist

            boxes = _detect_face_boxes(frame, src_w, src_h)
            chosen = None
            if len(boxes) == 1:
                chosen = boxes[0]
            elif len(boxes) > 1:
                boxes.sort(key=lambda b: b[2] * b[3], reverse=True)
                if is_cut:
                    chosen = boxes[0]
                else:
                    top_area = boxes[0][2] * boxes[0][3]
                    near = [b for b in boxes if (b[2] * b[3]) >= 0.55 * top_area]
                    chosen = min(near, key=lambda b: abs(b[0] - prev_cx))

            if chosen is not None:
                prev_cx = chosen[0]
            samples.append((f_idx, chosen, is_cut))
        f_idx += 1
    cap.release()

    if not samples:
        return np.full(max(1, f_idx), src_w / 2.0, dtype=np.float32)

    scenes = []
    cur_scene = [samples[0]]
    for s in samples[1:]:
        if s[2]:
            scenes.append(cur_scene)
            cur_scene = [s]
        else:
            cur_scene.append(s)
    scenes.append(cur_scene)

    track = np.full(max(1, f_idx), src_w / 2.0, dtype=np.float32)
    deadzone = crop_w * 0.16

    for sc_idx, sc in enumerate(scenes):
        start_f = sc[0][0]
        end_f = scenes[sc_idx + 1][0][0] if (sc_idx + 1 < len(scenes)) else f_idx
        valid_cxs = [box[0] for _, box, _ in sc if box is not None]

        if not valid_cxs:
            track[start_f:end_f] = src_w / 2.0
            continue

        med_cx = float(np.median(valid_cxs))
        spread = float(np.percentile(valid_cxs, 90) - np.percentile(valid_cxs, 10))
        min_cx = half_crop
        max_cx = max(half_crop, src_w - half_crop)

        if spread <= deadzone * 1.4:
            track[start_f:end_f] = max(min_cx, min(max_cx, med_cx))
        else:
            cur_cam = max(min_cx, min(max_cx, valid_cxs[0]))
            key_f, key_x = [], []
            for sf, box, _ in sc:
                if box is not None:
                    fx = box[0]
                    if abs(fx - cur_cam) > deadzone:
                        cur_cam = cur_cam + (fx - cur_cam) * 0.35
                        cur_cam = max(min_cx, min(max_cx, cur_cam))
                key_f.append(sf)
                key_x.append(cur_cam)
            f_range = np.arange(start_f, end_f)
            interp_x = np.interp(f_range, key_f, key_x)
            win = max(5, int(fps * 0.5) | 1)
            if len(interp_x) > win:
                kernel = np.ones(win, dtype=np.float32) / win
                padded = np.pad(interp_x, win // 2, mode="edge")
                interp_x = np.convolve(padded, kernel, mode="valid")[:len(interp_x)]
            track[start_f:end_f] = np.clip(interp_x, min_cx, max_cx)

    return track


def _make_bottom_gradient(w=OUT_W, h=740, max_alpha=205):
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
        x1 = int(round(target_cx - crop_w / 2.0))
        x1 = max(0, min(w - crop_w, x1))
        cropped = frame[:, x1:x1 + crop_w]
    else:
        crop_h = max(2, int(w / target_ratio))
        y1 = max(0, (h - crop_h) // 2)
        cropped = frame[y1:y1 + crop_h, :]
    return cv2.resize(cropped, (OUT_W, OUT_H), interpolation=cv2.INTER_CUBIC)


def _cut_segment(src_path, start_s, end_s, out_path):
    dur = _get_duration(src_path)
    s = max(0.0, min(float(start_s), max(0.0, dur - 1.0)))
    e = min(dur, float(end_s))
    if e - s < 0.8:
        e = min(dur, s + 5.0)
    _run([
        "ffmpeg", "-y",
        "-ss", f"{s:.3f}", "-to", f"{e:.3f}", "-i", src_path,
        "-r", "30", "-c:v", "libx264", "-crf", "16", "-preset", "veryfast",
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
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
        "-c:v", "libx264", "-crf", "16", "-preset", "veryfast",
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100", out_vid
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


def _fetch_pixabay_broll(query, out_path):
    """Fetches crisp HD stock B-roll from Pixabay if PIXABAY_API_KEY is configured."""
    api_key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not api_key or not query:
        return None
    try:
        r = requests.get(
            "https://pixabay.com/api/videos/",
            params={"key": api_key, "q": query[:95], "per_page": 6, "safesearch": "true"},
            timeout=15,
        )
        if r.status_code != 200:
            return None
        hits = r.json().get("hits", [])
        candidates = []
        for h in hits:
            vids = h.get("videos", {})
            for tier in ("large", "medium"):
                v = vids.get(tier) or {}
                url = v.get("url")
                w, ht = int(v.get("width") or 0), int(v.get("height") or 0)
                if url and max(w, ht) >= 720:
                    is_vertical = 1 if ht > w else 0
                    candidates.append((is_vertical, max(w, ht), url))
                    break
        candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
        for _, _, url in candidates[:2]:
            with requests.get(url, stream=True, timeout=30) as dr:
                dr.raise_for_status()
                with open(out_path, "wb") as fp:
                    for chunk in dr.iter_content(1024 * 256):
                        fp.write(chunk)
            if os.path.exists(out_path) and os.path.getsize(out_path) > 50000:
                return out_path
    except Exception as e:
        print("Pixabay B-roll fallback:", e)
    return None


def _fetch_pexels_broll(query, out_path):
    """Fetches crisp 1080p vertical stock B-roll from Pexels if PEXELS_API_KEY is configured."""
    api_key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not api_key or not query:
        return None
    try:
        r = requests.get(
            "https://api.pexels.com/videos/search",
            headers={"Authorization": api_key},
            params={"query": query, "orientation": "portrait", "per_page": 3},
            timeout=15,
        )
        if r.status_code != 200:
            return None
        vids = r.json().get("videos", [])
        for v in vids:
            files = sorted(
                v.get("video_files", []),
                key=lambda f: abs((f.get("height") or 0) - 1920),
            )
            for vf in files:
                link = vf.get("link")
                if link and (vf.get("width") or 0) >= 720:
                    with requests.get(link, stream=True, timeout=30) as dr:
                        dr.raise_for_status()
                        with open(out_path, "wb") as fp:
                            for chunk in dr.iter_content(1024 * 256):
                                fp.write(chunk)
                    if os.path.exists(out_path) and os.path.getsize(out_path) > 50000:
                        return out_path
    except Exception as e:
        print("Pexels B-roll fallback:", e)
    return None


def _safe_fetch_broll(query, out_path, duration=3):
    if not query:
        return None
    pb = _fetch_pixabay_broll(query, out_path)
    if pb:
        return pb
    px = _fetch_pexels_broll(query, out_path)
    if px:
        return px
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
    overlay = Image.new("RGBA", (OUT_W, OUT_H), (0, 0, 0, 70))
    base.alpha_composite(overlay)

    grad = _make_bottom_gradient(OUT_W, 950, max_alpha=225)
    base.alpha_composite(Image.fromarray(grad, mode="RGBA"), (0, OUT_H - 950))

    clean_hook = re.sub(r"[^A-Za-z0-9'?!., -]", "", (cover_hook or "")).strip().upper()
    if clean_hook:
        words = clean_hook.split()
        if len(words) >= 3:
            mid = len(words) // 2
            lines = [" ".join(words[:mid]), " ".join(words[mid:])]
        else:
            lines = [clean_hook]

        y = 1150
        font = _load_font("bold", 114)
        for idx, line in enumerate(lines):
            is_last = (idx == len(lines) - 1)
            fill = (255, 215, 70, 255) if is_last else (255, 255, 255, 255)
            glow = (255, 170, 0, 210) if is_last else (255, 255, 255, 120)
            sp, tw, th, pad = _render_3d_glow_word_sprite(line, font, fill, glow, (15, 10, 0, 235), glow_radius=16)
            sp_img = Image.fromarray(sp, mode="RGBA")
            base.alpha_composite(sp_img, ((OUT_W - sp.shape[1]) // 2, y - pad))
            y += th + 28

    if watermark:
        wm = _render_badge_rgba(watermark, "serif", 42, (255, 255, 255, 195), (0, 0, 0, 160), 600, 100)
        base.alpha_composite(Image.fromarray(wm, mode="RGBA"), ((OUT_W - 600) // 2, 1715))

    base.convert("RGB").save(cover_path, "JPEG", quality=94)
    return cover_path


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
    Studio-grade 9:16 Reel processor:
    - Zero-vibration scene-locked face tracking (face never cut)
    - Samsaam-style 3D Glow + Word-by-Word Flow animated captions
    - Sentence-end clean cut (never cuts mid-sentence)
    - Pixabay + Pexels + YouTube B-roll fallback
    - Direct FFmpeg H.264 pipe (CRF 17) -> ZERO quality compromise (1080x1920 HD)
    Returns (video_path, cover_path).
    """
    if mood not in MOOD_GRADES:
        mood = "deep_motivation"

    template = template_override or os.getenv("GL_CAPTION_PRESET")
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
        snapped_vid = os.path.join(tmpdir, "snapped.mp4")
        wav_path = os.path.join(tmpdir, "audio.wav")
        raw_h264 = os.path.join(tmpdir, "rendered_hq.mp4")

        # Cut with +4s tail buffer so we can snap cleanly to the sentence end
        target_body_dur = max(15.0, float(body_e) - float(body_s))
        _cut_segment(body_raw, body_s, float(body_e) + 4.0, body_cut)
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

        # Extract word-level timestamps & snap end to sentence boundary
        cards = []
        try:
            _run([
                "ffmpeg", "-y", "-i", assembled_vid,
                "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav_path
            ])
            cards, sent_end = _extract_word_cards_and_sentence_end(
                wav_path, target_dur=hook_dur + target_body_dur
            )
            full_dur = _get_duration(assembled_vid)
            if sent_end and 20.0 < sent_end < (full_dur - 0.35):
                _cut_segment(assembled_vid, 0.0, sent_end, snapped_vid)
                assembled_vid = snapped_vid
                cards = [c for c in cards if c["start"] < sent_end]
        except Exception as e:
            print("Caption/sentence-snap fallback:", e)

        if not cards:
            raise RuntimeError("No timed words available for captions. Check transcription logs.")
        flow_cards = []
        if template in TEMPLATES:
            flow_cards = [_build_flow_card_sprites(c, template) for c in cards]

        hook_badge = None
        clean_hook = re.sub(r"[^A-Za-z0-9'?!., -]", "", (hook_text or "")).strip()[:44]
        if clean_hook:
            hook_badge = _render_badge_rgba(
                clean_hook.upper(), "heavy", 54,
                fill=(255, 255, 255, 250), glow=(255, 190, 35, 200)
            )

        wm_badge = None
        if watermark:
            wm_badge = _render_badge_rgba(
                watermark, "serif", 38,
                fill=(255, 255, 255, 175), glow=(0, 0, 0, 150), box_w=700, box_h=95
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
        cap.release()

        # Pass 1: Zero-vibration scene-locked face tracking
        cam_track = _build_zero_vibration_camera_track(assembled_vid, src_w, src_h, fps)

        # Pass 2: Direct FFmpeg H.264 pipe (NO low-quality mp4v intermediate!)
        cap = cv2.VideoCapture(assembled_vid)
        ffmpeg_pipe = subprocess.Popen(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-f", "rawvideo", "-vcodec", "rawvideo",
                "-pix_fmt", "bgr24", "-s", f"{OUT_W}x{OUT_H}", "-r", f"{fps:.3f}",
                "-i", "-",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
                "-pix_fmt", "yuv420p", raw_h264
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=None,
        )

        frame_idx = 0
        card_idx = 0
        cover_frame = None

        motion = None
        motion_idx = 0
        try:
            if template not in TEMPLATES:
                from gl_motion import Motion
                motion = Motion(template)
            rendered_caption = False
            while True:
                ret, frame = cap.read()
                if not ret:
                    break

                t = frame_idx / fps
                cam_cx = float(cam_track[min(frame_idx, len(cam_track) - 1)]) if cam_track is not None else (src_w / 2.0)
                out_frame = _crop_to_vertical(frame, cam_cx)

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

                # Smooth slide-in hook badge
                if hook_badge is not None and t <= 3.5:
                    in_p = _ease_out_cubic(t / 0.30)
                    out_op = min(1.0, (3.5 - t) / 0.35)
                    dy_hook = int((1.0 - in_p) * -28)
                    _alpha_blit(
                        out_frame, hook_badge,
                        (OUT_W - hook_badge.shape[1]) // 2, 165 + dy_hook,
                        opacity=max(0.0, min(in_p, out_op))
                    )

                if motion is not None:
                    while motion_idx + 1 < len(cards) and cards[motion_idx + 1]["start"] <= t:
                        motion_idx += 1
                    current = cards[motion_idx]
                    if current["start"] <= t < current["end"]:
                        overlay = motion.frame(current, t)
                        if overlay is not None:
                            _alpha_blit(out_frame, *overlay)
                            rendered_caption = True
                if motion is None:
                    # Samsaam-style Word-by-Word Flow + 3D Aura Glow captions
                    while card_idx < len(flow_cards) and t > flow_cards[card_idx]["end"] + 0.05:
                        card_idx += 1
                    if card_idx < len(flow_cards):
                        fc_item = flow_cards[card_idx]
                        cs, ce = fc_item["start"], fc_item["end"]
                        if (cs - 0.04) <= t <= (ce + 0.05):
                            card_out = min(1.0, (ce + 0.05 - t) / 0.10) if t > (ce - 0.05) else 1.0
                            if fc_item["bg_pill"] is not None:
                                pill_rgba, px, py = fc_item["bg_pill"]
                                pill_in = _ease_out_cubic((t - cs) / 0.14)
                                _alpha_blit(out_frame, pill_rgba, px, py, opacity=max(0.0, min(pill_in, card_out)))

                            for w_sp in fc_item["words"]:
                                ws, we = w_sp["s"], w_sp["e"]
                                if t < ws - 0.03:
                                    continue
                                # Smooth upward flow reveal (no harsh pop)
                                flow_p = _ease_out_cubic((t - ws) / 0.18)
                                dy = int(round((1.0 - flow_p) * 32))
                                is_active = (ws <= t <= we + 0.06)
                                sprite = w_sp["act"] if is_active else w_sp["norm"]
                                op = max(0.0, min(flow_p, card_out))
                                _alpha_blit(out_frame, sprite, w_sp["x"], w_sp["y"] + dy, opacity=op)

                if wm_badge is not None:
                    _alpha_blit(out_frame, wm_badge, (OUT_W - wm_badge.shape[1]) // 2, 1745, opacity=0.85)

                ffmpeg_pipe.stdin.write(out_frame.tobytes())
                frame_idx += 1
            if motion is not None and not rendered_caption:
                raise RuntimeError("No V2 caption frames rendered")
        finally:
            if motion is not None:
                motion.close()
            cap.release()
            if ffmpeg_pipe.stdin:
                ffmpeg_pipe.stdin.close()
            ffmpeg_pipe.wait()
            for _, _, b_cap in broll_clips:
                try:
                    b_cap.release()
                except Exception:
                    pass

        if ffmpeg_pipe.returncode:
            raise RuntimeError("Caption video encoding failed")
        if cover_frame is None:
            cover_frame = np.zeros((OUT_H, OUT_W, 3), dtype=np.uint8)
        _save_cover_image(cover_frame, cover_hook or hook_text, watermark, cover_path)

        # Final High-Clarity 1080x1920 Export (CRF 17, 192k AAC - NO quality compromise)
        v_enc_opts = [
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "17",
            "-profile:v", "high", "-level", "4.2",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100",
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
                    "-i", raw_h264,
                    "-i", assembled_vid,
                    "-stream_loop", "-1", "-i", bgm_path,
                    "-filter_complex", fc,
                    "-map", "[vout]", "-map", "[aout]",
                    *v_enc_opts
                ])
            else:
                _run([
                    "ffmpeg", "-y",
                    "-i", raw_h264,
                    "-i", assembled_vid,
                    "-vf", f"{grade},format=yuv420p",
                    "-map", "0:v:0", "-map", "1:a:0?",
                    *v_enc_opts
                ])
        except Exception as e:
            print("Final mux fallback (voice only):", e)
            _run([
                "ffmpeg", "-y",
                "-i", raw_h264,
                "-i", assembled_vid,
                "-vf", f"{grade},format=yuv420p",
                "-map", "0:v:0", "-map", "1:a:0?",
                *v_enc_opts
            ])

    size_mb = os.path.getsize(video_path) / (1024 * 1024) if os.path.exists(video_path) else 0
    print(f"Final Studio HD Reel ready: {video_path} ({size_mb:.2f} MB)")
    return video_path, cover_path
