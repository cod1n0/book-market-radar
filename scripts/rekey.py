"""Re-encrypt the published bundles with a new dashboard password.

Reads OLD_DASHBOARD_PASSWORD and DASHBOARD_PASSWORD from the environment, decrypts
docs/data/latest.enc.json and docs/data/history.enc.json with the old password and
writes them back encrypted with the new one. A file that already opens with the new
password is left untouched, so running this twice is harmless.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from crypto_utils import read_encrypted_json, write_encrypted_json  # noqa: E402

BUNDLES = ("history.enc.json", "latest.enc.json")


def rekey(data_dir: Path, old_password: str, new_password: str) -> int:
    # Decrypt everything first so a wrong old password changes nothing at all.
    pending: list[tuple[Path, object]] = []
    for name in BUNDLES:
        path = data_dir / name
        if not path.exists():
            logging.info("%s: not found, skipping", name)
            continue
        try:
            read_encrypted_json(path, new_password)
            logging.info("%s: already encrypted with the new password, skipping", name)
            continue
        except Exception:
            pass
        try:
            payload = read_encrypted_json(path, old_password)
        except Exception as exc:
            logging.error(
                "%s: opens with neither the old nor the new password (%s). Nothing was changed.",
                name,
                type(exc).__name__,
            )
            return 2
        pending.append((path, payload))

    for path, payload in pending:
        write_encrypted_json(path, payload, new_password)
        logging.info("%s: re-encrypted with the new password", path.name)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Re-encrypt dashboard bundles with a new password.")
    parser.add_argument("--data-dir", type=Path, default=ROOT_DIR / "docs" / "data")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    old_password = os.environ.get("OLD_DASHBOARD_PASSWORD", "").strip()
    new_password = os.environ.get("DASHBOARD_PASSWORD", "").strip()
    if not old_password or not new_password:
        logging.error("Both OLD_DASHBOARD_PASSWORD and DASHBOARD_PASSWORD must be set.")
        return 1
    return rekey(args.data_dir, old_password, new_password)


if __name__ == "__main__":
    raise SystemExit(main())
