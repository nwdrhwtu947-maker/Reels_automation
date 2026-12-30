import os
import json
from media_policy import cleared, check_item
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from datetime import datetime
import ist_review as r


class ReviewTest(unittest.TestCase):
    def test_daily(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, REVIEW_DB=d+"/test", TELEGRAM_CHAT_ID="42"), patch.object(r,"tg",return_value={"message_id":12}) as tg, patch.dict(sys.modules,agent3_uploader=Mock()):
            os.environ["REEL_RIGHTS_FILE"] = d+"/rights.json"
            vid = "abcdefghijk"
            self.assertFalse(cleared(vid))
            with open(os.environ["REEL_RIGHTS_FILE"], "w") as f:
                json.dump({vid: dict(proof="mock",all_tracks=True,public_hosting=True,commercial=True,edit=True,platforms=["instagram"],until="2099-01-01")}, f)
            self.assertFalse(cleared(vid, ("facebook",)))
            self.assertFalse(cleared("unlisted123"))
            with self.assertRaises(PermissionError):
                check_item({"meta":{"video_id":vid}})
            ig = sys.modules["agent3_uploader"].upload_instagram_reel
            ig.side_effect = [("100","ok"), TimeoutError(), (None,"skip")]
            pool = Mock()
            pool.submit.side_effect = lambda fn,*args: fn(*args)
            for i in range(6):
                r.stage(str(i),dict(source_only=True,meta={"video_id":vid},clip_key=vid+":"+str(i),video_url="test",caption="text",tg_caption="preview"))
            for slot in ("08:29",)+r.SLOTS:
                for _ in range(2):
                    r.deliver(datetime.fromisoformat("2026-12-31T"+slot+"+05:30"))
            self.assertEqual(tg.call_count,5)
            self.assertEqual(tg.call_args_list[0].kwargs["reply_markup"]["inline_keyboard"][0][0]["callback_data"],"ig:0")
            cb = {"id":"1","from":{"id":42},"message":{"chat":{"id":42},"message_id":12}}
            r.handle(dict(cb,data="ig:0", **{"from":{"id":99}}),pool)
            self.assertFalse(ig.called)
            for data in ("ig:0","ig:0","ig:1","ig:2","skip:3","ig:3"):
                r.handle(dict(cb,data=data),pool)
            self.assertEqual(ig.call_count,3)
            with r.connect() as db:
                self.assertEqual([x[0] for x in db.execute("SELECT state FROM review ORDER BY rowid")],
                                 ["published","check","check","rejected","pending","ready"])
