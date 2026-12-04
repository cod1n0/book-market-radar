"""Dataset aggregation, 3-bookstore matching, delta calculation, period rollups, tagging, and encryption."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from crypto_utils import read_encrypted_json, write_encrypted_json

KST = timezone(timedelta(hours=9))
MAX_HISTORY_DAYS = 365
MAX_DAILY_PERIODS_IN_LATEST = 60
MAX_WEEKLY_PERIODS_IN_LATEST = 52
MAX_MONTHLY_PERIODS_IN_LATEST = 24
MAX_HISTORY_WEEKS = 104  # weekly-list snapshots kept in history
# History written before the switch to the stores' daily lists stored weekly/rolling lists
# as if they were days; such history is dropped once (see drop_pre_daily_list_history).
HISTORY_SOURCES = "daily-lists-v1"
WEEKLY_SOURCE = "store_weekly"  # period/series "source" for weeks built from weekly lists
MAX_HISTORY_MONTHS = 36  # monthly-list snapshots kept in history
MONTHLY_SOURCE = "store_monthly"  # period/series "source" for months built from monthly lists
# Store list pages show *today's* YES24 판매지수 / Aladin 세일즈포인트 even on a past week or
# month, so sales values are kept only when the list was fetched soon after the period ended.
SALES_FRESH_DAYS = {"week": 8, "month": 10}
PERIOD_TREND_FIELDS = ["i", "ur", "yr", "kr", "ka", "ar", "ys", "ap"]
HISTORICAL_PERIOD_RANKING_LIMIT = 200
ARCHIVED_ROLLUP_RANKING_LIMIT = 50
TOP_LIMIT = 300
# Bump when the daily score formula changes so stored history days get rescored.
SCORE_VERSION = 4
# Per-store weight on rank points. Stores differ in sales volume, so the same rank is not
# worth the same everywhere. Aladin is the smallest of the three (its sales points run
# 2-4x below YES24's sales index for the same book); the exact ratio cannot be read off
# the data because each store defines its index differently, so this is a chosen value.
STORE_WEIGHTS = {"yes24": 1.0, "kyobo": 1.0, "aladin": 0.7}
# Per-category overrides. The all-subject 종합 list weighs the three stores equally.
CATEGORY_STORE_WEIGHTS = {"overall": {"yes24": 1.0, "kyobo": 1.0, "aladin": 1.0}}


def store_weights(category: str = "it") -> dict[str, float]:
    return CATEGORY_STORE_WEIGHTS.get(category, STORE_WEIGHTS)
MULTI_STORE_BONUS = {3: 22.0, 2: 10.0}
EXAM_TOPIC = "자격증/수험서"
KYOBO_EXAM_CLST_PREFIX = "3328"  # Kyobo 컴퓨터/IT > 컴퓨터 수험서
CATEGORIES = ("it", "exam", "overall")
# "급상승 1위" highlight only considers books inside this unified rank, so a jump
# from 340위 to 292위 does not outrank real movers near the top of the chart.
HIGHLIGHT_MAX_RANK = 100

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
            r"활용능력|전산회계|전산세무|회계원리|cppg|\bpmp\b|aice|ai-pot|자격\s*검정|"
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
    weights: dict[str, float] | None = None,
) -> float:
    """0-100 score: weighted per-store rank points + multi-store consensus bonus.

    Scaled so rank 1 at all three stores is 100 (with equal weights this is the original
    ``(points + bonus) / 3.22``).
    """
    ranks = {"yes24": yes24_rank, "kyobo": kyobo_rank, "aladin": aladin_rank}
    present = {store: r for store, r in ranks.items() if r is not None}
    if not present:
        return 0.0
    weights = weights or STORE_WEIGHTS
    pts = sum(weights[store] * _rank_points(r) for store, r in present.items())
    bonus = MULTI_STORE_BONUS.get(len(present), 0.0)
    max_total = 100.0 * sum(weights.values()) + MULTI_STORE_BONUS[3]
    return round(min(100.0, (pts + bonus) / max_total * 100.0), 1)


def adjust_kyobo_ranks(entries: list[tuple[Any, int, bool]]) -> dict[Any, int]:
    """Re-rank Kyobo's list without exam-prep books.

    Kyobo's Computer/IT bestseller list mixes in certification/exam books, which YES24 and
    Aladin list in a separate category. A general IT book's Kyobo rank is therefore pushed
    down by every exam book above it. ``entries`` are ``(key, kyobo_rank, is_exam)``; general
    books get their position among general books, exam books keep their original rank.
    """
    adjusted: dict[Any, int] = {}
    general_pos = 0
    for key, rank, is_exam in sorted(entries, key=lambda e: e[1]):
        if is_exam:
            adjusted[key] = rank
        else:
            general_pos += 1
            adjusted[key] = general_pos
    return adjusted


def is_exam_book(item: dict[str, Any], store: str) -> bool:
    """Computer exam-prep book? Title rules first; Kyobo's exam sub-category backs them up.

    Kyobo files a few general books under its exam category, so its code only counts when
    the title also reads like an exam edition ("2027 ...").
    """
    if EXAM_TOPIC in classify_topics(item.get("title", ""), item.get("subtitle", "")):
        return True
    return (
        store == "kyobo"
        and str(item.get("category_code") or "").startswith(KYOBO_EXAM_CLST_PREFIX)
        and re.match(r"^\s*20\d{2}\b", item.get("title") or "") is not None
    )


def prepare_category_stores(
    stores: dict[str, list[dict[str, Any]]], category: str
) -> dict[str, list[dict[str, Any]]]:
    """Return per-store lists to score for a category, with ``rank_adj`` set on every item.

    "it": exam books are moved out (they get their own category). Kyobo's IT list mixes them
    in, so Kyobo items are re-ranked among the remaining books; YES24/Aladin keep their rank.
    "exam": lists are used as crawled, except Kyobo's exam category, which files a few
    general books too; those are dropped and the rest re-ranked.
    "overall": lists are used as crawled.
    """
    out: dict[str, list[dict[str, Any]]] = {}
    for store, items in stores.items():
        items = items or []
        if category == "overall":
            out[store] = [{**it, "rank_adj": it["rank"]} for it in items]
            continue
        if category != "it":
            if store == "kyobo":
                kept = sorted((it for it in items if is_exam_book(it, store)), key=lambda it: it["rank"])
                out[store] = [{**it, "rank": pos, "rank_adj": pos} for pos, it in enumerate(kept, start=1)]
            else:
                out[store] = [{**it, "rank_adj": it["rank"]} for it in items]
            continue
        flags = [is_exam_book(it, store) for it in items]
        adj = (
            adjust_kyobo_ranks([(i, it["rank"], flags[i]) for i, it in enumerate(items)])
            if store == "kyobo"
            else {i: it["rank"] for i, it in enumerate(items)}
        )
        out[store] = [{**it, "rank_adj": adj[i]} for i, it in enumerate(items) if not flags[i]]
    return out


def _rescore_history_day(
    day: dict[str, Any], book_meta: dict[str, dict[str, Any]], category: str = "it"
) -> dict[str, Any]:
    """Recompute a stored day's Kyobo-adjusted ranks, scores and unified ranks with the current formula.

    For "it", exam books stored by an older version are dropped, as today's build does.
    """
    if day.get("sv") == SCORE_VERSION:
        return day
    books = {bid: dict(rec) for bid, rec in (day.get("books") or {}).items()}

    def is_exam(bid: str) -> bool:
        meta = book_meta.get(bid) or {}
        tags = classify_topics(meta.get("title", ""), meta.get("subtitle", "")) if meta.get("title") else meta.get("tags") or []
        return EXAM_TOPIC in tags

    if category == "it":
        exam_ids = {bid for bid in books if is_exam(bid)}
        adj = adjust_kyobo_ranks(
            [(bid, rec["kr"], bid in exam_ids) for bid, rec in books.items() if rec.get("kr") is not None]
        )
        books = {bid: rec for bid, rec in books.items() if bid not in exam_ids}
    else:
        adj = {bid: rec["kr"] for bid, rec in books.items() if rec.get("kr") is not None}
    for bid, rec in books.items():
        rec["ka"] = adj.get(bid)
        rec["sc"] = compute_composite_score(rec.get("yr"), rec["ka"], rec.get("ar"), store_weights(category))

    def sort_key(item: tuple[str, dict[str, Any]]) -> tuple[Any, ...]:
        bid, rec = item
        ranks = [r for r in (rec.get("yr"), rec.get("kr"), rec.get("ar")) if r is not None]
        return (
            -rec["sc"],
            -(rec.get("ys") or 0),
            -len(ranks),
            min(ranks) if ranks else 999_999,
            (book_meta.get(bid) or {}).get("title", ""),
        )

    for idx, (_, rec) in enumerate(sorted(books.items(), key=sort_key), start=1):
        rec["ur"] = idx
    return {**day, "books": books, "sv": SCORE_VERSION}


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


def _is_recent_release(pub_date: str, ref_date_str: str, within_days: int = 60) -> bool:
    if not pub_date:
        return False
    try:
        ref_date = datetime.strptime(ref_date_str, "%Y-%m-%d").date()
        if len(pub_date) == 10:
            d = datetime.strptime(pub_date, "%Y-%m-%d").date()
        elif len(pub_date) == 7:
            d = datetime.strptime(pub_date + "-01", "%Y-%m-%d").date()
        else:
            return False
        delta = (ref_date - d).days
        return -14 <= delta <= within_days
    except ValueError:
        return False


def get_iso_week_key(date_str: str) -> str:
    d = datetime.strptime(date_str, "%Y-%m-%d").date()
    iso = d.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def get_iso_week_label(week_key: str) -> tuple[str, str, str]:
    year_s, week_s = week_key.split("-W")
    year = int(year_s)
    week = int(week_s)
    w_start = date.fromisocalendar(year, week, 1)
    w_end = date.fromisocalendar(year, week, 7)
    label = f"{week_key} ({w_start.strftime('%m/%d')}~{w_end.strftime('%m/%d')})"
    return label, w_start.isoformat(), w_end.isoformat()


def get_month_key(date_str: str) -> str:
    return date_str[:7]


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


def _merge_book_meta(existing: dict[str, Any] | None, incoming: dict[str, Any]) -> dict[str, Any]:
    if not existing:
        return dict(incoming)
    merged = dict(existing)
    for key in ("tk", "isbn", "title", "subtitle", "author", "publisher", "yes24_url", "kyobo_url", "aladin_url"):
        val = incoming.get(key)
        if val:
            merged[key] = val
    # Prefer fuller pub_date (YYYY-MM-DD over YYYY-MM)
    inc_pub = incoming.get("pub_date") or ""
    if len(inc_pub) >= len(merged.get("pub_date") or "") and inc_pub:
        merged["pub_date"] = inc_pub
    for num_key in ("kyobo_rating", "kyobo_reviews"):
        if incoming.get(num_key) is not None:
            merged[num_key] = incoming[num_key]
    if incoming.get("tags"):
        merged["tags"] = incoming["tags"]
    return merged


def _build_canonical_tk_map(
    days: list[dict[str, Any]],
    book_meta: dict[str, dict[str, Any]],
) -> dict[str, str]:
    """Map title_key -> canonical book ID (preferring isbn:* IDs over tk:* IDs)."""
    tk_to_id: dict[str, str] = {}

    def register(bid: str, tk: str | None) -> None:
        if not tk or tk == "|":
            return
        cur = tk_to_id.get(tk)
        if cur is None:
            tk_to_id[tk] = bid
        elif bid.startswith("isbn:") and not cur.startswith("isbn:"):
            tk_to_id[tk] = bid

    for bid, meta in book_meta.items():
        register(bid, meta.get("tk"))
    for d in days:
        for bid, rec in (d.get("books") or {}).items():
            register(bid, rec.get("tk"))
    return tk_to_id


def _resolve_meta(
    cid: str,
    tk: str | None,
    book_meta: dict[str, dict[str, Any]],
    meta_by_tk: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    meta = book_meta.get(cid) or (meta_by_tk.get(tk) if tk else None)
    if meta:
        return meta
    return {
        "tk": tk or "",
        "isbn": cid[5:] if cid.startswith("isbn:") else None,
        "title": cid,
        "subtitle": "",
        "author": "",
        "publisher": "",
        "pub_date": "",
        "tags": ["IT 일반"],
        "yes24_url": None,
        "kyobo_url": None,
        "aladin_url": None,
        "kyobo_rating": None,
        "kyobo_reviews": None,
    }


def _compute_topic_stats(all_rankings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_topic: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in all_rankings:
        topics = item.get("topics") or ["IT 일반"]
        for t in topics:
            by_topic[t].append(item)

    total_topic_books = sum(len(items) for items in by_topic.values())
    total_topic_score = sum(
        sum(float(b.get("score") or 0.0) for b in items)
        for items in by_topic.values()
    )

    stats: list[dict[str, Any]] = []
    for topic, items in by_topic.items():
        # items are already in rank order since all_rankings is sorted
        book_count = len(items)
        t_score = round(sum(float(b.get("score") or 0.0) for b in items), 1)
        top_item = items[0]
        top_pub = top_item.get("publisher") or ""
        if not top_pub:
            pub_scores: Counter[str] = Counter()
            for b in items:
                if b.get("publisher"):
                    pub_scores[b["publisher"]] += float(b.get("score") or 0.0)
            top_pub = pub_scores.most_common(1)[0][0] if pub_scores else ""
        sales_vals = [b["yes24_sales"] for b in items if b.get("yes24_sales") is not None]
        stats.append(
            {
                "topic": topic,
                "book_count": book_count,
                "book_share_pct": round((book_count / total_topic_books) * 100.0, 1) if total_topic_books else 0.0,
                "total_score": t_score,
                "score_share_pct": round((t_score / total_topic_score) * 100.0, 1) if total_topic_score else 0.0,
                "top_book": top_item.get("title", ""),
                "top_publisher": top_pub,
                "max_yes24_sales": max(sales_vals) if sales_vals else None,
            }
        )

    stats.sort(key=lambda s: (-s["total_score"], -s["book_count"], s["topic"]))
    return stats


def _compute_publisher_stats(all_rankings: list[dict[str, Any]], limit: int = 50) -> list[dict[str, Any]]:
    by_pub: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in all_rankings:
        pub = (item.get("publisher") or "").strip()
        if pub:
            by_pub[pub].append(item)

    total_books = len(all_rankings)
    total_all_score = sum(float(b.get("score") or 0.0) for b in all_rankings)

    stats: list[dict[str, Any]] = []
    for pub, items in by_pub.items():
        book_count = len(items)
        p_score = round(sum(float(b.get("score") or 0.0) for b in items), 1)
        top_item = items[0]
        stats.append(
            {
                "publisher": pub,
                "book_count": book_count,
                "book_share_pct": round((book_count / total_books) * 100.0, 1) if total_books else 0.0,
                "total_score": p_score,
                "score_share_pct": round((p_score / total_all_score) * 100.0, 1) if total_all_score else 0.0,
                "top_book": top_item.get("title", ""),
            }
        )

    stats.sort(key=lambda s: (-s["total_score"], -s["book_count"], s["publisher"]))
    return stats[:limit]


def _trim_rankings(
    all_rankings: list[dict[str, Any]],
    limit: int | None,
) -> list[dict[str, Any]]:
    if limit is None or len(all_rankings) <= limit:
        return list(all_rankings)
    head = list(all_rankings[:limit])
    seen = {r["id"] for r in head}
    for r in all_rankings[limit:]:
        if r.get("is_watched") and r["id"] not in seen:
            head.append(r)
            seen.add(r["id"])
    return head


def _build_period_aggregation(
    *,
    period_key: str,
    label: str,
    granularity: str,
    period_days: list[dict[str, Any]],
    book_meta: dict[str, dict[str, Any]],
    meta_by_tk: dict[str, dict[str, Any]],
    tk_to_id: dict[str, str],
    watchlist: dict[str, Any],
    prev_period_all_rankings: list[dict[str, Any]] | None,
    prev_period_key: str | None,
    prev_period_label: str | None,
    ranking_limit: int | None = None,
    range_start: str | None = None,
    range_end: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Compute full period aggregation, its series point, and full rankings list (for next-period delta)."""
    sorted_days = sorted(period_days, key=lambda d: d["date"])
    days_count = len(sorted_days)
    start_date = sorted_days[0]["date"]
    end_date = sorted_days[-1]["date"]

    book_obs: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    book_tk: dict[str, str] = {}

    for day in sorted_days:
        d_str = day["date"]
        # Guard against duplicate canonical ID within the same day
        seen_in_day: set[str] = set()
        for raw_bid, rec in (day.get("books") or {}).items():
            tk = rec.get("tk") or ""
            cid = tk_to_id.get(tk) if tk and tk in tk_to_id else raw_bid
            if cid in seen_in_day:
                continue
            seen_in_day.add(cid)
            book_obs[cid].append((d_str, rec))
            if tk and cid not in book_tk:
                book_tk[cid] = tk

    raw_items: list[dict[str, Any]] = []
    for cid, obs_list in book_obs.items():
        tk = book_tk.get(cid) or (book_meta.get(cid) or {}).get("tk") or ""
        meta = _resolve_meta(cid, tk, book_meta, meta_by_tk)

        days_in_period = len(obs_list)
        # Average over every snapshot day in the period, counting absent days as 0,
        # so one strong day cannot outrank a book that charted all period long.
        scores = [float(o["sc"]) for _, o in obs_list if o.get("sc") is not None]
        avg_score = round(sum(scores) / days_count, 1) if scores else 0.0

        urs = [int(o["ur"]) for _, o in obs_list if o.get("ur") is not None]
        avg_rank = round(sum(urs) / len(urs), 1) if urs else None
        best_rank = min(urs) if urs else None

        yr_vals = [int(o["yr"]) for _, o in obs_list if o.get("yr") is not None]
        ys_vals = [int(o["ys"]) for _, o in obs_list if o.get("ys") is not None]
        kr_vals = [int(o["kr"]) for _, o in obs_list if o.get("kr") is not None]
        ka_vals = [int(o["ka"]) for _, o in obs_list if o.get("ka") is not None]
        ar_vals = [int(o["ar"]) for _, o in obs_list if o.get("ar") is not None]
        ap_vals = [int(o["ap"]) for _, o in obs_list if o.get("ap") is not None]

        yes24_rank = yr_vals[-1] if yr_vals else None
        yes24_sales = ys_vals[-1] if ys_vals else None
        yes24_sales_max = max(ys_vals) if ys_vals else None
        yes24_sales_span_delta = (ys_vals[-1] - ys_vals[0]) if len(ys_vals) >= 2 else None

        kyobo_rank = kr_vals[-1] if kr_vals else None
        kyobo_rank_adj = ka_vals[-1] if ka_vals else kyobo_rank
        aladin_rank = ar_vals[-1] if ar_vals else None
        aladin_sales_point = ap_vals[-1] if ap_vals else None
        aladin_sales_span_delta = (ap_vals[-1] - ap_vals[0]) if len(ap_vals) >= 2 else None

        store_count = sum(1 for r in (yes24_rank, kyobo_rank, aladin_rank) if r is not None)
        topics = meta.get("tags") or classify_topics(meta.get("title", ""), meta.get("subtitle", ""))
        is_watched, watch_reason = match_watchlist(meta, watchlist)
        recent = _is_recent_release(meta.get("pub_date", ""), end_date)

        raw_items.append(
            {
                "id": cid,
                "_tk": tk,
                "isbn": meta.get("isbn"),
                "title": meta.get("title", ""),
                "subtitle": meta.get("subtitle", ""),
                "author": meta.get("author", ""),
                "publisher": meta.get("publisher", ""),
                "pub_date": meta.get("pub_date", ""),
                "topics": list(topics),
                "links": {
                    "yes24": meta.get("yes24_url"),
                    "kyobo": meta.get("kyobo_url"),
                    "aladin": meta.get("aladin_url"),
                },
                "store_count": store_count,
                "score": avg_score,
                "days_in_period": days_in_period,
                "avg_rank": avg_rank,
                "best_rank": best_rank,
                "yes24_rank": yes24_rank,
                "yes24_sales": yes24_sales,
                "yes24_sales_max": yes24_sales_max,
                "_ys_span_delta": yes24_sales_span_delta,
                "kyobo_rank": kyobo_rank,
                "kyobo_rank_adj": kyobo_rank_adj,
                "kyobo_rating": meta.get("kyobo_rating"),
                "kyobo_reviews": meta.get("kyobo_reviews"),
                "aladin_rank": aladin_rank,
                "aladin_sales_point": aladin_sales_point,
                "_ap_span_delta": aladin_sales_span_delta,
                "is_watched": is_watched,
                "watch_reason": watch_reason,
                "is_recent_release": recent,
            }
        )

    # Rank by period average unified score (tie-break by entry days & max sales)
    raw_items.sort(
        key=lambda r: (
            -r["score"],
            -r["days_in_period"],
            -(r["yes24_sales_max"] or 0),
            -r["store_count"],
            r["best_rank"] if r["best_rank"] is not None else 999_999,
            r["title"],
        )
    )

    has_prev = prev_period_all_rankings is not None
    prev_by_id: dict[str, dict[str, Any]] = {}
    prev_by_tk: dict[str, dict[str, Any]] = {}
    if prev_period_all_rankings:
        for pr in prev_period_all_rankings:
            prev_by_id[pr["id"]] = pr
            ptk = pr.get("_tk")
            if ptk:
                prev_by_tk[ptk] = pr

    all_rankings: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_items, start=1):
        tk = item["_tk"]
        ys_span = item.pop("_ys_span_delta", None)
        ap_span = item.pop("_ap_span_delta", None)
        item["rank"] = idx

        if has_prev:
            prev = prev_by_id.get(item["id"]) or (prev_by_tk.get(tk) if tk else None)
            if prev is None:
                item["prev_rank"] = None
                item["delta_rank"] = None
                item["is_new"] = True
                item["yes24_delta"] = None
                item["yes24_sales_delta"] = ys_span
                item["kyobo_delta"] = None
                item["aladin_delta"] = None
                item["aladin_sales_delta"] = ap_span
            else:
                item["prev_rank"] = prev["rank"]
                item["delta_rank"] = prev["rank"] - idx
                item["is_new"] = False
                item["yes24_delta"] = (
                    (prev["yes24_rank"] - item["yes24_rank"])
                    if prev.get("yes24_rank") is not None and item["yes24_rank"] is not None
                    else None
                )
                item["yes24_sales_delta"] = (
                    (item["yes24_sales"] - prev["yes24_sales"])
                    if prev.get("yes24_sales") is not None and item["yes24_sales"] is not None
                    else ys_span
                )
                item["kyobo_delta"] = (
                    (prev["kyobo_rank"] - item["kyobo_rank"])
                    if prev.get("kyobo_rank") is not None and item["kyobo_rank"] is not None
                    else None
                )
                item["aladin_delta"] = (
                    (prev["aladin_rank"] - item["aladin_rank"])
                    if prev.get("aladin_rank") is not None and item["aladin_rank"] is not None
                    else None
                )
                item["aladin_sales_delta"] = (
                    (item["aladin_sales_point"] - prev["aladin_sales_point"])
                    if prev.get("aladin_sales_point") is not None and item["aladin_sales_point"] is not None
                    else ap_span
                )
        else:
            item["prev_rank"] = None
            item["delta_rank"] = None
            item["is_new"] = False
            item["yes24_delta"] = None
            item["yes24_sales_delta"] = ys_span
            item["kyobo_delta"] = None
            item["aladin_delta"] = None
            item["aladin_sales_delta"] = ap_span

        # 판매지수 증가율(%) — 직전 기간 값(또는 기간 시작값) 대비
        prev_sales = None
        if item.get("yes24_sales_delta") is not None and item.get("yes24_sales") is not None:
            prev_sales = item["yes24_sales"] - item["yes24_sales_delta"]
        item["yes24_sales_delta_pct"] = (
            round(item["yes24_sales_delta"] / prev_sales * 100, 1) if prev_sales and prev_sales > 0 else None
        )

        all_rankings.append(item)

    # Strip internal _tk on public copy while keeping a lookup copy for next period
    public_all: list[dict[str, Any]] = []
    for item in all_rankings:
        clean = {k: v for k, v in item.items() if not k.startswith("_")}
        public_all.append(clean)

    # Rising & New Entries
    rising: list[dict[str, Any]] = []
    new_entries: list[dict[str, Any]] = []
    if has_prev:
        rising_candidates = [
            r
            for r in public_all
            if not r["is_new"]
            and (
                (r["delta_rank"] is not None and r["delta_rank"] > 0)
                or (r["yes24_sales_delta"] is not None and r["yes24_sales_delta"] > 0)
            )
        ]
        rising_candidates.sort(
            key=lambda r: (
                -(r["delta_rank"] or 0),
                -(r["yes24_sales_delta"] or 0),
                r["rank"],
            )
        )
        rising = rising_candidates[:50]
        new_entries = [r for r in public_all if r["is_new"]][:50]

        # 판매지수 급상승: YES24 판매지수 증가폭 순 (동률 시 증가율, 통합 순위)
        rising_sales = [
            r
            for r in public_all
            if not r["is_new"] and r["yes24_sales_delta"] is not None and r["yes24_sales_delta"] > 0
        ]
        rising_sales.sort(
            key=lambda r: (
                -r["yes24_sales_delta"],
                -(r.get("yes24_sales_delta_pct") or 0),
                r["rank"],
            )
        )
        rising_sales = rising_sales[:50]

        # 순위 급상승: 3사 통합 순위 상승폭 순 (동률 시 판매지수 증가폭, 통합 순위)
        rising_rank = [
            r for r in public_all if not r["is_new"] and r["delta_rank"] is not None and r["delta_rank"] > 0
        ]
        rising_rank.sort(
            key=lambda r: (
                -r["delta_rank"],
                -(r["yes24_sales_delta"] or 0),
                r["rank"],
            )
        )
        rising_rank = rising_rank[:50]
    else:
        rising_sales = []
        rising_rank = []

    topic_stats = _compute_topic_stats(public_all)
    publisher_stats = _compute_publisher_stats(public_all, limit=50)

    three_store_count = sum(1 for r in public_all if r["store_count"] == 3)
    two_plus_count = sum(1 for r in public_all if r["store_count"] >= 2)
    yes24_sales_vals = [r["yes24_sales"] for r in public_all if r["yes24_sales"] is not None]
    avg_yes24_sales = round(sum(yes24_sales_vals) / len(yes24_sales_vals)) if yes24_sales_vals else None

    top_topic = topic_stats[0]["topic"] if topic_stats else None
    top_topic_share = topic_stats[0]["score_share_pct"] if topic_stats else None

    top_highlight = None
    highlight_mover = next((r for r in rising if r["rank"] <= HIGHLIGHT_MAX_RANK), None) if has_prev else None
    if highlight_mover:
        tr = highlight_mover
        top_highlight = {
            "title": tr["title"],
            "publisher": tr["publisher"],
            "rank": tr["rank"],
            "delta_rank": tr["delta_rank"],
            "yes24_sales_delta": tr["yes24_sales_delta"],
        }
    elif public_all:
        tr = public_all[0]
        top_highlight = {
            "title": tr["title"],
            "publisher": tr["publisher"],
            "rank": tr["rank"],
            "delta_rank": None,
            "yes24_sales_delta": None,
        }

    kpi = {
        "total_books": len(public_all),
        "three_store_overlap": three_store_count,
        "two_plus_overlap": two_plus_count,
        "new_entries_count": sum(1 for r in public_all if r["is_new"]),
        "recent_releases_count": sum(1 for r in public_all if r["is_recent_release"]),
        "watched_count": sum(1 for r in public_all if r["is_watched"]),
        "avg_yes24_sales": avg_yes24_sales,
        "top_highlight": top_highlight,
    }

    series_point = {
        "period": period_key,
        "label": label,
        "days_count": days_count,
        "total_books": len(public_all),
        "overlap3_count": three_store_count,
        "avg_yes24_sales": avg_yes24_sales,
        "top_topic": top_topic,
        "top_topic_share": top_topic_share,
    }

    period_obj = {
        "period": period_key,
        "label": label,
        "granularity": granularity,
        "days_count": days_count,
        "start_date": start_date,
        "end_date": end_date,
        "range_start": range_start or start_date,
        "range_end": range_end or end_date,
        "has_prev": has_prev,
        "prev_period": prev_period_key,
        "prev_label": prev_period_label,
        "kpi": kpi,
        "rankings": _trim_rankings(public_all, ranking_limit),
        "rising": rising,
        "rising_sales": rising_sales,
        "rising_rank": rising_rank,
        "new_entries": new_entries,
        "topic_stats": topic_stats,
        "publisher_stats": publisher_stats,
    }

    return period_obj, series_point, all_rankings


def _compact_for_archive(period_obj: dict[str, Any], series_point: dict[str, Any]) -> dict[str, Any]:
    compact = dict(period_obj)
    compact["rankings"] = _trim_rankings(period_obj.get("rankings") or [], ARCHIVED_ROLLUP_RANKING_LIMIT)
    compact["rising"] = list((period_obj.get("rising") or [])[:20])
    compact["rising_sales"] = list((period_obj.get("rising_sales") or [])[:20])
    compact["rising_rank"] = list((period_obj.get("rising_rank") or [])[:20])
    compact["new_entries"] = list((period_obj.get("new_entries") or [])[:20])
    return {
        "series_point": dict(series_point),
        "period_summary": compact,
    }


def _build_all_periods(
    all_days: list[dict[str, Any]],
    *,
    book_meta: dict[str, dict[str, Any]],
    watchlist: dict[str, Any],
    archived_rollups: dict[str, dict[str, Any]],
    max_history_days: int = MAX_HISTORY_DAYS,
    week_snapshots: list[dict[str, Any]] | None = None,
    month_snapshots: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]], dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Build daily/weekly/monthly period payloads, series, updated archived_rollups, and retained days.

    With ``week_snapshots`` (the stores' weekly lists, one snapshot per Monday–Sunday week),
    each week is that snapshot; otherwise a week averages its daily snapshots. Months work the
    same way with ``month_snapshots`` (the stores' monthly lists of finished months).
    """
    sorted_days = sorted(all_days, key=lambda d: d["date"])
    tk_to_id = _build_canonical_tk_map(
        sorted_days + list(week_snapshots or []) + list(month_snapshots or []), book_meta
    )
    meta_by_tk = {m["tk"]: m for m in book_meta.values() if m.get("tk")}

    # --- 1. DAILY ---
    daily_order: list[str] = []
    daily_items_all: dict[str, dict[str, Any]] = {}
    daily_series: list[dict[str, Any]] = []
    prev_daily_rankings: list[dict[str, Any]] | None = None
    prev_daily_key: str | None = None

    total_days = len(sorted_days)
    daily_keep_start_idx = max(0, total_days - MAX_DAILY_PERIODS_IN_LATEST)

    for idx, day in enumerate(sorted_days):
        d_key = day["date"]
        is_latest = idx == total_days - 1
        # Keep full rankings for the latest day, bounded for older selectable days
        r_limit = None if is_latest else HISTORICAL_PERIOD_RANKING_LIMIT
        period_obj, s_point, full_ranks = _build_period_aggregation(
            period_key=d_key,
            label=d_key,
            granularity="daily",
            period_days=[day],
            book_meta=book_meta,
            meta_by_tk=meta_by_tk,
            tk_to_id=tk_to_id,
            watchlist=watchlist,
            prev_period_all_rankings=prev_daily_rankings,
            prev_period_key=prev_daily_key,
            prev_period_label=prev_daily_key,
            ranking_limit=r_limit,
        )
        daily_series.append(s_point)
        if idx >= daily_keep_start_idx:
            daily_order.append(d_key)
            daily_items_all[d_key] = period_obj
        prev_daily_rankings = full_ranks
        prev_daily_key = d_key

    # --- 2. WEEKLY ---
    weekly_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if week_snapshots is not None:
        for snap in week_snapshots:
            weekly_groups[snap["week"]] = [snap]
        archived_weekly: dict[str, Any] = {}  # each week is kept as its own snapshot
    else:
        for day in sorted_days:
            weekly_groups[get_iso_week_key(day["date"])].append(day)
        archived_weekly = dict((archived_rollups or {}).get("weekly") or {})
    all_week_keys = sorted(set(weekly_groups.keys()) | set(archived_weekly.keys()))

    weekly_computed: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    prev_week_rankings: list[dict[str, Any]] | None = None
    prev_week_key: str | None = None
    prev_week_label: str | None = None

    for idx, w_key in enumerate(all_week_keys):
        w_days = weekly_groups.get(w_key)
        arch = archived_weekly.get(w_key)
        # Use archived rollup when it has equal or more days than live (i.e. days were pruned past retention)
        if arch and (not w_days or arch["series_point"].get("days_count", 0) >= len(w_days)):
            p_obj = dict(arch["period_summary"])
            s_pt = dict(arch["series_point"])
            weekly_computed[w_key] = (p_obj, s_pt)
            prev_week_rankings = [
                {**r, "_tk": (book_meta.get(r["id"]) or {}).get("tk", "")}
                for r in (p_obj.get("rankings") or [])
            ]
            prev_week_key = w_key
            prev_week_label = p_obj.get("label", w_key)
        elif w_days:
            w_label, r_start, r_end = get_iso_week_label(w_key)
            is_latest = idx == len(all_week_keys) - 1
            r_limit = None if is_latest else HISTORICAL_PERIOD_RANKING_LIMIT
            p_obj, s_pt, full_ranks = _build_period_aggregation(
                period_key=w_key,
                label=w_label,
                granularity="weekly",
                period_days=w_days,
                book_meta=book_meta,
                meta_by_tk=meta_by_tk,
                tk_to_id=tk_to_id,
                watchlist=watchlist,
                prev_period_all_rankings=prev_week_rankings,
                prev_period_key=prev_week_key,
                prev_period_label=prev_week_label,
                ranking_limit=r_limit,
                range_start=r_start,
                range_end=r_end,
            )
            if week_snapshots is not None:
                p_obj["source"] = WEEKLY_SOURCE
                s_pt["source"] = WEEKLY_SOURCE
            weekly_computed[w_key] = (p_obj, s_pt)
            prev_week_rankings = full_ranks
            prev_week_key = w_key
            prev_week_label = w_label

    weekly_series = [weekly_computed[k][1] for k in all_week_keys if k in weekly_computed]
    weekly_order = [k for k in all_week_keys if k in weekly_computed][-MAX_WEEKLY_PERIODS_IN_LATEST:]
    weekly_items = {k: weekly_computed[k][0] for k in weekly_order}

    # --- 3. MONTHLY ---
    monthly_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if month_snapshots is not None:
        for snap in month_snapshots:
            monthly_groups[snap["month"]] = [snap]
        archived_monthly: dict[str, Any] = {}
    else:
        for day in sorted_days:
            monthly_groups[get_month_key(day["date"])].append(day)
        archived_monthly = dict((archived_rollups or {}).get("monthly") or {})
    all_month_keys = sorted(set(monthly_groups.keys()) | set(archived_monthly.keys()))

    monthly_computed: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    prev_month_rankings: list[dict[str, Any]] | None = None
    prev_month_key: str | None = None

    for idx, m_key in enumerate(all_month_keys):
        m_days = monthly_groups.get(m_key)
        arch = archived_monthly.get(m_key)
        if arch and (not m_days or arch["series_point"].get("days_count", 0) >= len(m_days)):
            p_obj = dict(arch["period_summary"])
            s_pt = dict(arch["series_point"])
            monthly_computed[m_key] = (p_obj, s_pt)
            prev_month_rankings = [
                {**r, "_tk": (book_meta.get(r["id"]) or {}).get("tk", "")}
                for r in (p_obj.get("rankings") or [])
            ]
            prev_month_key = m_key
        elif m_days:
            is_latest = idx == len(all_month_keys) - 1
            r_limit = None if is_latest else HISTORICAL_PERIOD_RANKING_LIMIT
            p_obj, s_pt, full_ranks = _build_period_aggregation(
                period_key=m_key,
                label=m_key,
                granularity="monthly",
                period_days=m_days,
                book_meta=book_meta,
                meta_by_tk=meta_by_tk,
                tk_to_id=tk_to_id,
                watchlist=watchlist,
                prev_period_all_rankings=prev_month_rankings,
                prev_period_key=prev_month_key,
                prev_period_label=prev_month_key,
                ranking_limit=r_limit,
                range_start=m_days[0].get("start") if month_snapshots is not None else None,
            )
            if month_snapshots is not None:
                p_obj["source"] = MONTHLY_SOURCE
                s_pt["source"] = MONTHLY_SOURCE
                if m_days[0].get("final") is False:
                    p_obj["provisional"] = True
                    s_pt["provisional"] = True
            monthly_computed[m_key] = (p_obj, s_pt)
            prev_month_rankings = full_ranks
            prev_month_key = m_key

    monthly_series = [monthly_computed[k][1] for k in all_month_keys if k in monthly_computed]
    monthly_order = [k for k in all_month_keys if k in monthly_computed][-MAX_MONTHLY_PERIODS_IN_LATEST:]
    monthly_items = {k: monthly_computed[k][0] for k in monthly_order}

    # --- 4. Retain 365 daily snapshots & archive rollups for expiring periods ---
    updated_archived_weekly = dict(archived_weekly)
    updated_archived_monthly = dict(archived_monthly)
    if len(sorted_days) > max_history_days:
        dropped_days = sorted_days[:-max_history_days]
        retained_days = sorted_days[-max_history_days:]
        dropped_weeks = {get_iso_week_key(d["date"]) for d in dropped_days}
        dropped_months = {get_month_key(d["date"]) for d in dropped_days}
        for wk in dropped_weeks if week_snapshots is None else ():
            if wk in weekly_computed:
                p_obj, s_pt = weekly_computed[wk]
                existing_arch = updated_archived_weekly.get(wk)
                if not existing_arch or s_pt["days_count"] >= existing_arch["series_point"].get("days_count", 0):
                    updated_archived_weekly[wk] = _compact_for_archive(p_obj, s_pt)
        for mk in dropped_months if month_snapshots is None else ():
            if mk in monthly_computed:
                p_obj, s_pt = monthly_computed[mk]
                existing_arch = updated_archived_monthly.get(mk)
                if not existing_arch or s_pt["days_count"] >= existing_arch["series_point"].get("days_count", 0):
                    updated_archived_monthly[mk] = _compact_for_archive(p_obj, s_pt)
    else:
        retained_days = sorted_days

    periods_payload = {
        "daily": {
            "order": daily_order,
            "latest": daily_order[-1] if daily_order else None,
            "items": daily_items_all,
        },
        "weekly": {
            "order": weekly_order,
            "latest": weekly_order[-1] if weekly_order else None,
            "items": weekly_items,
        },
        "monthly": {
            "order": monthly_order,
            "latest": monthly_order[-1] if monthly_order else None,
            "items": monthly_items,
        },
    }

    series_payload = {
        "daily": daily_series[-max_history_days:],
        "weekly": weekly_series,
        "monthly": monthly_series,
    }

    updated_archived_rollups = {
        "weekly": updated_archived_weekly,
        "monthly": updated_archived_monthly,
    }

    return periods_payload, series_payload, updated_archived_rollups, retained_days


def _score_store_lists(
    stores_raw: dict[str, list[dict[str, Any]]],
    category: str,
    today: str,
    watchlist: dict[str, Any],
) -> list[dict[str, Any]]:
    """Merge one period's store lists and return rows sorted by composite score with unified_rank."""
    merged = merge_books(prepare_category_stores(stores_raw, category))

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

        k_rank_adj = k["rank_adj"] if k else None
        score = compute_composite_score(y_rank, k_rank_adj, a_rank, store_weights(category))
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
                "kyobo_rank_adj": k_rank_adj,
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

    rows.sort(
        key=lambda r: (
            -r["composite_score"],
            -(r["yes24_sales"] or 0),
            -r["store_count"],
            r["_min_rank"],
            r["title"],
        )
    )
    for idx, row in enumerate(rows, start=1):
        row["unified_rank"] = idx
        row.pop("_min_rank", None)
    return rows


def _history_record(row: dict[str, Any]) -> dict[str, Any]:
    """Compact per-book record stored in a history day/week snapshot."""
    return {
        "tk": row["tk"],
        "ur": row["unified_rank"],
        "sc": row["composite_score"],
        "yr": row["yes24_rank"],
        "ys": row["yes24_sales"],
        "kr": row["kyobo_rank"],
        "ka": row["kyobo_rank_adj"],
        "ar": row["aladin_rank"],
        "ap": row["aladin_sales_point"],
    }


def _meta_from_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "tk": row["tk"],
        "isbn": row["isbn"],
        "title": row["title"],
        "subtitle": row["subtitle"],
        "author": row["author"],
        "publisher": row["publisher"],
        "pub_date": row["pub_date"],
        "tags": row["tags"],
        "yes24_url": row["yes24_url"],
        "kyobo_url": row["kyobo_url"],
        "aladin_url": row["aladin_url"],
        "kyobo_rating": row["kyobo_rating"],
        "kyobo_reviews": row["kyobo_reviews"],
    }


def _build_list_snapshot(
    crawl: dict[str, Any],
    *,
    key_field: str,
    key: str,
    start: str,
    end: str,
    book_meta: dict[str, dict[str, Any]],
    watchlist: dict[str, Any],
    category: str,
) -> dict[str, Any]:
    rows = _score_store_lists(crawl["stores"], category, end, watchlist)
    books: dict[str, dict[str, Any]] = {}
    for row in rows:
        books[row["id"]] = _history_record(row)
        book_meta[row["id"]] = _merge_book_meta(book_meta.get(row["id"]), _meta_from_row(row))
    return {
        "date": end,
        key_field: key,
        "start": start,
        "fetched_at": crawl["fetched_at"],
        "status": crawl["status"],
        "books": books,
        "sv": SCORE_VERSION,
    }


def build_week_snapshot(
    week_crawl: dict[str, Any],
    *,
    book_meta: dict[str, dict[str, Any]],
    watchlist: dict[str, Any],
    category: str = "it",
) -> dict[str, Any]:
    """Score one week of the stores' weekly lists into a history week snapshot (updates book_meta)."""
    return _build_list_snapshot(
        week_crawl,
        key_field="week",
        key=get_iso_week_key(week_crawl["week_start"]),
        start=week_crawl["week_start"],
        end=week_crawl["week_end"],
        book_meta=book_meta,
        watchlist=watchlist,
        category=category,
    )


def build_month_snapshot(
    month_crawl: dict[str, Any],
    *,
    book_meta: dict[str, dict[str, Any]],
    watchlist: dict[str, Any],
    category: str = "it",
) -> dict[str, Any]:
    """Score one month of the stores' monthly lists into a history month snapshot (updates book_meta)."""
    snap = _build_list_snapshot(
        month_crawl,
        key_field="month",
        key=get_month_key(month_crawl["month_start"]),
        start=month_crawl["month_start"],
        end=month_crawl["month_end"],
        book_meta=book_meta,
        watchlist=watchlist,
        category=category,
    )
    snap["final"] = bool(month_crawl.get("final", True))  # False: fetched before the month settled
    return snap


def _merge_list_snapshots(
    stored: list[dict[str, Any]],
    crawls: list[dict[str, Any]],
    *,
    key_field: str,
    build: Any,
    keep: int,
    book_meta: dict[str, dict[str, Any]],
    watchlist: dict[str, Any],
    category: str,
) -> list[dict[str, Any]]:
    """Rescore stored list snapshots, add/replace freshly crawled ones (skipping all-failed crawls)."""
    snaps = [_rescore_history_day(x, book_meta, category) for x in stored]
    for crawl in crawls:
        if not any(st.get("ok") for st in crawl["status"].values()):
            continue
        snap = build(crawl, book_meta=book_meta, watchlist=watchlist, category=category)
        snaps = [x for x in snaps if x.get(key_field) != snap[key_field]] + [snap]
    snaps = [_drop_stale_sales(x, SALES_FRESH_DAYS[key_field]) for x in snaps]
    return sorted(snaps, key=lambda x: x["date"])[-keep:]


def _drop_stale_sales(snap: dict[str, Any], fresh_days: int) -> dict[str, Any]:
    """Clear sales values of a week/month list fetched more than ``fresh_days`` after it ended.

    The stores print the current sales index on past lists, so a backfilled week would carry
    today's value; ranks stay valid. Marks the snapshot ``sales: false`` (idempotent).
    """
    if snap.get("sales") is False:
        return snap
    try:
        fetched = date.fromisoformat(str(snap.get("fetched_at") or "")[:10])
        end = date.fromisoformat(snap["date"])
    except ValueError:
        return snap
    if (fetched - end).days <= fresh_days:
        return snap
    books = {bid: {**rec, "ys": None, "ap": None} for bid, rec in (snap.get("books") or {}).items()}
    return {**snap, "books": books, "sales": False}


def _build_period_trends(
    snaps: list[dict[str, Any]], key_field: str, tk_to_id: dict[str, str]
) -> dict[str, Any]:
    """Per-book weekly/monthly trend for the book detail view, in a compact shape.

    ``keys`` lists the periods once; each book has rows ``[i, ur, yr, kr, ka, ar, ys, ap]``
    (``i`` indexes ``keys``) for the periods it was listed in. Book ids follow the same
    canonical mapping as the period rankings.
    """
    keys = [s[key_field] for s in snaps]
    books: dict[str, list[list[Any]]] = defaultdict(list)
    for i, snap in enumerate(snaps):
        seen: set[str] = set()
        for bid, rec in (snap.get("books") or {}).items():
            tk = rec.get("tk") or ""
            cid = tk_to_id.get(tk, bid) if tk else bid
            if cid in seen:
                continue
            seen.add(cid)
            books[cid].append([i, rec.get("ur"), rec.get("yr"), rec.get("kr"), rec.get("ka"), rec.get("ar"), rec.get("ys"), rec.get("ap")])
    return {"keys": keys, "fields": PERIOD_TREND_FIELDS, "books": dict(books)}



def build_datasets(
    crawl_result: dict[str, Any],
    *,
    history: dict[str, Any] | None = None,
    watchlist: dict[str, Any] | None = None,
    max_history_days: int = MAX_HISTORY_DAYS,
    category: str = "it",
    weekly_crawls: list[dict[str, Any]] | None = None,
    monthly_crawls: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build (latest_dashboard_payload, updated_history_payload) from crawl output.

    ``crawl_result`` holds one sales day's daily lists (``date_kst`` = that day).
    ``category`` is "it" (general IT books; exam books removed), "exam" (computer exam books)
    or "overall" (the all-subject 종합 list, stores weighed equally).
    ``weekly_crawls``: the stores' weekly lists for Monday–Sunday weeks (``crawl_week``
    output, may be empty). When given, or when the history already has ``weeks``, they are
    kept in ``history["weeks"]`` and the weekly view is built from them. Without them (the
    exam category, which has no weekly lists) a week averages its daily snapshots.
    ``monthly_crawls`` (``crawl_month`` output) does the same for months in ``history["months"]``.
    """
    if category not in CATEGORIES:
        raise ValueError(f"Unknown category: {category}")
    today = crawl_result["date_kst"]
    fetched_at = crawl_result["fetched_at"]
    store_status = crawl_result["status"]
    stores_raw = crawl_result["stores"]
    watchlist = watchlist or {"publishers": [], "titles": [], "isbns": []}

    history = history or {}
    hist_days: list[dict[str, Any]] = list(history.get("days") or [])
    book_meta: dict[str, dict[str, Any]] = {
        k: dict(v) for k, v in (history.get("book_meta") or {}).items()
    }
    hist_days = [_rescore_history_day(d, book_meta, category) for d in hist_days]
    # Weekly view from the stores' weekly lists when the caller collects them (the IT run);
    # otherwise (the exam category) a week averages its days.
    use_week_lists = weekly_crawls is not None or "weeks" in history
    use_month_lists = monthly_crawls is not None or "months" in history
    hist_weeks = _merge_list_snapshots(
        history.get("weeks") or [], weekly_crawls or [], key_field="week", build=build_week_snapshot,
        keep=MAX_HISTORY_WEEKS, book_meta=book_meta, watchlist=watchlist, category=category,
    ) if use_week_lists else []
    hist_months = _merge_list_snapshots(
        history.get("months") or [], monthly_crawls or [], key_field="month", build=build_month_snapshot,
        keep=MAX_HISTORY_MONTHS, book_meta=book_meta, watchlist=watchlist, category=category,
    ) if use_month_lists else []
    archived_rollups: dict[str, dict[str, Any]] = {
        "weekly": dict((history.get("archived_rollups") or {}).get("weekly") or {}),
        "monthly": dict((history.get("archived_rollups") or {}).get("monthly") or {}),
    }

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

    rows = _score_store_lists(stores_raw, category, today, watchlist)

    # Assign unified ranks & compute deltas vs previous day
    today_hist_books: dict[str, dict[str, Any]] = {}
    for row in rows:
        idx = row["unified_rank"]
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

        today_hist_books[row["id"]] = _history_record(row)
        book_meta[row["id"]] = _merge_book_meta(book_meta.get(row["id"]), _meta_from_row(row))

    # Combine all daily snapshots (replace same-day entry if re-run)
    all_days = [d for d in hist_days if d.get("date") != today]
    all_days.append(
        {
            "date": today,
            "fetched_at": fetched_at,
            "status": store_status,
            "books": today_hist_books,
            "sv": SCORE_VERSION,
        }
    )
    all_days.sort(key=lambda d: d["date"])

    # Build daily / weekly / monthly period aggregations & archive rollups beyond max_history_days
    periods_payload, series_payload, updated_archived_rollups, retained_days = _build_all_periods(
        all_days,
        book_meta=book_meta,
        watchlist=watchlist,
        archived_rollups=archived_rollups,
        max_history_days=max_history_days,
        week_snapshots=hist_weeks if use_week_lists else None,
        month_snapshots=hist_months if use_month_lists else None,
    )

    # Prune book_meta to IDs still referenced in retained_days so history stays lean
    active_ids: set[str] = set()
    active_tks: set[str] = set()
    for d in [*retained_days, *hist_weeks, *hist_months]:
        for bid, rec in (d.get("books") or {}).items():
            active_ids.add(bid)
            if rec.get("tk"):
                active_tks.add(rec["tk"])
    pruned_book_meta = {
        bid: meta
        for bid, meta in book_meta.items()
        if bid in active_ids or (meta.get("tk") and meta["tk"] in active_tks)
    }

    updated_history = {
        "version": 2,
        "updated_at": fetched_at,
        "max_history_days": max_history_days,
        "sources": HISTORY_SOURCES,
        "days": retained_days,
        **({"weeks": hist_weeks} if use_week_lists else {}),
        **({"months": hist_months} if use_month_lists else {}),
        "book_meta": pruned_book_meta,
        "archived_rollups": updated_archived_rollups,
    }

    # Attach compact per-book daily trend arrays from retained rolling history
    day_lookups: list[tuple[str, dict[str, dict[str, Any]], dict[str, dict[str, Any]]]] = []
    for d in retained_days:
        by_id = d.get("books") or {}
        by_tk = {rec["tk"]: rec for rec in by_id.values() if rec.get("tk")}
        day_lookups.append((d["date"], by_id, by_tk))

    def _collect_trend(bid: str, tk: str | None) -> list[dict[str, Any]]:
        trend: list[dict[str, Any]] = []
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
                        "ka": rec.get("ka"),
                        "ar": rec.get("ar"),
                        "ap": rec.get("ap"),
                    }
                )
        return trend

    today_ids: set[str] = set()
    for row in rows:
        bid = row["id"]
        tk = row["tk"]
        today_ids.add(bid)
        row["trend"] = _collect_trend(bid, tk)
        row.pop("tk", None)

    # Extra daily trends for books that appear in historical periods but not in today's unified list
    extra_trends: dict[str, list[dict[str, Any]]] = {}
    for gran in ("daily", "weekly", "monthly"):
        for p_obj in periods_payload[gran]["items"].values():
            for item in p_obj.get("rankings") or []:
                bid = item["id"]
                if bid not in today_ids and bid not in extra_trends:
                    tk = (pruned_book_meta.get(bid) or {}).get("tk")
                    t_arr = _collect_trend(bid, tk)
                    if t_arr:
                        extra_trends[bid] = t_arr

    # Weekly / monthly per-book trends (book detail view in the weekly / monthly views)
    period_tk_map = _build_canonical_tk_map(list(all_days) + hist_weeks + hist_months, book_meta)
    period_trends = {
        gran: _build_period_trends(snaps, key_field, period_tk_map)
        for gran, snaps, key_field in (("weekly", hist_weeks, "week"), ("monthly", hist_months, "month"))
        if snaps
    }

    # Rising & New Entries lists (legacy top-level fields for today)
    rising_ids: list[str] = []
    new_entry_ids: list[str] = []
    if has_prev_day:
        rising_candidates = [
            r
            for r in rows
            if not r["is_new"]
            and (
                (r["delta_rank"] is not None and r["delta_rank"] > 0)
                or (r["yes24_sales_delta"] is not None and r["yes24_sales_delta"] > 0)
            )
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

    # Publisher summary (top publishers by book count)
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
    rows_by_id = {r["id"]: r for r in rows}
    top_mover = None
    if has_prev_day:
        top_mover = next(
            (
                rows_by_id[bid]
                for bid in rising_ids
                if bid in rows_by_id and rows_by_id[bid]["unified_rank"] <= HIGHLIGHT_MAX_RANK
            ),
            None,
        )
    if top_mover:
        top_mover_summary = {
            "title": top_mover["title"],
            "publisher": top_mover["publisher"],
            "unified_rank": top_mover["unified_rank"],
            "delta_rank": top_mover["delta_rank"],
            "yes24_sales_delta": top_mover["yes24_sales_delta"],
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

    # Keep raw store lists compact for Tab 3/4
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
        "schema_version": 2,
        "date_kst": today,
        "fetched_at": fetched_at,
        "has_prev_day": has_prev_day,
        "prev_date_kst": prev_date,
        "history_days_count": len(retained_days),
        "history_retention_days": max_history_days,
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
        "periods": periods_payload,
        "series": series_payload,
        "book_trends": extra_trends,
        "period_trends": period_trends,
    }

    return latest_payload, updated_history


CATALOG_FIELDS = ("isbn", "title", "subtitle", "author", "publisher", "pub_date", "topics", "links")
PERIOD_LIST_FIELDS = ("rising", "rising_sales", "rising_rank", "new_entries")


def compact_latest_payload(latest_payload: dict[str, Any]) -> dict[str, Any]:
    """Deduplicate per-book static metadata across all period snapshots for transport.

    Every daily/weekly/monthly period repeats the same title/subtitle/author/links for
    each ranked book, which made the bundle grow ~200KB per retained period. Static
    fields move to a shared ``catalog`` keyed by book id, and the rising/new lists
    reference ranking rows by id when the row is present in the same period.
    The dashboard re-hydrates this shape right after decryption (see ``hydratePayload``).
    """
    periods = latest_payload.get("periods")
    if not isinstance(periods, dict):
        return latest_payload

    catalog: dict[str, dict[str, Any]] = {}

    def strip(item: dict[str, Any]) -> dict[str, Any]:
        bid = item.get("id")
        if not bid:
            return item
        if bid not in catalog:
            catalog[bid] = {k: item[k] for k in CATALOG_FIELDS if k in item}
        return {k: v for k, v in item.items() if k not in CATALOG_FIELDS}

    compact_periods: dict[str, Any] = {}
    for gran, bucket in periods.items():
        items_out: dict[str, Any] = {}
        for p_key, p_obj in (bucket.get("items") or {}).items():
            p_new = dict(p_obj)
            rankings = p_obj.get("rankings") or []
            ranking_ids = {r.get("id") for r in rankings}
            p_new["rankings"] = [strip(r) for r in rankings]
            for list_key in PERIOD_LIST_FIELDS:
                if list_key not in p_obj:
                    continue
                p_new[list_key] = [
                    r["id"] if r.get("id") in ranking_ids else strip(r)
                    for r in (p_obj.get(list_key) or [])
                ]
            items_out[p_key] = p_new
        compact_periods[gran] = {**bucket, "items": items_out}

    return {**latest_payload, "periods": compact_periods, "catalog": catalog, "compact": 1}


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
    compact = compact_latest_payload(latest_payload)
    for category in CATEGORIES:
        if category != "it" and isinstance(latest_payload.get(category), dict):
            compact = {**compact, category: compact_latest_payload(latest_payload[category])}
    write_encrypted_json(latest_path, compact, password)
    write_encrypted_json(history_path, history_payload, password)
    return latest_path, history_path


def drop_pre_daily_list_history(history: dict[str, Any]) -> dict[str, Any]:
    """Drop snapshots written before the stores' daily lists were used.

    Those "days" were weekly or rolling-7-day lists collected every day, so they cannot be
    mixed with daily-list days. Book metadata is kept; day/week snapshots and rollups go.
    """
    if not history or history.get("sources") == HISTORY_SOURCES:
        return history
    empty_rollups = {"weekly": {}, "monthly": {}}
    out = {**history, "days": [], "weeks": [], "months": [], "archived_rollups": empty_rollups, "sources": HISTORY_SOURCES}
    if isinstance(history.get("exam"), dict):
        out["exam"] = {**history["exam"], "days": [], "archived_rollups": empty_rollups, "sources": HISTORY_SOURCES}
    return out


def load_existing_history(history_path: Path | str, password: str) -> dict[str, Any]:
    p = Path(history_path)
    if not p.exists():
        return {"version": 2, "days": [], "book_meta": {}, "archived_rollups": {"weekly": {}, "monthly": {}}}
    return read_encrypted_json(p, password)
