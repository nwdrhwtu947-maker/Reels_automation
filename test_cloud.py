import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
import unittest
from unittest.mock import patch, Mock
import gh_queue as q
import ist_review as b
from agent2_editor import _local_pick

class Cloud(unittest.TestCase):
    def test_handoff(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,REVIEW_DB=d+"/first",TELEGRAM_CHAT_ID="99",REEL_RIGHTS_FILE=d+"/rights"),patch.object(q,"LEDGER",Path(d)/"ledger"),patch.object(q,"INBOX",Path(d)/"inbox"),patch.object(b,"tg",return_value={"message_id":81}) as tg,patch.object(b,"persist",q.checkpoint),patch.object(q,"save",side_effect=lambda p,data:p.write_text(json.dumps(data))):
            vid="abcdefghijk"
            Path(d+"/rights").write_text(json.dumps({vid:dict(all_tracks=True,edit=True,commercial=True,public_hosting=True,platforms=["instagram"],proof="mock",until="2099-12-31")}))
            item=dict(meta={"video_id":vid},tg_caption="Test",clip_key=vid+":31",source_only=True,video_url="test")
            q.INBOX.write_text(json.dumps({"x":item}))
            q.restore()
            b.deliver(datetime(2026,12,31,8,48))
            os.environ["REVIEW_DB"]=d+"/next"
            q.restore()
            b.deliver(datetime(2026,12,31,8,49))
            self.assertEqual(tg.call_count,1)
            cb={"id":"a","message":{"message_id":81,"chat":{"id":99}},"from":{"id":99}}
            b.handle(dict(cb,data="menu6:x"),Mock())
            b.handle(dict(cb,data="style51:x"),Mock())
            self.assertEqual(q.waiting()[0],"x")
            pool=Mock()
            b.handle(dict(cb,data="ig:x"),pool)
            pool.submit.assert_not_called()

    def test_local_pick(self):
        data=_local_pick({"transcript":"[0-5] Why now?\n[42-48] Here's why.","title":"Test"})
        self.assertEqual(data["body_end"],48)
