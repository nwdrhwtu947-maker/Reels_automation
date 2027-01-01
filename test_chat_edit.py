import unittest
import tempfile
import json
from pathlib import Path
from unittest.mock import patch,Mock
from chat_edit import youtube_id,parse_edit,script_range
import approval_worker as worker
import studio
import numpy as np

class ChatEditTests(unittest.TestCase):
    def test_url_allowlist(self):
        for u in ("https://youtu.be/abcdefghijk","https://www.youtube.com/watch?v=abcdefghijk&t=90"):
            self.assertEqual(youtube_id(u),"abcdefghijk")
        for u in ("https://youtube.com.evil.test/watch?v=abcdefghijk","https://www.youtube.com@evil.test/watch?v=abcdefghijk","file:///etc/passwd"):
            self.assertIsNone(youtube_id(u))

    def test_caption_settings(self):
        self.assertEqual(parse_edit("caption sahi karo aur caption niche"),{"fix":True,"position":.765})
        self.assertEqual(parse_edit("preset 52 no music"),{"preset":"52","music":False})
        self.assertEqual(parse_edit("professional editing"),{"rhythm":"pro"})
        self.assertEqual(parse_edit("caption नीचे",{"position":.78})["position"],.78)
        self.assertEqual(parse_edit("something",suggest=lambda _:{"shell":"rm","preset":99,"position":2,"look":"warm"}),{"look":"warm"})

    def test_spoken_script(self):
        script="this is the very important lesson about growing your business today"
        transcript="[0-2] a short introduction\n[20-30] "+script+"\n[30-32] ending"
        self.assertEqual(script_range(transcript,script),(20,30))
        with self.assertRaises(ValueError):
            script_range(transcript,"completely different unrelated words with no identifiable matching idea here")

    def test_wrong_chat_and_link(self):
        pending={};state={}
        msg={"chat":{"id":1},"text":"https://youtu.be/abcdefghijk"}
        with patch.object(worker,"candidate_for_video") as get:
            worker._handle_message(msg,20,"2",pending,state,[])
            get.assert_not_called()
        with patch.object(worker,"candidate_for_video",return_value={}) as get, \
             patch.object(worker,"select_and_edit_reel",return_value={}), \
             patch.object(worker,"make_pending_reel") as queue,patch.object(worker,"_chat_reply"):
            worker._handle_message(msg,20,"1",pending,state,[])
            get.assert_called_once_with("abcdefghijk")
            queue.assert_called_once_with({},pending,"m20")
            self.assertEqual(state["rid"],"m20")

    def test_chat_edit_requires_pending(self):
        with patch.object(worker,"_revise") as render,patch.object(worker,"_chat_reply"):
            worker._handle_message({"chat":{"id":1},"text":"caption niche"},1,"1",
                                   {"x":{"status":"queued"}},{"rid":"x"},[])
            render.assert_not_called()

    def test_chat_edit_keeps_revision_and_settings(self):
        pending={"x":{"status":"pending","meta":{"caption_preset":"19"},"reedit_count":1}}
        with patch.object(worker,"_revise") as render,patch.object(worker,"_chat_reply"):
            worker._handle_message({"chat":{"id":1},"text":"caption niche"},1,"1",pending,{"rid":"x"},[])
            self.assertEqual(render.call_args.args[3],"19")
            self.assertEqual(render.call_args.args[5]["edit_options"]["position"],.765)
            self.assertEqual(pending["x"]["reedit_count"],1)

    def test_edit_pacing(self):
        cards=[{"start":t,"end":t+.5} for t in range(0,20,2)]
        cues=studio.edit_cues(cards,[2,5,9,15],20)
        self.assertTrue(cues)
        self.assertTrue(all(b-a>=3.3 for a,b in zip(cues,cues[1:])))
        self.assertEqual(studio.edit_cues(cards,[2,5],20,mode="clean"),[])
        frame=np.zeros((192,108,3),dtype=np.uint8)
        self.assertEqual(studio.broll_motion(frame,1,2).shape,frame.shape)


    def test_text_with_link_and_latest_pending(self):
        pending={"old":{"status":"pending","meta":{}},
                 "new":{"status":"pending","meta":{"caption_preset":"19"}}}
        with patch.object(worker,"_revise") as render, patch.object(worker,"_chat_reply"):
            worker._handle_message({"chat":{"id":1},"text":"caption niche"},1,"1",
                                   pending,{},[])
            self.assertEqual(render.call_args.args[1],"new")
        with patch.object(worker,"candidate_for_video",return_value={}) as get, \
             patch.object(worker,"select_and_edit_reel",return_value={}), \
             patch.object(worker,"make_pending_reel"),patch.object(worker,"_chat_reply"):
            worker._handle_message({"chat":{"id":1},"text":"Edit this https://youtu.be/abcdefghijk please"},2,"1",pending,{},[])
            get.assert_called_once_with("abcdefghijk")

    def test_all_callback_routes(self):
        for action in ("chat","script","source","reedit","podcast","marker","glow","fix","approve","reject"):
            with self.subTest(action=action):
                pending={"x":{"status":"pending","meta":{"caption_preset":"19"},"reedit_count":0}}
                state={}
                cb={"id":"cb","data":action+":x:0","message":{"chat":{"id":1}}}
                with patch.object(worker,"_tg",return_value={"ok":False}), \
                     patch.object(worker,"_chat_reply") as reply,patch.object(worker,"_revise") as render:
                    worker._handle_update({"callback_query":cb},"1",pending,state,[])
                    if action in ("reedit","podcast","marker","glow","fix"):
                        render.assert_called_once()
                        reply.assert_called()
                    elif action in ("chat","script","source"):
                        self.assertEqual(state["rid"],"x")
                        reply.assert_called()
                    elif action=="approve":
                        self.assertEqual(pending["x"]["status"],"queued")
                    else:
                        self.assertEqual(pending["x"]["status"],"rejected")

    def test_poll_persists_offset_and_skips_duplicates(self):
        updates=[{"update_id":5,"message":{"chat":{"id":1},"text":"/status"}},
                 {"update_id":4,"message":{"chat":{"id":1},"text":"/status"}},
                 {"update_id":5,"message":{"chat":{"id":1},"text":"/status"}}]
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(worker,"STATE_FILE",str(Path(tmp)/"state.json")), \
             patch.object(worker,"checkpoint") as checkpoint, \
             patch.dict(worker.os.environ,{"GL_TELEGRAM_POLL_SECONDS":"0"}), \
             patch.object(worker,"_tg",return_value={"result":updates}), \
             patch.object(worker,"_chat_reply") as reply:
            self.assertEqual(worker._poll_updates({}, {}, 5, "1"), 6)
            self.assertEqual(json.loads(Path(worker.STATE_FILE).read_text())["offset"],6)
            reply.assert_called_once()
            checkpoint.assert_called_once()

    def test_telegram_poll_conflict_is_diagnostic(self):
        with patch.dict(worker.os.environ,{"TELEGRAM_BOT_TOKEN":"test"}), \
             patch.object(worker.requests,"post") as post:
            post.return_value.json.return_value={"ok":False,"error_code":409}
            with self.assertRaisesRegex(RuntimeError,"409"):
                worker._tg("getUpdates")
