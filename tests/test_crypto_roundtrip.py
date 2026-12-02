"""Round-trip tests for AES-256-GCM encryption between Python and Web Crypto API (Node.js)."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from crypto_utils import decrypt_json, encrypt_json  # noqa: E402


NODE_WEBCRYPTO_DECRYPT = r"""
const fs = require("fs");
const { webcrypto } = require("crypto");

async function main() {
  const input = JSON.parse(fs.readFileSync(0, "utf8"));
  const { envelope, password } = input;
  const enc = new TextEncoder();
  const fromB64 = (b64) => Uint8Array.from(Buffer.from(b64, "base64"));

  const salt = fromB64(envelope.salt);
  const iv = fromB64(envelope.iv);
  const ct = fromB64(envelope.ct);

  const keyMaterial = await webcrypto.subtle.importKey(
    "raw",
    enc.encode(password),
    "PBKDF2",
    false,
    ["deriveKey"]
  );
  const aesKey = await webcrypto.subtle.deriveKey(
    { name: "PBKDF2", salt, iterations: envelope.iter, hash: "SHA-256" },
    keyMaterial,
    { name: "AES-GCM", length: 256 },
    false,
    ["decrypt"]
  );
  const plainBuf = await webcrypto.subtle.decrypt(
    { name: "AES-GCM", iv },
    aesKey,
    ct
  );
  let bytes = plainBuf;
  if (envelope.z === "gzip") {
    // Same path as docs/app.js: Blob -> DecompressionStream("gzip")
    const stream = new Blob([plainBuf]).stream().pipeThrough(new DecompressionStream("gzip"));
    bytes = await new Response(stream).arrayBuffer();
  }
  process.stdout.write(Buffer.from(bytes).toString("utf8"));
}

main().catch((err) => {
  console.error(err.message || err);
  process.exit(1);
});
"""


class TestCryptoRoundtrip(unittest.TestCase):
    def test_python_encrypt_and_decrypt(self) -> None:
        sample = {
            "date_kst": "2026-12-02",
            "books": [
                {"title": "클로드 코드 제대로 시작하기", "sales": 92844},
                {"title": "바쁜 교사를 위한 바로 쓰는 AI", "publisher": "사회평론아카데미"},
            ],
        }
        pw = "TestPass9876XyZw"
        env = encrypt_json(sample, pw)
        self.assertEqual(env["v"], 1)
        self.assertEqual(env["alg"], "AES-256-GCM")
        self.assertEqual(env["iter"], 200_000)
        self.assertEqual(decrypt_json(env, pw), sample)

        with self.assertRaises(Exception):
            decrypt_json(env, "WrongPassword123")

    def test_python_encrypt_webcrypto_decrypt(self) -> None:
        sample = {
            "korean": "IT 도서 3사 판매지수 대시보드",
            "nums": [1, 200, 92844],
            "nested": {"ok": True, "pub": "사회평론아카데미"},
        }
        pw = "WebCryptoCheck42!"
        env = encrypt_json(sample, pw)

        proc = subprocess.run(
            ["node", "-e", NODE_WEBCRYPTO_DECRYPT],
            input=json.dumps({"envelope": env, "password": pw}),
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=f"WebCrypto decrypt failed: {proc.stderr}")
        self.assertEqual(json.loads(proc.stdout), sample)

        # Wrong password must fail in Web Crypto API
        bad_proc = subprocess.run(
            ["node", "-e", NODE_WEBCRYPTO_DECRYPT],
            input=json.dumps({"envelope": env, "password": "InvalidPassword"}),
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(bad_proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
