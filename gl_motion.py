"""Local caption renderer. Use the same canvas for preview and production."""
import json
import subprocess
import os
import random

from pathlib import Path
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent


def choose_preset():
    """Each daily workflow run advances one position. Explicit names and IDs take priority."""
    value = os.getenv("GL_CAPTION_PRESET") or (ROOT / "caption_preset.txt").read_text().strip()
    if value.lower() == "rotate":
        return str((int(os.getenv("GITHUB_RUN_NUMBER", "1")) - 1) % 52 + 1)
    if value.lower() == "random":
        return str(random.randint(1, 52))
    return value


class Motion:
    def __init__(self, name=None):
        env = {k: os.environ[k] for k in ("PATH", "HOME", "NODE_PATH", "LANG", "TMPDIR", "SystemRoot", "USERPROFILE") if k in os.environ}
        cache = Path.home() / ".cache" / "gl-canvas-0.1.100"
        worker = ROOT / "gl_canvas.cjs"
        env["NODE_PATH"] = os.pathsep.join(filter(None, [str(cache / "node_modules"), env.get("NODE_PATH")]))
        check = subprocess.run(["node", "-e", "require('@napi-rs/canvas')"], cwd=ROOT,
                               env=env, stderr=subprocess.DEVNULL)
        if check.returncode:
            subprocess.run(["npm", "install", "--prefix", str(cache), "--ignore-scripts",
                            "--no-audit", "--no-fund", "@napi-rs/canvas@0.1.100"],
                           check=True, timeout=120, env=env)
        self.proc = subprocess.Popen(["node", str(worker)], env=env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE)
        try:
            self.names = json.loads(self.proc.stdout.readline())
            name = str(name or choose_preset())
            key = name.lower().replace("_", " ")
            if key == "random":
                self.index = random.randrange(len(self.names))
            elif key.isdigit() and 1 <= int(key) <= len(self.names):
                self.index = int(key) - 1
            else:
                self.index = [s.lower() for s in self.names].index(key)
            print(f"GL captions V2 | {self.index+1}/52 | {self.names[self.index]}", flush=True)
        except Exception:
            self.close()
            raise

    def frame(self, card, t):
        words = [dict(text=w['w'], keyword=bool(w.get('keyword')), start=w['s'], end=w['e']) for w in card['words']]
        words[-1]['end'] = max(words[-1]['end'], card['end'])
        self.proc.stdin.write((json.dumps([self.index, words, t]) + "\n").encode())
        self.proc.stdin.flush()
        header = self.proc.stdout.read(4)
        if not header:
            raise RuntimeError("GL canvas worker closed")
        y = int.from_bytes(header, "big")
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
                rgba,x,y = engine.frame(sample,t)
                h,w = rgba.shape[:2]
                assert 0 <= x < x+w <= 1080 and 0 <= y < y+h <= 1920, name
            assert engine.frame(sample, 2) is None
        print('52 presets passed')
    finally:
        engine.close()
