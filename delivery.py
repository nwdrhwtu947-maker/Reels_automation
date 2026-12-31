"""Persist publication intent before network calls and keep receipts per platform."""
import json
import os
import subprocess
from pathlib import Path

CREDENTIALS = {
    "ig": ("META_ACCESS_TOKEN", "IG_USER_ID"),
    "fb": ("META_ACCESS_TOKEN", "FB_PAGE_ID"),
    "yt": ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN"),
}


def checkpoint(pending, paths=("pending_reels.json","tg_state.json","performance_stats.json")):
    """A rejected non-fast-forward push must stop the worker before another upload."""
    target = Path(paths[0])
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps(pending, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(target)
    if os.getenv("GITHUB_ACTIONS") != "true":
        return
    if os.getenv("GITHUB_REF") != "refs/heads/main":
        raise RuntimeError("Publishing is restricted to the main workflow branch")
    files = [name for name in paths if Path(name).is_file()]
    git = ["git", "-c", "user.name=github-actions[bot]", "-c",
           "user.email=github-actions[bot]@users.noreply.github.com"]
    subprocess.run(git+["add","--",*files],check=True)
    diff = subprocess.run(git+["diff","--cached","--quiet","--",*files])
    if diff.returncode == 0:
        return
    if diff.returncode != 1:
        raise RuntimeError("Unable to check queue changes")
    run = os.getenv("GITHUB_RUN_ID","local")+"."+os.getenv("GITHUB_RUN_ATTEMPT","1")
    subprocess.run(git+["commit","-m",f"Save approval state {run}","--",*files], check=True)
    subprocess.run(git+["push","origin","HEAD:main"],check=True,timeout=60)


def destinations(env):
    return [p for p, keys in CREDENTIALS.items() if all(env.get(k,"").strip() for k in keys)]


def deliver(item, handlers, persist, env=None):
    env = os.environ if env is None else env
    receipts = item.setdefault("delivery", {})
    targets = item.setdefault("destinations", destinations(env))
    if not targets:
        item["status"] = "needs_review"
        persist()
        return "No destination configured. Draft retained."
    for platform in targets:
        previous = receipts.get(platform,{})
        if previous.get("id") or previous.get("state") in ("sending","uncertain"):
            continue
        if platform not in destinations(env):
            receipts[platform] = {"state":"missing_credentials"}
            continue
        receipts[platform] = {"state":"sending"}
        persist()
        try:
            media_id, _ = handlers[platform]()
            if not media_id:
                raise ValueError("No platform receipt")
        except Exception as exc:
            receipts[platform] = {"state":"uncertain", "error":type(exc).__name__}
        else:
            receipts[platform] = {"state":"sent","id":str(media_id)}
            if platform == "ig":
                item["ig_media_id"] = str(media_id)
        persist()
    item["status"] = "published" if all(receipts[p].get("id") for p in targets) else "needs_review"
    return " | ".join(f"{p.upper()} {receipts.get(p,{}).get('state','skipped')}" for p in CREDENTIALS)
