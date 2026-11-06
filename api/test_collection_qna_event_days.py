import os
import unittest
from datetime import datetime, timedelta, timezone

os.environ.setdefault("ANALYTICS_TESTING", "1")

from db import CommerceQnaRaw, SessionLocal, init_db  # noqa: E402
from main import _collection_pending_summary, _collection_persistence_summary, _today_kst  # noqa: E402


class QnaEventDaysTest(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        with SessionLocal() as db:
            db.query(CommerceQnaRaw).delete()
            yesterday = _today_kst() - timedelta(days=1)
            for i, days_ago in enumerate((0, 3, 10)):
                d = yesterday - timedelta(days=days_ago)
                db.add(
                    CommerceQnaRaw(
                        qna_key=f"qna:test:{i}",
                        qna_kind="product",
                        external_inquiry_id=f"ext-{i}",
                        inquiry_text="문의",
                        inquiry_registered_at=datetime(d.year, d.month, d.day, 3, 0, tzinfo=timezone.utc),
                    )
                )
            db.commit()

    def tearDown(self) -> None:
        with SessionLocal() as db:
            db.query(CommerceQnaRaw).delete()
            db.commit()

    def test_days_without_inquiries_are_not_pending(self) -> None:
        with SessionLocal() as db:
            pending = _collection_pending_summary(db, "qna_collect")
        self.assertFalse(pending["has_pending"])
        self.assertEqual(pending["missing_dates_by_table"], {})

    def test_persistence_does_not_report_empty_inquiry_days(self) -> None:
        yesterday = _today_kst() - timedelta(days=1)
        with SessionLocal() as db:
            persisted = _collection_persistence_summary(db, "qna_collect", yesterday - timedelta(days=10), yesterday)
        self.assertEqual(persisted["missing_date_count"], 0)
        self.assertEqual(persisted["missing_dates_by_table"], {})


if __name__ == "__main__":
    unittest.main()
