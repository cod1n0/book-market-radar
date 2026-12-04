"""3-bookstore (YES24, Kyobo, Aladin) Computer/IT bestseller crawler.

Daily run: each store's *daily* list for one sales day (the day before the run):
YES24 일별 베스트, Kyobo 온라인 일간, Aladin 어제 베스트. Three categories are collected
the same way: Computer/IT ("it"), computer exam-prep ("exam") and the all-subject 종합
베스트 of domestic books ("overall"). YES24 has no daily list below its 3rd category level,
so the exam category has no YES24 daily list (its weekly/monthly lists exist).

Weekly: each store's *weekly* list for one Monday–Sunday week. YES24 (전주 월~일) and
Aladin (월~일, numbered within the month) publish fixed calendar weeks; Kyobo's weekly
list is a rolling 7 days ending the day before ``ymw``, so it is requested with
``ymw`` = the Monday after the week to get the same Monday–Sunday window.

Monthly: each store's *monthly* list for one finished calendar month (YES24 월별 베스트,
Kyobo 월간 ``period=003``, Aladin 월간 베스트). YES24's current month keeps accumulating, so
a month is collected once it has ended, and fetched again until the sales day is 5+ days
past its end (until then it is marked provisional).

Every list is checked against the date the store says it covers; a store that has not
published the requested day/week yet returns an empty list instead of another period.
Each store runs in an isolated try/except block so one failure never breaks the run.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import date, datetime, timezone, timedelta
from typing import Any

import requests
from bs4 import BeautifulSoup

KST = timezone(timedelta(hours=9))

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
}

logger = logging.getLogger(__name__)

# Category sources per store. "exam" = computer certification/exam-prep books,
# "overall" = the all-subject bestseller of domestic books (종합).
# YES24: IT 모바일 / 수험서 자격증 > 컴퓨터 수험서 / 국내도서
YES24_CATEGORIES = {"it": "001001003", "exam": "001001015025", "overall": "001"}
# YES24 answers a daily list below the 3rd category level with its parent's list.
YES24_NO_DAILY = {"exam"}
# Kyobo: 컴퓨터/IT / 컴퓨터/IT > 컴퓨터 수험서 / 종합 (no category code)
KYOBO_CATEGORIES = {"it": "33", "exam": "3328", "overall": ""}
KYOBO_EXAM_CLST_PREFIX = KYOBO_CATEGORIES["exam"]
# Aladin: 컴퓨터/모바일 / 수험서·자격증 > 컴퓨터 활용능력 / 종합
ALADIN_CATEGORIES = {"it": "351", "exam": "35777", "overall": "0"}
ALADIN_IT_CID = ALADIN_CATEGORIES["it"]


class PeriodUnavailable(Exception):
    """The store has not published the requested day/week (or returned a different one)."""


def data_date_for_run(now: datetime | None = None) -> date:
    """Sales day a run collects: yesterday in KST (all three daily lists cover the previous day)."""
    now = now or datetime.now(KST)
    return now.astimezone(KST).date() - timedelta(days=1)


def week_start_of(d: date) -> date:
    return d - timedelta(days=d.weekday())


def latest_complete_week_start(data_date: date) -> date:
    """Monday of the latest Monday–Sunday week that ended on or before ``data_date``."""
    sunday = data_date - timedelta(days=(data_date.weekday() + 1) % 7)
    return sunday - timedelta(days=6)


def aladin_week_params(week_start: date) -> tuple[int, int, int]:
    """(Year, Month, Week) Aladin uses for a Monday–Sunday week.

    Aladin numbers weeks within a month, the week holding the 1st being week 1, and lists a
    week that spans two months under both (e.g. 2026-10 week 5 == 2026-11 week 1). Use the
    month of the Sunday.
    """
    sunday = week_start + timedelta(days=6)
    first = sunday.replace(day=1)
    return sunday.year, sunday.month, (sunday.day - 1 + first.weekday()) // 7 + 1


def _clean_text(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def _parse_int(text: str | None) -> int | None:
    if text is None:
        return None
    digits = re.sub(r"[^\d]", "", str(text))
    return int(digits) if digits else None


def _parse_float(text: str | None) -> float | None:
    if text is None:
        return None
    m = re.search(r"\d+(?:\.\d+)?", str(text))
    return float(m.group(0)) if m else None


def _normalize_date(raw: str | None) -> str:
    """Normalize Korean date strings like '2026년 08월', '20260805', '2026.08.05' -> 'YYYY-MM-DD' or 'YYYY-MM'."""
    s = _clean_text(raw)
    if not s:
        return ""
    m = re.match(r"^(\d{4})(\d{2})(\d{2})$", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.search(r"(\d{4})\s*[년.\-/]\s*(\d{1,2})\s*[월.\-/]\s*(\d{1,2})", s)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.search(r"(\d{4})\s*[년.\-/]\s*(\d{1,2})", s)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}"
    return s


def _isbn10_to_13(isbn10: str) -> str | None:
    """Convert valid numeric 10-char ISBN (9 digits + check char) to ISBN-13."""
    s = re.sub(r"[^0-9Xx]", "", isbn10 or "")
    if len(s) != 10 or not s[:9].isdigit():
        return None
    core = "978" + s[:9]
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(core))
    check = (10 - (total % 10)) % 10
    return core + str(check)


def _normalize_isbn13(raw: str | None) -> str | None:
    if not raw:
        return None
    digits = re.sub(r"[^0-9Xx]", "", str(raw))
    if len(digits) == 13 and digits.isdigit() and digits.startswith(("978", "979")):
        return digits
    if len(digits) == 10:
        return _isbn10_to_13(digits)
    return None


def _make_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(DEFAULT_HEADERS)
    return session


def _get_with_retry(
    session: requests.Session,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: int = 20,
    retries: int = 3,
) -> requests.Response:
    last_exc: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            resp = session.get(url, headers=headers, timeout=timeout)
            resp.raise_for_status()
            return resp
        except Exception as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(1.2 * attempt)
    assert last_exc is not None
    raise last_exc


def _check_period(day: date | None, week_start: date | None, month: date | None) -> None:
    if sum(x is not None for x in (day, week_start, month)) != 1:
        raise ValueError("pass exactly one of day / week_start / month")


def _yes24_selected(soup: BeautifulSoup, sel_id: str) -> int | None:
    opt = soup.select_one(f"select#{sel_id} option[selected]")
    return _parse_int(opt.get("value")) if opt else None


def _yes24_week_no(soup: BeautifulSoup, week_start: date) -> str | None:
    """weekNo whose option label starts with the week's Monday, e.g. "11월 23일 ~ 11월 29일"."""
    want = (week_start.month, week_start.day)
    for opt in soup.select("select#scope_week option"):
        m = re.match(r"^(\d{1,2})월\s*(\d{1,2})일", _clean_text(opt.get_text()))
        if m and (int(m.group(1)), int(m.group(2))) == want:
            return (opt.get("value") or "").strip() or None
    return None


YES24_CONTENTS_URL = (
    "https://www.yes24.com/product/category/BestSellerContents?categoryNumber={cat}&goodsStatGb=06"
)


def crawl_yes24(
    limit: int = 300,
    category: str = "it",
    *,
    day: date | None = None,
    week_start: date | None = None,
    month: date | None = None,
) -> list[dict[str, Any]]:
    """Crawl YES24 일별 (``day``), 주별 (``week_start``) or 월별 (``month``) 베스트.

    Uses the list fragment the bestseller pages load (``BestSellerContents``), which honours
    past years, and checks the year/month/day/week it says it shows: YES24 answers a period
    it does not have with its latest one.
    """
    _check_period(day, week_start, month)
    if day is not None and category in YES24_NO_DAILY:
        raise PeriodUnavailable(f"YES24 has no daily list for the {category} category")
    category_number = YES24_CATEGORIES[category]
    session = _make_session()
    page_size = 100
    pages = max(1, (limit + page_size - 1) // page_size)
    books: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    base = YES24_CONTENTS_URL.format(cat=category_number)
    if day is not None:
        list_url = f"{base}&bestType=DAY_BESTSELLER&type=day&saleYear={day.year}&saleMonth={day.month}&saleDts={day.isoformat()}"
        expect = {"scope_year": day.year, "scope_month": day.month, "scope_day": day.day}
    elif month is not None:
        list_url = f"{base}&bestType=MONTH_BESTSELLER&type=month&saleYear={month.year}&saleMonth={month.month}"
        expect = {"scope_year": month.year, "scope_month": month.month}
    else:
        # YES24 files a week under the year of its Sunday; read that year's week selector
        # to find the weekNo (e.g. 1196 = "11월 23일 ~ 11월 29일").
        sunday = week_start + timedelta(days=6)  # type: ignore[operator]
        probe = _get_with_retry(session, f"{base}&bestType=WEEK_BESTSELLER&type=week&saleYear={sunday.year}&pageNumber=1&pageSize=1")
        week_no = _yes24_week_no(BeautifulSoup(probe.text, "lxml"), week_start)  # type: ignore[arg-type]
        if not week_no:
            raise PeriodUnavailable(f"YES24 has no weekly list for the week of {week_start}")
        list_url = f"{base}&bestType=WEEK_BESTSELLER&type=week&saleYear={sunday.year}&weekNo={week_no}"
        expect = {"scope_year": sunday.year, "scope_week": int(week_no)}

    for page in range(1, pages + 1):
        url = f"{list_url}&pageNumber={page}&pageSize={page_size}"
        resp = _get_with_retry(session, url)
        soup = BeautifulSoup(resp.text, "lxml")
        if page == 1:
            shown = {k: _yes24_selected(soup, k) for k in expect}
            if shown != expect:
                raise PeriodUnavailable(f"YES24 list shows {shown}, not {expect}")
        items = soup.select("#yesBestList > li[data-goods-no]")
        if not items:
            items = soup.select("#yesBestList > li")
        if not items:
            break

        for idx, li in enumerate(items, start=1):
            goods_no = (li.get("data-goods-no") or "").strip()
            name_el = li.select_one("a.gd_name")
            if not name_el:
                continue
            href = (name_el.get("href") or "").strip()
            if not goods_no:
                m = re.search(r"/goods/(\d+)", href)
                goods_no = m.group(1) if m else ""
            if goods_no and goods_no in seen_ids:
                continue
            if goods_no:
                seen_ids.add(goods_no)

            rank_el = li.select_one("em.ico.rank")
            rank = _parse_int(rank_el.get_text()) if rank_el else None
            if rank is None:
                rank = (page - 1) * page_size + idx

            title = _clean_text(name_el.get_text())
            sub_el = li.select_one("span.gd_nameE")
            subtitle = _clean_text(sub_el.get_text()) if sub_el else ""

            auth_el = li.select_one("span.info_auth")
            author = _clean_text(auth_el.get_text()) if auth_el else ""
            author = re.sub(r"\s*(저|역|편저|감수|글|그림)\s*$", "", author).strip()

            pub_el = li.select_one("span.info_pub a") or li.select_one("span.info_pub")
            publisher = _clean_text(pub_el.get_text()) if pub_el else ""

            date_el = li.select_one("span.info_date")
            pub_date = _normalize_date(date_el.get_text() if date_el else "")

            sales_el = li.select_one("span.saleNum")
            sales_index = _parse_int(sales_el.get_text()) if sales_el else None

            rating_el = li.select_one("span.rating_grade em.yes_b")
            rating = _parse_float(rating_el.get_text()) if rating_el else None

            rev_el = li.select_one("span.rating_rvCount em.txC_blue")
            review_count = _parse_int(rev_el.get_text()) if rev_el else None

            book_url = (
                f"https://www.yes24.com{href}"
                if href.startswith("/")
                else (href or f"https://www.yes24.com/product/goods/{goods_no}")
            )

            books.append(
                {
                    "store": "yes24",
                    "rank": rank,
                    "title": title,
                    "subtitle": subtitle,
                    "author": author,
                    "publisher": publisher,
                    "pub_date": pub_date,
                    "sales_index": sales_index,
                    "rating": rating,
                    "review_count": review_count,
                    "product_id": goods_no,
                    "url": book_url,
                    "isbn": None,
                }
            )
            if len(books) >= limit:
                break

        if len(books) >= limit:
            break
        time.sleep(0.4)

    books.sort(key=lambda x: x["rank"])
    return books[:limit]


def crawl_kyobo(
    limit: int = 300,
    category: str = "it",
    *,
    day: date | None = None,
    week_start: date | None = None,
    month: date | None = None,
) -> list[dict[str, Any]]:
    """Crawl Kyobo online bestsellers (Computer/IT ``33`` or its computer-exam ``3328``).

    ``day``: 일간 list for that sales day (period=001, ymw=day).
    ``week_start``: 주간 list for that Monday–Sunday week. Kyobo's weekly list covers the 7
    days before ``ymw``, so ymw = the following Monday.
    ``month``: 월간 list for that calendar month (period=003, ymw=YYYYMM; finished months only).
    """
    _check_period(day, week_start, month)
    clst_code = KYOBO_CATEGORIES[category]
    if day is not None:
        period, ymw = "001", day.strftime("%Y%m%d")
        expected_ymw = ymw
    elif month is not None:
        period, ymw = "003", month.strftime("%Y%m")
        expected_ymw = ymw
    else:
        week_end = week_start + timedelta(days=6)  # type: ignore[operator]
        period, ymw = "002", (week_end + timedelta(days=1)).strftime("%Y%m%d")
        expected_ymw = week_start.strftime("%Y%m%d") + week_end.strftime("%Y%m%d")  # type: ignore[union-attr]
    session = _make_session()
    per_page = 50
    pages = max(1, (limit + per_page - 1) // per_page)
    books: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    api_headers = {
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://product.kyobobook.co.kr/category/KOR/33",
    }

    for page in range(1, pages + 1):
        url = (
            "https://product.kyobobook.co.kr/api/gw/best/best-seller/online"
            f"?page={page}&per={per_page}&period={period}&ymw={ymw}"
            "&dsplDvsnCode=001&dsplTrgtDvsnCode=004"
            f"&saleCmdtDvsnCode=KOR&saleCmdtClstCode={clst_code}"
        )
        resp = _get_with_retry(session, url, headers=api_headers)
        data = resp.json()
        items = (data.get("data") or {}).get("bestSeller") or []
        if not items:
            break
        # Kyobo answers a day/week it has not published with its latest list; reject that.
        shown = str(items[0].get("ymw") or "")
        if shown and shown != expected_ymw:
            raise PeriodUnavailable(f"Kyobo list covers {shown}, not {expected_ymw}")

        for idx, item in enumerate(items, start=1):
            sale_id = str(item.get("saleCmdtid") or item.get("saleCmdtId") or "").strip()
            if sale_id and sale_id in seen_ids:
                continue
            if sale_id:
                seen_ids.add(sale_id)

            # rowNum is the position in the requested list; prstRnkn is the rank within the
            # whole Computer/IT category even on a sub-category list (equal on the "33" list).
            rank = (
                _parse_int(item.get("rowNum"))
                or _parse_int(item.get("prstRnkn"))
                or ((page - 1) * per_page + idx)
            )
            title = _clean_text(item.get("cmdtName"))
            author = _clean_text(item.get("chrcName"))
            publisher = _clean_text(item.get("pbcmName"))
            pub_date = _normalize_date(item.get("rlseDate") or item.get("ppbkRlseDate"))
            isbn = _normalize_isbn13(item.get("cmdtCode"))
            rating = _parse_float(item.get("buyRevwRvgr"))
            review_count = _parse_int(item.get("buyRevwNumc"))
            book_url = (
                f"https://product.kyobobook.co.kr/detail/{sale_id}"
                if sale_id
                else ""
            )

            books.append(
                {
                    "store": "kyobo",
                    "rank": rank,
                    "title": title,
                    "subtitle": "",
                    "author": author,
                    "publisher": publisher,
                    "pub_date": pub_date,
                    "rating": rating,
                    "review_count": review_count,
                    "product_id": sale_id,
                    "url": book_url,
                    "isbn": isbn,
                    # Kyobo's own sub-category code; "3328…" marks a computer-exam book.
                    "category_code": str(item.get("saleCmdtClstCode") or ""),
                }
            )
            if len(books) >= limit:
                break

        if len(books) >= limit:
            break
        time.sleep(0.35)

    books.sort(key=lambda x: x["rank"])
    return books[:limit]


def crawl_aladin(
    limit: int = 300,
    category: str = "it",
    *,
    day: date | None = None,
    week_start: date | None = None,
    month: date | None = None,
) -> list[dict[str, Any]]:
    """Crawl an Aladin category's 어제 베스트 (``day``), 주간 (``week_start``) or 월간 (``month``) 베스트.

    Aladin's daily list is always "yesterday" and has no date parameter, so ``day`` must be
    yesterday.
    """
    _check_period(day, week_start, month)
    cid = ALADIN_CATEGORIES[category]
    if day is not None:
        if day != data_date_for_run():
            raise PeriodUnavailable("Aladin's daily list only covers yesterday")
        url_template = (
            "https://www.aladin.co.kr/shop/common/wbest.aspx?BestType=DailyBest&BranchType=1"
            f"&CID={cid}" "&page={page}&cnt={per_page}"
        )
    elif month is not None:
        url_template = (
            "https://www.aladin.co.kr/shop/common/wbest.aspx?BestType=MonthlyBest&BranchType=1"
            f"&CID={cid}&Year={month.year}&Month={month.month}" "&page={page}&cnt={per_page}"
        )
    else:
        y, m, w = aladin_week_params(week_start)  # type: ignore[arg-type]
        url_template = (
            "https://www.aladin.co.kr/shop/common/wbest.aspx?BestType=Bestseller&BranchType=1"
            f"&CID={cid}&Year={y}&Month={m}&Week={w}" "&page={page}&cnt={per_page}"
        )
    session = _make_session()
    per_page = 50
    pages = max(1, (limit + per_page - 1) // per_page)
    books: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for page in range(1, pages + 1):
        url = url_template.format(page=page, per_page=per_page)
        resp = _get_with_retry(session, url)
        soup = BeautifulSoup(resp.text, "lxml")
        boxes = soup.select("div.ss_book_box")
        if not boxes:
            break

        for idx, box in enumerate(boxes, start=1):
            item_id = (box.get("itemid") or box.get("itemId") or "").strip()
            title_el = box.select_one("a.bo3")
            if not title_el:
                continue
            href = (title_el.get("href") or "").strip()
            if not item_id:
                m = re.search(r"ItemId=(\d+)", href, re.I)
                item_id = m.group(1) if m else ""
            if item_id and item_id in seen_ids:
                continue
            if item_id:
                seen_ids.add(item_id)

            # Rank is shown in the first centered div e.g. "1."
            rank = None
            for div in box.select("td div"):
                txt = _clean_text(div.get_text())
                m_rank = re.match(r"^(\d+)\.$", txt)
                if m_rank:
                    rank = int(m_rank.group(1))
                    break
            if rank is None:
                rank = (page - 1) * per_page + idx

            title = _clean_text(title_el.get_text())
            subtitle = ""
            sub_el = title_el.find_next_sibling("span", class_="ss_f_g2")
            if sub_el:
                subtitle = _clean_text(sub_el.get_text()).lstrip("- ").strip()

            # Parse author | publisher | date from the <li> right after title <li>
            author = ""
            publisher = ""
            pub_date = ""
            title_li = title_el.find_parent("li")
            meta_li = title_li.find_next_sibling("li") if title_li else None
            if meta_li:
                meta_text = _clean_text(meta_li.get_text())
                parts = [p.strip() for p in meta_text.split("|")]
                if len(parts) >= 3:
                    author = re.sub(r"\s*\((지은이|옮긴이|엮은이|그림|감수)[^)]*\)", "", parts[0]).strip()
                    publisher = parts[1].strip()
                    pub_date = _normalize_date(parts[2])
                elif len(parts) == 2:
                    author = re.sub(r"\s*\((지은이|옮긴이|엮은이)[^)]*\)", "", parts[0]).strip()
                    pub_date = _normalize_date(parts[1])

            sales_el = box.select_one("span.sales_point")
            sales_point = _parse_int(sales_el.get_text()) if sales_el else None

            rating_el = box.select_one("span.star_score")
            rating = _parse_float(rating_el.get_text()) if rating_el else None

            # Check if checkbox contains numeric ISBN10 (convertible to ISBN13)
            isbn = None
            chk = box.select_one("input[name^='chkCart.']")
            if chk:
                code = (chk.get("name") or "").split("chkCart.", 1)[-1].strip()
                isbn = _normalize_isbn13(code)

            book_url = (
                href
                if href.startswith("http")
                else f"https://www.aladin.co.kr/shop/wproduct.aspx?ItemId={item_id}"
            )

            books.append(
                {
                    "store": "aladin",
                    "rank": rank,
                    "title": title,
                    "subtitle": subtitle,
                    "author": author,
                    "publisher": publisher,
                    "pub_date": pub_date,
                    "sales_point": sales_point,
                    "rating": rating,
                    "product_id": item_id,
                    "url": book_url,
                    "isbn": isbn,
                }
            )
            if len(books) >= limit:
                break

        if len(books) >= limit:
            break
        time.sleep(0.4)

    books.sort(key=lambda x: x["rank"])
    return books[:limit]


def _crawl_category(
    category: str,
    limit: int,
    *,
    day: date | None = None,
    week_start: date | None = None,
    month: date | None = None,
) -> dict[str, Any]:
    """Run the 3 store crawlers for one category and one day/week in isolated try/except blocks."""
    crawlers = {
        "yes24": crawl_yes24,
        "kyobo": crawl_kyobo,
        "aladin": crawl_aladin,
    }
    results: dict[str, list[dict[str, Any]]] = {}
    status: dict[str, dict[str, Any]] = {}
    label = f"{category}/" + (f"day {day}" if day else f"week {week_start}" if week_start else f"month {month:%Y-%m}")

    for store, fn in crawlers.items():
        started = time.monotonic()
        fetched_at = datetime.now(KST).isoformat(timespec="seconds")
        try:
            items = fn(limit=limit, category=category, day=day, week_start=week_start, month=month)
            elapsed = round(time.monotonic() - started, 2)
            results[store] = items
            status[store] = {
                "ok": len(items) > 0,
                "count": len(items),
                "error": None if items else "No items returned",
                "fetched_at": fetched_at,
                "elapsed_sec": elapsed,
            }
            logger.info("[%s/%s] collected %d books in %.2fs", label, store, len(items), elapsed)
        except PeriodUnavailable as exc:
            elapsed = round(time.monotonic() - started, 2)
            logger.warning("[%s/%s] not published: %s", label, store, exc)
            results[store] = []
            status[store] = {
                "ok": False,
                "count": 0,
                "error": f"PeriodUnavailable: {exc}",
                "fetched_at": fetched_at,
                "elapsed_sec": elapsed,
            }
        except Exception as exc:
            elapsed = round(time.monotonic() - started, 2)
            logger.exception("[%s/%s] crawl failed: %s", label, store, exc)
            results[store] = []
            status[store] = {
                "ok": False,
                "count": 0,
                "error": f"{type(exc).__name__}: {exc}",
                "fetched_at": fetched_at,
                "elapsed_sec": elapsed,
            }

    return {
        "fetched_at": datetime.now(KST).isoformat(timespec="seconds"),
        "status": status,
        "stores": results,
    }


EXTRA_CATEGORIES = ("exam", "overall")


def crawl_all(
    limit: int = 300,
    exam_limit: int = 300,
    overall_limit: int = 300,
    *,
    day: date | None = None,
) -> dict[str, Any]:
    """Crawl one sales day's daily lists: IT at the top level, the other categories under
    ``"exam"`` and ``"overall"`` (a limit of 0 skips that category).

    ``day`` defaults to yesterday (KST), the day all three stores' daily lists cover.
    ``date_kst`` in the result is that sales day, not the run date.
    """
    day = day or data_date_for_run()
    result = _crawl_category("it", limit, day=day)
    result["date_kst"] = day.isoformat()
    for category, cat_limit in (("exam", exam_limit), ("overall", overall_limit)):
        if cat_limit > 0:
            extra = _crawl_category(category, cat_limit, day=day)
            extra["date_kst"] = result["date_kst"]
            result[category] = extra
    return result


MONTHLY_PUBLISH_LAG_DAYS = 5  # a month's lists count as final 5+ days after it ends


def month_end_of(month: date) -> date:
    return (month.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)


def latest_finished_month(data_date: date) -> date:
    """First day of the latest calendar month that ended on or before ``data_date``.

    YES24's 월별 베스트 keeps adding to the current month, so only finished months are used.
    """
    if month_end_of(data_date) == data_date:
        return data_date.replace(day=1)
    return (data_date.replace(day=1) - timedelta(days=1)).replace(day=1)


def is_month_final(month: date, data_date: date) -> bool:
    """A month's lists are final once the sales day is ``MONTHLY_PUBLISH_LAG_DAYS``+ days past its end
    (stores may still settle the last days); earlier fetches are provisional and fetched again."""
    return data_date >= month_end_of(month) + timedelta(days=MONTHLY_PUBLISH_LAG_DAYS)


def crawl_month(month: date, limit: int = 300, *, final: bool = True, category: str = "it") -> dict[str, Any]:
    """Crawl one category's monthly lists of the three stores for one finished calendar month."""
    month = month.replace(day=1)
    result = _crawl_category(category, limit, month=month)
    result["month_start"] = month.isoformat()
    result["month_end"] = month_end_of(month).isoformat()
    result["final"] = final
    return result


def crawl_week(week_start: date, limit: int = 300, *, category: str = "it") -> dict[str, Any]:
    """Crawl one category's weekly lists of the three stores for one Monday–Sunday week."""
    if week_start.weekday() != 0:
        raise ValueError(f"week_start must be a Monday: {week_start}")
    result = _crawl_category(category, limit, week_start=week_start)
    result["week_start"] = week_start.isoformat()
    result["week_end"] = (week_start + timedelta(days=6)).isoformat()
    return result


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    summary = crawl_all(limit=300)
    week = crawl_week(latest_complete_week_start(data_date_for_run()))
    parts = (("day/it", summary), ("day/exam", summary.get("exam") or {"status": {}}), ("week/it", week))
    for label, part in parts:
        for k, st in part["status"].items():
            print(f"{label}/{k}: ok={st['ok']} count={st['count']} elapsed={st['elapsed_sec']}s err={st['error']}")
