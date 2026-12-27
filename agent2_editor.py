import os, re, json, time, random, inspect, tempfile, subprocess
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
    MP_DETECTOR = mp.solutions.face_detection.FaceDetection(model_selection=1, min_detection_confidence=0.55)
except Exception:
    pass

try:
    FACE_CASCADE = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
except Exception:
    FACE_CASCADE = None


def _run(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def _get_duration(path):
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", path
    ]).decode().strip()
    return float(out or 10)


def _load_font(kind, size):
    paths = {
        "bold": ["assets/fonts/Anton-Regular.ttf", "assets/fonts/Montserrat-Black.ttf"],
        "heavy": ["assets/fonts/Montserrat-Black.ttf", "assets/fonts/Anton-Regular.ttf"],
        "cursive": ["assets/fonts/GreatVibes-Regular.ttf", "assets/fonts/PlayfairDisplay-Italic.ttf"],
        "serif": ["assets/fonts/PlayfairDisplay-Italic.ttf", "assets/fonts/Montserrat-Black.ttf"],
    }
    fallbacks = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf"]
    for p in paths.get(kind, []) + fallbacks:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _trim_dead_air(in_vid, out_vid):
    dur = _get_duration(in_vid)
    res = subprocess.run(["ffmpeg", "-i", in_vid, "-af", "silencedetect=noise=-32dB:d=0.45", "-f", "null", "-"], capture_output=True, text=True)
    starts = [float(x) for x in re.findall(r"silence_start:\s*([0-9.]+)", res.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([0-9.]+)", res.stderr)]
    if not starts or len(starts) > 40:
        _run(["ffmpeg", "-y", "-i", in_vid, "-c", "copy", out_vid])
        return
    keep, cur = [], 0.0
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else dur
        seg_end = min(dur, s + 0.08)
        if seg_end - cur > 0.15:
            keep.append((cur, seg_end))
        cur = max(cur, e - 0.08)
    if dur - cur > 0.15:
        keep.append((cur, dur))
    kept = sum(b - a for a, b in keep)
    if len(keep) <= 1 or (dur - kept) < 1.2 or kept < 42:
        _run(["ffmpeg", "-y", "-i", in_vid, "-c", "copy", out_vid])
        return
    parts, cin = [], ""
    for i, (a, b) in enumerate(keep):
        parts += [f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{i}]", f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{i}]"]
        cin += f"[v{i}][a{i}]"
    fc = ";".join(parts) + f";{cin}concat=n={len(keep)}:v=1:a=1[v][a]"
    _run(["ffmpeg", "-y", "-i", in_vid, "-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-r", "30", "-c:v", "libx264", "-crf", "16", "-preset", "fast", "-c:a", "aac", "-ar", "44100", out_vid])


def _extract_caption_cards(wav_path):
    model = WhisperModel("small", device="cpu", compute_type="int8")
    segs, _ = model.transcribe(wav_path, word_timestamps=True)
    raw_words = [{"w": w.word.strip(), "s": round(w.start, 2), "e": round(w.end, 2)} for s in segs for w in (s.words or []) if w.word.strip()]
    if not raw_words:
        return []
    groups, cur = [], []
    for rw in raw_words:
        if cur and (len(cur) >= 5 or (rw["s"] - cur[-1]["e"]) > 0.35 or sum(len(x["w"]) for x in cur) > 26):
            groups.append(cur)
            cur = []
        cur.append(rw)
    if cur:
        groups.append(cur)
    raw_phrases = [" ".join(x["w"] for x in g) for g in groups]
    clean_phrases = list(raw_phrases)
    api_key = os.environ.get("GEMINI_API_KEY", "")
    if api_key:
        try:
            client = genai.Client(api_key=api_key)
            prompt = "Convert each Hindi/Hinglish phrase in this JSON array into crisp Roman Hinglish (ONLY A-Z & numbers, NO Devanagari, NO emojis). Return ONLY a JSON array of the exact same length:\n" + json.dumps(raw_phrases, ensure_ascii=False)
            txt = (client.models.generate_content(model=GEMINI_MODEL, contents=prompt).text or "").strip().strip("`")
            if txt.startswith("json"):
                txt = txt[4:].strip()
            parsed = json.loads(txt)
            if isinstance(parsed, list) and len(parsed) == len(raw_phrases):
                clean_phrases = [str(x) for x in parsed]
        except Exception as e:
            print("Caption Hinglish fallback:", e)
    cards = []
    for g, txt in zip(groups, clean_phrases):
        words = [w for w in re.sub(r"[^A-Za-z0-9'?!., -]", "", txt).strip().split() if w]
        if words:
            cards.append({"words": words, "start": g[0]["s"], "end": max(g[-1]["e"], g[0]["s"] + 0.35)})
    return cards


def _draw_glow_text(canvas, text, cx, y, font, fill_rgba, glow_rgba, glow_radius=12):
    w, h = canvas.size
    tmp = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(tmp)
    bb = d.textbbox((0, 0), text, font=font)
    x = int(cx - (bb[2] - bb[0]) / 2)
    gl = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(gl).text((x, y), text, font=font, fill=glow_rgba)
    canvas.alpha_composite(gl.filter(ImageFilter.GaussianBlur(glow_radius)))
    d.text((x + 3, y + 4), text, font=font, fill=(0, 0, 0, 210))
    d.text((x, y), text, font=font, fill=fill_rgba)
    canvas.alpha_composite(tmp)
    return bb[3] - bb[1]


def _render_caption_card_rgba(words, template, box_w=1000, box_h=380):
    img = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    cx = box_w // 2
    if template == "3layer_stack":
        if len(words) >= 4:
            t1, t2, t3 = " ".join(words[:2]).title(), " ".join(words[2:-1]).upper(), words[-1].lower()
        elif len(words) == 3:
            t1, t2, t3 = words[0].title(), words[1].upper(), words[2].lower()
        elif len(words) == 2:
            t1, t2, t3 = words[0].title(), words[1].upper(), ""
        else:
            t1, t2, t3 = "", words[0].upper(), ""
        y = 25
        if t1:
            y += _draw_glow_text(img, t1, cx, y, _load_font("cursive", 58), (245, 245, 245, 255), (255, 255, 255, 110), 6) + 8
        y += _draw_glow_text(img, t2, cx, y, _load_font("bold", 104), (255, 216, 77, 255), (255, 180, 0, 190), 16) + 12
        if t3:
            _draw_glow_text(img, t3, cx, y, _load_font("serif", 46), (235, 235, 235, 245), (0, 0, 0, 150), 5)
    elif template == "gold_cursive_pair":
        m = max(1, (len(words) + 1) // 2)
        y = 55 + _draw_glow_text(img, " ".join(words[:m]).upper(), cx, 55, _load_font("heavy", 80), (255, 214, 64, 255), (255, 175, 0, 185), 14) + 16
        bot = " ".join(words[m:]).title()
        if bot:
            _draw_glow_text(img, bot, cx, y, _load_font("cursive", 76), (255, 255, 255, 255), (255, 255, 255, 130), 8)
    elif template == "calligraphy_hero":
        hi = max(range(len(words)), key=lambda i: len(words[i]))
        before, hero, after = " ".join(words[:hi]).upper(), words[hi].title(), " ".join(words[hi + 1:]).upper()
        y = 22
        if before:
            y += _draw_glow_text(img, before, cx, y, _load_font("heavy", 44), (245, 245, 245, 255), (255, 255, 255, 90), 5) + 4
        y += _draw_glow_text(img, hero, cx, y, _load_font("cursive", 122), (255, 215, 70, 255), (255, 170, 0, 200), 16) + 6
        if after:
            _draw_glow_text(img, after, cx, y, _load_font("serif", 44), (230, 230, 230, 245), (0, 0, 0, 140), 5)
    else:
        m = max(1, len(words) // 2)
        y = 50 + _draw_glow_text(img, " ".join(words[:m]).upper(), cx, 50, _load_font("heavy", 68), (255, 255, 255, 255), (255, 255, 255, 120), 10) + 14
        l2 = " ".join(words[m:]).title()
        if l2:
            _draw_glow_text(img, l2, cx, y, _load_font("serif", 64), (255, 215, 80, 255), (255, 180, 0, 160), 12)
    return np.array(img)


def _render_badge_rgba(text, font_kind, size, fill=(255, 255, 255, 195), glow=(255, 215, 70, 140), box_w=960, box_h=150):
    img = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    _draw_glow_text(img, text, box_w // 2, 22, _load_font(font_kind, size), fill, glow, 10)
    return np.array(img)


def _alpha_blit(frame_bgr, overlay_rgba, x, y, opacity=1.0):
    if opacity <= 0.01:
        return
    oh, ow = overlay_rgba.shape[:2]
    fh, fw = frame_bgr.shape[:2]
    x1, y1, x2, y2 = max(0, x), max(0, y), min(fw, x + ow), min(fh, y + oh)
    if x2 <= x1 or y2 <= y1:
        return
    ov = overlay_rgba[y1 - y:y2 - y, x1 - x:x2 - x]
    a = (ov[:, :, 3:4].astype(np.float32) / 255.0) * opacity
    frame_bgr[y1:y2, x1:x2] = (ov[:, :, [2, 1, 0]].astype(np.float32) * a + frame_bgr[y1:y2, x1:x2].astype(np.float32) * (1.0 - a)).astype(np.uint8)


def _detect_faces(frame, w, h):
    centers = []
    if MP_DETECTOR is not None:
        try:
            res = MP_DETECTOR.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            for det in (res.detections or []):
                bb = det.location_data.relative_bounding_box
                centers.append(max(0, min(w, int((bb.xmin + bb.width * 0.5) * w))))
        except Exception:
            pass
    if not centers and FACE_CASCADE is not None:
        try:
            for (fx, fy, fw, fh) in FACE_CASCADE.detectMultiScale(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), 1.15, 5, minSize=(40, 40)):
                centers.append(max(0, min(w, int(fx + fw * 0.5))))
        except Exception:
            pass
    return centers


def _make_bottom_gradient(w=OUT_W, h=720, max_alpha=195):
    g = np.zeros((h, w, 4), dtype=np.uint8)
    g[:, :, 3] = np.linspace(0, max_alpha, h, dtype=np.uint8)[:, None]
    return g


def _crop_to_vertical(frame, target_cx=None):
    h, w = frame.shape[:2]
    target_cx = w / 2.0 if target_cx is None else target_cx
    ratio = OUT_W / OUT_H
    if (w / h) > ratio:
        cw = max(2, int(h * ratio))
        x1 = max(0, min(w - cw, int(target_cx - cw / 2)))
        crop = frame[:, x1:x1 + cw]
    else:
        ch = max(2, int(w / ratio))
        y1 = max(0, (h - ch) // 2)
        crop = frame[y1:y1 + ch, :]
    return cv2.resize(crop, (OUT_W, OUT_H), interpolation=cv2.INTER_LINEAR)


def _cut_segment(src, s, e, out):
    dur = _get_duration(src)
    s = max(0.0, min(float(s), max(0.0, dur - 1.0)))
    e = min(dur, float(e))
    if e - s < 0.8:
        e = min(dur, s + 5.0)
    _run(["ffmpeg", "-y", "-ss", f"{s:.3f}", "-to", f"{e:.3f}", "-i", src, "-r", "30", "-c:v", "libx264", "-crf", "16", "-preset", "fast", "-c:a", "aac", "-ar", "44100", "-ac", "2", out])


def _concat_hook_body(hook_vid, body_vid, out_vid):
    cap = cv2.VideoCapture(body_vid)
    bw, bh = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1920), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1080)
    cap.release()
    fc = (
        f"[0:v]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},setsar=1,fps=30[v0];"
        f"[1:v]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},setsar=1,fps=30[v1];"
        f"[0:a]aresample=44100,aformat=channel_layouts=stereo[a0];[1:a]aresample=44100,aformat=channel_layouts=stereo[a1];"
        f"[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]"
    )
    _run(["ffmpeg", "-y", "-i", hook_vid, "-i", body_vid, "-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-crf", "16", "-preset", "fast", "-c:a", "aac", "-ar", "44100", out_vid])


def _safe_fetch_bgm(query, out_path):
    if not query:
        return None
    try:
        req = [p for p in inspect.signature(fetch_online_bgm).parameters.values() if p.default is inspect.Parameter.empty]
        res = fetch_online_bgm(query, out_path) if len(req) >= 2 else fetch_online_bgm(query)
        return res if (isinstance(res, str) and os.path.exists(res)) else (out_path if os.path.exists(out_path) else None)
    except Exception as e:
        print("BGM fetch skipped:", e)
        return None


def _safe_fetch_broll(query, out_path, duration=3):
    if not query:
        return None
    try:
        params = list(inspect.signature(fetch_online_broll).parameters.values())
        req = [p for p in params if p.default is inspect.Parameter.empty]
        if len(req) >= 3:
            res = fetch_online_broll(query, duration, out_path)
        elif len(req) == 2:
            res = fetch_online_broll(query, duration) if any(k in params[1].name.lower() for k in ("dur", "sec", "len", "time")) else fetch_online_broll(query, out_path)
        else:
            res = fetch_online_broll(query)
        return res if (isinstance(res, str) and os.path.exists(res)) else (out_path if os.path.exists(out_path) else None)
    except Exception as e:
        print("B-roll fetch skipped:", e)
        return None


def _save_cover_image(frame_bgr, cover_hook, watermark, cover_path):
    base = Image.fromarray(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)).convert("RGBA")
    base.alpha_composite(Image.new("RGBA", (OUT_W, OUT_H), (0, 0, 0, 75)))
    base.alpha_composite(Image.fromarray(_make_bottom_gradient(OUT_W, 950, 220), mode="RGBA"), (0, OUT_H - 950))
    clean = re.sub(r"[^A-Za-z0-9'?!., -]", "", (cover_hook or "")).strip().upper()
    if clean:
        words = clean.split()
        lines = [" ".join(words[:len(words) // 2]), " ".join(words[len(words) // 2:])] if len(words) >= 3 else [clean]
        y = 1160
        for i, line in enumerate(lines):
            col = (255, 215, 70, 255) if i == len(lines) - 1 else (255, 255, 255, 255)
            glw = (255, 175, 0, 200) if i == len(lines) - 1 else (255, 255, 255, 120)
            y += _draw_glow_text(base, line, OUT_W // 2, y, _load_font("bold", 118), col, glw, 16) + 18
    if watermark:
        _draw_glow_text(base, watermark, OUT_W // 2, 1720, _load_font("serif", 42), (255, 255, 255, 190), (0, 0, 0, 160), 8)
    base.convert("RGB").save(cover_path, "JPEG", quality=92)


def process_clip_pro(body_raw, body_s=0, body_e=60, hook_raw=None, hook_s=0, hook_e=0, mood="deep_motivation", bgm_query="", hook_text="", cover_hook="", broll_moments=None, watermark="GL", template_override=None):
    mood = mood if mood in MOOD_GRADES else "deep_motivation"
    template = template_override if template_override in TEMPLATES else random.choice(TEMPLATES)
    os.makedirs("output", exist_ok=True)
    ts = int(time.time())
    video_path, cover_path = f"output/reel_{ts}.mp4", f"output/cover_{ts}.jpg"

    with tempfile.TemporaryDirectory() as tmp:
        body_cut, body_trim, assembled, wav, raw_vid = [os.path.join(tmp, n) for n in ("b.mp4", "bt.mp4", "asm.mp4", "a.wav", "raw.mp4")]
        _cut_segment(body_raw, body_s, body_e, body_cut)
        try:
            _trim_dead_air(body_cut, body_trim)
        except Exception:
            _run(["ffmpeg", "-y", "-i", body_cut, "-c", "copy", body_trim])

        hook_dur = 0.0
        if hook_raw and os.path.exists(hook_raw) and (float(hook_e) - float(hook_s) >= 1.5):
            try:
                hc = os.path.join(tmp, "h.mp4")
                _cut_segment(hook_raw, hook_s, hook_e, hc)
                hook_dur = _get_duration(hc)
                _concat_hook_body(hc, body_trim, assembled)
            except Exception:
                hook_dur, assembled = 0.0, body_trim
        else:
            assembled = body_trim

        rendered_cards = []
        try:
            _run(["ffmpeg", "-y", "-i", assembled, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav])
            for c in _extract_caption_cards(wav):
                rendered_cards.append((c["start"], c["end"], _render_caption_card_rgba(c["words"], template)))
        except Exception as e:
            print("Caption fallback:", e)

        clean_hook = re.sub(r"[^A-Za-z0-9'?!., -]", "", (hook_text or "")).strip()[:44]
        hook_badge = _render_badge_rgba(clean_hook.upper(), "heavy", 54, (255, 255, 255, 245), (255, 195, 40, 185)) if clean_hook else None
        wm_badge = _render_badge_rgba(watermark, "serif", 38, (255, 255, 255, 170), (0, 0, 0, 150), 700, 95) if watermark else None
        grad_rgba = _make_bottom_gradient()
        bgm_path = _safe_fetch_bgm(bgm_query, os.path.join(tmp, "bgm.mp3"))

        broll_clips = []
        for idx, bm in enumerate((broll_moments or [])[:4]):
            try:
                off, dur = float(bm.get("offset", 0)) + hook_dur, max(1.5, min(5.0, float(bm.get("duration", 3))))
                bp = _safe_fetch_broll(bm.get("query", ""), os.path.join(tmp, f"br_{idx}.mp4"), dur)
                if bp and os.path.exists(bp):
                    bc = cv2.VideoCapture(bp)
                    if bc.isOpened():
                        broll_clips.append((off, off + dur, bc))
                    else:
                        bc.release()
            except Exception:
                pass

        cap = cv2.VideoCapture(assembled)
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        fps = fps if 1 < fps <= 120 else 30.0
        sw, sh = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1920), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1080)
        writer = cv2.VideoWriter(raw_vid, cv2.VideoWriter_fourcc(*"mp4v"), fps, (OUT_W, OUT_H))
        smooth_cx = target_cx = sw / 2.0
        f_idx, c_idx, cover_frame = 0, 0, None

        try:
            while True:
                ret, frame = cap.read()
                if not ret:
                    break
                t = f_idx / fps
                if f_idx % 8 == 0:
                    cs = _detect_faces(frame, sw, sh)
                    if cs:
                        target_cx = sum(cs) / len(cs)
                smooth_cx = smooth_cx * 0.88 + target_cx * 0.12
                out_f = _crop_to_vertical(frame, smooth_cx)
                if cover_frame is None or abs(t - (hook_dur + 2.5)) < (1.0 / fps):
                    cover_frame = out_f.copy()
                for bs_t, be_t, bc in broll_clips:
                    if bs_t <= t <= be_t:
                        ok, bf = bc.read()
                        if not ok:
                            bc.set(cv2.CAP_PROP_POS_FRAMES, 0)
                            ok, bf = bc.read()
                        if ok and bf is not None:
                            out_f = _crop_to_vertical(bf)
                        break
                _alpha_blit(out_f, grad_rgba, 0, OUT_H - grad_rgba.shape[0], 1.0)
                if hook_badge is not None and t <= 3.5:
                    _alpha_blit(out_f, hook_badge, (OUT_W - hook_badge.shape[1]) // 2, 165, max(0.0, min(1.0, t / 0.25) * min(1.0, (3.5 - t) / 0.35)))
                while c_idx < len(rendered_cards) and t > rendered_cards[c_idx][1]:
                    c_idx += 1
                if c_idx < len(rendered_cards):
                    cs_t, ce_t, cr = rendered_cards[c_idx]
                    if cs_t <= t <= ce_t:
                        op = min(min(1.0, (t - cs_t) / 0.10), min(1.0, (ce_t - t) / 0.10))
                        _alpha_blit(out_f, cr, (OUT_W - cr.shape[1]) // 2, 1270, max(0.0, op))
                if wm_badge is not None:
                    _alpha_blit(out_f, wm_badge, (OUT_W - wm_badge.shape[1]) // 2, 1740, 0.85)
                writer.write(out_f)
                f_idx += 1
        finally:
            cap.release()
            writer.release()
            for _, _, bc in broll_clips:
                bc.release()

        _save_cover_image(cover_frame if cover_frame is not None else np.zeros((OUT_H, OUT_W, 3), dtype=np.uint8), cover_hook or hook_text, watermark, cover_path)

        grade = MOOD_GRADES[mood]
        try:
            if bgm_path and os.path.exists(bgm_path):
                fc = f"[0:v]{grade},format=yuv420p[vout];[1:a]volume=1.15[v];[2:a]volume=0.14[b];[v][b]amix=inputs=2:duration=first:dropout_transition=2[aout]"
                _run(["ffmpeg", "-y", "-i", raw_vid, "-i", assembled, "-stream_loop", "-1", "-i", bgm_path, "-filter_complex", fc, "-map", "[vout]", "-map", "[aout]", "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-movflags", "+faststart", "-shortest", video_path])
            else:
                raise RuntimeError("No BGM")
        except Exception:
            _run(["ffmpeg", "-y", "-i", raw_vid, "-i", assembled, "-vf", f"{grade},format=yuv420p", "-map", "0:v:0", "-map", "1:a:0?", "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-movflags", "+faststart", "-shortest", video_path])

    return video_path, cover_path
