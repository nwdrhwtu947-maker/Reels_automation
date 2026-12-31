"""Local editorial scoring and guarded use of model-suggested timestamps."""
import math
import re
from collections import Counter
from datetime import datetime, timezone
from statistics import median

COMMON = set("the this that you your with from what how why hindi podcast episode india show shorts interview about full".split())


def rank_episodes(entries, now=None):
    """Use only the configured channel's recent uploads, never claim a global rank."""
    now = now or datetime.now(timezone.utc).timestamp()
    def terms(e):
        return set(re.findall(r"[a-z]{4,}", (e.get("title") or "").lower())) - COMMON
    counts = Counter(w for e in entries for w in terms(e))
    def score(e):
        repeat = sum(min(2,counts[w]-1) for w in terms(e) if counts[w]<len(entries))
        try:
            views = max(0, int(e.get("view_count") or 0))
            ts = float(e.get("timestamp") or 0)
        except (ValueError, TypeError):
            return 0
        days = max(1, (now-ts)/86400) if ts else 14
        return math.log1p(views/days) + min(1.5, repeat*.35)
    return sorted(entries, key=score, reverse=True)


def validate(data, candidate):
    if not isinstance(data, dict):
        raise ValueError("Expected a clip object")
    for field in ("seo_title","seo_caption","first_comment","cover_hook","hashtags","mood"):
        if field in data and not isinstance(data[field], str):
            del data[field]
    if not isinstance(data.get("broll_moments"), list):
        data["broll_moments"] = []
    times = [(int(a),int(b)) for a,b in re.findall(r"(?m)^\[(\d+)-(\d+)\]",candidate["transcript"])]
    if not times:
        raise ValueError("No transcript timestamps")
    last = max(e for s,e in times)
    bs,be = int(data["body_start"]),min(int(data["body_end"]),last)
    if bs<0 or be-bs<45 or not any(s<=bs+3 and e>=bs-3 for s,e in times):
        raise ValueError("Body outside usable speech")
    if any(abs(bs-float(ts))<45 for ts in candidate.get("used_ts",[]) if str(ts).isdigit()):
        raise ValueError("Clip too close to a previously selected segment")
    data.update(body_start=bs,body_end=min(bs+175,be))
    options = data.get("hook_options") or [data]
    if not isinstance(options, list):
        options = [data]
    best = None
    for choice in options[:3]:
        try:
            start,end = int(choice["hook_start"]),int(choice["hook_end"])
            label = str(choice.get("hook_text") or "").strip()
            if not (0<=start<end<=last and 2<=end-start<=5 and label):
                continue
            if not any(s<=start+1 and e>=start for s,e in times):
                continue
            if bs<start<bs+8:
                continue
            score = min(100,max(0,int(choice.get("score",50)))) + 3*bool(re.search(r"[?0-9]",label))
            if not best or score>best[0]:
                best = score,start,end,label
        except (ValueError,TypeError,KeyError,AttributeError):
            continue
    _,hs,he,title = best or (0,bs,bs,str(data.get("cover_hook") or ""))
    data.update(hook_start=hs,hook_end=he,hook_text=title[:48])
    if data.get("look") not in ("neutral","warm","cool","contrast"):
        data["look"]="neutral"
    return data


def learning_hint(stats):
    hints = []
    for field in ("mood","preset","creator"):
        samples = stats.get(field+"_views",{})
        ranked = [(median(values[-20:]), k) for k,values in samples.items() if len(values)>=3]
        if ranked:
            value, name = max(ranked)
            hints.append(f"{field}: {name} (median {value} IG views, at least 3 observations)")
    return "Use these historical observations only as a tie-breaker. " + " / ".join(hints) if hints else ""
