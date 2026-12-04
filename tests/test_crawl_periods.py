"""Which day/week each store list is requested for (no network)."""

from __future__ import annotations

import sys
import unittest
from datetime import date, datetime
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from crawl_bookstores import (  # noqa: E402
    KST,
    aladin_week_params,
    data_date_for_run,
    is_month_final,
    latest_complete_week_start,
    latest_finished_month,
)
from run_pipeline import months_to_crawl, weeks_to_crawl  # noqa: E402


class TestCrawlPeriods(unittest.TestCase):
    def test_daily_lists_cover_yesterday_kst(self) -> None:
        self.assertEqual(data_date_for_run(datetime(2026, 12, 3, 6, 43, tzinfo=KST)), date(2026, 12, 2))
        self.assertEqual(data_date_for_run(datetime(2026, 1, 1, 0, 5, tzinfo=KST)), date(2025, 12, 31))

    def test_latest_complete_week_is_monday_to_sunday(self) -> None:
        # Data day Wed 12-02 -> week 11-23..11-29; data day Sun 11-29 -> that same week.
        self.assertEqual(latest_complete_week_start(date(2026, 12, 2)), date(2026, 11, 23))
        self.assertEqual(latest_complete_week_start(date(2026, 11, 29)), date(2026, 11, 23))
        self.assertEqual(latest_complete_week_start(date(2026, 11, 30)), date(2026, 11, 23))
        self.assertEqual(latest_complete_week_start(date(2026, 12, 6)), date(2026, 11, 30))

    def test_aladin_week_numbering(self) -> None:
        # Checked on aladin.co.kr: 2026-10 week 5 == 2026-11 week 1 (10/26..11/1),
        # 2026-08 week 6 == 2026-09 week 1 (8/31..9/6), 2026-11 week 5 == 11/23..11/29.
        self.assertEqual(aladin_week_params(date(2026, 11, 23)), (2026, 11, 5))
        self.assertEqual(aladin_week_params(date(2026, 10, 26)), (2026, 11, 1))
        self.assertEqual(aladin_week_params(date(2026, 8, 31)), (2026, 9, 1))
        self.assertEqual(aladin_week_params(date(2026, 11, 2)), (2026, 11, 2))
        self.assertEqual(aladin_week_params(date(2025, 12, 29)), (2026, 1, 1))

    def test_weeks_to_crawl(self) -> None:
        ok = {"ok": True}
        history = {
            "weeks": [
                {"start": "2026-11-16", "status": {"yes24": ok, "kyobo": ok, "aladin": {"ok": False}}},
                {"start": "2026-11-23", "status": {"yes24": ok, "kyobo": ok, "aladin": ok}},
            ]
        }
        # Complete latest week, older partial week kept: only missing older weeks are fetched.
        self.assertEqual(weeks_to_crawl(history, date(2026, 12, 2), 2), [date(2026, 11, 9)])
        # Latest week missing a store is fetched again.
        history["weeks"][1]["status"]["aladin"] = {"ok": False}
        self.assertEqual(weeks_to_crawl(history, date(2026, 12, 2), 0), [date(2026, 11, 23)])
        self.assertEqual(
            weeks_to_crawl({}, date(2026, 12, 2), 1), [date(2026, 11, 16), date(2026, 11, 23)]
        )

    def test_finished_month_and_when_it_is_final(self) -> None:
        # YES24's current month keeps accumulating: only finished months are taken.
        self.assertEqual(latest_finished_month(date(2026, 11, 29)), date(2026, 10, 1))
        self.assertEqual(latest_finished_month(date(2026, 11, 30)), date(2026, 11, 1))
        self.assertEqual(latest_finished_month(date(2026, 12, 2)), date(2026, 11, 1))
        self.assertEqual(latest_finished_month(date(2027, 1, 1)), date(2026, 12, 1))
        # Fetched before month end + 5 days it is provisional (fetched again); final from then on.
        self.assertFalse(is_month_final(date(2026, 11, 1), date(2026, 12, 4)))
        self.assertTrue(is_month_final(date(2026, 11, 1), date(2026, 12, 5)))
        self.assertTrue(is_month_final(date(2027, 2, 1), date(2027, 3, 5)))

    def test_months_to_crawl(self) -> None:
        ok = {"ok": True}
        st = {"yes24": ok, "kyobo": ok, "aladin": ok}
        history = {"months": [{"start": "2026-11-01", "status": st, "final": True}]}
        self.assertEqual(months_to_crawl(history, date(2026, 12, 10), 2), [date(2026, 9, 1), date(2026, 10, 1)])
        self.assertEqual(months_to_crawl({}, date(2027, 1, 6), 1), [date(2026, 11, 1), date(2026, 12, 1)])
        # A provisional month is fetched again (also when it is no longer the latest).
        history["months"][0]["final"] = False
        self.assertEqual(months_to_crawl(history, date(2026, 12, 6), 0), [date(2026, 11, 1)])
        self.assertEqual(months_to_crawl(history, date(2027, 1, 2), 1), [date(2026, 11, 1), date(2026, 12, 1)])


if __name__ == "__main__":
    unittest.main()


class TestCategoryScoring(unittest.TestCase):
    def test_overall_weighs_stores_equally_and_keeps_lists_as_crawled(self) -> None:
        import crawl_bookstores
        from build_dataset import compute_composite_score, prepare_category_stores, store_weights

        # 종합: Aladin counts as much as the other stores (IT keeps Aladin at 0.7).
        self.assertEqual(store_weights("overall")["aladin"], 1.0)
        self.assertEqual(store_weights("it")["aladin"], 0.7)
        self.assertGreater(
            compute_composite_score(None, None, 1, store_weights("overall")),
            compute_composite_score(None, None, 1),
        )
        kyobo = [{"rank": 1, "title": "2027 시나공 정보처리기사", "category_code": "332801"}, {"rank": 2, "title": "소설"}]
        out = prepare_category_stores({"kyobo": kyobo}, "overall")
        self.assertEqual([(it["title"], it["rank_adj"]) for it in out["kyobo"]], [("2027 시나공 정보처리기사", 1), ("소설", 2)])

        # YES24 has no daily list for the exam sub-category (it would return its parent's list).
        with self.assertRaises(crawl_bookstores.PeriodUnavailable):
            crawl_bookstores.crawl_yes24(category="exam", day=date(2026, 12, 3))
