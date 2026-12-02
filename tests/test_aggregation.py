"""Unit tests for 3-bookstore matching, delta calculation, tagging, and watchlist."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from build_dataset import build_datasets, classify_topics, compute_composite_score  # noqa: E402


class TestAggregation(unittest.TestCase):
    def test_cross_store_matching_and_deltas(self) -> None:
        day1_crawl = {
            "date_kst": "2026-12-01",
            "fetched_at": "2026-12-01T07:00:00+09:00",
            "status": {
                "yes24": {"ok": True, "count": 2, "error": None, "fetched_at": "2026-12-01T07:00:00+09:00"},
                "kyobo": {"ok": True, "count": 2, "error": None, "fetched_at": "2026-12-01T07:00:00+09:00"},
                "aladin": {"ok": True, "count": 1, "error": None, "fetched_at": "2026-12-01T07:00:00+09:00"},
            },
            "stores": {
                "yes24": [
                    {
                        "store": "yes24",
                        "rank": 1,
                        "title": "클로드 코드 제대로 시작하기",
                        "subtitle": "바이브 코딩과 MCP",
                        "author": "주홍철, 황진성",
                        "publisher": "길벗",
                        "pub_date": "2026-08",
                        "sales_index": 80000,
                        "product_id": "194483933",
                        "url": "https://www.yes24.com/product/goods/194483933",
                        "isbn": None,
                    },
                    {
                        "store": "yes24",
                        "rank": 15,
                        "title": "바쁜 교사를 위한 바로 쓰는 AI",
                        "subtitle": "수업 자동화 가이드",
                        "author": "홍길동",
                        "publisher": "사회평론아카데미",
                        "pub_date": "2026-11",
                        "sales_index": 12000,
                        "product_id": "999999",
                        "url": "https://www.yes24.com/product/goods/999999",
                        "isbn": None,
                    },
                ],
                "kyobo": [
                    {
                        "store": "kyobo",
                        "rank": 2,
                        "title": "클로드 코드 제대로 시작하기",
                        "subtitle": "",
                        "author": "주홍철 외",
                        "publisher": "(주)길벗",
                        "pub_date": "2026-08-05",
                        "rating": 9.6,
                        "review_count": 70,
                        "product_id": "S000220662769",
                        "url": "https://product.kyobobook.co.kr/detail/S000220662769",
                        "isbn": "9791140719914",
                    },
                    {
                        "store": "kyobo",
                        "rank": 10,
                        "title": "바쁜 교사를 위한 바로 쓰는 AI",
                        "subtitle": "",
                        "author": "홍길동",
                        "publisher": "사회평론아카데미",
                        "pub_date": "2026-11-15",
                        "rating": 9.8,
                        "review_count": 12,
                        "product_id": "S000999",
                        "url": "https://product.kyobobook.co.kr/detail/S000999",
                        "isbn": "9791100000001",
                    },
                ],
                "aladin": [
                    {
                        "store": "aladin",
                        "rank": 3,
                        "title": "클로드 코드 제대로 시작하기",
                        "subtitle": "바이브 코딩",
                        "author": "주홍철",
                        "publisher": "길벗",
                        "pub_date": "2026-08",
                        "sales_point": 15000,
                        "rating": 9.7,
                        "product_id": "404900",
                        "url": "https://www.aladin.co.kr/shop/wproduct.aspx?ItemId=404900",
                        "isbn": None,
                    },
                ],
            },
        }
        watchlist = {
            "publishers": ["사회평론아카데미"],
            "titles": [{"keyword": "바쁜 교사를 위한 바로 쓰는 AI", "label": "자사 도서"}],
            "isbns": [],
        }

        latest1, hist1 = build_datasets(day1_crawl, history=None, watchlist=watchlist)
        self.assertFalse(latest1["has_prev_day"])
        self.assertEqual(len(latest1["unified"]), 2)
        self.assertEqual(latest1["kpi"]["three_store_overlap"], 1)
        self.assertEqual(latest1["kpi"]["watched_count"], 1)

        first = latest1["unified"][0]
        self.assertEqual(first["title"], "클로드 코드 제대로 시작하기")
        self.assertEqual(first["store_count"], 3)
        self.assertEqual(first["isbn"], "9791140719914")
        self.assertIn("에이전트/바이브코딩", first["tags"])

        second = latest1["unified"][1]
        self.assertTrue(second["is_watched"])
        self.assertIn("에듀테크/교사", second["tags"])

        # Day 2: second book jumps in YES24 sales & rank, plus a new entry appears
        day2_crawl = {
            **day1_crawl,
            "date_kst": "2026-12-02",
            "fetched_at": "2026-12-02T07:00:00+09:00",
            "stores": {
                "yes24": [
                    {**day1_crawl["stores"]["yes24"][1], "rank": 2, "sales_index": 25000},
                    {**day1_crawl["stores"]["yes24"][0], "rank": 1, "sales_index": 85000},
                    {
                        "store": "yes24",
                        "rank": 5,
                        "title": "엑셀 실무 자동화 입문",
                        "subtitle": "",
                        "author": "김철수",
                        "publisher": "한빛미디어",
                        "pub_date": "2026-11",
                        "sales_index": 9000,
                        "product_id": "888888",
                        "url": "https://www.yes24.com/product/goods/888888",
                        "isbn": None,
                    },
                ],
                "kyobo": day1_crawl["stores"]["kyobo"],
                "aladin": day1_crawl["stores"]["aladin"],
            },
        }
        latest2, hist2 = build_datasets(day2_crawl, history=hist1, watchlist=watchlist)
        self.assertTrue(latest2["has_prev_day"])
        self.assertEqual(latest2["prev_date_kst"], "2026-12-01")
        self.assertEqual(len(hist2["days"]), 2)

        watched = next(b for b in latest2["unified"] if b["is_watched"])
        self.assertEqual(watched["yes24_delta"], 13)
        self.assertEqual(watched["yes24_sales_delta"], 13000)
        self.assertEqual(len(watched["trend"]), 2)

        new_book = next(b for b in latest2["unified"] if "엑셀" in b["title"])
        self.assertTrue(new_book["is_new"])
        self.assertIn("엑셀/OA", new_book["tags"])
        self.assertIn(new_book["id"], latest2["new_entry_ids"])

    def test_composite_score_bounds(self) -> None:
        self.assertEqual(compute_composite_score(1, 1, 1), 100.0)
        self.assertGreater(compute_composite_score(10, 10, 10), compute_composite_score(10, None, None))
        self.assertIn("AI/LLM", classify_topics("모두를 위한 챗GPT 활용법"))


if __name__ == "__main__":
    unittest.main()
