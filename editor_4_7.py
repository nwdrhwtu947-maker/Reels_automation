import argparse
import os
import subprocess
import tempfile
import cv2
import numpy as np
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


def _detect_speaker_center_x(video_path: str, sample_fps: float = 2.0) -> float:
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

        trim_cmd = ["ffmpeg", "-y"]
        if start_time:
            trim_cmd += ["-ss", start_time]
        if end_time:
            trim_cmd += ["-to", end_time]
        trim_cmd += [
            "-i",
            input_path,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            trimmed_path,
        ]
        subprocess.run(trim_cmd, check=True)

        center_x = _detect_speaker_center_x(trimmed_path)

        cap = cv2.VideoCapture(trimmed_path)
        src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) or 1920
        src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) or 1080
        cap.release()

        crop_h = src_h
        crop_w = int(round(crop_h * (4.0 / 7.0)))
        if crop_w > src_w:
            crop_w = src_w
            crop_h = int(round(crop_w * (7.0 / 4.0)))
        crop_w -= crop_w % 2
        crop_h -= crop_h % 2

        crop_x = int(round(center_x * src_w - crop_w / 2.0))
        crop_x = max(0, min(crop_x, src_w - crop_w))
        crop_y = max(0, (src_h - crop_h) // 2)

        _generate_tscaps_ass(
            trimmed_path, ass_path, model_size=whisper_model, language=language
        )

        ass_escaped = ass_path.replace("\\", "/").replace(":", "\\:")

        vf = f"crop={crop_w}:{crop_h}:{crop_x}:{crop_y},scale={OUT_W}:{OUT_H},ass='{ass_escaped}'"
        render_cmd = [
            "ffmpeg",
            "-y",
            "-i",
            trimmed_path,
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            output_path,
        ]
        subprocess.run(render_cmd, check=True)

    return output_path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Speaker-centered 4:7 crop + Tscaps-style animated captions"
    )
    parser.add_argument("--input", required=True, help="Input video path")
    parser.add_argument("--output", required=True, help="Output 4:7 MP4 path")
    parser.add_argument("--start", default=None, help="Start timestamp (e.g. 00:05:32)")
    parser.add_argument("--end", default=None, help="End timestamp (e.g. 00:06:06)")
    parser.add_argument("--model", default="small", help="faster-whisper model size")
    parser.add_argument("--lang", default=None, help="Language code (e.g. hi, en)")
    args = parser.parse_args()

    process_clip_4_7(
        args.input,
        args.output,
        start_time=args.start,
        end_time=args.end,
        whisper_model=args.model,
        language=args.lang,
    )
    print(f"Done! Saved 4:7 edited reel to: {args.output}")
