import json
import os
import subprocess
import yaml
from editor_4_7 import process_clip_4_7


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

detection = ContentTypeDetector().detect_content_type_full(video_path)
content_type = detection.content_type

clips = AIPipeline().process_audio(
    str(audio_path),
    video_path=str(video_path),
    force=True,
    detected_type=content_type,
    detection_evidence=detection.evidence if not detection.is_confident else None,
)

best = clips[0] if clips else {}
start_time = float(best.get("start_time") or best.get("start", 0.0))
end_time = float(best.get("end_time") or best.get("end", 38.0))
raw_caption = best.get("caption") or best.get("title") or fallback_title

caption = raw_caption
if _gemini_key:
    try:
        client = genai.Client(api_key=_gemini_key)
        cap_prompt = (
            "Rewrite this Instagram Reel caption strictly in catchy Hinglish (Hindi written in Roman/English letters, e.g. 'Bhai yeh video dekh kar hosh udd jayenge!'). "
            "NO pure English sentences, NO Urdu script, NO Devanagari script. Keep 2 punchy lines + 5 hashtags:\n\n"
            f"{raw_caption}"
        )
        resp = client.models.generate_content(model="gemini-3.5-flash-lite", contents=cap_prompt)
        if resp.text and resp.text.strip():
            caption = resp.text.strip()
    except Exception:
        pass

Path("yaclip_result.json").write_text(
    json.dumps({"start_time": start_time, "end_time": end_time, "caption": caption}),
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

    final_path = "final_reel.mp4"
    process_clip_4_7(
        abs_video,
        final_path,
        start_time=str(res["start_time"]),
        end_time=str(res["end_time"]),
    )

    caption = res.get("caption") or f"{title}\n\n#reels #podcast #viral #trending #hinglish"
    return final_path, caption
