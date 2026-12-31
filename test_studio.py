import copy
import json
import os
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import studio
import strategy
import delivery
import approval_worker as worker
import agent3_uploader as uploader
from roman_captions import romanize


class Editing(unittest.TestCase):
    def test_speech_and_keywords(self):
        text = romanize("आपका business कैसे grow होगा?".split())
        self.assertEqual(text, "aapka business kaise grow hoga?".split())
        cards = [dict(words=[dict(w=w, s=i) for i, w in enumerate(text)])]
        self.assertEqual(studio.emphasis(cards,["business"]), [1])
        self.assertTrue(cards[0]["words"][1]["keyword"])

    def test_cutaway_anchor_and_spacing(self):
        data = [dict(query="shop",offset=8,anchor="business"),dict(query="shop",offset=19)]
        cards = [dict(words=[dict(w="Business", s=10)])]
        self.assertEqual(list(studio.cutaways(data,cards,0,30)), [("shop",10,2.4)])

    def test_grade(self):
        for look in ("warm","contrast","neutral","cool"):
            lut=studio.grade_lut([60],look)
            self.assertTrue((np.diff(lut.astype(int),axis=0)>=0).all())
            self.assertTrue((lut[128]>128).all())

    def test_two_speakers(self):
        s=studio.Speaker()
        faces=[(50,50,60,60),(150,50,60,60)]
        selected=[]
        for level in (0,220,0):
            frame=np.zeros((100,200,3),np.uint8)
            frame[60:80,130:170]=level
            selected.append(s.choose(frame,faces,False)[0][0])
        self.assertEqual(selected,[50,50,150])
        self.assertEqual(s.choose(frame,faces,True)[0][0],50)

    def test_zoom_limits(self):
        frame=np.zeros((192,108,3),np.uint8)
        self.assertIs(studio.push_in(frame,1,[0],None),frame)
        self.assertIs(studio.push_in(frame,1,[0],(.32,.6)),frame)
        self.assertIsNot(studio.push_in(frame,1,[0],(.32,.2)),frame)

    def test_validate(self):
        cand=dict(transcript="[0-30] Intro\n[30-60] Business\n[60-90] end")
        data=dict(body_start=0,body_end=120,hook_options=[
            dict(hook_start=91,hook_end=95,score=99,hook_text="wrong"),
            dict(hook_start=30,hook_end=33,score=80,hook_text="ok")])
        result=strategy.validate(data,cand)
        self.assertEqual((result["body_end"],result["hook_start"]),(90,30))
        with self.assertRaises(ValueError):
            strategy.validate(data,dict(cand,used_ts=["20"]))

    def test_learning(self):
        stats={"preset_views":{"7":[4000,3000,2000],"9":[999999]}}
        self.assertIn("preset: 7",strategy.learning_hint(stats))
        self.assertNotIn("999999",strategy.learning_hint(stats))

    def test_recent_topics(self):
        older=dict(title="old",view_count=2000,timestamp=1)
        fresh=dict(title="new",view_count=1900,timestamp=999990)
        self.assertEqual(strategy.rank_episodes([older,fresh],1000000)[0],fresh)


class Posting(unittest.TestCase):
    env={"IG_USER_ID":"test","META_ACCESS_TOKEN":"test","FB_PAGE_ID":"test"}

    def test_missing_accounts(self):
        item={}
        delivery.deliver(item,{},lambda:None,{})
        self.assertEqual(item["status"],"needs_review")

    def test_partial_publish(self):
        item={}
        states=[]
        ig=Mock(return_value=("ig1","ok"))
        fb=Mock(side_effect=TimeoutError())
        for _ in range(2):
            delivery.deliver(item,{"ig":ig,"fb":fb},lambda:states.append(copy.deepcopy(item)),self.env)
        self.assertEqual(states[0]["delivery"]["ig"]["state"],"sending")
        self.assertEqual(item["status"],"needs_review")
        ig.assert_called_once()
        fb.assert_called_once()

    def test_crash_after_intent(self):
        item={"delivery":{"ig":{"state":"sending"}}}
        ig=Mock()
        delivery.deliver(item,{"ig":ig,"fb":lambda: ("fb1","ok")},lambda:None,self.env)
        ig.assert_not_called()
        self.assertEqual(item["status"],"needs_review")

    def test_no_network_before_persist(self):
        ig=Mock()
        with self.assertRaises(OSError):
            delivery.deliver({},{"ig":ig},Mock(side_effect=OSError()),self.env)
        ig.assert_not_called()

    def test_published(self):
        item={}
        delivery.deliver(item,{"ig":lambda:("i","ok"),"fb":lambda:("f","ok")},lambda:None,self.env)
        self.assertEqual(item["status"],"published")
        self.assertEqual(item["ig_media_id"],"i")

    def test_comment_failure(self):
        with patch.dict(os.environ,self.env), patch.object(uploader.requests,"post") as post, patch.object(uploader.requests,"get") as get:
            post.side_effect=[Mock(**{"json.return_value":{"id":"container"}}),Mock(**{"json.return_value":{"id":"result"}}),uploader.requests.RequestException()]
            get.return_value.json.return_value={"status_code":"FINISHED"}
            self.assertEqual(uploader.upload_instagram_reel("sample","caption",first_comment="hi")[0],"result")

    def test_wrong_chat_and_stale_buttons(self):
        pending={"a":{"status":"pending","reedit_count":1}}
        updates=[dict(update_id=i,callback_query={"id":"x","data":data,"message":{"chat":{"id":chat}}})
                 for i,(data,chat) in enumerate([("approve:a:1",123),("approve:a:0",789)])]
        with TemporaryDirectory() as folder, patch.dict(os.environ,{"TELEGRAM_CHAT_ID":"789"}), \
             patch.object(worker,"STATE_FILE",str(Path(folder)/"state.json")), \
             patch.object(worker,"load_pending",return_value=pending),patch.object(worker,"checkpoint"), \
             patch.object(worker,"_tg",return_value={"result":updates}):
            worker.main()
        self.assertEqual(pending["a"]["status"],"pending")

    def test_reedit_preserves_last_version_on_failure(self):
        item = {"status":"pending","meta":{},"asset_name":"previous.mp4"}
        event = {"update_id":1, "callback_query":{"id":"x","data":"marker:a:0","message":{"chat":{"id":789}}}}
        with TemporaryDirectory() as folder, patch.dict(os.environ,{"TELEGRAM_CHAT_ID":"789"}), \
             patch.object(worker,"STATE_FILE",str(Path(folder)/"state.json")), \
             patch.object(worker,"load_pending",return_value={"a":item}),patch.object(worker,"checkpoint"), \
             patch.object(worker,"_tg",return_value={"result":[event]}), \
             patch.object(worker,"re_edit_from_meta",return_value=("draft","cover")) as render, \
             patch.object(worker,"upload_release_assets",side_effect=TimeoutError()), \
             patch.object(worker,"_delete_asset") as delete:
            worker.main()
        render.assert_called_once_with({},template_override="8")
        delete.assert_not_called()
        self.assertEqual(item["asset_name"],"previous.mp4")

    def test_learning_uses_saved_preset(self):
        pending={"a":{"status":"published","published_at":"2023-03-02T01:00:00+00:00",
                      "ig_media_id":"test","meta":{"caption_preset":"1","creator":"demo"},"caption_preset":"8"}}
        with TemporaryDirectory() as folder, patch.object(worker,"STATS_FILE",str(Path(folder)/"stats.json")), \
             patch.object(worker,"fetch_ig_reel_views",return_value=990):
            self.assertTrue(worker._sync_48h_learning(pending))
            self.assertFalse(worker._sync_48h_learning(pending))
            stats=json.loads(Path(worker.STATS_FILE).read_text())
            self.assertEqual(stats["preset_views"],{"8":[990]})
