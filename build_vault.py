#!/usr/bin/env python3
"""Encrypt the per-visitor CV versions from your private source file into data/vault.json.

Usage:  python3 build_vault.py [private/cv-source.json] [--keep-others] [--yes]
Needs:  pip install cryptography

Every version in the source file is (re)built and overwrites the vault slot with the same key id.
Slots in the current vault.json that are NOT in the source file are either decoys or versions you made with the
Telegram bot. By default a rebuild removes them (after asking); use --keep-others to leave them untouched.
Optional: set TELEGRAM_TOKEN (the bot's token) on EVERY run, so the decoys made here are marked for the bot too; the
bot can then reuse and trim them instead of growing the file. (Be consistent: always set it, or never.)
"""
import argparse
import base64
import datetime
import hashlib
import hmac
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
    """Decrypt one slot (used to verify the result). Returns None on any failure."""
    try:
        slot_id, secret = token.strip().split(".")
        slot = next(s for s in vault["slots"] if s["id"] == slot_id)
        buf = AESGCM(derive_key(secret, unb64(slot["salt"]))).decrypt(
            unb64(slot["iv"]), unb64(slot["ct"]), slot_id.encode())
        return json.loads(buf[4:4 + int.from_bytes(buf[:4], "big")])
    except Exception:
        return None


# ---- decoys: marked with a keyed MAC so that later runs (and the Telegram bot) recognise them as decoys ----
MARK_KEYS = []  # the first key marks new decoys; all of them are recognised


def _derive(secret: str) -> bytes:
    return hashlib.sha256(b"decoy:" + secret.encode()).digest()


def make_decoy(widest: int) -> dict:
    slot = seal(new_token(), {"d": "x" * int(widest * 0.7)})
    prefix = os.urandom(8)
    slot["salt"] = b64(prefix + hmac.new(MARK_KEYS[0], prefix, "sha256").digest()[:8])
    return slot


def is_marked_decoy(slot: dict) -> bool:
    raw = unb64(slot["salt"])
    return len(raw) == 16 and any(hmac.compare_digest(raw[8:], hmac.new(k, raw[:8], "sha256").digest()[:8]) for k in MARK_KEYS)


def assemble(real: list, others: list) -> list:
    """Real slots + untouched others, padded with decoys to a multiple of 10 (minimum 10), unique ids."""
    ids = {s["id"] for s in real}
    slots = real + [s for s in others if s["id"] not in ids and not is_marked_decoy(s)]
    widest = max(len(s["ct"]) for s in slots)
    while len(slots) < max(10, math.ceil(len(slots) / 10) * 10):
        slots.append(make_decoy(widest))
    return sorted(slots, key=lambda s: s["id"])


def compose(master: dict, variant: dict) -> dict:
    hide, skip = set(variant.get("hideSections", [])), set(variant.get("hideRows", []))
    sections = []
    for sec in master["sections"]:
        if sec["title"] in hide:
            continue
        out = dict(sec, title=variant.get("titles", {}).get(sec["title"], sec["title"]))
        if variant.get("text", {}).get(sec["title"]):
            out["text"] = variant["text"][sec["title"]]
        if "rows" in sec:
            out["rows"] = [r for r in sec["rows"] if r.get("id") not in skip]
            if not out["rows"]:
                continue  # drop sections whose rows were all hidden
        sections.append(out)
    data = {**master, "for": variant.get("for", ""), "sections": sections}
    if variant.get("layout") in ("research", "job"):
        data["layout"] = variant["layout"]
    return data


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("source", nargs="?", default=str(ROOT / "private" / "cv-source.json"))
    ap.add_argument("--keep-others", action="store_true", help="keep slots that are not in the source file untouched")
    ap.add_argument("--yes", action="store_true", help="do not ask before removing slots that are not in the source file")
    args = ap.parse_args()

    src_path = Path(args.source)
    vault_path = ROOT / "data" / "vault.json"
    src = json.loads(src_path.read_text("utf-8"))
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    source_changed, items = False, []
    if not src.get("decoyKey"):  # private key that lets this script recognise its own decoys later
        src["decoyKey"], source_changed = os.urandom(16).hex(), True
    bot_token = os.environ.get("TELEGRAM_TOKEN")  # with the bot's token, decoys are marked for the bot as well
    MARK_KEYS[:] = ([_derive(bot_token)] if bot_token else []) + [_derive(src["decoyKey"])]

    for v in src["variants"]:
        if not v.get("token"):
            v["token"], source_changed = new_token(), True
        data = compose(src["master"], v)
        digest = hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
        if v.get("_hash") != digest:  # content changed (or first build): record when
            v["_hash"], v["updated"], source_changed = digest, stamp, True
        if "created" not in v:
            v["created"], source_changed = stamp, True
        data["created"], data["updated"] = v["created"], v["updated"]  # shown by the bot's /getcv
        items.append({"token": v["token"], "data": data})

    ids = {i["token"].split(".")[0] for i in items}
    existing = json.loads(vault_path.read_text("utf-8"))["slots"] if vault_path.exists() else []
    others = [s for s in existing if s["id"] not in ids and not is_marked_decoy(s)]
    if others and not args.keep_others and not args.yes:
        print(f"{len(others)} slot(s) in the current vault.json are not in your source file. Usually these are just the decoys "
              "of the previous build, but they may be versions you created with the Telegram bot.\n"
              "A rebuild REMOVES them. (Use --keep-others to keep them, or --yes to skip this question.)")
        if not sys.stdin.isatty() or input("Continue and remove them? [y/N] ").strip().lower() != "y":
            sys.exit("Aborted. Nothing was changed.")

    real = [seal(i["token"], i["data"]) for i in items]
    vault = {"v": 1, "slots": assemble(real, others if args.keep_others else [])}
    for item in items:  # self-check: every version must open with its own key
        assert open_slot(vault, item["token"]) == item["data"], "verification failed"

    vault_path.parent.mkdir(exist_ok=True)
    vault_path.write_text(json.dumps(vault, separators=(",", ":")), "utf-8")
    if source_changed:
        src_path.write_text(json.dumps(src, indent=2, ensure_ascii=False), "utf-8")

    kept = len(others) if args.keep_others else 0
    print(f"vault.json written: {len(items)} version(s) from the source, {kept} kept untouched, "
          f"{len(vault['slots']) - len(items) - kept} decoys, all verified\n")


if __name__ == "__main__":
    main()