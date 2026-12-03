"""Main pipeline: crawl 3 bookstores -> merge with 365-day history & period rollups -> write AES-256-GCM bundles."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from build_dataset import (  # noqa: E402
    build_datasets,
    load_existing_history,
    load_watchlist,
    save_encrypted_outputs,
)
from crawl_bookstores import crawl_all  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Run 3-bookstore IT radar crawl and encrypted build.")
    parser.add_argument("--limit", type=int, default=300, help="Top N books per bookstore (default: 300)")
    parser.add_argument(
        "--exam-limit",
        type=int,
        default=100,
        help="Top N computer-exam books per bookstore, shown as a separate category (0 disables)",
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

    crawl_result = crawl_all(limit=args.limit, exam_limit=args.exam_limit)
    ok_stores = [name for name, st in crawl_result["status"].items() if st["ok"]]
    if not ok_stores:
        logging.error("All 3 bookstores failed to return data; aborting without overwriting bundles.")
        return 2

    watchlist = load_watchlist(args.watchlist)
    latest_payload, updated_history = build_datasets(
        crawl_result,
        history=existing_history,
        watchlist=watchlist,
    )

    # Computer-exam books: a separate category with its own history under history["exam"].
    exam_crawl = crawl_result.get("exam")
    prev_exam_history = existing_history.get("exam")
    if exam_crawl and any(st["ok"] for st in exam_crawl["status"].values()):
        exam_latest, exam_history = build_datasets(
            exam_crawl,
            history=prev_exam_history,
            watchlist=watchlist,
            category="exam",
        )
        latest_payload["exam"] = exam_latest
        updated_history["exam"] = exam_history
    else:
        logging.warning("Computer-exam lists unavailable this run; keeping the previous exam history.")
        if prev_exam_history:
            updated_history["exam"] = prev_exam_history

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
        "Date (KST): %s | History days: %d | Periods (D/W/M): %d/%d/%d",
        latest_payload["date_kst"],
        latest_payload["history_days_count"],
        len((periods.get("daily") or {}).get("order") or []),
        len((periods.get("weekly") or {}).get("order") or []),
        len((periods.get("monthly") or {}).get("order") or []),
    )
    store_status = [("it", n, st) for n, st in crawl_result["status"].items()]
    store_status += [("exam", n, st) for n, st in ((exam_crawl or {}).get("status") or {}).items()]
    for category, store_name, st in store_status:
        logging.info(
            "Store %-4s/%-6s | ok=%s | count=%3d | elapsed=%.2fs | err=%s",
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
    if "exam" in latest_payload:
        logging.info("Exam category books: %d", latest_payload["exam"]["kpi"]["total_unique_books"])
    logging.info("Encrypted outputs written: %s (%d B), %s (%d B)", latest_path.name, latest_path.stat().st_size, hist_path.name, hist_path.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
