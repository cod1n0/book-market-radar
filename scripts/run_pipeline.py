"""Main pipeline: crawl 3 bookstores -> merge with 365-day history & period rollups -> write AES-256-GCM bundles.

Each run collects yesterday's daily lists (the day snapshot) and, when missing, the stores'
weekly lists for the latest finished Monday–Sunday week (plus up to ``--backfill-weeks``
earlier weeks not yet in the history), and the monthly lists of the latest finished month
once the sales day is 5+ days past its end (plus up to ``--backfill-months`` earlier months).

The computer-exam ("exam") and all-subject 종합 ("overall") categories are collected the same
way, each with its own history under ``history["exam"]`` / ``history["overall"]``. Only
"overall" also goes into the latest (dashboard) bundle; the exam category is history only.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from build_dataset import (  # noqa: E402
    build_datasets,
    drop_pre_daily_list_history,
    load_existing_history,
    load_watchlist,
    save_encrypted_outputs,
)
from crawl_bookstores import (  # noqa: E402
    EXTRA_CATEGORIES,
    crawl_all,
    crawl_month,
    crawl_week,
    is_month_final,
    latest_complete_week_start,
    latest_finished_month,
)


def _periods_to_crawl(stored: list[dict[str, Any]], latest: date, backfill: int, step: Any) -> list[date]:
    """Period starts to fetch, oldest first: the latest until every store has it, older ones if missing."""
    have = {x.get("start"): x for x in stored}
    todo: list[date] = []
    for back in range(max(backfill, 0), -1, -1):
        start = step(latest, back)
        snap = have.get(start.isoformat())
        if snap is None:
            todo.append(start)
        elif snap.get("final") is False:
            todo.append(start)  # provisional month: fetch again until it has settled
        elif back == 0 and not all(st.get("ok") for st in (snap.get("status") or {}).values()):
            todo.append(start)
    return todo


def _months_back(month: date, n: int) -> date:
    index = month.year * 12 + month.month - 1 - n
    return date(index // 12, index % 12 + 1, 1)


def months_to_crawl(history: dict[str, Any], data_date: date, backfill_months: int) -> list[date]:
    """First days of the months whose monthly lists to fetch this run, oldest first.

    The latest finished month is fetched as soon as it ends, and again every run until it is
    final (5+ days past its end) and every store has it.
    """
    return _periods_to_crawl(history.get("months") or [], latest_finished_month(data_date), backfill_months, _months_back)


def weeks_to_crawl(history: dict[str, Any], data_date: date, backfill_weeks: int) -> list[date]:
    """Mondays of the weeks whose weekly lists to fetch this run, oldest first.

    The latest finished week is fetched until every store has published it; earlier weeks
    (back to ``backfill_weeks``) only when the history has no snapshot for them.
    """
    return _periods_to_crawl(
        history.get("weeks") or [],
        latest_complete_week_start(data_date),
        backfill_weeks,
        lambda ws, n: ws - timedelta(weeks=n),
    )


# Categories built into the latest (dashboard) bundle besides IT. "exam" stays in the history only.
LATEST_CATEGORIES = ("overall",)


def _period_crawls(category: str, history: dict[str, Any], data_date: date, args: argparse.Namespace) -> tuple[list, list]:
    """A category's weekly and monthly store lists to add this run."""
    weekly = [
        crawl_week(ws, limit=args.limit, category=category)
        for ws in weeks_to_crawl(history, data_date, args.backfill_weeks)
    ]
    monthly = [
        crawl_month(m, limit=args.limit, final=is_month_final(m, data_date), category=category)
        for m in months_to_crawl(history, data_date, args.backfill_months)
    ]
    return weekly, monthly


def main() -> int:
    parser = argparse.ArgumentParser(description="Run 3-bookstore IT radar crawl and encrypted build.")
    parser.add_argument("--limit", type=int, default=300, help="Top N books per bookstore (default: 300)")
    parser.add_argument(
        "--exam-limit",
        type=int,
        default=300,
        help="Top N computer-exam books per bookstore, a separate category (0 disables)",
    )
    parser.add_argument(
        "--overall-limit",
        type=int,
        default=300,
        help="Top N all-subject 종합 bestsellers per bookstore, collected into the history (0 disables)",
    )
    parser.add_argument(
        "--backfill-weeks",
        type=int,
        default=8,
        help="Also fetch this many earlier weeks' weekly lists when they are missing (default: 8)",
    )
    parser.add_argument(
        "--backfill-months",
        type=int,
        default=6,
        help="Also fetch this many earlier months' monthly lists when they are missing (default: 6)",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=ROOT_DIR / "docs" / "data",
        help="Output directory for encrypted JSON bundles",
    )
    parser.add_argument(
        "--watchlist",
        type=Path,
        default=ROOT_DIR / "config" / "watchlist.json",
        help="Path to watchlist configuration JSON",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    password = os.environ.get("DASHBOARD_PASSWORD", "").strip()
    if not password:
        logging.error("DASHBOARD_PASSWORD environment variable is required.")
        return 1

    history_path = args.data_dir / "history.enc.json"
    try:
        existing_history = load_existing_history(history_path, password)
    except Exception as exc:
        # Never silently start over: a wrong password or corrupted file would otherwise
        # overwrite the accumulated history with a single day and commit it.
        logging.error(
            "Could not decrypt existing history (%s); aborting without overwriting bundles. "
            "Check DASHBOARD_PASSWORD or restore history.enc.json from git history.",
            type(exc).__name__,
        )
        return 3
    # One-time reset: history before the switch to daily lists holds weekly/rolling lists.
    if existing_history.get("days") and existing_history.get("sources") is None:
        logging.warning("Dropping %d snapshot days collected from weekly/rolling lists.", len(existing_history["days"]))
    existing_history = drop_pre_daily_list_history(existing_history)

    crawl_result = crawl_all(limit=args.limit, exam_limit=args.exam_limit, overall_limit=args.overall_limit)
    ok_stores = [name for name, st in crawl_result["status"].items() if st["ok"]]
    if not ok_stores:
        logging.error("All 3 bookstores failed to return data; aborting without overwriting bundles.")
        return 2

    data_date = date.fromisoformat(crawl_result["date_kst"])
    weekly_crawls, monthly_crawls = _period_crawls("it", existing_history, data_date, args)

    watchlist = load_watchlist(args.watchlist)
    latest_payload, updated_history = build_datasets(
        crawl_result,
        history=existing_history,
        watchlist=watchlist,
        weekly_crawls=weekly_crawls,
        monthly_crawls=monthly_crawls,
    )

    # Other categories: each with its own history under history[category], built like IT.
    extra_status: list[tuple[str, str, dict[str, Any]]] = []
    for category in EXTRA_CATEGORIES:
        day_crawl = crawl_result.get(category)
        prev = existing_history.get(category)
        if category == "exam" and prev and "weeks" not in prev:
            # One-time reset: the exam history before store weekly/monthly lists held Top 100
            # days, and YES24's "exam" daily list was its whole 수험서 category.
            logging.warning("Dropping the old exam history (%d days).", len(prev.get("days") or []))
            prev = None
        if day_crawl is not None:
            extra_status += [(category, n, st) for n, st in day_crawl["status"].items()]
        if day_crawl is None or not any(st["ok"] for st in day_crawl["status"].values()):
            # Skip the category this run; its missing weeks/months are fetched on the next one.
            logging.warning("%s daily lists unavailable this run; keeping the previous history.", category)
            if prev:
                updated_history[category] = prev
            continue
        weekly, monthly = _period_crawls(category, prev or {}, data_date, args)
        for wc in weekly:
            extra_status += [(f"{category[:2]} wk {wc['week_start']}", n, st) for n, st in wc["status"].items()]
        for mc in monthly:
            extra_status += [(f"{category[:2]} mo {mc['month_start'][:7]}", n, st) for n, st in mc["status"].items()]
        cat_latest, cat_history = build_datasets(
            day_crawl,
            history=prev,
            watchlist=watchlist,
            category=category,
            weekly_crawls=weekly,
            monthly_crawls=monthly,
        )
        updated_history[category] = cat_history
        if category in LATEST_CATEGORIES:
            latest_payload[category] = cat_latest

    latest_path, hist_path = save_encrypted_outputs(
        latest_payload,
        updated_history,
        data_dir=args.data_dir,
        password=password,
    )

    # Log only aggregate non-sensitive metrics (NEVER log password or plaintext book contents)
    kpi = latest_payload["kpi"]
    periods = latest_payload.get("periods") or {}
    logging.info(
        "Data date (KST): %s | History days: %d | Periods (D/W/M): %d/%d/%d",
        latest_payload["date_kst"],
        latest_payload["history_days_count"],
        len((periods.get("daily") or {}).get("order") or []),
        len((periods.get("weekly") or {}).get("order") or []),
        len((periods.get("monthly") or {}).get("order") or []),
    )
    store_status = [("it", n, st) for n, st in crawl_result["status"].items()]
    for wc in weekly_crawls:
        store_status += [(f"wk {wc['week_start']}", n, st) for n, st in wc["status"].items()]
    for mc in monthly_crawls:
        store_status += [(f"mo {mc['month_start'][:7]}", n, st) for n, st in mc["status"].items()]
    store_status += extra_status
    for category, store_name, st in store_status:
        logging.info(
            "Store %-4s / %-6s | ok=%s | count=%3d | elapsed=%.2fs | err=%s",
            category,
            store_name,
            st["ok"],
            st["count"],
            st["elapsed_sec"],
            st["error"],
        )
    logging.info(
        "Unified books: %d | 3-store overlap: %d | 2+ overlap: %d | watched: %d",
        kpi["total_unique_books"],
        kpi["three_store_overlap"],
        kpi["two_plus_overlap"],
        kpi["watched_count"],
    )
    for category in EXTRA_CATEGORIES:
        hist = updated_history.get(category) or {}
        logging.info(
            "%s history: days %d | weeks %d | months %d",
            category,
            len(hist.get("days") or []),
            len(hist.get("weeks") or []),
            len(hist.get("months") or []),
        )
    logging.info("Encrypted outputs written: %s (%d B), %s (%d B)", latest_path.name, latest_path.stat().st_size, hist_path.name, hist_path.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
