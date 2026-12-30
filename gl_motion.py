"""Local caption renderer. Use the same canvas for preview and production."""
import json
import subprocess
import os
import random
import re
import hashlib

from pathlib import Path


ROOT = Path(__file__).resolve().parent


def names():
    raw = (ROOT / "GL-Presets.html").read_text(encoding="utf-8")
    return [line.split("|")[0] for line in raw.split("const styles=" + chr(96))[1].split(chr(96))[0].splitlines()]


def choose(mood, key):
    groups = {
        "deep_motivation": [1, 7, 13, 19, 21, 30, 34, 42, 44, 52],
        "money_business": [2, 6, 11, 22, 29, 32, 36, 45, 48, 49, 50, 51],
        "sad_betrayal": [10, 12, 14, 16, 20, 26, 31, 39],
        "hustle_attitude": [4, 5, 8, 9, 15, 18, 25, 35, 37, 38, 43, 47],
        "funny_roast": [3, 17, 23, 24, 27, 28, 33, 40, 41, 46],
    }
    choices = groups.get(mood, list(range(1,53)))
    return names()[choices[int(hashlib.sha256(str(key).encode()).hexdigest(),16)%len(choices)]-1]


class Motion:
    def __init__(self, name=None):
        env = os.environ.copy()
        worker = ROOT / "gl_canvas.cjs"
        self.proc = subprocess.Popen(["node", str(worker)], env=env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE)
        try:
            self.names = json.loads(self.proc.stdout.readline())
            name = name or "random"
            key = name.lower().replace("_", " ")
            if key == "random":
                self.index = random.randrange(len(self.names))
            elif key.isdigit() and 1 <= int(key) <= len(self.names):
                self.index = int(key) - 1
            else:
                self.index = [s.lower() for s in self.names].index(key)
            print("GL captions", self.names[self.index])
        except Exception:
            self.close()
            raise

    def frame(self, card, t):
        words = [dict(text=w['w'], start=w['s'], end=w['e']) for w in card['words']]
        words[-1]['end'] = max(words[-1]['end'], card['end'])
        self.proc.stdin.write((json.dumps([self.index, words, t]) + "\n").encode())
        self.proc.stdin.flush()
        header = self.proc.stdout.read(4)
        if not header:
            raise RuntimeError("GL canvas worker closed")
        y = int.from_bytes(header, "big")
        import numpy as np
        from PIL import Image
        im = Image.frombytes("RGBA", (1080, 700), self.proc.stdout.read(1080*700*4))
        box = im.getbbox()
        if box:
            return np.asarray(im.crop(box)), box[0], y + box[1]

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()
            self.proc.wait()
        self.proc.stdout.close()


if __name__ == '__main__':
    engine = Motion("Attention")
    try:
        sample = dict(end=1.6, words=[dict(w=w, s=i*.4, e=i*.4+.4)
                                     for i,w in enumerate("Jaipur ka future".split())])
        assert len(engine.names) == 52
        for i,name in enumerate(engine.names):
            engine.index = i
            for t in (.15, .63, 1.2):
                layer = engine.frame(sample,t)
                assert layer is not None, (name,t)
                rgba,x,y = layer
                h,w = rgba.shape[:2]
                assert 0 <= x < x+w <= 1080 and 0 <= y < y+h <= 1920, name
            assert engine.frame(sample, 2) is None
        print('52 presets passed')
    finally:
        engine.close()
