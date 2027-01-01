import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import numpy as np
from speech_audio import pcm16k
import editor_4_7 as editor


class SpeechAudioTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_pcm_and_inference_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.wav"
            with wave.open(str(path), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(16000)
                wav.writeframes(np.full(16000, 2000, dtype="<i2").tobytes())
            audio = pcm16k(path)
            self.assertEqual(audio.dtype, np.float32)
            self.assertEqual(audio.shape, (16000,))
            self.assertAlmostEqual(float(audio[0]), 2000 / 32768, places=5)
            def model(name):
                def transcribe(audio, **kwargs):
                    self.assertIsInstance(audio, np.ndarray)
                    if name == "small":
                        raise TypeError("metadata_errors")
                    return iter([SimpleNamespace(words=[SimpleNamespace(word="Hello", start=.1, end=.5)])]), None
                return SimpleNamespace(transcribe=transcribe)
            with patch.dict(editor.os.environ, {"GEMINI_API_KEY":"", "GL_CAPTION_MODEL":"small"}), patch.object(editor, "_caption_model", side_effect=model):
                cards, _ = editor._extract_word_cards_and_sentence_end(str(path))
                self.assertTrue(cards)
