import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch,Mock
from types import SimpleNamespace
import numpy as np
from reel_captions import roman, accents
from editor_4_7 import _extract_word_cards_and_sentence_end

class CaptionTests(unittest.TestCase):
    def test_roman(self):
        self.assertEqual(roman("आज भी सिर्फ paint करवा रहे हो?"),"aaj bhi sirf paint karwa rahe ho?")
        self.assertEqual(roman("जयपुर में १२ panels।"),"Jaipur mein 12 panels.")
        self.assertEqual(roman("PVC panels ₹500!"),"PVC panels ₹500!")

    def test_cards(self):
        raw=[SimpleNamespace(word=w,start=i*.4,end=i*.4+.3)
             for i,w in enumerate("क्या आप भी पेंट करवा रहे हो?".split())]
        module=Mock()
        module.WhisperModel.return_value.transcribe.return_value=([SimpleNamespace(words=raw)],None)
        with patch.dict("sys.modules",faster_whisper=module):
            cards,_=_extract_word_cards_and_sentence_end("fake")
        self.assertTrue(all(len(c["words"])<=3 for c in cards))
        words=[w for c in cards for w in c["words"]]
        self.assertEqual([w["w"] for w in words],"kya aap bhi paint karwa rahe ho?".split())
        self.assertEqual([w["s"] for w in words],[round(x.start,2) for x in raw])

    def test_accents(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'fx.wav'
            accents([dict(start=t,words=[dict(s=t)]) for t in (0,.7,4,8)],9,path)
            with wave.open(str(path)) as f:
                x=np.frombuffer(f.readframes(f.getnframes()),dtype='<i2')
            self.assertEqual(len(x),9*48000)
            self.assertFalse(x[24000:48000].any())
            self.assertLess(abs(x).max(),3000)
            for t in (0,4,8):
                self.assertTrue(x[t*48000:(t+1)*48000].any())
