import glob
import json
import os
import random
import re
import subprocess
import cv2
from faster_whisper import WhisperModel
from google import genai

EDITED_REEL_PATH = "ready_reel.mp4"
ASS_PATH = "viral_subs.ass"


def ass_time(sec):
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int((sec - int(sec)) * 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def transcribe_video(video_path):
    audio_tmp = "audio_tmp.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-i", video_path, "-t", "600", "-vn", "-ac", "1", "-ar", "16000", audio_tmp],
        check=True,
    )
    model = WhisperModel("base", device="cpu", compute_type="int8")
    segments, _ = model.transcribe(audio_tmp, beam_size=1, language="hi")
    seg_list = [{"start": s.start, "end": s.end, "text": s.text.strip()} for s in segments if s.text.strip()]
    if os.path.exists(audio_tmp):
        os.remove(audio_tmp)
    return seg_list


def pick_viral_hook(segments, title):
    default_start, default_end = 15.0, 52.0
    default_hook = "DEKHO YE VIRAL MOMENT!"
    default_caption = f"{title}\n\n#reels #hindireels #podcast #bollywood #trending #viral"

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or not segments:
        return default_start, default_end, default_hook, default_caption

    transcript_lines = "\n".join(
        f"[{s['start']:.1f}s - {s['end']:.1f}s] {s['text']}" for s in segments[:120]
    )
    prompt = (
        f"Video title: '{title}'\nTranscript:\n{transcript_lines}\n\n"
        "Isme se sabse engaging, suspenseful ya viral 30 se 40 second ka HOOK part chuno.\n"
        "Sirf valid JSON return karo:\n"
        '{"start": 25, "end": 62, "hook_title": "4 WORD HINGLISH HOOK", "caption": "Catchy Hinglish Reel caption + 8 hashtags"}'
    )
    try:
        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(model="gemini-3.5-flash-lite", contents=prompt)
        raw = re.sub(r"```json|```", "", resp.text).strip()
        data = json.loads(raw)
        start = float(data.get("start", default_start))
        end = float(data.get("end", start + 35))
        if end - start < 20 or end - start > 45:
            end = start + 38
        return start, end, str(data.get("hook_title", default_hook))[:40].upper(), str(data.get("caption", default_caption))
    except Exception as e:
        print(f"Gemini hook fallback: {e}")
        return default_start, default_end, default_hook, default_caption


def build_viral_ass(segments, start_sec, end_sec, hook_title):
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Hook,Arial,54,&H00FFFFFF,&H000000FF,&H00000000,&H900000D0,1,0,0,0,100,100,0,0,3,12,0,8,40,40,210,1
Style: Viral,Arial,68,&H0000FFFF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,4,2,2,50,50,360,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = [f"Dialogue: 1,0:00:00.00,0:00:05.50,Hook,,0,0,0,,{hook_title}"]

    for seg in segments:
        if seg["end"] < start_sec or seg["start"] > end_sec:
            continue
        s_rel = max(0.0, seg["start"] - start_sec)
        e_rel = min(end_sec - start_sec, seg["end"] - start_sec)
        words = seg["text"].split()
        if not words or e_rel <= s_rel:
            continue
        chunks = [" ".join(words[i:i + 3]) for i in range(0, len(words), 3)]
        step = (e_rel - s_rel) / len(chunks)
        for idx, ch in enumerate(chunks):
            cs = s_rel + idx * step
            ce = cs + step
            events.append(f"Dialogue: 0,{ass_time(cs)},{ass_time(ce)},Viral,,0,0,0,,{ch.upper()}")

    with open(ASS_PATH, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(events))


def smart_face_track_crop(input_clip, output_tracked):
    cap = cv2.VideoCapture(input_clip)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    crop_w = min(w, int(h * 9 / 16))
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    out = cv2.VideoWriter(output_tracked, fourcc, fps, (1080, 1920))

    face_cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    smooth_x = w / 2.0
    target_x = w / 2.0
    frame_idx = 0

    while True:
        ret, frame = cap.read()
        if not ret:
            break
        # Har 5th frame par face detect karein (fast + smooth)
        if frame_idx % 5 == 0 and w > crop_w:
            small = cv2.resize(frame, (0, 0), fx=0.5, fy=0.5)
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            faces = face_cascade.detectMultiScale(gray, 1.15, 5, minSize=(25, 25))
            if len(faces) > 0:
                # Sabse bada (main speaker) face chunein
                fx, _, fw, _ = max(faces, key=lambda b: b[2] * b[3])
                target_x = (fx + fw / 2.0) * 2.0

        # Smooth camera pan (jhatke nahi lagenge)
        smooth_x = 0.88 * smooth_x + 0.12 * target_x
        x1 = int(max(0, min(w - crop_w, smooth_x - crop_w / 2.0)))
        cropped = frame[0:h, x1:x1 + crop_w]
        resized = cv2.resize(cropped, (1080, 1920), interpolation=cv2.INTER_LANCZOS4)
        out.write(resized)
        frame_idx += 1

    cap.release()
    out.release()


def edit_video(raw_path, title):
    segments = transcribe_video(raw_path)
    start_sec, end_sec, hook_title, caption = pick_viral_hook(segments, title)
    duration = round(end_sec - start_sec, 2)
    build_viral_ass(segments, start_sec, end_sec, hook_title)

    hook_clip = "hook_16x9.mp4"
    tracked_clip = "tracked_9x16.mp4"

    # Step 1: Sirf viral hook cut karein
    subprocess.run(
        ["ffmpeg", "-y", "-ss", str(start_sec), "-t", str(duration), "-i", raw_path, "-c", "copy", hook_clip],
        check=True,
    )

    # Step 2: AI Face-Tracking 9:16 Auto-Reframe
    smart_face_track_crop(hook_clip, tracked_clip)

    # Step 3: Cinematic Color Grading + BG Song + Pro Viral Captions
    bg_files = glob.glob("bg_music/*.mp3")
    bg_song = random.choice(bg_files) if bg_files else None

    vf = f"eq=contrast=1.12:brightness=0.02:saturation=1.25,unsharp=5:5:1.1:5:5:0.0,ass={ASS_PATH}"

    cmd = ["ffmpeg", "-y", "-i", tracked_clip, "-i", hook_clip]
    if bg_song:
        cmd.extend(["-stream_loop", "-1", "-i", bg_song])
        cmd.extend([
            "-filter_complex",
            f"[0:v]{vf}[vout];[1:a]volume=0.9[a0];[2:a]volume=0.16[a1];[a0][a1]amix=inputs=2:duration=first:dropout_transition=2,loudnorm[aout]",
            "-map", "[vout]",
            "-map", "[aout]",
        ])
    else:
        cmd.extend([
            "-filter_complex",
            f"[0:v]{vf}[vout];[1:a]loudnorm[aout]",
            "-map", "[vout]",
            "-map", "[aout]",
        ])

    cmd.extend([
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "19",
        "-c:a", "aac",
        "-b:a", "192k",
        "-movflags", "+faststart",
        EDITED_REEL_PATH,
    ])

    subprocess.run(cmd, check=True)
    for tmp in (hook_clip, tracked_clip, ASS_PATH):
        if os.path.exists(tmp):
            os.remove(tmp)

    print(f"Agent 2: Pro Face-Tracked Reel ready ({start_sec:.1f}s - {end_sec:.1f}s)!")
    return EDITED_REEL_PATH, caption
