"""Timing, framing and sound design for the vertical editor."""
import math
import re
import wave
from collections import Counter
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

STOP = set("mein main hum tum hai tha thi hain toh aur nahi bhi yeh woh kya ke se ka ki ko is us ek par aap aapka kar raha karna the in at for that this but with was from have your you are can and how".split())


def key(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def emphasis(cards, hints):
    """Choose only spoken words, preserving order, timing and casing."""
    wanted = {key(s) for phrase in hints if isinstance(phrase, str) for s in phrase.split()}
    counts = Counter(key(w["w"]) for c in cards for w in c["words"])
    cues = []
    for card in cards:
        options = []
        for word in card["words"]:
            k = key(word["w"])
            if not k or k in STOP:
                continue
            score = 8*(k in wanted) + 6*any(ch.isdigit() for ch in k) + min(4, len(k)//2)
            score += min(2, counts[k]-1)
            if score >= 4:
                options.append((score, word))
        if options:
            score, word = max(options, key=lambda pair: pair[0])
            if not cues or word["s"] - cues[-1] >= (1.6 if score >= 8 else 3.5):
                word["keyword"] = True
                cues.append(word["s"])
    return cues


def cutaways(moments, cards, intro, length):
    """Snap optional cutaways to nearby words, leaving intro and ending clear."""
    end = 0
    seen = set()
    for moment in moments:
        try:
            query = str(moment.get("query") or "").strip()[:96]
            offset = float(moment["offset"]) + intro
            dur = max(1.5, min(3.2, float(moment.get("duration", 2.4))))
            anchor = key(str(moment.get("anchor", "")))
        except (AttributeError, TypeError, ValueError, KeyError):
            continue
        if not query or query.lower() in seen or not math.isfinite(offset):
            continue
        matches = [w["s"] for c in cards for w in c["words"]
                   if anchor and key(w["w"]) == anchor and abs(w["s"]-offset) < 6]
        if anchor and not matches:
            continue
        if matches:
            offset = min(matches, key=lambda t: abs(t-offset))
        if offset < max(intro+2.6, end+2.3) or offset+dur > length-2:
            continue
        seen.add(query.lower())
        end = offset+dur
        yield query, offset, dur
        if len(seen) >= 4:
            break


class Speaker:
    """Visual activity proxy with hysteresis, independent of audio identities."""
    def __init__(self):
        self.last = []
        self.current = self.challenger = None
        self.votes = 0

    def choose(self, frame, boxes, cut):
        if cut:
            self.__init__()
        if not boxes:
            self.last = []
            return None, False
        largest = max(w*h for _, _, w, h in boxes)
        candidates = []
        recent = []
        for box in boxes:
            x,y,w,h = box
            if w*h < .4*largest:
                continue
            roi = frame[max(0,int(y-.2*h)):int(y+.48*h), max(0,int(x-.3*w)):int(x+.3*w)]
            if not roi.size:
                continue
            patch = cv2.cvtColor(cv2.resize(roi,(30,30)), cv2.COLOR_BGR2GRAY)
            prev = min(self.last, key=lambda v: abs(v[0]-x), default=None)
            motion = 0
            if prev and abs(prev[0]-x) < .55*w:
                diff = cv2.absdiff(prev[1], patch)
                motion = float(diff[14:].mean() - .85*diff[:12].mean())
            recent.append((x, patch))
            candidates.append((motion + 4*w*h/largest, box))
        self.last = recent
        if not candidates:
            return None, False
        peak, best = max(candidates, key=lambda v:v[0])
        switched = False
        if self.current is not None:
            value, old = min(candidates, key=lambda v:abs(v[1][0]-self.current))
            if abs(best[0]-self.current) > .7*best[2]:
                if abs(old[0]-self.current) < .7*old[2]:
                    if peak > value+3:
                        self.votes = self.votes+1 if self.challenger is not None and abs(best[0]-self.challenger)<best[2]/2 else 1
                        self.challenger = best[0]
                    else:
                        self.votes = 0
                    if self.votes < 2:
                        best = old
                    else:
                        switched = True
                else:
                    switched = True
            else:
                self.votes = 0
        self.current = best[0]
        return best, switched


def edit_cues(cards, emphasized, length, hook_time=0, mode="pro"):
    """Plan purposeful crop changes at speech beats, with a minimum spacing."""
    if mode == "clean":
        return []
    candidates = [(float(t), 3) for t in emphasized if 0 <= t < length]
    for i, card in enumerate(cards):
        start = float(card["start"])
        if i and start - float(cards[i-1]["end"]) >= .18:
            candidates.append((start, 2))
    if length > 3:
        candidates.append((.2, 4))
    if hook_time > .8:
        candidates.append((hook_time, 4))
    chosen = []
    for t, weight in sorted(candidates, key=lambda v:(-v[1],v[0])):
        if t > length-1.7 or any(abs(t-c)<(3.3 if weight==4 else 4.7) for c in chosen):
            continue
        chosen.append(t)
        if len(chosen)>=max(2, math.ceil(length/5.5)):
            break
    return sorted(chosen)


def push_in(frame, t, cues, face):
    if face is None:
        return frame
    pos, size = face
    if not .20 < pos < .67 or size > .42:
        return frame
    phase = next((t-s for s in cues if 0 <= t-s < 2.7), None)
    if phase is None:
        return frame
    # Smooth ramp, brief hold, smooth release. Protect the original face framing.
    smooth = lambda x: (max(0,min(1,x))**2)*(3-2*max(0,min(1,x)))
    gain = smooth(phase/.34)*smooth((2.7-phase)/.60)
    h,w = frame.shape[:2]
    x = int(w*.055*gain)
    y = int(x*h/w)
    if x == 0:
        return frame
    top = round(2*y*pos)
    return cv2.resize(frame[top:top+h-2*y,x:w-x], (w,h), interpolation=cv2.INTER_LINEAR)


def broll_motion(frame, elapsed, duration):
    """Gentle movement on stock cutaways, with continuous original narration."""
    h,w = frame.shape[:2]
    amount = max(0, min(1, elapsed/max(.1,duration)))
    x = min(w//10, round(w*.023*amount))
    y = round(x*h/w)
    if x < 1 or y < 1:
        return frame
    return cv2.resize(frame[y:h-y,x:w-x], (w,h), interpolation=cv2.INTER_LINEAR)


def grade_lut(samples, look):
    # Small exposure adjustment with bounded channel offsets. Applied before captions.
    brightness = float(np.median(samples)) if samples else 115
    exposure = np.clip((112-brightness)*.2, -10, 12)
    offsets = {"warm":(-4,1,5), "cool":(5,2,-3), "neutral":(0,0,0),
               "contrast":(-2,0,2)}.get(look, (0,0,0))
    x = np.linspace(0,1,256)
    curve = x + (.40 if look=="contrast" else .23)*x*(1-x)*(2*x-1)
    return np.clip(curve[:,None]*255 + 4*x[:,None]*(1-x[:,None])*(exposure+np.array(offsets)),
                   0,255).astype(np.uint8).reshape(256,1,3)


def hook_title(title, font, width=900):
    """Clean editorial headline, at most two readable lines."""
    words = title.split()[:9]
    if not words:
        return None
    line = " ".join(words)
    face = font("heavy", 64)
    lines = [line]
    if face.getlength(line)>width-90 and len(words)>1:
        split=min(range(1,len(words)),key=lambda n:abs(face.getlength(" ".join(words[:n]))-face.getlength(" ".join(words[n:]))))
        lines=[" ".join(words[:split]), " ".join(words[split:])]
    size=64
    while max(face.getlength(v) for v in lines)>width-90 and size>28:
        size-=2
        face=font("heavy",size)
    h=32+(size+16)*len(lines)
    im=Image.new("RGBA",(width,h));d=ImageDraw.Draw(im)
    for i,line in enumerate(lines):
        y=20+(size+16)*i
        d.text((width//2,y),line,font=face,anchor="mt",fill="#ffffff" if i==0 else "#d3ffed",
               stroke_width=2,stroke_fill="#101820")
    d.rounded_rectangle((width//2-29,3,width//2+29,8),2,fill="#91ffcc")
    return np.asarray(im)


def cover(frame, title, mark, dest, font):
    base = Image.fromarray(cv2.cvtColor(frame,cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(base, "RGBA")
    for y in range(720,1920):
        draw.line((0,y,1080,y),fill=(4,13,20,int(231*min(1,(y-720)/750))))
    words = title.upper().split()[:6]
    if words:
        split = min(range(1,len(words)), key=lambda i:abs(len(' '.join(words[:i]))-len(' '.join(words[i:])))) if len(words)>1 else 1
        lines = [' '.join(words[:split]),' '.join(words[split:])]
        lines = [s for s in lines if s]
        draw.rounded_rectangle((78,1110,185,1122),6,fill='#91ffcc')
        for i,line in enumerate(lines):
            size = 138
            face = font("heavy",size)
            while face.getlength(line)>915 and size>22:
                size -= 3
                face = font("heavy",size)
            draw.text((76,1240+i*155),line,anchor="lm",font=face,
                      fill='#91ffcc' if i==len(lines)-1 else '#ffffff')
    if mark:
        draw.text((82,1594),mark,font=font('bold',42),fill='#eaf5f3')
    base.save(dest, quality=95)
    return dest


def transition_audio(path, seconds, cues):
    """Short filtered-noise swishes at edit points. No melodic material."""
    rate = 44100
    rng = np.random.default_rng(18)
    audio = np.zeros(round(rate*seconds),dtype=np.float32)
    prev = -3
    for t in sorted(cues):
        if t < .22 or t > seconds-.5 or t-prev < 2.8:
            continue
        prev = t
        start = round((t-.12)*rate)
        n = int(rate*.22)
        noise = rng.normal(size=n)
        envelope = np.sin(np.linspace(0,math.pi,n))**3
        audio[start:start+n] += .055*np.convolve(noise,np.ones(13)/13,'same')*envelope
    if prev < 0:
        return None
    with wave.open(str(path),'wb') as out:
        out.setparams((1,2,rate,0,'NONE','NONE'))
        out.writeframes((audio*32767).astype('<i2').tobytes())
    return str(path)


def music_for(mood, alternate=False):
    files = sorted(p for p in Path('assets/music').glob('*') if p.suffix.lower() in ('.mp3','.wav','.m4a'))
    if not files:
        return None
    ordered = sorted(files, key=lambda f: not f.stem.startswith(mood))
    return str(ordered[int(alternate) % len(ordered)])

