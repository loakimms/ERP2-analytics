import os
import unittest

os.environ.setdefault("ANALYTICS_TESTING", "1")

import main  # noqa: E402


class PageMetricsRecentBadgesTest(unittest.TestCase):
    def test_itemscout_and_naver_badges_fill_fields(self):
        metrics = {
            "recent_purchase_status": "not_visible",
            "recent_badge_texts": [
                "예상판매량(7일) 217건",
                "예상매출액 304만원",
                "오늘 11명 구매",
                "최근 3개월간 569명 재구매",
            ],
        }
        out = main._page_metrics_fill_recent_badges(metrics)
        self.assertEqual(out["recent_purchase_7d_count"], 217)
        self.assertEqual(out["recent_purchase_count"], 217)
        self.assertEqual(out["recent_purchase_window"], "7d")
        self.assertEqual(out["recent_repurchase_3m_count"], 569)
        self.assertEqual(out["recent_purchase_status"], "collected")
        self.assertIn("오늘 11명 구매", out["recent_badge_text"])

    def test_naver_weekly_badge(self):
        out = main._page_metrics_fill_recent_badges({"recent_badge_texts": ["최근 1주간 109명 구매"]})
        self.assertEqual(out["recent_purchase_7d_count"], 109)
        self.assertEqual(out["recent_purchase_status"], "collected")

    def test_today_only_does_not_count_as_weekly(self):
        out = main._page_metrics_fill_recent_badges({"recent_badge_texts": ["오늘 11명 구매"]})
        self.assertIsNone(out["recent_purchase_7d_count"])
        self.assertIsNone(out["recent_purchase_count"])
        self.assertEqual(out["recent_purchase_status"], "today_only")
        self.assertEqual(main._parse_recent_purchase_badges("오늘 11명 구매")["today_purchase_count"], 11)

    def test_old_agent_payload_is_untouched(self):
        metrics = {"recent_purchase_count": 5, "recent_purchase_status": "collected"}
        self.assertEqual(main._page_metrics_fill_recent_badges(metrics), metrics)

    def test_unrelated_lines_are_not_visible(self):
        out = main._page_metrics_fill_recent_badges({"recent_badge_texts": ["구매하기 3개 옵션"]})
        self.assertEqual(out["recent_purchase_status"], "not_visible")
        self.assertIsNone(out["recent_purchase_7d_count"])


if __name__ == "__main__":
    unittest.main()
