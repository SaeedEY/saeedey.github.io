#!/usr/bin/env python3
"""Encrypt the per-visitor CV variants into data/vault.json (format used by assets/vault.js).

Usage:  SITE_URL=https://USER.github.io/REPO python3 build_vault.py [private/cv-source.json]
Needs:  pip install cryptography
"""
import base64
import json
import math
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ROOT = Path(__file__).resolve().parent
BUCKET = 4096  # plaintext is padded to a multiple of this, so sizes reveal nothing


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def new_token() -> str:
    return b64(os.urandom(6)) + "." + b64(os.urandom(16))  # id.secret (128-bit secret)


def derive_key(secret: str, salt: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=b"cv-vault-v1").derive(secret.encode())


def seal(token: str, data: dict) -> dict:
    slot_id, secret = token.split(".")
    raw = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
    buf = bytearray(os.urandom(math.ceil((len(raw) + 4) / BUCKET) * BUCKET))  # random padding
    buf[0:4] = len(raw).to_bytes(4, "big")
    buf[4:4 + len(raw)] = raw
    salt, iv = os.urandom(16), os.urandom(12)
    ct = AESGCM(derive_key(secret, salt)).encrypt(iv, bytes(buf), slot_id.encode())  # id is authenticated
    return {"id": slot_id, "salt": b64(salt), "iv": b64(iv), "ct": b64(ct)}


def open_slot(vault: dict, token: str):
    """Decrypt one slot (used here to verify the result). Returns None on any failure."""
    try:
        slot_id, secret = token.strip().split(".")
        slot = next(s for s in vault["slots"] if s["id"] == slot_id)
        buf = AESGCM(derive_key(secret, unb64(slot["salt"]))).decrypt(
            unb64(slot["iv"]), unb64(slot["ct"]), slot_id.encode())
        n = int.from_bytes(buf[:4], "big")
        return json.loads(buf[4:4 + n])
    except Exception:
        return None


def build(items: list) -> dict:
    slots = [seal(i["token"], i["data"]) for i in items]
    widest = max(len(s["ct"]) for s in slots)
    total = math.ceil((len(slots) + 1) / 10) * 10  # decoys hide how many visitors exist
    while len(slots) < total:
        slots.append(seal(new_token(), {"d": "x" * int(widest * 0.7)}))
    slots.sort(key=lambda s: s["id"])
    return {"v": 1, "slots": slots}


def main() -> None:
    src_path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "private" / "cv-source.json"
    base = os.environ.get("SITE_URL", "https://YOUR-NAME.github.io/YOUR-REPO")
    src = json.loads(src_path.read_text("utf-8"))
    new_tokens = False
    items = []

    for v in src["variants"]:
        if not v.get("token"):
            v["token"], new_tokens = new_token(), True
        hide = set(v.get("hideSections", []))
        skip = set(v.get("hideRows", []))
        sections = []
        for sec in src["master"]["sections"]:
            if sec["title"] in hide:
                continue
            out = dict(sec, title=v.get("titles", {}).get(sec["title"], sec["title"]))
            if v.get("text", {}).get(sec["title"]):
                out["text"] = v["text"][sec["title"]]
            if "rows" in sec:
                out["rows"] = [r for r in sec["rows"] if r.get("id") not in skip]
                if not out["rows"]:
                    continue  # drop sections whose rows were all hidden
            sections.append(out)
        items.append({"token": v["token"], "data": {**src["master"], "for": v.get("for", ""), "sections": sections}})

    vault = build(items)
    for item in items:  # self-check: every variant must open with its own key
        assert open_slot(vault, item["token"]) == item["data"], "verification failed"

    (ROOT / "data").mkdir(exist_ok=True)
    (ROOT / "data" / "vault.json").write_text(json.dumps(vault, separators=(",", ":")), "utf-8")
    if new_tokens:
        src_path.write_text(json.dumps(src, indent=2, ensure_ascii=False), "utf-8")

    print(f"vault.json written ({len(items)} variants + decoys, all verified)\n")
    for v in src["variants"]:
        print(f"{v['label']}\n  {base}/#/cv/{v['token']}\n")


if __name__ == "__main__":
    main()
