import json
import os
import shutil
import subprocess
import yaml


def _write_yaclip_config(yaclip_dir):
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    example_path = os.path.join(yaclip_dir, "config.yaml.example")
    config_path = os.path.join(yaclip_dir, "config.yaml")

    with open(example_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    cfg["ai_pipeline"]["stt"]["provider"] = "local"
    cfg["ai_pipeline"]["stt"]["local"]["device"] = "cpu"
    cfg["ai_pipeline"]["stt"]["local"]["model_size"] = "base"

    cfg["ai_pipeline"]["llm"]["provider"] = "cloud"
    cfg["ai_pipeline"]["llm"]["cloud"]["provider"] = "google"
    cfg["ai_pipeline"]["llm"]["cloud"]["api_key"] = api_key
    cfg["ai_pipeline"]["llm"]["cloud"]["model"] = "gemini-3.5-flash-lite"

    cfg["clip_selection"]["default_clips"] = 1
    cfg["clip_selection"]["default_clip_duration_seconds"] = 38
    cfg["clip_selection"]["min_clip_duration_seconds"] = 25
    cfg["clip_selection"]["max_clip_duration_seconds"] = 48

    cfg["video_processing"]["device"] = "cpu"
    cfg["video_processing"]["video_encoder"] = "cpu"
    cfg["video_processing"]["fast_mode"] = False
    cfg["video_processing"]["content_type_override"] = "PODCAST"
    cfg["video_processing"]["auto_face_tracking"] = True
    cfg["video_processing"]["subtitles"]["enabled"] = True
    cfg["video_processing"]["subtitles"]["uppercase"] = True
    cfg["video_processing"]["subtitles"]["language"] = "hi"
    cfg["video_processing"]["subtitles"]["font_file"] = "Anton.ttf"
    cfg["video_processing"]["subtitles"]["font_size"] = 80

    with open(config_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, sort_keys=False)


def _write_yaclip_runner(yaclip_dir):
    runner_code = r'''import json
import os
import sys
from pathlib import Path
from google import genai
from src.core.config import load_config
from src.core.environment import setup_environment, ensure_vision_runtime
from src.core.logger import setup_logger
from src.core.workspace import ensure_workspace_integrity
from src.ai.pipeline import AIPipeline
from src.media.renderer import ClipRenderer
from src.media.subtitles import SubtitleGenerator
from src.vision.content_type_detector import ContentTypeDetector

video_path = Path(sys.argv[1]).resolve()
audio_path = Path(sys.argv[2]).resolve()
fallback_title = sys.argv[3]

load_config()
setup_environment()
setup_logger()
ensure_workspace_integrity()
ensure_vision_runtime()

_gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
_orig_extract = SubtitleGenerator._extract_flat_words


def _hinglish_extract(self, transcript_segments, force_upper):
    words = _orig_extract(self, transcript_segments, force_upper)
    if not words or not _gemini_key:
        return words
    try:
        client = genai.Client(api_key=_gemini_key)
        raw_tokens = [w["word"] for w in words]
        prompt = (
            "Convert each spoken word in this JSON array into Hinglish (Hindi written in Roman/English letters, e.g. 'यह' -> 'YEH', 'देखो' -> 'DEKHO'). "
            "Do NOT use Urdu script, Devanagari script, or translate Hindi words into English. Keep exact same array length and order. "
            f"Return ONLY a JSON array of {len(raw_tokens)} strings:\n{json.dumps(raw_tokens, ensure_ascii=False)}"
        )
        resp = client.models.generate_content(model="gemini-3.5-flash-lite", contents=prompt)
        cleaned = resp.text.strip().replace("```json", "").replace("```", "").strip()
        hinglish_tokens = json.loads(cleaned)
        if isinstance(hinglish_tokens, list) and len(hinglish_tokens) == len(words):
            for w, ht in zip(words, hinglish_tokens):
                w["word"] = str(ht).upper() if force_upper else str(ht)
    except Exception:
        pass
    return words


SubtitleGenerator._extract_flat_words = _hinglish_extract

detection = ContentTypeDetector().detect_content_type_full(video_path)
content_type = detection.content_type

clips = AIPipeline().process_audio(
    str(audio_path),
    video_path=str(video_path),
    force=True,
    detected_type=content_type,
    detection_evidence=detection.evidence if not detection.is_confident else None,
)

formatted = [
    {
        "start_time": float(c.get("start_time") or c.get("start", 0.0)),
        "end_time": float(c.get("end_time") or c.get("end", 0.0)),
        "title": c.get("title", fallback_title),
        "caption": c.get("caption", ""),
        "description": c.get("description", ""),
        "hashtags": c.get("hashtags", ""),
    }
    for c in clips[:1]
]

rendered = ClipRenderer().render_clips(video_path, formatted, content_type=content_type)
out_mp4 = Path(rendered[0]).resolve()
txt_path = Path(str(out_mp4).replace(".mp4", ".txt"))
raw_caption = txt_path.read_text(encoding="utf-8").strip() if txt_path.exists() else fallback_title

caption = raw_caption
if _gemini_key:
    try:
        client = genai.Client(api_key=_gemini_key)
        cap_prompt = (
            "Rewrite this Instagram Reel caption strictly in catchy Hinglish (Hindi written in Roman/English letters, e.g. 'Bhai yeh trailer dekh kar hosh udd jayenge!'). "
            "NO pure English sentences, NO Urdu script, NO Devanagari script. Keep 2 punchy lines + 5 movie hashtags:\n\n"
            f"{raw_caption}"
        )
        resp = client.models.generate_content(model="gemini-3.5-flash-lite", contents=cap_prompt)
        if resp.text and resp.text.strip():
            caption = resp.text.strip()
    except Exception:
        pass

Path("yaclip_result.json").write_text(
    json.dumps({"mp4": str(out_mp4), "caption": caption}),
    encoding="utf-8",
)
'''
    with open(os.path.join(yaclip_dir, "run_yaclip_clip.py"), "w", encoding="utf-8") as f:
        f.write(runner_code)


def edit_video(raw_path, title="Trending Hindi Video"):
    yaclip_dir = os.path.abspath("yaclip")
    _write_yaclip_config(yaclip_dir)
    _write_yaclip_runner(yaclip_dir)

    abs_video = os.path.abspath(raw_path)
    abs_audio = os.path.abspath("audio_tmp.wav")

    subprocess.run(
        ["ffmpeg", "-y", "-i", abs_video, "-vn", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", abs_audio],
        check=True,
    )

    subprocess.run(
        ["python", "run_yaclip_clip.py", abs_video, abs_audio, title],
        cwd=yaclip_dir,
        check=True,
    )

    with open(os.path.join(yaclip_dir, "yaclip_result.json"), "r", encoding="utf-8") as f:
        res = json.load(f)

    src_mp4 = res["mp4"]
    if not os.path.isabs(src_mp4):
        src_mp4 = os.path.join(yaclip_dir, src_mp4)

    final_path = "final_reel.mp4"
    shutil.copyfile(src_mp4, final_path)
    caption = res.get("caption") or f"{title}\n\n#reels #bollywood #movies #trending #hinglish"
    return final_path, caption
