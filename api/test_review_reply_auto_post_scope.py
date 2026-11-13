import unittest
from unittest.mock import MagicMock, patch

import main


class TestReviewReplyAutoPostScope(unittest.TestCase):
    def setUp(self):
        with main.REVIEW_REPLY_DAILY_AUTO_POST_SCOPE_LOCK:
            main.REVIEW_REPLY_DAILY_AUTO_POST_SCOPES.clear()

    def tearDown(self):
        with main.REVIEW_REPLY_DAILY_AUTO_POST_SCOPE_LOCK:
            main.REVIEW_REPLY_DAILY_AUTO_POST_SCOPES.clear()

    def test_scope_allows_only_server_registered_draft_ids(self):
        token = main._register_review_reply_daily_auto_post_scope(["draft-a", "draft-b"])

        self.assertEqual(
            main._review_reply_daily_auto_post_scope_draft_ids(token, ["draft-b", "old-approved", "draft-a"]),
            ["draft-b", "draft-a"],
        )

    def test_scope_missing_or_empty_never_falls_back_to_all_approved(self):
        token = main._register_review_reply_daily_auto_post_scope(["draft-a"])

        self.assertEqual(main._review_reply_daily_auto_post_scope_draft_ids("", ["draft-a"]), [])
        self.assertEqual(main._review_reply_daily_auto_post_scope_draft_ids(token, []), [])
        self.assertEqual(main._review_reply_daily_auto_post_scope_draft_ids(token, None), [])
        self.assertEqual(main._review_reply_daily_auto_post_scope_draft_ids("wrong-token", ["draft-a"]), [])

    def test_expired_scope_is_fail_closed(self):
        token = main._register_review_reply_daily_auto_post_scope(["draft-a"])
        with main.REVIEW_REPLY_DAILY_AUTO_POST_SCOPE_LOCK:
            main.REVIEW_REPLY_DAILY_AUTO_POST_SCOPES[token]["created_at"] = (
                main.time.time() - main.REVIEW_REPLY_DAILY_AUTO_POST_SCOPE_TTL_SECONDS - 1
            )

        self.assertEqual(main._review_reply_daily_auto_post_scope_draft_ids(token, ["draft-a"]), [])

    def test_queued_collector_job_carries_scope_and_only_current_draft_ids(self):
        captured = {}

        def fake_create(payload):
            captured["payload"] = payload
            return {"job_id": "pmc_scope", "params": payload.params}

        with patch.object(main, "create_page_metrics_collector_job", side_effect=fake_create):
            result = main._queue_review_reply_daily_auto_post_collector_job(
                MagicMock(),
                collector_device_id="settings-data-collection:192.168.0.50",
                draft_ids=["draft-a", "draft-b"],
            )

        payload = captured["payload"]
        self.assertEqual(payload.mode, "review_reply_daily_auto_post_cdp")
        self.assertEqual(payload.created_by_device_id, "settings-data-collection:192.168.0.50")
        self.assertEqual(payload.params["draft_ids"], ["draft-a", "draft-b"])
        self.assertTrue(payload.params["scope_token"])
        self.assertEqual(result["stopped_reason"], "collector_pc_queued")
        self.assertEqual(result["scope_token"], payload.params["scope_token"])
        self.assertEqual(
            main._review_reply_daily_auto_post_scope_draft_ids(payload.params["scope_token"], ["draft-b", "old"]),
            ["draft-b"],
        )


if __name__ == "__main__":
    unittest.main()
