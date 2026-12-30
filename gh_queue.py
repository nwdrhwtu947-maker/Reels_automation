"""Two serialized Actions lanes. Only the review lane writes the receipt ledger."""
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from datetime import datetime
import ist_review as bot
from media_policy import check_item

LEDGER = Path("gl_receipts.json")
INBOX = Path("gl_ready.json")


def read(path):
    return json.loads(path.read_text()) if path.exists() else {}


def save(path, data, *extra):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n")
    def git(*args):
        subprocess.run(["git",*args],check=True)
    git("add","--",str(path),*extra)
    git("commit","-m","Record reel queue transition")
    git("pull","--rebase","origin","main")
    git("push","origin","HEAD:main")


def checkpoint():
    with bot.connect() as db:
        rows = db.execute("SELECT id,clip,item,state,slot,msg,media FROM review ORDER BY rowid").fetchall()
    payload = {r[0]:list(r[1:]) for r in rows}
    if payload != read(LEDGER):
        save(LEDGER,payload)


def restore():
    with bot.connect() as db:
        for rid, fields in read(LEDGER).items():
            db.execute("INSERT INTO review VALUES (?,?,?,?,?,?,?)",(rid,*fields))
        for rid,item in read(INBOX).items():
            if not db.execute("SELECT 1 FROM review WHERE id=?",(rid,)).fetchone():
                db.execute("INSERT OR IGNORE INTO review(id,clip,item,state) VALUES(?,?,?,'ready')",
                           (rid,item["clip_key"],json.dumps(item)))


class Inline:
    def submit(self, fn, *args):
        checkpoint()
        fn(*args)
        checkpoint()


def review():
    restore()
    bot.persist = checkpoint
    bot.deliver(datetime.now(bot.IST))
    checkpoint()
    for rid,item in read(INBOX).items():
        ticket = item.get("revision")
        if not ticket:
            continue
        with bot.connect() as db:
            old = db.execute("SELECT msg FROM review WHERE id=? AND state='restyle'", (rid,)).fetchone()
            if not old or str(old[0]) != ticket:
                continue
            check_item(item)
            db.execute("UPDATE review SET state='sending',item=? WHERE id=?", (json.dumps(item),rid))
        checkpoint()
        msg = bot.preview(rid,item)
        with bot.connect() as db:
            db.execute("UPDATE review SET state='pending',msg=? WHERE id=?", (msg["message_id"],rid))
        checkpoint()
    for update in bot.tg("getUpdates",timeout=1,allowed_updates=["callback_query"]):
        if "callback_query" in update:
            bot.handle(update["callback_query"],Inline())
        checkpoint()
        bot.tg("getUpdates",offset=update["update_id"]+1,limit=1,timeout=0,allowed_updates=["callback_query"])
    checkpoint()


def waiting():
    inbox = read(INBOX)
    for rid,fields in read(LEDGER).items():
        if fields[2]=="restyle" and inbox.get(rid,{}).get("revision")!=str(fields[4]):
            return rid, fields


def restyle():
    from agent2_editor import re_edit_from_meta
    from run_pipeline import upload_release_assets
    if not waiting():
        return
    rid, fields = waiting()
    item=json.loads(fields[1])
    check_item(item)
    style=item.pop("requested_style")
    video,cover = re_edit_from_meta(item["meta"],template_override=style)
    check_item(item)
    asset,cov,url,cu = upload_release_assets(video,cover,uuid.uuid4().hex[:12])
    item.update(asset_name=asset,cover_asset=cov,video_url=url,cover_url=cu,revision=str(fields[4]))
    item["meta"]["preset"]=style
    inbox=read(INBOX)
    inbox[rid]=item
    save(INBOX,inbox)


def render():
    import run_pipeline
    run_pipeline.main()
    with bot.connect() as db:
        rid, raw = db.execute("SELECT id,item FROM review WHERE state='ready'").fetchone()
    inbox = read(INBOX)
    inbox[rid] = json.loads(raw)
    save(INBOX,inbox,"posted_history.json","daily_state.json")


if __name__ == "__main__":
    if os.getenv("GITHUB_REF") != "refs/heads/main":
        raise SystemExit("Production runs require main")
    os.environ["REVIEW_DB"] = os.environ["RUNNER_TEMP"]+"/gl-review.db"
    rights = Path(os.environ["RUNNER_TEMP"])/"gl-rights.json"
    rights.write_text(os.environ.pop("REEL_RIGHTS_JSON"))
    os.environ["REEL_RIGHTS_FILE"] = str(rights)
    if not json.loads(rights.read_text()):
        raise SystemExit("No cleared sources")
    {"review":review,"render":render,"restyle":restyle}[sys.argv[1]]()
    if sys.argv[1]=="review" and waiting():
        with open(os.environ["GITHUB_OUTPUT"],"a") as output:
            print("restyle=true", file=output)
