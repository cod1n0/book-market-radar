"""run_pipeline: corrupt history aborts, missing history starts fresh, exam category is kept apart."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import run_pipeline  # noqa: E402
from crypto_utils import read_encrypted_json  # noqa: E402

EMPTY_STORES = {"yes24": [], "kyobo": [], "aladin": []}


def _snapshot(date_kst: str, title: str, isbn: str, ok: bool = True) -> dict:
    book = {
        "store": "kyobo",
        "rank": 1,
        "title": title,
        "subtitle": "",
        "author": "홍길동",
        "publisher": "테스트출판",
        "pub_date": "2026-11-01",
        "rating": None,
        "review_count": None,
        "product_id": "S1",
        "url": "",
        "isbn": isbn,
    }
    status = {
        name: {
            "ok": ok and name == "kyobo",
            "count": int(ok and name == "kyobo"),
            "error": None,
            "fetched_at": "",
            "elapsed_sec": 0.0,
        }
        for name in EMPTY_STORES
    }
    return {
        "fetched_at": f"{date_kst}T07:00:00+09:00",
        "date_kst": date_kst,
        "status": status,
        "stores": {**EMPTY_STORES, "kyobo": [book] if ok else []},
    }


def _fake_crawl(
    limit: int = 300,
    exam_limit: int = 300,
    overall_limit: int = 300,
    *,
    date_kst: str = "2026-12-03",
    exam_ok: bool = True,
) -> dict:
    result = _snapshot(date_kst, "테스트 도서", "9788900000000")
    result["exam"] = _snapshot(date_kst, "2027 시나공 정보처리기사 필기", "9791100000000", ok=exam_ok)
    result["overall"] = _snapshot(date_kst, "종합 도서", "9788900000009")
    return result


WEEK_TITLES = {"it": "주간 도서", "exam": "2027 이기적 컴활 1급", "overall": "주간 종합 도서"}
MONTH_TITLES = {"it": "월간 도서", "exam": "2027 시나공 컴활 2급", "overall": "월간 종합 도서"}


def _fake_week(week_start, limit: int = 300, category: str = "it") -> dict:
    snap = _snapshot(week_start.isoformat(), WEEK_TITLES[category], f"97889000001{len(category):02d}")
    del snap["date_kst"]
    end = week_start.toordinal() + 6
    from datetime import date

    return {**snap, "week_start": week_start.isoformat(), "week_end": date.fromordinal(end).isoformat()}


def _fake_month(month, limit: int = 300, final: bool = True, category: str = "it") -> dict:
    from datetime import date, timedelta

    snap = _snapshot(month.isoformat(), MONTH_TITLES[category], f"97889000002{len(category):02d}")
    del snap["date_kst"]
    next_month = (month + timedelta(days=32)).replace(day=1)
    return {
        **snap,
        "month_start": month.isoformat(),
        "month_end": (next_month - timedelta(days=1)).isoformat(),
        "final": final,
    }


class TestRunPipelineHistorySafety(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name)
        self.history = self.data_dir / "history.enc.json"
        self.latest = self.data_dir / "latest.enc.json"

    def _run(self, password: str, **crawl_kwargs: object) -> tuple[int, mock.Mock]:
        argv = ["run_pipeline.py", "--data-dir", str(self.data_dir)]
        fake = lambda limit, exam_limit, overall_limit: _fake_crawl(limit, exam_limit, overall_limit, **crawl_kwargs)  # noqa: E731
        with (
            mock.patch.object(sys, "argv", argv),
            mock.patch.dict(os.environ, {"DASHBOARD_PASSWORD": password}),
            mock.patch.object(run_pipeline, "crawl_all", side_effect=fake) as crawl,
            mock.patch.object(run_pipeline, "crawl_week", side_effect=_fake_week),
            mock.patch.object(run_pipeline, "crawl_month", side_effect=_fake_month),
        ):
            return run_pipeline.main(), crawl

    def test_corrupt_history_aborts_without_touching_it(self) -> None:
        self.history.write_text("{not json", encoding="utf-8")

        code, _ = self._run("RightPass123")

        self.assertEqual(code, 3)
        self.assertEqual(self.history.read_text(encoding="utf-8"), "{not json")
        self.assertFalse(self.latest.exists())

    def test_missing_history_starts_fresh_then_accumulates(self) -> None:
        self.assertEqual(self._run("RightPass123")[0], 0)
        history = read_encrypted_json(self.history, "RightPass123")
        self.assertEqual(len(history["days"]), 1)
        # Latest finished week + 8 backfilled weeks of weekly lists.
        self.assertEqual(len(history["weeks"]), 9)
        self.assertEqual(history["weeks"][-1]["start"], "2026-11-23")
        # Data day 12-03: November has ended but is not final yet (provisional), plus 6 earlier.
        self.assertEqual([m["month"] for m in history["months"]][-1], "2026-11")
        self.assertEqual(len(history["months"]), 7)
        self.assertEqual([m["final"] for m in history["months"]], [True] * 6 + [False])
        latest = read_encrypted_json(self.latest, "RightPass123")
        self.assertEqual(latest["periods"]["weekly"]["latest"], "2026-W48")
        self.assertEqual(latest["periods"]["monthly"]["latest"], "2026-11")
        self.assertEqual(latest["periods"]["monthly"]["items"]["2026-11"]["source"], "store_monthly")
        self.assertTrue(latest["periods"]["monthly"]["items"]["2026-11"]["provisional"])
        self.assertEqual(self._run("RightPass123")[0], 0)
        self.assertEqual(len(read_encrypted_json(self.history, "RightPass123")["weeks"]), 9)

    def test_history_from_weekly_lists_is_reset(self) -> None:
        from crypto_utils import write_encrypted_json

        old = {"version": 2, "days": [{"date": "2026-12-01", "books": {}, "status": {}}], "book_meta": {}}
        write_encrypted_json(self.history, old, "RightPass123")
        self.assertEqual(self._run("RightPass123")[0], 0)
        history = read_encrypted_json(self.history, "RightPass123")
        self.assertEqual([d["date"] for d in history["days"]], ["2026-12-03"])
        self.assertEqual(history["sources"], "daily-lists-v1")

    def test_exam_category_has_its_own_history(self) -> None:
        pw = "RightPass123"
        self.assertEqual(self._run(pw, date_kst="2026-12-03")[0], 0)
        self.assertEqual(self._run(pw, date_kst="2026-12-04")[0], 0)
        latest = read_encrypted_json(self.latest, pw)
        history = read_encrypted_json(self.history, pw)
        self.assertEqual([r["title"] for r in latest["unified"]], ["테스트 도서"])
        self.assertEqual(latest["overall"]["unified"][0]["title"], "종합 도서")
        self.assertEqual(latest["overall"]["compact"], 1)  # the 종합 payload is compacted too
        self.assertNotIn("exam", latest)  # exam is collected into the history only
        self.assertEqual(history["exam"]["days"][0]["books"].__len__(), 1)
        self.assertEqual(len(history["exam"]["days"]), 2)
        # Exam and 종합 are collected like IT: store weekly/monthly lists in their own history.
        self.assertEqual(len(history["exam"]["weeks"]), 9)
        self.assertEqual(len(history["exam"]["months"]), 7)
        self.assertEqual(latest["overall"]["periods"]["weekly"]["items"]["2026-W48"]["source"], "store_weekly")
        self.assertEqual(len(history["overall"]["days"]), 2)
        self.assertEqual(len(history["overall"]["weeks"]), 9)
        self.assertEqual(len(history["overall"]["months"]), 7)

        # A day when every exam list fails keeps the exam history instead of dropping it.
        self.assertEqual(self._run(pw, date_kst="2026-12-05", exam_ok=False)[0], 0)
        history = read_encrypted_json(self.history, pw)
        self.assertEqual(len(history["days"]), 3)
        self.assertEqual(len(history["exam"]["days"]), 2)
        self.assertNotIn("exam", read_encrypted_json(self.latest, pw))

    def test_old_exam_history_without_store_lists_is_reset(self) -> None:
        from crypto_utils import write_encrypted_json

        pw = "RightPass123"
        old_exam = {"days": [{"date": "2026-12-01", "books": {}, "status": {}}], "book_meta": {}}
        write_encrypted_json(self.history, {"sources": "daily-lists-v1", "days": [], "exam": old_exam}, pw)
        self.assertEqual(self._run(pw)[0], 0)
        history = read_encrypted_json(self.history, pw)
        self.assertEqual([d["date"] for d in history["exam"]["days"]], ["2026-12-03"])


if __name__ == "__main__":
    unittest.main()
