import io
import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from urllib.error import HTTPError
from telegram_probe import pending_updates, needs_queue_work


class ProbeTests(unittest.TestCase):
    def test_no_update_acknowledged_early(self):
        with patch("telegram_probe.urlopen", return_value=io.BytesIO(b'{"ok":true,"result":[{"update_id":52}]}')) as open_url:
            self.assertTrue(pending_updates("not-a-real-token", 20))
            request = open_url.call_args.args[0]
            self.assertEqual(json.loads(request.data)["offset"], 20)

    def test_no_updates(self):
        with patch("telegram_probe.urlopen", return_value=io.BytesIO(b'{"ok":true,"result":[]}')):
            self.assertFalse(pending_updates("not-a-real-token", 20))

    def test_due_queue_and_conflict(self):
        now = datetime(2027,1,1,tzinfo=timezone.utc)
        self.assertTrue(needs_queue_work({"one":{"status":"queued","scheduled_ist":"2026-12-31T20:00:00+00:00"}},now))
        self.assertFalse(needs_queue_work({"one":{"status":"queued","scheduled_ist":"2027-01-02T00:00:00+00:00"}},now))
        with patch("telegram_probe.urlopen", side_effect=HTTPError("", 409, "conflict", {}, None)):
            with self.assertRaisesRegex(RuntimeError,"409"):
                pending_updates("not-a-real-token",0)
