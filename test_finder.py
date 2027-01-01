import unittest
import numpy as np
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import agent1_finder as finder


class FinderTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(finder.os.environ, {"GH_TOKEN": ""}))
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
             patch.object(finder, "pcm16k", return_value=np.zeros(16000, dtype=np.float32)), \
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

    def test_session_failure_retries_public_once(self):
        with patch.object(finder, "_setup_cookies", return_value=True), \
             patch.object(finder, "_public_ids", set()), \
             patch.object(finder, "_fetch_transcript_fast", side_effect=[
                 finder.TranscriptUnavailable("download failed"), "words " * 300]) as fetch:
            self.assertEqual(finder.find_podcast_candidates()[0]["video_id"], "0")
            self.assertEqual([x.args for x in fetch.call_args_list], [("0", True), ("0", False)])

    def test_safe_errors(self):
        for message, expected in [
            ("HTTP Error 503: https://example.invalid/?secret=123", "HTTP 503"),
            ("ERROR: no such option --remote-components", "incompatible downloader"),
            ("WARNING: n challenge solving failed", "JS challenge failed"),
            ("ERROR: sign in to confirm", "authentication required"),
        ]:
            self.assertEqual(finder._reason(message), expected)

    def test_backup_after_failed_sources(self):
        with patch.object(finder, "_fetch_transcript_fast", side_effect=finder.TranscriptUnavailable("download failed")), \
             patch.object(finder, "_speech_transcript", side_effect=finder.TranscriptUnavailable("download failed")), \
             patch.object(finder, "_fetch_channel_videos", return_value=[(str(i),"episode") for i in range(59)]), \
             patch.object(finder.podcast_inbox, "backup", return_value=[{"video_id":"inbox_test.mp4"}]) as backup:
            self.assertEqual(finder.find_podcast_candidates()[0]["video_id"], "inbox_test.mp4")
            backup.assert_called_once()

    def test_inbox_path_validation(self):
        with self.assertRaises(ValueError):
            finder.podcast_inbox._file("../secret.mp4")

