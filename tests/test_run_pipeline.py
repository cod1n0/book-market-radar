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


def _fake_crawl(limit: int = 300, exam_limit: int = 100, *, date_kst: str = "2026-12-03", exam_ok: bool = True) -> dict:
    result = _snapshot(date_kst, "테스트 도서", "9788900000000")
    result["exam"] = _snapshot(date_kst, "2027 시나공 정보처리기사 필기", "9791100000000", ok=exam_ok)
    return result


class TestRunPipelineHistorySafety(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name)
        self.history = self.data_dir / "history.enc.json"
        self.latest = self.data_dir / "latest.enc.json"

    def _run(self, password: str, **crawl_kwargs: object) -> tuple[int, mock.Mock]:
        argv = ["run_pipeline.py", "--data-dir", str(self.data_dir)]
        fake = lambda limit, exam_limit: _fake_crawl(limit, exam_limit, **crawl_kwargs)  # noqa: E731
        with (
            mock.patch.object(sys, "argv", argv),
            mock.patch.dict(os.environ, {"DASHBOARD_PASSWORD": password}),
            mock.patch.object(run_pipeline, "crawl_all", side_effect=fake) as crawl,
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
        self.assertEqual(len(read_encrypted_json(self.history, "RightPass123")["days"]), 1)
        self.assertEqual(self._run("RightPass123")[0], 0)

    def test_exam_category_has_its_own_history(self) -> None:
        pw = "RightPass123"
        self.assertEqual(self._run(pw, date_kst="2026-12-03")[0], 0)
        self.assertEqual(self._run(pw, date_kst="2026-12-04")[0], 0)
        latest = read_encrypted_json(self.latest, pw)
        history = read_encrypted_json(self.history, pw)
        self.assertEqual([r["title"] for r in latest["unified"]], ["테스트 도서"])
        self.assertEqual(latest["exam"]["unified"][0]["title"], "2027 시나공 정보처리기사 필기")
        self.assertEqual(latest["exam"]["compact"], 1)  # the exam payload is compacted too
        self.assertEqual(len(history["exam"]["days"]), 2)

        # A day when every exam list fails keeps the exam history instead of dropping it.
        self.assertEqual(self._run(pw, date_kst="2026-12-05", exam_ok=False)[0], 0)
        history = read_encrypted_json(self.history, pw)
        self.assertEqual(len(history["days"]), 3)
        self.assertEqual(len(history["exam"]["days"]), 2)
        self.assertNotIn("exam", read_encrypted_json(self.latest, pw))


if __name__ == "__main__":
    unittest.main()
