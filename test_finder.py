import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import agent1_finder as finder


class FinderTests(unittest.TestCase):
    def setUp(self):
        for name, result in [
            ("_setup_cookies", False), ("load_posted", []),
            ("load_daily_state", {"creators": [], "moods": []}),
            ("_fetch_channel_videos", [(str(i), "episode") for i in range(5)]),
        ]:
            self.enterContext(patch.object(finder, name, return_value=result))
        self.enterContext(patch.object(finder, "CHANNELS", [("creator", "channel")]))

    def test_partial_subtitle_download(self):
        def download(cmd, **kwargs):
            prefix = cmd[cmd.index("-o")+1]
            Path(prefix.replace("%(ext)s", "hi.vtt")).write_text("WEBVTT")
            Path(prefix.replace("%(ext)s", "en.vtt")).write_text(
                "WEBVTT\n\n00:00:01.000 --> 00:00:05.000\n" + "talk " * 300)
            return SimpleNamespace(returncode=1, stderr="one track failed")
        with patch.object(finder.subprocess, "run", download):
            self.assertIn("[1-5] talk", finder.find_podcast_candidates()[0]["transcript"])

    def test_speech_timestamps(self):
        def download(cmd, **kwargs):
            self.assertIn("*0-360", cmd)
            Path(cmd[cmd.index("-o")+1].replace("%(ext)s", "m4a")).touch()
            return SimpleNamespace(returncode=0)
        with patch.object(finder, "_fetch_transcript_fast", return_value=""), \
             patch.object(finder.subprocess, "run", download), \
             patch.object(finder, "_speech_model") as model:
            model.return_value.transcribe.return_value = (
                [SimpleNamespace(start=5.2, end=200.6, text="spoken words " * 100)], None)
            result = finder.find_podcast_candidates()[0]
            self.assertTrue(result["transcript"].startswith("[5-201] spoken"))
            self.assertEqual(result["video_id"], "0")

    def test_limit_and_no_fake_candidate(self):
        with patch.object(finder, "_fetch_transcript_fast", return_value=""), \
             patch.object(finder, "_speech_transcript", return_value="short") as fallback:
            with self.assertRaisesRegex(RuntimeError, "speech too short"):
                finder.find_podcast_candidates()
            self.assertEqual(fallback.call_count, 3)

    def test_rate_limit(self):
        with patch.object(finder.subprocess, "run", return_value=SimpleNamespace(
                returncode=1, stderr="HTTP Error 429: Too Many Requests")) as run:
            with self.assertRaisesRegex(RuntimeError, "429"):
                finder.find_podcast_candidates()
            self.assertEqual(run.call_count, 1)

    def test_timeout_then_success(self):
        with patch.object(finder, "_fetch_transcript_fast", side_effect=[
                finder.subprocess.TimeoutExpired("yt-dlp", 60), "abc " * 400]), \
             patch.object(finder, "_speech_transcript", return_value=""):
            self.assertEqual(finder.find_podcast_candidates()[0]["video_id"], "1")
