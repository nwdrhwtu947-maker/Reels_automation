import argparse
import json
import os
import subprocess
import tempfile
from faster_whisper import WhisperModel

OUT_W = 1080
OUT_H = 1890


def _ass_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    cs = min(99, int(round((seconds - int(seconds)) * 100)))
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _probe_dimensions(video_path: str) -> tuple[int, int]:
    try:
        out = subprocess.check_output(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height", "-of", "json", video_path,
            ],
            text=True,
        )
        stream = json.loads(out)["streams"][0]
        return int(stream["width"]), int(stream["height"])
    except Exception:
        return 1920, 1080


def _detect_speaker_center_x(video_path: str, sample_fps: float = 2.0) -> float:
    try:
        import cv2
        import numpy as np

        if not hasattr(cv2, "CascadeClassifier") or not hasattr(cv2, "VideoCapture"):
            return 0.5
        cap = cv2.VideoCapture(video_path)
        if not cap.isOpened():
            return 0.5
        fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) or 1920
        step = max(1, int(round(fps / sample_fps)))
        face_cascade = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        )
        xs = []
        idx = 0
        while True:
            ret, frame = cap.read()
            if not ret:
                break
            if idx % step == 0:
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                faces = face_cascade.detectMultiScale(gray, 1.15, 5, minSize=(60, 60))
                if len(faces) > 0:
                    x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
                    xs.append((x + w / 2.0) / width)
            idx += 1
        cap.release()
        return float(np.median(xs)) if xs else 0.5
    except Exception:
        return 0.5


def _to_hinglish_words(words: list[dict]) -> list[dict]:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not words or not api_key:
        return words
    try:
        from google import genai
        client = genai.Client(api_key=api_key)
        raw_tokens = [w["text"] for w in words]
        prompt = (
            "Convert each spoken word in this JSON array into Hinglish (Hindi written in Roman/English letters, e.g. 'अगर' -> 'AGAR', 'मेरे' -> 'MERE'). "
            "Do NOT use Devanagari or Urdu script, and do NOT translate Hindi into English. Keep exact same array length and order. "
            f"Return ONLY a JSON array of {len(raw_tokens)} strings:\n{json.dumps(raw_tokens, ensure_ascii=False)}"
        )
        resp = client.models.generate_content(model="gemini-3.5-flash-lite", contents=prompt)
        cleaned = resp.text.strip().replace("```json", "").replace("```", "").strip()
        hinglish_tokens = json.loads(cleaned)
        if isinstance(hinglish_tokens, list) and len(hinglish_tokens) == len(words):
            for w, ht in zip(words, hinglish_tokens):
                w["text"] = str(ht)
    except Exception:
        pass
    return words


def _generate_tscaps_ass(video_path: str, ass_path: str, model_size: str = "small", language: str | None = None):
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    segments, _ = model.transcribe(video_path, language=language, word_timestamps=True, vad_filter=True)
    words = [
        {"text": w.word.strip(), "start": w.start, "end": w.end}
        for seg in segments if seg.words
        for w in seg.words if w.word.strip()
    ]
    words = _to_hinglish_words(words)
    header = (
        f"[Script Info]\nScriptType: v4.00+\nPlayResX: {OUT_W}\nPlayResY: {OUT_H}\n"
        "WrapStyle: 2\nScaledBorderAndShadow: yes\n\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Tscaps,DejaVu Sans,68,&H00FFFFFF,&H0000D6FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,5,3,2,60,60,260,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events = []
    for i in range(0, len(words), 3):
        chunk = words[i : i + 3]
        for idx, aw in enumerate(chunk):
            st = aw["start"]
            en = chunk[idx + 1]["start"] if idx + 1 < len(chunk) else aw["end"]
            if en <= st:
                en = st + 0.12
            parts = []
            for j, w in enumerate(chunk):
                clean = w["text"].upper().replace("{", "").replace("}", "")
                if j == idx:
                    parts.append(r"{\c&H0000D6FF&\fscx112\fscy112\t(0,120,\fscx100\fscy100)}" + clean + r"{\r}")
                else:
                    parts.append(clean)
            events.append(f"Dialogue: 0,{_ass_time(st)},{_ass_time(en)},Tscaps,,0,0,0,,{' '.join(parts)}")
    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(events) + "\n")


def process_clip_4_7(input_path: str, output_path: str, start_time: str | None = None, end_time: str | None = None, whisper_model: str = "small", language: str | None = None) -> str:
    with tempfile.TemporaryDirectory() as tmpdir:
        trimmed = os.path.join(tmpdir, "trimmed.mp4")
        ass_file = os.path.join(tmpdir, "captions.ass")
        cmd = ["ffmpeg", "-y"]
        if start_time:
            cmd += ["-ss", str(start_time)]
        if end_time:
            cmd += ["-to", str(end_time)]
        cmd += ["-i", input_path, "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-c:a", "aac", "-b:a", "128k", trimmed]
        subprocess.run(cmd, check=True)

        cx = _detect_speaker_center_x(trimmed)
        sw, sh = _probe_dimensions(trimmed)
        ch = sh
        cw = int(round(ch * (4.0 / 7.0)))
        if cw > sw:
            cw = sw
            ch = int(round(cw * (7.0 / 4.0)))
        cw -= cw % 2
        ch -= ch % 2
        crop_x = max(0, min(int(round(cx * sw - cw / 2.0)), sw - cw))
        crop_y = max(0, (sh - ch) // 2)

        _generate_tscaps_ass(trimmed, ass_file, model_size=whisper_model, language=language)
        ass_esc = ass_file.replace("\\", "/").replace(":", "\\:")
        vf = f"crop={cw}:{ch}:{crop_x}:{crop_y},scale={OUT_W}:{OUT_H},ass='{ass_esc}'"
        subprocess.run(
            ["ffmpeg", "-y", "-i", trimmed, "-vf", vf, "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", output_path],
            check=True,
        )
    return output_path


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--input", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--start", default=None)
    p.add_argument("--end", default=None)
    p.add_argument("--model", default="small")
    p.add_argument("--lang", default=None)
    a = p.parse_args()
    process_clip_4_7(a.input, a.output, a.start, a.end, a.model, a.lang)
    print("Done!")
