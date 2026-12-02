"""History handling in run_pipeline: corrupt files abort, missing files start fresh."""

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


def _fake_crawl(limit: int = 200) -> dict:
    book = {
        "store": "kyobo",
        "rank": 1,
        "title": "테스트 도서",
        "subtitle": "",
        "author": "홍길동",
        "publisher": "테스트출판",
        "pub_date": "2026-11-01",
        "rating": None,
        "review_count": None,
        "product_id": "S1",
        "url": "",
        "isbn": "9788900000000",
    }
    status = {
        name: {"ok": name == "kyobo", "count": int(name == "kyobo"), "error": None, "fetched_at": "", "elapsed_sec": 0.0}
        for name in EMPTY_STORES
    }
    return {
        "fetched_at": "2026-12-03T07:00:00+09:00",
        "date_kst": "2026-12-03",
        "status": status,
        "stores": {**EMPTY_STORES, "kyobo": [book]},
    }


class TestRunPipelineHistorySafety(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name)
        self.history = self.data_dir / "history.enc.json"
        self.latest = self.data_dir / "latest.enc.json"

    def _run(self, password: str) -> tuple[int, mock.Mock]:
        argv = ["run_pipeline.py", "--data-dir", str(self.data_dir)]
        with (
            mock.patch.object(sys, "argv", argv),
            mock.patch.dict(os.environ, {"DASHBOARD_PASSWORD": password}),
            mock.patch.object(run_pipeline, "crawl_all", side_effect=_fake_crawl) as crawl,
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


if __name__ == "__main__":
    unittest.main()
