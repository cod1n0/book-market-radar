"""3-bookstore (YES24, Kyobo, Aladin) Computer/IT bestseller crawler.

Collects Top 300 Computer/IT books per bookstore, plus each store's computer-exam
(certification) list as a separate category, using list pages / public JSON endpoints.
Each store runs in an isolated try/except block so one failure never breaks the run.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timezone, timedelta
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

# Category sources per store. "exam" = computer certification/exam-prep books.
YES24_CATEGORIES = {"it": "001001003", "exam": "001001015025"}  # IT 모바일 / 수험서 자격증 > 컴퓨터 수험서
KYOBO_CATEGORIES = {"it": "33", "exam": "3328"}  # 컴퓨터/IT / 컴퓨터/IT > 컴퓨터 수험서
KYOBO_EXAM_CLST_PREFIX = KYOBO_CATEGORIES["exam"]
ALADIN_LIST_URLS = {
    # 컴퓨터/모바일 weekly bestseller
    "it": "https://www.aladin.co.kr/shop/common/wbest.aspx?BestType=Bestseller&BranchType=1&CID=351&page={page}&cnt={per_page}",
    # 수험서/자격증 > 컴퓨터 활용능력 has no bestseller page; list it by sales (SortOrder=2)
    "exam": (
        "https://www.aladin.co.kr/shop/wbrowse.aspx?CID=35777&BrowseTarget=List"
        "&ViewRowsCount={per_page}&ViewType=Detail&SortOrder=2&page={page}"
    ),
}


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


def crawl_yes24(limit: int = 300, category: str = "it") -> list[dict[str, Any]]:
    """Crawl a YES24 bestseller list (IT/Mobile or computer exam) directly from list pages."""
    category_number = YES24_CATEGORIES[category]
    session = _make_session()
    page_size = 100
    pages = max(1, (limit + page_size - 1) // page_size)
    books: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for page in range(1, pages + 1):
        url = (
            "https://www.yes24.com/Product/Category/BestSeller"
            f"?categoryNumber={category_number}&pageNumber={page}&pageSize={page_size}"
        )
        resp = _get_with_retry(session, url)
        soup = BeautifulSoup(resp.text, "lxml")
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


def crawl_kyobo(limit: int = 300, category: str = "it") -> list[dict[str, Any]]:
    """Crawl Kyobo online weekly bestsellers (Computer/IT ``33`` or its computer-exam ``3328``)."""
    clst_code = KYOBO_CATEGORIES[category]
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
            f"?page={page}&per={per_page}&period=002"
            "&dsplDvsnCode=001&dsplTrgtDvsnCode=004"
            f"&saleCmdtDvsnCode=KOR&saleCmdtClstCode={clst_code}"
        )
        resp = _get_with_retry(session, url, headers=api_headers)
        data = resp.json()
        items = (data.get("data") or {}).get("bestSeller") or []
        if not items:
            break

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


def crawl_aladin(limit: int = 300, category: str = "it") -> list[dict[str, Any]]:
    """Crawl Aladin Computer/Mobile bestsellers, or its computer-exam category by sales."""
    url_template = ALADIN_LIST_URLS[category]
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


def _crawl_category(category: str, limit: int) -> dict[str, Any]:
    """Run the 3 store crawlers for one category in isolated try/except blocks."""
    crawlers = {
        "yes24": crawl_yes24,
        "kyobo": crawl_kyobo,
        "aladin": crawl_aladin,
    }
    results: dict[str, list[dict[str, Any]]] = {}
    status: dict[str, dict[str, Any]] = {}

    for store, fn in crawlers.items():
        started = time.monotonic()
        fetched_at = datetime.now(KST).isoformat(timespec="seconds")
        try:
            items = fn(limit=limit, category=category)
            elapsed = round(time.monotonic() - started, 2)
            results[store] = items
            status[store] = {
                "ok": len(items) > 0,
                "count": len(items),
                "error": None if items else "No items returned",
                "fetched_at": fetched_at,
                "elapsed_sec": elapsed,
            }
            logger.info("[%s/%s] collected %d books in %.2fs", category, store, len(items), elapsed)
        except Exception as exc:
            elapsed = round(time.monotonic() - started, 2)
            logger.exception("[%s/%s] crawl failed: %s", category, store, exc)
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
        "date_kst": datetime.now(KST).strftime("%Y-%m-%d"),
        "status": status,
        "stores": results,
    }


def crawl_all(limit: int = 300, exam_limit: int = 100) -> dict[str, Any]:
    """Crawl the IT lists (top level) and the computer-exam lists (under ``"exam"``)."""
    result = _crawl_category("it", limit)
    exam = _crawl_category("exam", exam_limit) if exam_limit > 0 else None
    if exam is not None:
        exam["date_kst"] = result["date_kst"]  # keep both categories on the same snapshot day
        result["exam"] = exam
    return result

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    summary = crawl_all(limit=300)
    for label, part in (("it", summary), ("exam", summary.get("exam") or {"status": {}})):
        for k, st in part["status"].items():
            print(f"{label}/{k}: ok={st['ok']} count={st['count']} elapsed={st['elapsed_sec']}s err={st['error']}")
