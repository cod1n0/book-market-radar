"""Dataset aggregation, 3-bookstore matching, delta calculation, tagging, and encryption."""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from crypto_utils import read_encrypted_json, write_encrypted_json

KST = timezone(timedelta(hours=9))
MAX_HISTORY_DAYS = 90
TOP_LIMIT = 200

TOPIC_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "에이전트/바이브코딩",
        re.compile(
            r"(에이전트|에이전틱|agent|바이브\s*코딩|vibe\s*coding|클로드\s*코드|claude\s*code|"
            r"커서|cursor|mcp|코파일럿|copilot|코덱스|codex|n8n|랭체인|langchain|langgraph|"
            r"오픈클로|openclaw|안티그래비티|하네스|스펙\s*주도|sdd|자동화\s*비서|ai\s*비서)",
            re.I,
        ),
    ),
    (
        "AI/LLM",
        re.compile(
            r"(챗\s*gpt|chatgpt|gpt-?\d*|클로드|claude|제미나이|gemini|노트북\s*lm|notebooklm|"
            r"퍼플렉시티|perplexity|생성형|llm|프롬프트|prompt|\brag\b|딥러닝|머신러닝|"
            r"파인튜닝|인공지능|\bai\b|미드저니|소라|sora)",
            re.I,
        ),
    ),
    (
        "에듀테크/교사",
        re.compile(
            r"(교사|선생님|수업|에듀테크|학교|학급|생기부|생활기록부|교육\s*현장|초등|중등|교실)",
            re.I,
        ),
    ),
    (
        "디자인/캔바",
        re.compile(
            r"(캔바|canva|피그마|figma|포토샵|photoshop|일러스트|프리미어|애프터\s*이펙트|"
            r"블렌더|blender|영상\s*편집|웹툰|디자인|ui/ux|ux/ui|브랜딩|캐드|cad|스케치업)",
            re.I,
        ),
    ),
    (
        "엑셀/OA",
        re.compile(
            r"(엑셀|excel|파워포인트|ppt|워드|한글\s*문서|노션|notion|구글\s*시트|구글\s*워크스페이스|"
            r"오피스|ms\s*오피스|보고서\s*작성|업무\s*자동화|문서\s*작성|oa|옵시디언|obsidian)",
            re.I,
        ),
    ),
    (
        "자격증/수험서",
        re.compile(
            r"(정보처리기사|정처기|빅데이터분석기사|컴퓨터활용능력|컴활|sqld|adsp|리눅스마스터|"
            r"네트워크관리사|정보보안기사|전기기사|자격증|필기|실기|기출|수험서|시나공|이기적|수제비|"
            r"시대에듀|기사\s*필기|기사\s*실기|산업기사|기능사|워드프로세서|itq|gtq)",
            re.I,
        ),
    ),
    (
        "데이터/통계",
        re.compile(
            r"(데이터\s*분석|데이터\s*과학|데이터\s*엔지니어|빅데이터|판다스|pandas|태블로|tableau|"
            r"power\s*bi|파워\s*bi|통계|시각화|sql\s*분석|데이터베이스|데이터\s*모델)",
            re.I,
        ),
    ),
    (
        "개발/프로그래밍",
        re.compile(
            r"(파이썬|python|자바스크립트|javascript|타입스크립트|typescript|자바|java\b|"
            r"리액트|react|next\.?js|스프링|spring|도커|docker|쿠버네티스|kubernetes|k8s|"
            r"리눅스|linux|\bsql\b|알고리즘|자료구조|코딩|프로그래밍|개발자|아키텍처|시스템\s*설계|"
            r"클린\s*코드|컴퓨터\s*구조|운영체제|네트워크|보안|해킹|rust|golang|c\+\+|c#|flutter|"
            r"swift|kotlin|git\b|aws|클라우드|백엔드|프론트엔드|웹\s*개발|앱\s*개발|임베디드|반도체)",
            re.I,
        ),
    ),
]


def normalize_publisher(pub: str | None) -> str:
    s = (pub or "").strip().lower()
    s = re.sub(r"\(주\)|주식회사|도서출판|출판사$", "", s)
    s = re.sub(r"[^0-9a-z가-힣]", "", s)
    return s


def normalize_title(title: str | None) -> str:
    s = (title or "").strip().lower()
    # Remove bracketed edition/promo tags like [개정판], (전면개정판), (양장)
    s = re.sub(r"\[[^\]]*\]", " ", s)
    s = re.sub(r"\((?:[^)]*(?:판|개정|증보|양장|스프링|리커버|특별|세트|합본|부록)[^)]*)\)", " ", s)
    # Strip subtitle after ' - ' or ' : ' only when keeping meaningful base title
    base = re.split(r"\s+[-–—:]\s+", s, maxsplit=1)[0]
    if len(re.sub(r"[^0-9a-z가-힣]", "", base)) >= 4:
        s = base
    s = re.sub(r"[^0-9a-z가-힣]", "", s)
    return s


def extract_first_author_token(author: str | None) -> str:
    s = (author or "").strip().lower()
    if not s:
        return ""
    s = re.split(r"[,/|·]| 외|\(", s, maxsplit=1)[0]
    s = re.sub(r"\s*(지은이|저|옮긴이|역|편저|감수|글|그림)\s*", "", s)
    return re.sub(r"[^0-9a-z가-힣]", "", s)


def classify_topics(title: str, subtitle: str = "") -> list[str]:
    haystack = f"{title} {subtitle}".strip()
    tags = [name for name, pattern in TOPIC_RULES if pattern.search(haystack)]
    return tags if tags else ["IT 일반"]


def _rank_points(rank: int | None, max_rank: int = TOP_LIMIT) -> float:
    if not rank or rank <= 0 or rank > max_rank:
        return 0.0
    return 100.0 * (((max_rank + 1 - rank) / float(max_rank)) ** 1.35)


def compute_composite_score(
    yes24_rank: int | None,
    kyobo_rank: int | None,
    aladin_rank: int | None,
) -> float:
    """Transparent 0-100 composite score combining 3-store rank points + multi-store consensus bonus."""
    ranks = [r for r in (yes24_rank, kyobo_rank, aladin_rank) if r is not None]
    if not ranks:
        return 0.0
    pts = sum(_rank_points(r) for r in ranks)
    store_count = len(ranks)
    bonus = 22.0 if store_count == 3 else (10.0 if store_count == 2 else 0.0)
    return round(min(100.0, (pts + bonus) / 3.22), 1)


def load_watchlist(path: Path | str) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        return {"publishers": [], "titles": [], "isbns": []}
    return json.loads(p.read_text(encoding="utf-8"))


def match_watchlist(book: dict[str, Any], watchlist: dict[str, Any]) -> tuple[bool, str | None]:
    isbn = (book.get("isbn") or "").strip()
    if isbn and isbn in set(watchlist.get("isbns") or []):
        return True, "관심 ISBN"

    pub_raw = (book.get("publisher") or "").strip()
    pub_norm = normalize_publisher(pub_raw)
    for wp in watchlist.get("publishers") or []:
        wp_norm = normalize_publisher(wp)
        if wp_norm and (wp_norm == pub_norm or wp_norm in pub_norm):
            return True, f"자사·관심 출판사 ({wp})"

    full_title = f"{book.get('title', '')} {book.get('subtitle', '')}".lower()
    full_title_compact = re.sub(r"\s+", "", full_title)
    for item in watchlist.get("titles") or []:
        kw = (item.get("keyword") if isinstance(item, dict) else str(item)).strip()
        if not kw:
            continue
        kw_compact = re.sub(r"\s+", "", kw.lower())
        if kw.lower() in full_title or kw_compact in full_title_compact:
            label = item.get("label", "관심 도서") if isinstance(item, dict) else "관심 도서"
            return True, f"{label} ({kw})"

    return False, None


def _is_recent_release(pub_date: str, today_str: str, within_days: int = 60) -> bool:
    if not pub_date:
        return False
    try:
        today = datetime.strptime(today_str, "%Y-%m-%d").date()
        if len(pub_date) == 10:
            d = datetime.strptime(pub_date, "%Y-%m-%d").date()
        elif len(pub_date) == 7:
            d = datetime.strptime(pub_date + "-01", "%Y-%m-%d").date()
        else:
            return False
        delta = (today - d).days
        return -14 <= delta <= within_days
    except ValueError:
        return False


def merge_books(stores: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Match books across Kyobo, YES24, and Aladin (ISBN13 first, then normalized title+publisher)."""
    # Process Kyobo first because Kyobo reliably includes ISBN13
    order = ["kyobo", "yes24", "aladin"]
    merged: list[dict[str, Any]] = []
    by_isbn: dict[str, int] = {}
    by_title_pub: dict[tuple[str, str], int] = {}
    by_title_author: dict[tuple[str, str], int] = {}

    for store_name in order:
        for item in stores.get(store_name) or []:
            isbn = item.get("isbn")
            t_norm = normalize_title(item.get("title"))
            p_norm = normalize_publisher(item.get("publisher"))
            a_tok = extract_first_author_token(item.get("author"))

            match_idx: int | None = None
            if isbn and isbn in by_isbn:
                match_idx = by_isbn[isbn]
            elif t_norm and p_norm and (t_norm, p_norm) in by_title_pub:
                match_idx = by_title_pub[(t_norm, p_norm)]
            elif len(t_norm) >= 5 and a_tok and (t_norm, a_tok) in by_title_author:
                candidate = merged[by_title_author[(t_norm, a_tok)]]
                # Do not collide two different books from the same store
                if store_name not in candidate["stores"]:
                    match_idx = by_title_author[(t_norm, a_tok)]

            if match_idx is None:
                entry = {
                    "isbn": isbn,
                    "title": item.get("title", ""),
                    "subtitle": item.get("subtitle", ""),
                    "author": item.get("author", ""),
                    "publisher": item.get("publisher", ""),
                    "pub_date": item.get("pub_date", ""),
                    "title_key": f"{t_norm}|{p_norm}",
                    "stores": {store_name: item},
                }
                match_idx = len(merged)
                merged.append(entry)
            else:
                entry = merged[match_idx]
                if store_name not in entry["stores"]:
                    entry["stores"][store_name] = item
                if not entry["isbn"] and isbn:
                    entry["isbn"] = isbn
                if not entry["subtitle"] and item.get("subtitle"):
                    entry["subtitle"] = item["subtitle"]
                # Prefer fuller YYYY-MM-DD pub_date (Kyobo provides exact date)
                if len(item.get("pub_date", "")) > len(entry.get("pub_date", "")):
                    entry["pub_date"] = item["pub_date"]
                if not entry["author"] and item.get("author"):
                    entry["author"] = item["author"]
                if not entry["publisher"] and item.get("publisher"):
                    entry["publisher"] = item["publisher"]

            if isbn:
                by_isbn[isbn] = match_idx
            if t_norm and p_norm:
                by_title_pub[(t_norm, p_norm)] = match_idx
            if len(t_norm) >= 5 and a_tok:
                by_title_author[(t_norm, a_tok)] = match_idx

    return merged


def _build_stable_id(entry: dict[str, Any]) -> str:
    if entry.get("isbn"):
        return f"isbn:{entry['isbn']}"
    if entry.get("title_key") and entry["title_key"] != "|":
        return f"tk:{entry['title_key']}"
    for st in ("yes24", "kyobo", "aladin"):
        if st in entry["stores"] and entry["stores"][st].get("product_id"):
            return f"{st}:{entry['stores'][st]['product_id']}"
    return f"t:{normalize_title(entry.get('title'))}"


def build_datasets(
    crawl_result: dict[str, Any],
    *,
    history: dict[str, Any] | None = None,
    watchlist: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build (latest_dashboard_payload, updated_history_payload) from crawl output."""
    today = crawl_result["date_kst"]
    fetched_at = crawl_result["fetched_at"]
    store_status = crawl_result["status"]
    stores_raw = crawl_result["stores"]
    watchlist = watchlist or {"publishers": [], "titles": [], "isbns": []}

    hist_days: list[dict[str, Any]] = list((history or {}).get("days") or [])
    # Previous snapshot strictly before today
    prev_days = [d for d in hist_days if d.get("date", "") < today]
    prev_days.sort(key=lambda d: d["date"])
    prev_snapshot = prev_days[-1] if prev_days else None
    has_prev_day = prev_snapshot is not None
    prev_date = prev_snapshot["date"] if prev_snapshot else None

    # Build lookup index for previous day (by id and by title_key)
    prev_by_id: dict[str, dict[str, Any]] = {}
    prev_by_tk: dict[str, dict[str, Any]] = {}
    if prev_snapshot:
        for bid, rec in (prev_snapshot.get("books") or {}).items():
            prev_by_id[bid] = rec
            tk = rec.get("tk")
            if tk:
                prev_by_tk[tk] = rec

    merged = merge_books(stores_raw)

    # First pass: compute composite score & rank
    rows: list[dict[str, Any]] = []
    for entry in merged:
        st_map = entry["stores"]
        y = st_map.get("yes24")
        k = st_map.get("kyobo")
        a = st_map.get("aladin")

        y_rank = y["rank"] if y else None
        k_rank = k["rank"] if k else None
        a_rank = a["rank"] if a else None
        y_sales = y.get("sales_index") if y else None
        a_sales = a.get("sales_point") if a else None

        score = compute_composite_score(y_rank, k_rank, a_rank)
        min_rank = min(r for r in (y_rank, k_rank, a_rank) if r is not None)
        bid = _build_stable_id(entry)
        tk = entry["title_key"]

        tags = classify_topics(entry["title"], entry.get("subtitle", ""))
        is_watched, watch_reason = match_watchlist(entry, watchlist)
        recent = _is_recent_release(entry.get("pub_date", ""), today)

        rows.append(
            {
                "id": bid,
                "tk": tk,
                "isbn": entry.get("isbn"),
                "title": entry["title"],
                "subtitle": entry.get("subtitle", ""),
                "author": entry.get("author", ""),
                "publisher": entry.get("publisher", ""),
                "pub_date": entry.get("pub_date", ""),
                "store_count": len(st_map),
                "composite_score": score,
                "_min_rank": min_rank,
                "yes24_rank": y_rank,
                "yes24_sales": y_sales,
                "yes24_url": y.get("url") if y else None,
                "kyobo_rank": k_rank,
                "kyobo_rating": k.get("rating") if k else None,
                "kyobo_reviews": k.get("review_count") if k else None,
                "kyobo_url": k.get("url") if k else None,
                "aladin_rank": a_rank,
                "aladin_sales_point": a_sales,
                "aladin_url": a.get("url") if a else None,
                "tags": tags,
                "is_watched": is_watched,
                "watch_reason": watch_reason,
                "is_recent_release": recent,
            }
        )

    rows.sort(key=lambda r: (-r["composite_score"], -r["store_count"], r["_min_rank"], r["title"]))

    # Assign unified ranks & compute deltas vs previous day
    today_hist_books: dict[str, dict[str, Any]] = {}
    for idx, row in enumerate(rows, start=1):
        row["unified_rank"] = idx
        row.pop("_min_rank", None)

        prev = prev_by_id.get(row["id"]) or (prev_by_tk.get(row["tk"]) if row["tk"] else None)
        if has_prev_day:
            if prev is None:
                row["is_new"] = True
                row["delta_rank"] = None
                row["yes24_delta"] = None
                row["yes24_sales_delta"] = None
                row["kyobo_delta"] = None
                row["aladin_delta"] = None
                row["aladin_sales_delta"] = None
            else:
                row["is_new"] = False
                row["delta_rank"] = (
                    (prev["ur"] - idx) if prev.get("ur") is not None else None
                )
                row["yes24_delta"] = (
                    (prev["yr"] - row["yes24_rank"])
                    if prev.get("yr") is not None and row["yes24_rank"] is not None
                    else None
                )
                row["yes24_sales_delta"] = (
                    (row["yes24_sales"] - prev["ys"])
                    if prev.get("ys") is not None and row["yes24_sales"] is not None
                    else None
                )
                row["kyobo_delta"] = (
                    (prev["kr"] - row["kyobo_rank"])
                    if prev.get("kr") is not None and row["kyobo_rank"] is not None
                    else None
                )
                row["aladin_delta"] = (
                    (prev["ar"] - row["aladin_rank"])
                    if prev.get("ar") is not None and row["aladin_rank"] is not None
                    else None
                )
                row["aladin_sales_delta"] = (
                    (row["aladin_sales_point"] - prev["ap"])
                    if prev.get("ap") is not None and row["aladin_sales_point"] is not None
                    else None
                )
        else:
            row["is_new"] = False
            row["delta_rank"] = None
            row["yes24_delta"] = None
            row["yes24_sales_delta"] = None
            row["kyobo_delta"] = None
            row["aladin_delta"] = None
            row["aladin_sales_delta"] = None

        today_hist_books[row["id"]] = {
            "tk": row["tk"],
            "ur": idx,
            "sc": row["composite_score"],
            "yr": row["yes24_rank"],
            "ys": row["yes24_sales"],
            "kr": row["kyobo_rank"],
            "ar": row["aladin_rank"],
            "ap": row["aladin_sales_point"],
        }

    # Update rolling 90-day history (replace same-day entry if re-run)
    updated_days = [d for d in hist_days if d.get("date") != today]
    updated_days.append(
        {
            "date": today,
            "fetched_at": fetched_at,
            "status": store_status,
            "books": today_hist_books,
        }
    )
    updated_days.sort(key=lambda d: d["date"])
    updated_days = updated_days[-MAX_HISTORY_DAYS:]
    updated_history = {
        "version": 1,
        "updated_at": fetched_at,
        "days": updated_days,
    }

    # Attach compact per-book daily trend arrays from rolling history
    # Pre-index history days by id and title_key for O(N) trend lookup
    day_lookups: list[tuple[str, dict[str, dict[str, Any]], dict[str, dict[str, Any]]]] = []
    for d in updated_days:
        by_id = d.get("books") or {}
        by_tk = {rec["tk"]: rec for rec in by_id.values() if rec.get("tk")}
        day_lookups.append((d["date"], by_id, by_tk))

    for row in rows:
        trend: list[dict[str, Any]] = []
        bid = row["id"]
        tk = row["tk"]
        for d_str, by_id, by_tk in day_lookups:
            rec = by_id.get(bid) or (by_tk.get(tk) if tk else None)
            if rec:
                trend.append(
                    {
                        "d": d_str,
                        "ur": rec.get("ur"),
                        "yr": rec.get("yr"),
                        "ys": rec.get("ys"),
                        "kr": rec.get("kr"),
                        "ar": rec.get("ar"),
                        "ap": rec.get("ap"),
                    }
                )
        row["trend"] = trend
        row.pop("tk", None)

    # Rising & New Entries lists
    rising_ids: list[str] = []
    new_entry_ids: list[str] = []
    if has_prev_day:
        rising_candidates = [
            r
            for r in rows
            if (r["delta_rank"] is not None and r["delta_rank"] > 0)
            or (r["yes24_sales_delta"] is not None and r["yes24_sales_delta"] > 0)
        ]
        rising_candidates.sort(
            key=lambda r: (
                -(r["delta_rank"] or 0),
                -(r["yes24_sales_delta"] or 0),
                r["unified_rank"],
            )
        )
        rising_ids = [r["id"] for r in rising_candidates[:50]]
        new_entry_ids = [r["id"] for r in rows if r["is_new"]][:50]

    # Publisher summary (top publishers by book count & average score)
    pub_counter = Counter(r["publisher"] for r in rows if r["publisher"])
    publishers_summary = [
        {"name": pub, "count": cnt}
        for pub, cnt in pub_counter.most_common(40)
    ]

    # Topic summary
    tag_counter = Counter(t for r in rows for t in r["tags"])
    topics_summary = [
        {"name": tag, "count": cnt}
        for tag, cnt in tag_counter.most_common()
    ]

    watched_books = [r for r in rows if r["is_watched"]]
    three_store_count = sum(1 for r in rows if r["store_count"] == 3)
    two_plus_count = sum(1 for r in rows if r["store_count"] >= 2)

    top_mover_summary = None
    if has_prev_day and rising_ids:
        top_r = next((r for r in rows if r["id"] == rising_ids[0]), None)
        if top_r:
            top_mover_summary = {
                "title": top_r["title"],
                "publisher": top_r["publisher"],
                "unified_rank": top_r["unified_rank"],
                "delta_rank": top_r["delta_rank"],
                "yes24_sales_delta": top_r["yes24_sales_delta"],
            }
    elif rows:
        top_r = rows[0]
        top_mover_summary = {
            "title": top_r["title"],
            "publisher": top_r["publisher"],
            "unified_rank": top_r["unified_rank"],
            "delta_rank": None,
            "yes24_sales_delta": None,
        }

    # Keep raw store lists compact for Tab 3
    raw_by_store: dict[str, list[dict[str, Any]]] = {}
    for store_name in ("yes24", "kyobo", "aladin"):
        raw_by_store[store_name] = [
            {
                "rank": b["rank"],
                "title": b["title"],
                "subtitle": b.get("subtitle", ""),
                "author": b.get("author", ""),
                "publisher": b.get("publisher", ""),
                "pub_date": b.get("pub_date", ""),
                "sales_index": b.get("sales_index"),
                "sales_point": b.get("sales_point"),
                "rating": b.get("rating"),
                "review_count": b.get("review_count"),
                "isbn": b.get("isbn"),
                "url": b.get("url"),
            }
            for b in (stores_raw.get(store_name) or [])
        ]

    latest_payload = {
        "schema_version": 1,
        "date_kst": today,
        "fetched_at": fetched_at,
        "has_prev_day": has_prev_day,
        "prev_date_kst": prev_date,
        "history_days_count": len(updated_days),
        "status": store_status,
        "kpi": {
            "total_unique_books": len(rows),
            "three_store_overlap": three_store_count,
            "two_plus_overlap": two_plus_count,
            "new_entries_count": len(new_entry_ids),
            "recent_releases_count": sum(1 for r in rows if r["is_recent_release"]),
            "watched_count": len(watched_books),
            "top_highlight": top_mover_summary,
        },
        "publishers": publishers_summary,
        "topics": topics_summary,
        "watchlist_config": watchlist,
        "rising_ids": rising_ids,
        "new_entry_ids": new_entry_ids,
        "unified": rows,
        "raw": raw_by_store,
    }

    return latest_payload, updated_history


def save_encrypted_outputs(
    latest_payload: dict[str, Any],
    history_payload: dict[str, Any],
    *,
    data_dir: Path | str,
    password: str,
) -> tuple[Path, Path]:
    out_dir = Path(data_dir)
    latest_path = out_dir / "latest.enc.json"
    history_path = out_dir / "history.enc.json"
    write_encrypted_json(latest_path, latest_payload, password)
    write_encrypted_json(history_path, history_payload, password)
    return latest_path, history_path


def load_existing_history(history_path: Path | str, password: str) -> dict[str, Any]:
    p = Path(history_path)
    if not p.exists():
        return {"version": 1, "days": []}
    return read_encrypted_json(p, password)
