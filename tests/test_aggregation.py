"""Unit tests for 3-bookstore matching, delta calculation, period rollups, archival, tagging, and watchlist."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from build_dataset import (  # noqa: E402
    MAX_HISTORY_DAYS,
    SCORE_VERSION,
    STORE_WEIGHTS,
    adjust_kyobo_ranks,
    build_datasets,
    classify_topics,
    drop_pre_daily_list_history,
    compute_composite_score,
    is_exam_book,
    get_iso_week_key,
    get_iso_week_label,
)


def _make_crawl(
    date_kst: str,
    *,
    yes24: list[dict[str, Any]],
    kyobo: list[dict[str, Any]],
    aladin: list[dict[str, Any]],
) -> dict[str, Any]:
    fetched_at = f"{date_kst}T07:00:00+09:00"
    return {
        "date_kst": date_kst,
        "fetched_at": fetched_at,
        "status": {
            "yes24": {"ok": True, "count": len(yes24), "error": None, "fetched_at": fetched_at},
            "kyobo": {"ok": True, "count": len(kyobo), "error": None, "fetched_at": fetched_at},
            "aladin": {"ok": True, "count": len(aladin), "error": None, "fetched_at": fetched_at},
        },
        "stores": {
            "yes24": yes24,
            "kyobo": kyobo,
            "aladin": aladin,
        },
    }


def _book_entry(
    store: str,
    rank: int,
    title: str,
    *,
    subtitle: str = "",
    author: str = "저자A",
    publisher: str = "길벗",
    pub_date: str = "2026-10",
    sales_index: int | None = None,
    sales_point: int | None = None,
    rating: float | None = None,
    review_count: int | None = None,
    product_id: str = "1001",
    isbn: str | None = None,
) -> dict[str, Any]:
    url_map = {
        "yes24": f"https://www.yes24.com/product/goods/{product_id}",
        "kyobo": f"https://product.kyobobook.co.kr/detail/{product_id}",
        "aladin": f"https://www.aladin.co.kr/shop/wproduct.aspx?ItemId={product_id}",
    }
    row: dict[str, Any] = {
        "store": store,
        "rank": rank,
        "title": title,
        "subtitle": subtitle,
        "author": author,
        "publisher": publisher,
        "pub_date": pub_date,
        "product_id": product_id,
        "url": url_map[store],
        "isbn": isbn,
    }
    if store == "yes24":
        row["sales_index"] = sales_index
    elif store == "kyobo":
        row["rating"] = rating
        row["review_count"] = review_count
    elif store == "aladin":
        row["sales_point"] = sales_point
        row["rating"] = rating
    return row


def _make_week_crawl(week_start: str, week_end: str, **stores: list[dict[str, Any]]) -> dict[str, Any]:
    crawl = _make_crawl(week_end, yes24=stores.get("yes24", []), kyobo=stores.get("kyobo", []), aladin=stores.get("aladin", []))
    del crawl["date_kst"]
    return {**crawl, "week_start": week_start, "week_end": week_end}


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

    def test_store_weights_make_aladin_rank_count_less(self) -> None:
        kyobo_only = compute_composite_score(None, 1, None)
        yes24_only = compute_composite_score(1, None, None)
        aladin_only = compute_composite_score(None, None, 1)
        self.assertEqual(kyobo_only, yes24_only)
        self.assertAlmostEqual(aladin_only / kyobo_only, STORE_WEIGHTS["aladin"], delta=0.01)
        # Kyobo #1 + YES24 #1 beats Kyobo #1 + Aladin #1.
        self.assertGreater(compute_composite_score(1, 1, None), compute_composite_score(None, 1, 1))
        self.assertIn("AI/LLM", classify_topics("모두를 위한 챗GPT 활용법"))
        self.assertEqual(MAX_HISTORY_DAYS, 365)

    def test_multi_week_and_multi_month_period_rollups(self) -> None:
        """Synthetic snapshots spanning 3 ISO weeks (W48, W49, W50) and 2 months (2026-11, 2026-12)."""
        watchlist = {
            "publishers": ["사회평론아카데미"],
            "titles": [],
            "isbns": [],
        }

        # Book A (Agent/AI, Gilbut) — steady leader in W48/Nov, drops slightly in W50/Dec
        # Book B (Edutech/AI, Sapyoung) — rises sharply from W48 -> W49 -> W50 (overtakes Book A in W50)
        # Book C (Excel/OA, Hanbit) — enters only starting in W49 (new in W49 & Dec)
        # Book D (Python/Dev, Easys) — enters only in W50 (new in W50)
        snapshots = [
            # Week 48 (2026-11-23 ~ 2026-11-29), Month 2026-11
            _make_crawl(
                "2026-11-24",
                yes24=[
                    _book_entry("yes24", 1, "클로드 코드 마스터", subtitle="에이전트 가이드", publisher="길벗", sales_index=50000, product_id="Y1"),
                    _book_entry("yes24", 20, "바쁜 교사를 위한 AI 수업", publisher="사회평론아카데미", sales_index=10000, product_id="Y2"),
                ],
                kyobo=[
                    _book_entry("kyobo", 1, "클로드 코드 마스터", publisher="길벗", rating=9.6, review_count=50, product_id="K1", isbn="9791100001001"),
                    _book_entry("kyobo", 25, "바쁜 교사를 위한 AI 수업", publisher="사회평론아카데미", rating=9.8, review_count=10, product_id="K2", isbn="9791100001002"),
                ],
                aladin=[
                    _book_entry("aladin", 2, "클로드 코드 마스터", publisher="길벗", sales_point=12000, product_id="A1"),
                ],
            ),
            _make_crawl(
                "2026-11-26",
                yes24=[
                    _book_entry("yes24", 1, "클로드 코드 마스터", subtitle="에이전트 가이드", publisher="길벗", sales_index=54000, product_id="Y1"),
                    _book_entry("yes24", 18, "바쁜 교사를 위한 AI 수업", publisher="사회평론아카데미", sales_index=12000, product_id="Y2"),
                ],
                kyobo=[
                    _book_entry("kyobo", 2, "클로드 코드 마스터", publisher="길벗", rating=9.6, review_count=55, product_id="K1", isbn="9791100001001"),
                    _book_entry("kyobo", 22, "바쁜 교사를 위한 AI 수업", publisher="사회평론아카데미", rating=9.8, review_count=12, product_id="K2", isbn="9791100001002"),
                ],
                aladin=[
                    _book_entry("aladin", 2, "클로드 코드 마스터", publisher="길벗", sales_point=13000, product_id="A1"),
                ],
            ),
            # Week 49 (2026-11-30 ~ 2026-12-06): spans Nov 30 and Dec 1-2!
            _make_crawl(
                "2026-11-30",
                yes24=[
                    _book_entry("yes24", 2, "클로드 코드 마스터", subtitle="에이전트 가이드", publisher="길벗", sales_index=60000, product_id="Y1"),
                    _book_entry("yes24", 8, "바쁜 교사를 위한 AI 수업", publisher="사회평론아카데미", sales_index=24000, product_id="Y2"),
                    _book_entry("yes24", 12, "엑셀 업무 자동화 바이블", publisher="한빛미디어", sales_index=18000, product_id="Y3"),
                ],
                kyobo=[
                    _book_entry("kyobo", 3, "클로드 코드 마스터", publisher="길벗", rating=9.6, review_count=60, product_id="K1", isbn="9791100001001"),
                    _book_entry("kyobo", 6, "바쁜 교사를 위한 AI 수업", publisher="사회평론아카데미", rating=9.9, review_count=20, product_id="K2", isbn="9791100001002"),
                    _book_entry("kyobo", 15, "엑셀 업무 자동화 바이블", publisher="한빛미디어", rating=9.4, review_count=8, product_id="K3", isbn="9791100001003"),
                ],
                aladin=[
                    _book_entry("aladin", 4, "클로드 코드 마스터", publisher="길벗", sales_point=14000, product_id="A1"),
                    _book_entry("aladin", 7, "바쁜 교사를 위한 AI 수업", publisher="사회평론아카데미", sales_point=11000, product_id="A2"),
                ],
            ),
            _make_crawl(
                "2026-12-01",
                yes24=[
                    _book_entry("yes24", 3, "클로드 코드 마스터", subtitle="에이전트 가이드", publisher="길벗", sales_index=61000, product_id="Y1"),
                    _book_entry("yes24", 5, "바쁜 교사를 위한 AI 수업", publisher="사회평론아카데미", sales_index=30000, product_id="Y2"),
                    _book_entry("yes24", 10, "엑셀 업무 자동화 바이블", publisher="한빛미디어", sales_index=21000, product_id="Y3"),
                ],
                kyobo=[
                    _book_entry("kyobo", 4, "클로드 코드 마스터", publisher="길벗", rating=9.6, review_count=62, product_id="K1", isbn="9791100001001"),
                    _book_entry("kyobo", 4, "바쁜 교사를 위한 AI 수업", publisher="사회평론아카데미", rating=9.9, review_count=24, product_id="K2", isbn="9791100001002"),
                ],
                aladin=[
                    _book_entry("aladin", 5, "클로드 코드 마스터", publisher="길벗", sales_point=14500, product_id="A1"),
                    _book_entry("aladin", 5, "바쁜 교사를 위한 AI 수업", publisher="사회평론아카데미", sales_point=12500, product_id="A2"),
                ],
            ),
            # Week 50 (2026-12-07 ~ 2026-12-13), Month 2026-12
            _make_crawl(
                "2026-12-07",
                yes24=[
                    _book_entry("yes24", 1, "바쁜 교사를 위한 AI 수업", publisher="사회평론아카데미", sales_index=48000, product_id="Y2"),
                    _book_entry("yes24", 6, "클로드 코드 마스터", subtitle="에이전트 가이드", publisher="길벗", sales_index=55000, product_id="Y1"),
                    _book_entry("yes24", 9, "파이썬 데이터 분석 실전", publisher="이지스퍼블리싱", sales_index=22000, product_id="Y4"),
                ],
                kyobo=[
                    _book_entry("kyobo", 1, "바쁜 교사를 위한 AI 수업", publisher="사회평론아카데미", rating=9.9, review_count=35, product_id="K2", isbn="9791100001002"),
                    _book_entry("kyobo", 8, "클로드 코드 마스터", publisher="길벗", rating=9.6, review_count=65, product_id="K1", isbn="9791100001001"),
                    _book_entry("kyobo", 11, "파이썬 데이터 분석 실전", publisher="이지스퍼블리싱", rating=9.5, review_count=14, product_id="K4", isbn="9791100001004"),
                ],
                aladin=[
                    _book_entry("aladin", 1, "바쁜 교사를 위한 AI 수업", publisher="사회평론아카데미", sales_point=20000, product_id="A2"),
                    _book_entry("aladin", 9, "클로드 코드 마스터", publisher="길벗", sales_point=13500, product_id="A1"),
                ],
            ),
            _make_crawl(
                "2026-12-08",
                yes24=[
                    _book_entry("yes24", 1, "바쁜 교사를 위한 AI 수업", publisher="사회평론아카데미", sales_index=52000, product_id="Y2"),
                    _book_entry("yes24", 7, "클로드 코드 마스터", subtitle="에이전트 가이드", publisher="길벗", sales_index=53000, product_id="Y1"),
                    _book_entry("yes24", 8, "파이썬 데이터 분석 실전", publisher="이지스퍼블리싱", sales_index=25000, product_id="Y4"),
                ],
                kyobo=[
                    _book_entry("kyobo", 1, "바쁜 교사를 위한 AI 수업", publisher="사회평론아카데미", rating=9.9, review_count=38, product_id="K2", isbn="9791100001002"),
                    _book_entry("kyobo", 9, "클로드 코드 마스터", publisher="길벗", rating=9.6, review_count=66, product_id="K1", isbn="9791100001001"),
                ],
                aladin=[
                    _book_entry("aladin", 1, "바쁜 교사를 위한 AI 수업", publisher="사회평론아카데미", sales_point=22000, product_id="A2"),
                    _book_entry("aladin", 10, "클로드 코드 마스터", publisher="길벗", sales_point=13000, product_id="A1"),
                ],
            ),
        ]

        hist = None
        latest = None
        for snap in snapshots:
            latest, hist = build_datasets(snap, history=hist, watchlist=watchlist)

        assert latest is not None and hist is not None
        self.assertEqual(latest["schema_version"], 2)
        self.assertEqual(hist["version"], 2)
        self.assertEqual(len(hist["days"]), 6)

        periods = latest["periods"]
        # Daily checks
        self.assertEqual(
            periods["daily"]["order"],
            ["2026-11-24", "2026-11-26", "2026-11-30", "2026-12-01", "2026-12-07", "2026-12-08"],
        )
        self.assertEqual(periods["daily"]["latest"], "2026-12-08")

        # Weekly checks (W48, W49, W50)
        self.assertEqual(periods["weekly"]["order"], ["2026-W48", "2026-W49", "2026-W50"])
        w48 = periods["weekly"]["items"]["2026-W48"]
        w49 = periods["weekly"]["items"]["2026-W49"]
        w50 = periods["weekly"]["items"]["2026-W50"]

        self.assertEqual(w48["days_count"], 2)
        self.assertEqual(w49["days_count"], 2)
        self.assertEqual(w50["days_count"], 2)
        self.assertEqual(w49["label"], "2026-W49 (11/30~12/06)")
        self.assertFalse(w48["has_prev"])
        self.assertTrue(w49["has_prev"])
        self.assertEqual(w49["prev_period"], "2026-W48")
        self.assertTrue(w50["has_prev"])
        self.assertEqual(w50["prev_period"], "2026-W49")

        # In W48, Claude Code Master is #1, Teacher AI is #2
        self.assertEqual(w48["rankings"][0]["title"], "클로드 코드 마스터")
        self.assertEqual(w48["rankings"][1]["title"], "바쁜 교사를 위한 AI 수업")

        # In W49, Excel book is a new entry vs W48
        w49_new_titles = [b["title"] for b in w49["new_entries"]]
        self.assertIn("엑셀 업무 자동화 바이블", w49_new_titles)

        # In W50, Teacher AI overtakes Claude Code Master to become #1, Python book is NEW
        w50_top = w50["rankings"][0]
        self.assertEqual(w50_top["title"], "바쁜 교사를 위한 AI 수업")
        self.assertEqual(w50_top["rank"], 1)
        self.assertEqual(w50_top["days_in_period"], 2)
        self.assertEqual(w50_top["avg_rank"], 1.0)
        self.assertEqual(w50_top["best_rank"], 1)
        self.assertEqual(w50_top["yes24_sales"], 52000)
        self.assertEqual(w50_top["yes24_sales_delta"], 52000 - 30000)  # vs W49 latest
        self.assertEqual(w50_top["aladin_delta"], 5 - 1)  # W49 aladin_rank=5 -> W50 aladin_rank=1 => +4
        self.assertIn("links", w50_top)
        self.assertTrue(w50_top["links"]["yes24"].startswith("https://www.yes24.com/"))

        # Check all required ranking keys exist
        required_ranking_keys = {
            "rank",
            "prev_rank",
            "delta_rank",
            "is_new",
            "days_in_period",
            "avg_rank",
            "best_rank",
            "yes24_rank",
            "yes24_sales",
            "yes24_sales_delta",
            "kyobo_rank",
            "aladin_rank",
            "aladin_sales_point",
            "aladin_delta",
            "score",
            "topics",
            "title",
            "author",
            "publisher",
            "pub_date",
            "links",
        }
        for r in w50["rankings"]:
            self.assertTrue(required_ranking_keys.issubset(r.keys()), f"Missing keys: {required_ranking_keys - set(r.keys())}")

        # Python book is NEW in W50 and has start->end sales delta (25000 - 22000 = 3000)
        w50_python = next(b for b in w50["rankings"] if "파이썬" in b["title"])
        self.assertTrue(w50_python["is_new"])
        self.assertEqual(w50_python["yes24_sales_delta"], 3000)
        self.assertIn("파이썬 데이터 분석 실전", [b["title"] for b in w50["new_entries"]])

        # Rising list in W50 includes Teacher AI
        self.assertIn("바쁜 교사를 위한 AI 수업", [b["title"] for b in w50["rising"]])

        # 판매지수 급상승 / 순위 급상승 split lists
        rs = w50["rising_sales"]
        rr = w50["rising_rank"]
        self.assertIn("바쁜 교사를 위한 AI 수업", [b["title"] for b in rs])
        self.assertIn("바쁜 교사를 위한 AI 수업", [b["title"] for b in rr])
        for b in rs:
            self.assertFalse(b["is_new"])
            self.assertGreater(b["yes24_sales_delta"], 0)
        self.assertEqual(
            [b["yes24_sales_delta"] for b in rs],
            sorted((b["yes24_sales_delta"] for b in rs), reverse=True),
        )
        for b in rr:
            self.assertFalse(b["is_new"])
            self.assertGreater(b["delta_rank"], 0)
        self.assertEqual(
            [b["delta_rank"] for b in rr],
            sorted((b["delta_rank"] for b in rr), reverse=True),
        )
        teacher_rs = next(b for b in rs if "교사" in b["title"])
        self.assertEqual(teacher_rs["yes24_sales_delta_pct"], round(22000 / 30000 * 100, 1))
        # First period has no prev -> empty split lists
        first_week = periods["weekly"]["items"][periods["weekly"]["order"][0]]
        self.assertFalse(first_week["has_prev"])
        self.assertEqual(first_week["rising_sales"], [])
        self.assertEqual(first_week["rising_rank"], [])

        # Monthly checks (2026-11 has 3 days: 11/24, 11/26, 11/30; 2026-12 has 3 days: 12/01, 12/07, 12/08)
        self.assertEqual(periods["monthly"]["order"], ["2026-11", "2026-12"])
        nov = periods["monthly"]["items"]["2026-11"]
        dec = periods["monthly"]["items"]["2026-12"]
        self.assertEqual(nov["days_count"], 3)
        self.assertEqual(dec["days_count"], 3)
        self.assertFalse(nov["has_prev"])
        self.assertTrue(dec["has_prev"])
        self.assertEqual(dec["prev_period"], "2026-11")

        # In Nov, Claude Code Master #1 (3 days), Teacher AI #2 (3 days), Excel #3 (1 day on 11/30)
        nov_excel = next(b for b in nov["rankings"] if "엑셀" in b["title"])
        self.assertEqual(nov_excel["days_in_period"], 1)

        # In Dec, Teacher AI becomes #1 (prev_rank=2 -> delta_rank=+1), Python is NEW vs Nov
        dec_teacher = next(b for b in dec["rankings"] if "교사" in b["title"])
        self.assertEqual(dec_teacher["rank"], 1)
        self.assertEqual(dec_teacher["prev_rank"], 2)
        self.assertEqual(dec_teacher["delta_rank"], 1)
        self.assertEqual(dec_teacher["days_in_period"], 3)

        dec_new_titles = [b["title"] for b in dec["new_entries"]]
        self.assertEqual(dec_new_titles, ["파이썬 데이터 분석 실전"])

        # Topic stats & Publisher stats checks
        self.assertTrue(len(dec["topic_stats"]) >= 3)
        topic_share_sum = sum(t["book_share_pct"] for t in dec["topic_stats"])
        score_share_sum = sum(t["score_share_pct"] for t in dec["topic_stats"])
        self.assertAlmostEqual(topic_share_sum, 100.0, delta=0.5)
        self.assertAlmostEqual(score_share_sum, 100.0, delta=0.5)
        for ts in dec["topic_stats"]:
            for k in ("topic", "book_count", "book_share_pct", "total_score", "score_share_pct", "top_book", "top_publisher", "max_yes24_sales"):
                self.assertIn(k, ts)

        self.assertTrue(len(dec["publisher_stats"]) >= 3)
        pub_share_sum = sum(p["book_share_pct"] for p in dec["publisher_stats"])
        self.assertAlmostEqual(pub_share_sum, 100.0, delta=0.5)
        top_pub = dec["publisher_stats"][0]
        self.assertEqual(top_pub["publisher"], "사회평론아카데미")
        self.assertEqual(top_pub["top_book"], "바쁜 교사를 위한 AI 수업")

        # Series checks
        series = latest["series"]
        self.assertEqual(len(series["daily"]), 6)
        self.assertEqual(len(series["weekly"]), 3)
        self.assertEqual(len(series["monthly"]), 2)
        for gran in ("daily", "weekly", "monthly"):
            for pt in series[gran]:
                for k in ("period", "label", "days_count", "total_books", "overlap3_count", "avg_yes24_sales", "top_topic", "top_topic_share"):
                    self.assertIn(k, pt)

        # Extra trends exist for books not in latest day (Excel book dropped out in W50)
        excel_id = nov_excel["id"]
        self.assertIn(excel_id, latest["book_trends"])
        self.assertEqual(len(latest["book_trends"][excel_id]), 2)  # 11/30 and 12/01

    def test_tie_break_by_days_and_sales_and_long_term_archival(self) -> None:
        """Verify tie-break rules and archival of weekly/monthly rollups beyond retention limit."""
        # Build 6 days spanning 2 months & 3 weeks, with max_history_days=3 to trigger archival!
        dates = ["2026-11-24", "2026-11-25", "2026-11-30", "2026-12-01", "2026-12-07", "2026-12-08"]
        hist = None
        latest = None
        for idx, d_str in enumerate(dates):
            yes24 = [
                _book_entry("yes24", 1, "책 알파 AI", publisher="출판사A", sales_index=30000 + idx * 1000, product_id="YA"),
            ]
            # Book Beta enters only on 2026-12-08 with identical rank=1 on Kyobo (wait: let's test exact tie on score)
            if d_str == "2026-12-08":
                yes24.append(
                    _book_entry("yes24", 1, "책 베타 AI", publisher="출판사B", sales_index=90000, product_id="YB")
                )
            snap = _make_crawl(
                d_str,
                yes24=yes24,
                kyobo=[],
                aladin=[],
            )
            latest, hist = build_datasets(snap, history=hist, max_history_days=3)

        assert latest is not None and hist is not None
        # Daily snapshots retained should be capped at max_history_days=3
        self.assertEqual(len(hist["days"]), 3)
        self.assertEqual([d["date"] for d in hist["days"]], ["2026-12-01", "2026-12-07", "2026-12-08"])

        # Archived rollups preserve W48 and 2026-11 beyond daily retention!
        self.assertIn("2026-W48", hist["archived_rollups"]["weekly"])
        self.assertIn("2026-11", hist["archived_rollups"]["monthly"])
        self.assertEqual(hist["archived_rollups"]["monthly"]["2026-11"]["series_point"]["days_count"], 3)

        # Monthly series still includes BOTH 2026-11 (archived) and 2026-12 (live)!
        monthly_periods = [p["period"] for p in latest["series"]["monthly"]]
        self.assertEqual(monthly_periods, ["2026-11", "2026-12"])

        # Weekly W50: both books are rank 1 on YES24 only, but Book Beta is absent on one of
        # the 2 days, so its period score is halved -> Book Alpha must rank #1!
        w50 = latest["periods"]["weekly"]["items"]["2026-W50"]
        self.assertEqual(w50["rankings"][0]["title"], "책 알파 AI")
        self.assertEqual(w50["rankings"][0]["days_in_period"], 2)
        self.assertEqual(w50["rankings"][1]["title"], "책 베타 AI")
        self.assertEqual(w50["rankings"][1]["days_in_period"], 1)

        # On daily 2026-12-08, both have identical score AND days_in_period=1,
        # so tie-break by max YES24 sales puts Book Beta (90000) ahead of Book Alpha (35000)!
        d_last = latest["periods"]["daily"]["items"]["2026-12-08"]
        self.assertEqual(d_last["rankings"][0]["title"], "책 베타 AI")
        self.assertEqual(d_last["rankings"][1]["title"], "책 알파 AI")

    def test_period_score_counts_absent_days_as_zero(self) -> None:
        """A book that charted every day beats one that peaked on a single day."""
        dates = ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10"]
        hist = None
        latest = None
        for d_str in dates:
            # YES24 + Aladin only: Kyobo ranks are re-ranked, which would blur this check.
            yes24 = [_book_entry("yes24", 20, "꾸준한 책", publisher="출판사A", product_id="S1")]
            aladin = [_book_entry("aladin", 20, "꾸준한 책", publisher="출판사A", product_id="S1")]
            if d_str == "2026-12-08":
                yes24.insert(0, _book_entry("yes24", 1, "하루 반짝 책", publisher="출판사B", product_id="F1"))
                aladin.insert(0, _book_entry("aladin", 1, "하루 반짝 책", publisher="출판사B", product_id="F1"))
            latest, hist = build_datasets(_make_crawl(d_str, yes24=yes24, kyobo=[], aladin=aladin), history=hist)

        assert latest is not None
        daily_score = compute_composite_score(20, None, 20)
        flash_daily = compute_composite_score(1, None, 1)
        self.assertGreater(flash_daily, daily_score)  # the flash book wins its single day

        week = latest["periods"]["weekly"]["items"]["2026-W50"]
        self.assertEqual(week["days_count"], 4)
        by_title = {b["title"]: b for b in week["rankings"]}
        self.assertEqual(week["rankings"][0]["title"], "꾸준한 책")
        self.assertAlmostEqual(by_title["꾸준한 책"]["score"], daily_score, delta=0.1)
        self.assertAlmostEqual(by_title["하루 반짝 책"]["score"], flash_daily / 4, delta=0.1)
        self.assertEqual(by_title["하루 반짝 책"]["days_in_period"], 1)

        # Daily periods are unchanged: a single day's score is the composite score itself.
        day = latest["periods"]["daily"]["items"]["2026-12-08"]
        self.assertEqual(day["rankings"][0]["title"], "하루 반짝 책")
        self.assertAlmostEqual(day["rankings"][0]["score"], flash_daily, delta=0.1)

    def test_weekly_view_comes_from_store_weekly_lists(self) -> None:
        """With weekly lists, a week is the stores' weekly ranking, not an average of days."""
        week = _make_week_crawl(
            "2026-11-23",
            "2026-11-29",
            yes24=[_book_entry("yes24", 1, "주간 1위 책", product_id="W1"), _book_entry("yes24", 2, "일간 1위 책", product_id="D1")],
            aladin=[_book_entry("aladin", 1, "주간 1위 책", product_id="W1")],
        )
        day = _make_crawl(
            "2026-12-02",
            yes24=[_book_entry("yes24", 1, "일간 1위 책", product_id="D1")],
            kyobo=[],
            aladin=[],
        )
        latest, hist = build_datasets(day, weekly_crawls=[week])

        weekly = latest["periods"]["weekly"]
        self.assertEqual(weekly["order"], ["2026-W48"])
        w48 = weekly["items"]["2026-W48"]
        self.assertEqual(w48["source"], "store_weekly")
        self.assertEqual((w48["range_start"], w48["range_end"]), ("2026-11-23", "2026-11-29"))
        self.assertEqual([b["title"] for b in w48["rankings"]], ["주간 1위 책", "일간 1위 책"])
        self.assertAlmostEqual(w48["rankings"][0]["score"], compute_composite_score(1, None, 1), delta=0.1)
        # The day of 12-02 (ISO W49) does not create a weekly period of its own.
        self.assertNotIn("2026-W49", weekly["items"])
        self.assertEqual(latest["periods"]["daily"]["order"], ["2026-12-02"])
        self.assertEqual([w["week"] for w in hist["weeks"]], ["2026-W48"])

        # Next day: no new weekly crawl; the stored week is kept and rebuilt from history.
        day2 = _make_crawl("2026-12-03", yes24=[_book_entry("yes24", 1, "일간 1위 책", product_id="D1")], kyobo=[], aladin=[])
        latest2, hist2 = build_datasets(day2, history=hist, weekly_crawls=[])
        self.assertEqual(latest2["periods"]["weekly"]["order"], ["2026-W48"])
        self.assertEqual(len(hist2["weeks"]), 1)

        # A re-crawl of the same week replaces it; a week where every store failed is ignored.
        week_again = _make_week_crawl("2026-11-23", "2026-11-29", yes24=[_book_entry("yes24", 1, "일간 1위 책", product_id="D1")])
        failed = _make_week_crawl("2026-11-30", "2026-12-06")
        for st in failed["status"].values():
            st["ok"] = False
        latest3, hist3 = build_datasets(day2, history=hist2, weekly_crawls=[week_again, failed])
        self.assertEqual([w["week"] for w in hist3["weeks"]], ["2026-W48"])
        self.assertEqual(latest3["periods"]["weekly"]["items"]["2026-W48"]["rankings"][0]["title"], "일간 1위 책")

    def test_monthly_view_comes_from_store_monthly_lists(self) -> None:
        month = _make_week_crawl("x", "2026-11-30", yes24=[_book_entry("yes24", 1, "월간 1위 책", product_id="M1")])
        del month["week_start"], month["week_end"]
        month.update(month_start="2026-11-01", month_end="2026-11-30")
        day = _make_crawl("2026-12-06", yes24=[_book_entry("yes24", 1, "일간 1위 책", product_id="D1")], kyobo=[], aladin=[])
        latest, hist = build_datasets(day, monthly_crawls=[month])
        monthly = latest["periods"]["monthly"]
        self.assertEqual(monthly["order"], ["2026-11"])  # the running month (12) is not shown
        m11 = monthly["items"]["2026-11"]
        self.assertEqual(m11["source"], "store_monthly")
        self.assertEqual((m11["range_start"], m11["range_end"]), ("2026-11-01", "2026-11-30"))
        self.assertEqual(m11["rankings"][0]["title"], "월간 1위 책")
        self.assertEqual([m["month"] for m in hist["months"]], ["2026-11"])
        latest2, _ = build_datasets(day, history=hist, monthly_crawls=[])
        self.assertEqual(latest2["periods"]["monthly"]["order"], ["2026-11"])

    def test_late_fetched_list_sales_are_dropped_and_period_trends_built(self) -> None:
        """A backfilled week shows today's sales index, so only ranks are kept from it."""
        def week(start: str, end: str, fetched: str, ys: int) -> dict[str, Any]:
            crawl = _make_week_crawl(start, end, yes24=[_book_entry("yes24", 2, "주간 책", product_id="W1", sales_index=ys)])
            crawl["fetched_at"] = f"{fetched}T07:00:00+09:00"
            return crawl

        old = week("2026-11-09", "2026-11-15", "2026-12-03", 5000)  # fetched 18 days late
        fresh = week("2026-11-23", "2026-11-29", "2026-12-01", 5200)  # fetched 2 days after
        day = _make_crawl("2026-12-02", yes24=[_book_entry("yes24", 1, "주간 책", product_id="W1", sales_index=5300)], kyobo=[], aladin=[])
        latest, hist = build_datasets(day, weekly_crawls=[old, fresh])

        by_week = {w["week"]: w for w in hist["weeks"]}
        old_rec = next(iter(by_week["2026-W46"]["books"].values()))
        self.assertIsNone(old_rec["ys"])
        self.assertEqual(old_rec["yr"], 2)  # the rank is kept
        self.assertFalse(by_week["2026-W46"]["sales"])
        self.assertEqual(next(iter(by_week["2026-W48"]["books"].values()))["ys"], 5200)

        trends = latest["period_trends"]["weekly"]
        self.assertEqual(trends["keys"], ["2026-W46", "2026-W48"])
        self.assertEqual(trends["fields"], ["i", "ur", "yr", "kr", "ka", "ar", "ys", "ap"])
        (rows,) = trends["books"].values()
        self.assertEqual([(r[0], r[2], r[6]) for r in rows], [(0, 2, None), (1, 2, 5200)])
        self.assertNotIn("monthly", latest["period_trends"])

    def test_history_from_weekly_lists_is_dropped_once(self) -> None:
        old = {
            "version": 2,
            "days": [{"date": "2026-12-02", "books": {}}],
            "book_meta": {"isbn:1": {"title": "책"}},
            "archived_rollups": {"weekly": {"2026-W48": {}}, "monthly": {}},
            "exam": {"days": [{"date": "2026-12-02", "books": {}}], "book_meta": {}},
        }
        reset = drop_pre_daily_list_history(old)
        self.assertEqual(reset["days"], [])
        self.assertEqual(reset["exam"]["days"], [])
        self.assertEqual(reset["archived_rollups"], {"weekly": {}, "monthly": {}})
        self.assertEqual(reset["book_meta"], old["book_meta"])

        _, hist = build_datasets(_make_crawl("2026-12-02", yes24=[_book_entry("yes24", 1, "책")], kyobo=[], aladin=[]), history=reset)
        self.assertEqual(len(hist["days"]), 1)
        self.assertIs(drop_pre_daily_list_history(hist), hist)  # new history is kept as is
        self.assertEqual(drop_pre_daily_list_history({}), {})

    def test_adjust_kyobo_ranks_skips_exam_books(self) -> None:
        adj = adjust_kyobo_ranks([("g1", 1, False), ("e1", 2, True), ("e2", 3, True), ("g2", 4, False), ("g3", 6, False)])
        self.assertEqual(adj, {"g1": 1, "e1": 2, "e2": 3, "g2": 2, "g3": 3})

    def test_it_category_moves_exam_books_out_and_reranks_kyobo(self) -> None:
        kyobo = [
            _book_entry("kyobo", 1, "2027 시나공 정보처리기사 필기", publisher="길벗", product_id="K1"),
            _book_entry("kyobo", 2, "2027 원큐패스 신규 자격 대비", publisher="다락원", product_id="K2"),
            _book_entry("kyobo", 3, "클로드 코드 입문", publisher="한빛미디어", product_id="K3"),
            _book_entry("kyobo", 4, "된다! 교사를 위한 에듀테크", publisher="이지스퍼블리싱", product_id="K4"),
        ]
        kyobo[1]["category_code"] = "33280105"  # Kyobo exam code + "2027 ..." title -> exam
        kyobo[3]["category_code"] = "33280105"  # Kyobo exam code but a general title -> stays
        yes24 = [_book_entry("yes24", 1, "클로드 코드 입문", publisher="한빛미디어", product_id="Y3")]
        latest, hist = build_datasets(_make_crawl("2026-12-07", yes24=yes24, kyobo=kyobo, aladin=[]))
        by_title = {r["title"]: r for r in latest["unified"]}

        self.assertEqual(set(by_title), {"클로드 코드 입문", "된다! 교사를 위한 에듀테크"})
        general = by_title["클로드 코드 입문"]
        self.assertEqual(general["kyobo_rank"], 3)  # real rank, shown next to the adjusted one
        self.assertEqual(general["kyobo_rank_adj"], 1)
        self.assertEqual(general["yes24_rank"], 1)  # other stores keep their rank
        self.assertEqual(general["composite_score"], compute_composite_score(1, 1, None))
        self.assertEqual(by_title["된다! 교사를 위한 에듀테크"]["kyobo_rank_adj"], 2)
        self.assertEqual(len(latest["raw"]["kyobo"]), 4)  # the raw tab still shows Kyobo's full list

        day = hist["days"][-1]
        self.assertEqual(day["sv"], SCORE_VERSION)
        self.assertEqual(sorted(rec["ka"] for rec in day["books"].values()), [1, 2])

    def test_exam_category_keeps_lists_as_crawled(self) -> None:
        kyobo = [
            _book_entry("kyobo", 1, "2027 시나공 정보처리기사 필기", publisher="길벗", product_id="K1"),
            _book_entry("kyobo", 2, "2027 이기적 컴퓨터활용능력 1급 필기", publisher="영진닷컴", product_id="K2"),
        ]
        yes24 = [_book_entry("yes24", 1, "2027 이기적 컴퓨터활용능력 1급 필기", publisher="영진닷컴", product_id="Y2")]
        latest, _ = build_datasets(
            _make_crawl("2026-12-07", yes24=yes24, kyobo=kyobo, aladin=[]), category="exam"
        )
        ranked = [(r["title"], r["kyobo_rank"], r["kyobo_rank_adj"]) for r in latest["unified"]]
        self.assertEqual(
            ranked,
            [("2027 이기적 컴퓨터활용능력 1급 필기", 2, 2), ("2027 시나공 정보처리기사 필기", 1, 1)],
        )
        # Kyobo files some general books under its exam category; they are dropped there.
        kyobo_mixed = [
            _book_entry("kyobo", 1, "된다! 교사를 위한 에듀테크", publisher="이지스퍼블리싱", product_id="K9"),
            *kyobo,
        ]
        for item in kyobo_mixed:
            item["category_code"] = "33280105"
        latest, _ = build_datasets(
            _make_crawl("2026-12-07", yes24=[], kyobo=[dict(b, rank=i + 1) for i, b in enumerate(kyobo_mixed)], aladin=[]),
            category="exam",
        )
        self.assertEqual(
            sorted((r["kyobo_rank"], r["title"]) for r in latest["unified"]),
            [(1, "2027 시나공 정보처리기사 필기"), (2, "2027 이기적 컴퓨터활용능력 1급 필기")],
        )
        with self.assertRaises(ValueError):
            build_datasets(_make_crawl("2026-12-07", yes24=[], kyobo=[], aladin=[]), category="nope")

    def test_old_history_days_are_rescored(self) -> None:
        kyobo = [
            _book_entry("kyobo", 1, "2027 시나공 정보처리기사 필기", publisher="길벗", product_id="K1"),
            _book_entry("kyobo", 2, "클로드 코드 입문", publisher="한빛미디어", product_id="K3"),
        ]
        _, hist = build_datasets(_make_crawl("2026-12-07", yes24=[], kyobo=kyobo, aladin=[]))
        # Simulate a day stored by an older version: exam book kept, raw-rank score, no "ka".
        old_day = hist["days"][0]
        general_id = next(iter(old_day["books"]))
        exam_id = "isbn:9790000000001"
        old_day["books"][exam_id] = {"tk": "exam", "ur": 1, "sc": 50.0, "kr": 1}
        hist["book_meta"][exam_id] = {"title": "2027 시나공 정보처리기사 필기", "tags": ["IT 일반"]}
        old_day["books"][general_id].update({"ur": 2, "sc": 0.0, "kr": 2})
        old_day["books"][general_id].pop("ka")
        old_day.pop("sv")

        latest, hist2 = build_datasets(_make_crawl("2026-12-08", yes24=[], kyobo=kyobo, aladin=[]), history=hist)
        rescored = hist2["days"][0]
        self.assertEqual(rescored["sv"], SCORE_VERSION)
        self.assertEqual(set(rescored["books"]), {general_id})  # exam book dropped from the IT history
        rec = rescored["books"][general_id]
        self.assertEqual((rec["ka"], rec["ur"]), (1, 1))
        self.assertEqual(rec["sc"], compute_composite_score(None, 1, None))
        # Day-over-day deltas compare against the rescored unified ranks, so nothing moved.
        self.assertEqual({r["delta_rank"] for r in latest["unified"]}, {0})

    def test_is_exam_book_rules(self) -> None:
        self.assertTrue(is_exam_book({"title": "2026 에듀윌 전산회계 2급"}, "yes24"))
        self.assertTrue(is_exam_book({"title": "2027 이기적 SQLD"}, "aladin"))
        self.assertFalse(is_exam_book({"title": "클로드 코드 입문"}, "kyobo"))
        coded = {"title": "2027 신규 자격 대비", "category_code": "3328"}
        self.assertTrue(is_exam_book(coded, "kyobo"))
        self.assertFalse(is_exam_book(coded, "yes24"))  # the code only means something at Kyobo

    def test_iso_week_label_format(self) -> None:
        self.assertEqual(get_iso_week_key("2026-12-02"), "2026-W49")
        label, start_s, end_s = get_iso_week_label("2026-W49")
        self.assertEqual(label, "2026-W49 (11/30~12/06)")
        self.assertEqual(start_s, "2026-11-30")
        self.assertEqual(end_s, "2026-12-06")

    def test_upgrade_from_v1_history(self) -> None:
        """Upgrading a v1 history (no book_meta / archived_rollups) works seamlessly."""
        v1_hist = {
            "version": 1,
            "updated_at": "2026-12-01T07:00:00+09:00",
            "days": [
                {
                    "date": "2026-12-01",
                    "fetched_at": "2026-12-01T07:00:00+09:00",
                    "status": {},
                    "books": {
                        "isbn:9791100001001": {
                            "tk": "클로드코드마스터|길벗",
                            "ur": 1,
                            "sc": 95.0,
                            "yr": 1,
                            "ys": 50000,
                            "kr": 2,
                            "ar": 3,
                            "ap": 12000,
                        }
                    },
                }
            ],
        }
        day2 = _make_crawl(
            "2026-12-02",
            yes24=[
                _book_entry("yes24", 1, "클로드 코드 마스터", publisher="길벗", sales_index=55000, product_id="Y1"),
            ],
            kyobo=[
                _book_entry("kyobo", 1, "클로드 코드 마스터", publisher="길벗", rating=9.6, review_count=60, product_id="K1", isbn="9791100001001"),
            ],
            aladin=[
                _book_entry("aladin", 2, "클로드 코드 마스터", publisher="길벗", sales_point=13000, product_id="A1"),
            ],
        )
        latest, hist = build_datasets(day2, history=v1_hist)
        self.assertEqual(hist["version"], 2)
        self.assertEqual(len(hist["days"]), 2)
        self.assertEqual(latest["periods"]["daily"]["order"], ["2026-12-01", "2026-12-02"])
        d1 = latest["periods"]["daily"]["items"]["2026-12-01"]
        self.assertEqual(d1["rankings"][0]["title"], "클로드 코드 마스터")
        w49 = latest["periods"]["weekly"]["items"]["2026-W49"]
        self.assertEqual(w49["days_count"], 2)
        self.assertEqual(w49["rankings"][0]["days_in_period"], 2)


if __name__ == "__main__":
    unittest.main()
