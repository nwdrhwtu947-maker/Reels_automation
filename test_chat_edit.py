import unittest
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
