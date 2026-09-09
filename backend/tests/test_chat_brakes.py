# -*- coding: utf-8 -*-
"""Freios que nao deixam nem comecar (design 6.8): kill switch, cota, lease."""
import unittest
from datetime import datetime, timezone
from unittest import mock

from _chat_fakes import ACTOR, MSG, FakeStore

from app.core import config
from app.services.chat import brakes


class TestKillSwitch(unittest.TestCase):
    def test_disabled_is_503(self):
        with mock.patch.object(config, "CHAT_ENABLED", False):
            with self.assertRaises(brakes.ChatDisabled) as cm:
                brakes.ensure_enabled()
        self.assertEqual(cm.exception.status_code, 503)
        self.assertEqual(cm.exception.as_payload()["code"], "chat_disabled")

    def test_enabled_passes(self):
        with mock.patch.object(config, "CHAT_ENABLED", True):
            brakes.ensure_enabled()


class TestQuota(unittest.TestCase):
    def test_window_is_local_midnight_in_sao_paulo(self):
        # 01:00 UTC do dia 9 = 22:00 do dia 8 em Brasilia (UTC-3): o dia local e o 8
        now = datetime(2026, 9, 9, 1, 0, tzinfo=timezone.utc)
        start, end = brakes.quota_window(now)
        self.assertEqual(start, datetime(2026, 9, 8, 3, 0, tzinfo=timezone.utc))
        self.assertEqual(end, datetime(2026, 9, 9, 3, 0, tzinfo=timezone.utc))

    def test_under_quota_returns_status(self):
        store = FakeStore(quota_used=39)
        with mock.patch.object(config, "CHAT_DAILY_MESSAGE_QUOTA", 40):
            st = brakes.check_quota(store, ACTOR)
        self.assertEqual((st["used"], st["quota"]), (39, 40))
        self.assertIn("resets_at", st)
        self.assertEqual(store.calls[0][0], "count")

    def test_at_quota_is_429_with_reset(self):
        store = FakeStore(quota_used=40)
        with mock.patch.object(config, "CHAT_DAILY_MESSAGE_QUOTA", 40):
            with self.assertRaises(brakes.QuotaExceeded) as cm:
                brakes.check_quota(store, ACTOR)
        self.assertEqual(cm.exception.status_code, 429)
        p = cm.exception.as_payload()
        self.assertEqual((p["used"], p["quota"]), (40, 40))
        self.assertIn("meia-noite", p["detail"])

    def test_bad_timezone_falls_back(self):
        with mock.patch.object(config, "CHAT_QUOTA_TIMEZONE", "Nao/Existe"):
            start, _ = brakes.quota_window(datetime(2026, 9, 9, 1, 0, tzinfo=timezone.utc))
        self.assertEqual(start.hour, 3)


class TestLease(unittest.TestCase):
    def test_busy_is_409_with_the_running_message(self):
        store = FakeStore(lease_busy=True)
        with self.assertRaises(brakes.LeaseBusy) as cm:
            brakes.claim_lease(store, ACTOR, MSG)
        self.assertEqual(cm.exception.status_code, 409)
        self.assertEqual(cm.exception.as_payload()["message_id"], "other-msg")

    def test_claim_uses_loop_timeout_and_release_only_by_holder(self):
        store = FakeStore()
        res = brakes.claim_lease(store, ACTOR, MSG)
        self.assertTrue(res["claimed"])
        self.assertEqual(store.calls[0], ("claim_lease", ACTOR, MSG, config.CHAT_MAX_SECONDS))
        self.assertFalse(brakes.release_lease(store, ACTOR, "outra"))
        self.assertTrue(brakes.release_lease(store, ACTOR, MSG))


if __name__ == "__main__":
    unittest.main()
