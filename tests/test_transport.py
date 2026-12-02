"""Tests for the compact/gzip transport bundle and the pipeline's history safety guard."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import run_pipeline  # noqa: E402
from build_dataset import CATALOG_FIELDS, compact_latest_payload  # noqa: E402
from crypto_utils import decrypt_json, encrypt_json, write_encrypted_json  # noqa: E402


def _book(bid: str, rank: int) -> dict:
    return {
        "id": bid,
        "isbn": bid[-4:],
        "title": f"책 {bid}",
        "subtitle": "부제 " * 20,
        "author": "저자",
        "publisher": "출판사",
        "pub_date": "2026-01-01",
        "topics": ["AI/LLM"],
        "links": {"yes24": f"https://example.com/{bid}", "kyobo": None, "aladin": None},
        "rank": rank,
        "delta_rank": 1,
        "yes24_sales": 1000 - rank,
    }


def _hydrate(payload: dict) -> dict:
    """Python mirror of hydratePayload() in docs/app.js."""
    catalog = payload["catalog"]
    out = json.loads(json.dumps(payload))
    for bucket in out["periods"].values():
        for p in bucket["items"].values():
            p["rankings"] = [{**catalog.get(r["id"], {}), **r} for r in p["rankings"]]
            by_id = {r["id"]: r for r in p["rankings"]}
            for key in ("rising", "rising_sales", "rising_rank", "new_entries"):
                if key in p:
                    p[key] = [
                        by_id[e] if isinstance(e, str) else {**catalog.get(e["id"], {}), **e}
                        for e in p[key]
                    ]
    del out["catalog"], out["compact"]
    return out


class TestCompactTransport(unittest.TestCase):
    def _payload(self) -> dict:
        ranked = [_book(f"isbn:97900000000{i:02d}", i) for i in range(1, 6)]
        outside = _book("isbn:9790000000999", 250)  # rising entry beyond the trimmed rankings
        period = {
            "period": "2026-12-02",
            "rankings": ranked,
            "rising": [ranked[2], outside],
            "rising_sales": [ranked[0]],
            "rising_rank": [],
            "new_entries": [ranked[4]],
        }
        return {
            "date_kst": "2026-12-02",
            "unified": [{"id": "x"}],
            "periods": {
                "daily": {"order": ["2026-12-02"], "latest": "2026-12-02", "items": {"2026-12-02": period}},
                "weekly": {"order": ["2026-W49"], "latest": "2026-W49", "items": {"2026-W49": dict(period)}},
            },
        }

    def test_compaction_round_trips_through_hydration(self) -> None:
        original = self._payload()
        compact = compact_latest_payload(original)
        self.assertEqual(_hydrate(compact), json.loads(json.dumps(original)))

    def test_compaction_strips_static_fields_and_uses_id_refs(self) -> None:
        compact = compact_latest_payload(self._payload())
        p = compact["periods"]["daily"]["items"]["2026-12-02"]
        for row in p["rankings"]:
            for field in CATALOG_FIELDS:
                self.assertNotIn(field, row)
        self.assertEqual(p["rising"][0], "isbn:9790000000003")
        self.assertIsInstance(p["rising"][1], dict)  # not in rankings → kept as stripped object
        self.assertNotIn("title", p["rising"][1])
        self.assertIn("isbn:9790000000999", compact["catalog"])

    def test_compaction_is_smaller(self) -> None:
        original = self._payload()
        size = lambda o: len(json.dumps(o, ensure_ascii=False))  # noqa: E731
        self.assertLess(size(compact_latest_payload(original)), size(original))

    def test_gzip_envelope_round_trip_and_legacy_envelope(self) -> None:
        payload = {"k": "한글" * 500}
        env = encrypt_json(payload, "pw-123", iterations=1000)
        self.assertEqual(env.get("z"), "gzip")
        self.assertEqual(decrypt_json(env, "pw-123"), payload)
        legacy = encrypt_json(payload, "pw-123", iterations=1000, compress=False)
        self.assertNotIn("z", legacy)
        self.assertEqual(decrypt_json(legacy, "pw-123"), payload)
        self.assertLess(len(env["ct"]), len(legacy["ct"]))


class TestPipelineHistoryGuard(unittest.TestCase):
    def test_wrong_password_aborts_before_crawling_and_keeps_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            history_path = data_dir / "history.enc.json"
            write_encrypted_json(history_path, {"version": 2, "days": [{"date": "2026-12-01"}]}, "old-password")
            before = history_path.read_bytes()

            argv = ["run_pipeline.py", "--data-dir", str(data_dir)]
            with mock.patch.object(sys, "argv", argv), mock.patch.dict(
                os.environ, {"DASHBOARD_PASSWORD": "new-password"}
            ), mock.patch.object(run_pipeline, "crawl_all") as crawl:
                code = run_pipeline.main()

            self.assertEqual(code, 3)
            crawl.assert_not_called()
            self.assertEqual(history_path.read_bytes(), before)
            self.assertFalse((data_dir / "latest.enc.json").exists())


if __name__ == "__main__":
    unittest.main()
