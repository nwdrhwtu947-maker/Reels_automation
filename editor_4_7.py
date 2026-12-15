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
    cs = int(round((seconds - int(seconds)) * 100))
    if cs >= 100:
        cs = 99
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _probe_dimensions(video_path: str) -> tuple[int, int]:
    try:
        out = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "json",
                video_path,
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

        cascade_path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        face_cascade = cv2.CascadeClassifier(cascade_path)

        xs = []
        frame_idx = 0
        while True:
            ret, frame = cap.read()
            if not ret:
                break
            if frame_idx % step == 0:
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                faces = face_cascade.detectMultiScale(
                    gray, scaleFactor=1.15, minNeighbors=5, minSize=(60, 60)
                )
                if len(faces) > 0:
                    x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
                    xs.append((x + w / 2.0) / width)
            frame_idx += 1

        cap.release()
        if not xs:
            return 0.5
        return float(np.median(xs))
    except Exception:
        return 0.5


def _generate_tscaps_ass(
    video_path: str,
    ass_path: str,
    model_size: str = "small",
    language: str | None = None,
    words_per_line: int = 3,
) -> None:
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    segments, _ = model.transcribe(
        video_path,
        language=language,
        word_timestamps=True,
        vad_filter=True,
    )

    words = []
    for seg in segments:
        if not seg.words:
            continue
        for w in seg.words:
            text = w.word.strip()
            if text:
                words.append({"text": text, "start": w.start, "end": w.end})

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {OUT_W}
PlayResY: {OUT_H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Tscaps,Arial Black,72,&H00FFFFFF,&H0000D6FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,5,3,2,60,60,260,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    events = []
    for i in range(0, len(words), words_per_line):
        chunk = words[i : i + words_per_line]
        if not chunk:
            continue

        for active_idx, active_word in enumerate(chunk):
            ev_start = active_word["start"]
            ev_end = (
                chunk[active_idx + 1]["start"]
                if active_idx + 1 < len(chunk)
                else active_word["end"]
            )
            if ev_end <= ev_start:
                ev_end = ev_start + 0.12

            styled_parts = []
            for j, w in enumerate(chunk):
                clean = w["text"].upper().replace("{", "").replace("}", "")
                if j == active_idx:
                    styled_parts.append(
                        r"{\c&H0000D6FF&\fscx112\fscy112\t(0,120,\fscx100\fscy100)}"
                        + clean
                        + r"{\r}"
                    )
                else:
                    styled_parts.append(clean)

            line_text = " ".join(styled_parts)
            events.append(
                f"Dialogue: 0,{_ass_time(ev_start)},{_ass_time(ev_end)},Tscaps,,0,0,0,,{line_text}"
            )

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(events) + "\n")


def process_clip_4_7(
    input_path: str,
    output_path: str,
    start_time: str | None = None,
    end_time: str | None = None,
    whisper_model: str = "small",
    language: str | None = None,
) -> str:
    with tempfile.TemporaryDirectory() as tmpdir:
        trimmed_path = os.path.join(tmpdir, "trimmed.mp4")
        ass_path = os.path.join(tmpdir, "captions.ass")

        trim
