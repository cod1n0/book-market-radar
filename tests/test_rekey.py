"""Tests for scripts/rekey.py."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from crypto_utils import read_encrypted_json, write_encrypted_json  # noqa: E402
from rekey import rekey  # noqa: E402


class TestRekey(unittest.TestCase):
    def _setup(self, tmp: str, password: str) -> Path:
        d = Path(tmp)
        write_encrypted_json(d / "history.enc.json", {"days": [1, 2, 3]}, password)
        write_encrypted_json(d / "latest.enc.json", {"date_kst": "2026-12-02"}, password)
        return d

    def test_rekey_moves_both_bundles_to_new_password(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = self._setup(tmp, "old-pw")
            self.assertEqual(rekey(d, "old-pw", "new-pw"), 0)
            self.assertEqual(read_encrypted_json(d / "history.enc.json", "new-pw"), {"days": [1, 2, 3]})
            self.assertEqual(read_encrypted_json(d / "latest.enc.json", "new-pw"), {"date_kst": "2026-12-02"})
            # running again is a no-op
            before = (d / "history.enc.json").read_bytes()
            self.assertEqual(rekey(d, "old-pw", "new-pw"), 0)
            self.assertEqual((d / "history.enc.json").read_bytes(), before)

    def test_wrong_old_password_changes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = self._setup(tmp, "old-pw")
            before = {n: (d / n).read_bytes() for n in ("history.enc.json", "latest.enc.json")}
            self.assertEqual(rekey(d, "typo-pw", "new-pw"), 2)
            for n, b in before.items():
                self.assertEqual((d / n).read_bytes(), b)


if __name__ == "__main__":
    unittest.main()
