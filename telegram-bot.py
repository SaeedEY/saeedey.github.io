#!/usr/bin/env python3
"""Telegram bot that manages the personal site (blog posts, site text, private CV versions)
by committing to the GitHub repo through the GitHub API.

Offline preview: python3 telegram-bot.py --preview
Live mode requires TELEGRAM_TOKEN, ALLOWED_USER_ID, GITHUB_TOKEN, GITHUB_REPO and SITE_URL.
Set GITHUB_BRANCH if the target branch is not master. Keep credentials outside the repository.
"""
import argparse
import base64
import datetime
import fnmatch
import hashlib
import hmac
import html
import json
import math
import os
import re
import shutil
import time
from pathlib import Path
from urllib.parse import quote

import requests
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

# ----------------------------------------------------------------------------- CONFIG
def load_settings(path):
    """Read simple KEY=value settings without overriding the shell environment."""
    if not path.is_file():
        return
    allowed = {"TELEGRAM_TOKEN", "ALLOWED_USER_ID", "GITHUB_TOKEN", "GITHUB_REPO",
               "GITHUB_BRANCH", "SITE_URL", "ALLOW_HARD_RESET"}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if sep and key in allowed:
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            os.environ.setdefault(key, value)


load_settings(Path(__file__).resolve().with_name(".env"))
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
owner = os.getenv("ALLOWED_USER_ID", "").strip()
ALLOWED_USER_ID = int(owner) if owner.isdecimal() else 0
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
GITHUB_REPO = os.getenv("GITHUB_REPO", "").strip()
GITHUB_BRANCH = os.getenv("GITHUB_BRANCH", "master")
SITE_URL = os.getenv("SITE_URL", "").strip().rstrip("/")
TG_BASE = "https://api.telegram.org"
GH_BASE = "https://api.github.com"


def validate_config():
    missing = [k for k in ("TELEGRAM_TOKEN", "GITHUB_TOKEN", "GITHUB_REPO", "SITE_URL")
               if not globals()[k]]
    if ALLOWED_USER_ID <= 0:
        missing.append("ALLOWED_USER_ID")
    if missing:
        raise SystemExit("Missing or invalid settings: " + ", ".join(missing))
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", GITHUB_REPO) or not GITHUB_BRANCH:
        raise SystemExit("Set GITHUB_REPO to owner/repository and specify a branch.")
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?:/[\w./-]*)?", SITE_URL):
        raise SystemExit("SITE_URL must be an HTTPS page without credentials, query or fragment.")


BUCKET = 4096
S = requests.Session()
STATE = {}    # per-chat conversation state
QUERIES = {}  # short id -> search text (used by the inline buttons)
PAGE = 8      # posts per page


class Oops(Exception):
    """An error whose message is safe to show to the user."""


# ----------------------------------------------------------------------------- vault crypto (same format as assets/vault.js)
def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def new_token():
    return b64(os.urandom(6)) + "." + b64(os.urandom(16))


def derive_key(secret, salt):
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=b"cv-vault-v1").derive(secret.encode())


def seal(token, data):
    slot_id, secret = token.split(".")
    raw = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
    buf = bytearray(os.urandom(math.ceil((len(raw) + 4) / BUCKET) * BUCKET))
    buf[0:4] = len(raw).to_bytes(4, "big")
    buf[4:4 + len(raw)] = raw
    salt, iv = os.urandom(16), os.urandom(12)
    ct = AESGCM(derive_key(secret, salt)).encrypt(iv, bytes(buf), slot_id.encode())
    return {"id": slot_id, "salt": b64(salt), "iv": b64(iv), "ct": b64(ct)}


def open_slot(vault, token):
    try:
        slot_id, secret = token.strip().split(".")
        slot = next(s for s in vault["slots"] if s["id"] == slot_id)
        buf = AESGCM(derive_key(secret, unb64(slot["salt"]))).decrypt(
            unb64(slot["iv"]), unb64(slot["ct"]), slot_id.encode())
        return json.loads(buf[4:4 + int.from_bytes(buf[:4], "big")])
    except Exception:
        return None


def _decoy_mac(prefix):
    key = hashlib.sha256(b"decoy:" + TELEGRAM_TOKEN.encode()).digest()
    return hmac.new(key, prefix, "sha256").digest()[:8]


def make_decoy(widest):
    """A random slot nobody can open. Its salt carries a keyed mark that only this bot recognises."""
    slot = seal(new_token(), {"d": "x" * int(widest * 0.7)})
    prefix = os.urandom(8)
    slot["salt"] = b64(prefix + _decoy_mac(prefix))
    return slot


def is_decoy(slot):
    raw = unb64(slot["salt"])
    return len(raw) == 16 and hmac.compare_digest(raw[8:], _decoy_mac(raw[:8]))


def pad_and_sort(slots):
    """Keep the slot count a multiple of 10 (min. 10) using decoys, so the number of visitors stays hidden.
    Decoys made by this bot are reused or trimmed as real versions come and go; unmarked slots are never touched."""
    slots = list({x["id"]: x for x in slots}.values())  # one slot per key id: a later one overwrites an earlier one
    real = [x for x in slots if not is_decoy(x)]
    decoys = [x for x in slots if is_decoy(x)]
    need = max(10, math.ceil(len(real) / 10) * 10) - len(real)
    widest = max((len(x["ct"]) for x in slots), default=4000)
    decoys = decoys[:need] + [make_decoy(widest) for _ in range(need - len(decoys))]
    return sorted(real + decoys, key=lambda x: x["id"])


# ----------------------------------------------------------------------------- Telegram helpers
def mask(text):
    text = str(text)
    for value in (TELEGRAM_TOKEN, GITHUB_TOKEN):
        if value:
            text = text.replace(value, "***")
    return FIND_KEY.sub("[private key]", text)


def esc(text):
    return html.escape(str(text), quote=False)


def telegram_result(response):
    payload = response.json()
    if not payload.get("ok"):
        raise Oops(f"Telegram request failed (HTTP {response.status_code}).")
    return payload


def tg(method, **params):
    response = S.post(f"{TG_BASE}/bot{TELEGRAM_TOKEN}/{method}", json=params, timeout=60)
    return telegram_result(response)


def markup(rows):
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]}


def say(chat, text, rows=None):
    """Send an HTML message (long ones are split at line breaks); buttons go on the last part."""
    chunks, cur = [], ""
    for line in text.split("\n"):
        if cur and len(cur) + len(line) > 3900:
            chunks.append(cur.rstrip("\n"))
            cur = ""
        cur += line + "\n"
    chunks.append(cur.rstrip("\n"))
    for n, part in enumerate(chunks):
        params = {"chat_id": chat, "text": part, "parse_mode": "HTML", "disable_web_page_preview": True}
        if rows and n == len(chunks) - 1:
            params["reply_markup"] = markup(rows)
        tg("sendMessage", **params)


def edit(chat, mid, text, rows=None):
    params = {"chat_id": chat, "message_id": mid, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    if rows:
        params["reply_markup"] = markup(rows)
    tg("editMessageText", **params)


def send_file(chat, name, content, caption=""):
    response = S.post(f"{TG_BASE}/bot{TELEGRAM_TOKEN}/sendDocument", data={"chat_id": chat, "caption": caption},
           files={"document": (name, content if isinstance(content, bytes) else content.encode("utf-8"))}, timeout=60)
    telegram_result(response)


def remove_key_message(chat, msg):
    """Replace the owner's plaintext command with a tap-to-reveal key."""
    raw = msg.get("text") or msg.get("caption") or ""
    found = FIND_KEY.search(raw)
    if not found:
        return
    say(chat, f"🔑 CV key · reply with /pdf\n<tg-spoiler>{esc(found.group())}</tg-spoiler>")
    try:
        tg("deleteMessage", chat_id=chat, message_id=msg["message_id"])
    except (Oops, requests.RequestException, KeyError):
        say(chat, "Please delete the message containing your key manually.")


def spoiler_link(token):
    return f"<tg-spoiler>{esc(link(token))}</tg-spoiler>"


def fetch_doc(doc):
    """Text of a Telegram document (max 1 MB)."""
    if doc.get("file_size", 0) > 1_000_000:
        raise Oops("File too large (max 1 MB).")
    info = tg("getFile", file_id=doc["file_id"])["result"]
    response = S.get(f"{TG_BASE}/file/bot{TELEGRAM_TOKEN}/{info['file_path']}", timeout=60)
    response.raise_for_status()
    if len(response.content) > 1_000_000:
        raise Oops("File too large (max 1 MB).")
    return response.content.decode("utf-8-sig").strip()


def content_of(msg):
    """Text of a message, or of its attached file."""
    return fetch_doc(msg["document"]) if msg.get("document") else (msg.get("text") or "").strip()


# ----------------------------------------------------------------------------- GitHub helpers (one commit per action)
SITE, VAULT = "data/site.json", "data/vault.json"
GH_HEADERS = {"Authorization": f"Bearer {GITHUB_TOKEN}", "Accept": "application/vnd.github+json",
              "X-GitHub-Api-Version": "2022-11-28"}
DEPLOY = "✅ Committed. GitHub Pages updates in about a minute."


def api(method, path, ok404=False, **kw):
    r = S.request(method, f"{GH_BASE}/repos/{GITHUB_REPO}/{path}", headers=GH_HEADERS, timeout=30, **kw)
    if r.status_code == 404 and ok404:
        return None
    if r.status_code >= 400:
        raise Oops(f"GitHub request failed (HTTP {r.status_code}).")
    return r.json()


def read(path):
    j = api("GET", f"contents/{path}", ok404=True, params={"ref": GITHUB_BRANCH})
    return None if j is None else base64.b64decode(j["content"])


def head():
    return api("GET", f"git/ref/heads/{GITHUB_BRANCH}")["object"]["sha"]


def commit(files, message):
    """ONE atomic commit for a whole action. files: {path: bytes, or None to delete}."""
    for path, content in files.items():
        if path != VAULT and content and FIND_KEY.search(content.decode("utf-8")):
            raise Oops("Public content appears to contain a CV access key. Remove it first.")
    if FIND_KEY.search(message):
        raise Oops("Remove the access key from the commit message.")
    base = head()
    tree = api("GET", f"git/commits/{base}")["tree"]["sha"]
    entries = [{"path": p, "mode": "100644", "type": "blob", **({"content": d.decode("utf-8")} if d is not None else {"sha": None})}
               for p, d in files.items()]
    new_tree = api("POST", "git/trees", json={"base_tree": tree, "tree": entries})["sha"]
    new = api("POST", "git/commits", json={"message": message, "tree": new_tree, "parents": [base]})["sha"]
    api("PATCH", f"git/refs/heads/{GITHUB_BRANCH}", json={"sha": new})
    return new


def one_line(text):
    return re.sub(r"\s+", " ", str(text)).strip()


def cm(title, *details):
    """Commit message: 'bot: <what happened>' + details. Never put visitor names or keys in here: the repo is public."""
    body = "\n".join(details)
    return f"bot: {one_line(title)}" + (f"\n\n{body}" if body else "") + "\n\nVia the Telegram site manager."


def load_site():
    data = read(SITE)
    if data is None:
        raise Oops("data/site.json not found in the repo.")
    return json.loads(data)


def site_file(site):
    return {SITE: (json.dumps(site, indent=2, ensure_ascii=False) + "\n").encode()}


def load_vault():
    data = read(VAULT)
    return json.loads(data) if data else {"v": 1, "slots": []}


def vault_file(vault):
    vault["slots"] = pad_and_sort(vault["slots"])
    return {VAULT: json.dumps(vault, separators=(",", ":")).encode()}


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


# ----------------------------------------------------------------------------- validation and CV helpers
KEY_RE = re.compile(r"^[A-Za-z0-9_-]{4,16}\.[A-Za-z0-9_-]{22,64}$")
FIND_KEY = re.compile(r"[A-Za-z0-9_-]{4,16}\.[A-Za-z0-9_-]{22,64}")
TEMPLATE = {
    "layout": "research", "title": "ACADEMIC CV", "tagline": "Your name or subtitle", "contact": "City * phone * email",
    "for": "Prepared for: (who this version is for)",
    "sections": [
        {"title": "Personal Profile", "text": "Two or three sentences about you. *italic* and ^superscript^ work."},
        {"title": "Education", "rows": [{"date": "08/20XX–05/20XX", "lines": ["*University*", "Degree"], "bullets": []}]},
        {"title": "Professional Appointments", "rows": [{"date": "09/20XX–Present", "lines": ["Role, *Employer*"], "bullets": ["What you did"]}]},
        {"title": "References", "cols": [["Name", "Address", "email"], ["Name", "Address", "email"]]},
    ],
}


def check_cv(cv):
    s = lambda x: isinstance(x, str)
    ls = lambda x: isinstance(x, list) and all(s(i) for i in x)
    if not (isinstance(cv, dict) and all(s(cv.get(k)) for k in ("title", "tagline", "contact"))
            and isinstance(cv.get("sections"), list)):
        raise Oops("The CV needs string fields title, tagline, contact and a list called sections.")
    if not all(s(cv.get(k, "")) for k in ("for", "updated", "created")):
        raise Oops('"for", "updated" and "created" must be text.')
    if cv.get("layout", "research") not in ("job", "research"):
        raise Oops("Choose job or research for the CV layout.")
    for sec in cv["sections"]:
        ok = (isinstance(sec, dict) and s(sec.get("title")) and s(sec.get("text", ""))
              and isinstance(sec.get("rows", []), list) and isinstance(sec.get("cols", []), list)
              and all(isinstance(r, dict) and s(r.get("date", "")) and ls(r.get("lines", [])) and ls(r.get("bullets", []))
                      for r in sec.get("rows", []))
              and all(ls(c) for c in sec.get("cols", [])))
        if not ok:
            raise Oops(f"Invalid section: {sec.get('title') if isinstance(sec, dict) else sec!r}")


def parse_cv(text):
    try:
        cv = json.loads(text)
    except ValueError as e:
        raise Oops(f"That is not valid JSON: {e}")
    check_cv(cv)
    return cv


def check_key(raw):
    k = raw.strip()
    if not KEY_RE.match(k):
        raise Oops("A key looks like <id>.<secret>: id of 4–16 and secret of 22–64 characters from A-Z a-z 0-9 - _ "
                   "Send /addcv without a key to get a random one.")
    if len(set(k.split(".")[1])) < 10:
        raise Oops("That secret is too guessable (vault.json is public, so anyone can try keys offline). Use a long random one.")
    return k


def norm_key(text):
    parts = text.strip().split("/cv/")[-1].split()
    return parts[0].split("/", 1)[0].split("?", 1)[0] if parts else ""


def stamp(cv, created=None):
    cv["updated"] = now()
    if created:
        cv["created"] = created
    cv.setdefault("created", cv["updated"])
    return cv


def describe(token, cv):
    secs = [x["title"] for x in cv["sections"]]
    text = (f"📄 Version {token.split('.')[0]}\n{cv.get('for') or 'Prepared for: — (none set)'}\n"
            f"Last updated: {cv.get('updated', 'unknown (built offline)')}\nCreated: {cv.get('created', 'unknown')}\n"
            f"Sections ({len(secs)}): {', '.join(secs)}")
    return text[:880] + "\n\nEdit it, then send it back as a file with the caption /setcv <key>"


# ----------------------------------------------------------------------------- private CV versions
def unlock(token):
    token = norm_key(token)
    vault = load_vault()
    cv = open_slot(vault, token)
    if cv is None:
        raise Oops("That key does not open any version.")
    return token, vault, cv


def put_slot(vault, slot):
    vault["slots"] = [x for x in vault["slots"] if x["id"] != slot["id"]] + [slot]


def link(token):
    return f"{SITE_URL}/#/cv/{token}"


def render_pdf(token, cv, layout, *, site_url=SITE_URL):
    """Run the actual CV page offline. Only the selected encrypted slot is available."""
    from playwright.sync_api import sync_playwright

    root = Path(__file__).resolve().parent
    base = site_url.rstrip("/") + "/"
    files = {base: root / "index.html"}
    for asset in ("app.js", "vault.js", "qr.js", "style.css"):
        files[base + "assets/" + asset] = root / "assets" / asset

    if any(not path.is_file() for path in files.values()):
        raise Oops("PDF site files are missing. Check the index.html and assets mounts.")

    def serve(route):
        url = route.request.url
        if url in files:
            return route.fulfill(path=files[url])
        if url == base + "data/site.json":
            return route.fulfill(json={"name": "CV", "posts": []})
        if url == base + "data/vault.json":
            return route.fulfill(json={"v": 1, "slots": [seal(token, cv)]})
        route.abort()

    chrome = shutil.which("chromium") or shutil.which("google-chrome")
    mac = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if not chrome and mac.exists():
        chrome = str(mac)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome, env={"PATH": os.defpath, "HOME": "/tmp"})
        try:
            page = browser.new_page(offline=True, service_workers="block")
            page.set_default_timeout(10000)
            page.route("**/*", serve)
            page.goto(f"{base}#/cv/{token}/{layout}")
            page.locator(f"#cv-sheet.{layout} .cv-qr").wait_for()
            return page.pdf(format="A4", prefer_css_page_size=True, print_background=True)
        finally:
            browser.close()


def c_pdf(chat, arg, msg):
    if arg:
        remove_key_message(chat, msg)
    else:
        reply = msg.get("reply_to_message") or {}
        match = FIND_KEY.search(reply.get("text") or reply.get("caption") or "")
        if not match:
            STATE[chat] = {"k": "pdf_key"}
            return say(chat, "Send the CV key or QR link, or reply to a saved key with /pdf.")
        arg = match.group()
    if not KEY_RE.fullmatch(norm_key(arg)):
        raise Oops("Send /pdf followed by a CV key or a private QR link.")
    token, _, cv = unlock(arg)
    check_cv(cv)
    suffix = re.search(r"/(job|research)/?$", arg)
    layout = suffix.group(1) if suffix else cv.get("layout", "research")
    try:
        pdf = render_pdf(token, cv, layout)
    except Oops:
        raise
    except ModuleNotFoundError:
        raise Oops("PDF dependencies are missing. Run docker compose up -d --build --force-recreate bot.") from None
    except Exception as exc:
        print("PDF rendering failed:", type(exc).__name__)
        raise Oops("PDF generation failed. Check Chromium, Playwright and the mounted site files.") from None
    send_file(chat, f"CV-{layout}.pdf", pdf,
              f"{layout.title()} CV · Anyone with this PDF can open its private QR link.")


def c_getcv(chat, arg, msg):
    remove_key_message(chat, msg)
    token, _, cv = unlock(arg)
    who = re.sub(r"[^a-z0-9]+", "-", re.sub(r"(?i)^prepared for:?\s*", "", cv.get("for", "")).lower()).strip("-")[:30]
    name = f"cv-{token.split('.')[0]}" + (f"-{who}" if who else "") + ".json"
    send_file(chat, name, json.dumps(cv, indent=2, ensure_ascii=False), describe(token, cv))


def apply_cv(chat, token, text):
    cv = parse_cv(text)
    token, vault, old = unlock(token)
    if "layout" in old:
        cv.setdefault("layout", old["layout"])
    put_slot(vault, seal(token, stamp(cv, created=old.get("created"))))
    commit(vault_file(vault), cm(f"cv: update version {token.split('.')[0]}", "Content re-encrypted with the same key."))
    say(chat, "🔐 Version updated and re-encrypted with the same key.\n" + DEPLOY)


def c_setcv(chat, arg, msg):
    remove_key_message(chat, msg)
    token, _, _ = unlock(arg)
    if msg.get("document"):
        return apply_cv(chat, token, content_of(msg))
    STATE[chat] = {"k": "cv_file", "token": token}
    say(chat, "📎 Now send the edited JSON file (from /getcv).")


def c_cvfor(chat, arg, msg):
    key, _, line = arg.partition(" ")
    remove_key_message(chat, msg)
    token, vault, cv = unlock(key)
    cv["for"] = line.strip()
    put_slot(vault, seal(token, stamp(cv)))
    commit(vault_file(vault), cm(f"cv: change the “prepared for” line of version {token.split('.')[0]}"))
    say(chat, "✏️ “Prepared for” line updated.\n" + DEPLOY)


def c_newcv(chat, arg, msg):
    """Copy an existing version (needs its key) into a new version with a random new key."""
    key, _, line = arg.partition(" ")
    remove_key_message(chat, msg)
    _, vault, cv = unlock(key)
    token = new_token()
    if line.strip():
        cv["for"] = line.strip()
    cv.pop("created", None)
    put_slot(vault, seal(token, stamp(cv)))
    commit(vault_file(vault), cm(f"cv: add version {token.split('.')[0]}"))
    say(chat, f"🆕 New version created from the one you unlocked.\n🔗 {spoiler_link(token)}\n{DEPLOY}")


def add_version(chat, key, cv, line=""):
    """Add a version under `key`. The same key always overwrites its previous version; ids are unique."""
    check_cv(cv)
    if line:
        cv["for"] = line
    vault = load_vault()
    slot = next((x for x in vault["slots"] if x["id"] == key.split(".")[0]), None)
    old = None
    if slot and not is_decoy(slot):
        old = open_slot(vault, key)
        if old is None:
            raise Oops(f"A version with id {key.split('.')[0]} already exists under a different secret. "
                       "Pick another id, or use its exact key to overwrite it.")
    if old is None:
        cv.pop("created", None)
    else:
        cv["created"] = old.get("created") or now()
    put_slot(vault, seal(key, stamp(cv)))
    vid = key.split(".")[0]
    commit(vault_file(vault), cm(f"cv: {'overwrite' if old else 'add'} version {vid}"))
    say(chat, ("♻️ A version with this key already existed, so it was <b>overwritten</b>.\n" if old else "🆕 Version added.\n")
        + f"🔗 {spoiler_link(key)}\n{DEPLOY}")


def fresh_key():
    taken = {x["id"] for x in load_vault()["slots"] if not is_decoy(x)}
    while True:
        token = new_token()
        if token.split(".")[0] not in taken:
            return token


def c_addcv(chat, arg, msg):
    """/addcv [key] [prepared-for line]: from a replied-to file or key message, an attached file, or a blank template."""
    first, _, rest = arg.strip().partition(" ")
    key, line = "", arg.strip()
    if first and re.fullmatch(r"[\w-]+\.[\w-]+", norm_key(first)):
        key, line = check_key(norm_key(first)), rest.strip()
        remove_key_message(chat, msg)
    reply, cv = msg.get("reply_to_message") or {}, None
    if msg.get("document"):
        cv = parse_cv(content_of(msg))
    elif reply.get("document"):
        cv = parse_cv(fetch_doc(reply["document"]))
    elif FIND_KEY.search(reply.get("text") or reply.get("caption") or ""):
        _, _, cv = unlock(FIND_KEY.search(reply.get("text") or reply.get("caption")).group(0))
    if cv is not None:
        return add_version(chat, key or fresh_key(), cv, line)
    key = key or fresh_key()
    STATE[chat] = {"k": "add_file", "key": key, "line": line}
    send_file(chat, "cv-template.json", json.dumps(TEMPLATE, indent=2, ensure_ascii=False),
              "Blank template. Fill it in and send it back as a file.")
    say(chat, "Fill in the template and return the JSON file. Your link will follow after saving.")


def c_rekey(chat, arg, msg):
    remove_key_message(chat, msg)
    old, vault, cv = unlock(arg)
    token = new_token()
    vault["slots"] = [x for x in vault["slots"] if x["id"] != old.split(".")[0]]
    put_slot(vault, seal(token, stamp(cv)))
    commit(vault_file(vault), cm(f"cv: new key for version {old.split('.')[0]} → {token.split('.')[0]}",
                                 "The old link no longer works."))
    say(chat, f"🔄 New link (the old one no longer works):\n🔗 {spoiler_link(token)}\n{DEPLOY}")


def c_delcv(chat, arg, msg):
    remove_key_message(chat, msg)
    token, vault, _ = unlock(arg)
    slot_id = token.split(".")[0]
    slot = next(x for x in vault["slots"] if x["id"] == slot_id)
    STATE[chat] = {"k": "delete_cv", "slot": slot, "expires": time.monotonic() + 300}
    say(chat, f"🗑 Remove version <code>{esc(slot_id)}</code>?", [[("✅ Yes, remove", f"K|{slot_id}|{slot['iv']}"), ("✖ Cancel", "X")]])


def c_vault(chat, arg, msg):
    say(chat, f"🗄 <code>vault.json</code> has <b>{len(load_vault()['slots'])}</b> slots (real versions plus decoys).")


# ----------------------------------------------------------------------------- history and undo
def commits(n):
    j = api("GET", "commits", params={"sha": GITHUB_BRANCH, "per_page": n})
    return [{"sha": c["sha"], "title": c["commit"]["message"].split("\n")[0], "date": c["commit"]["author"]["date"]} for c in j]


def fmt_date(iso):
    return iso.replace("T", " ")[:16] + " UTC"


def c_history(chat, arg, msg):
    n = min(max(int(arg), 1), 20) if arg.strip().isdigit() else 10
    cs = commits(n)
    lines = [f"<b>#{i}</b> <code>{c['sha'][:7]}</code> {esc(c['title'])}\n      <i>{fmt_date(c['date'])}</i>" for i, c in enumerate(cs, 1)]
    btn = [(f"↩ #{i}", f"H|{c['sha']}") for i, c in enumerate(cs, 1) if i > 1]
    say(chat, "🕘 <b>History</b> (newest first, #1 is the current state)\n\n" + "\n\n".join(lines)
        + "\n\n<i>Tap ↩ to restore the site to that state, or use</i> <code>/undo</code> <i>[steps | commit id]</i>",
        [btn[i:i + 5] for i in range(0, len(btn), 5)] or None)


def undo_prompt(sha):
    cs = commits(50)
    idx = next((i for i, c in enumerate(cs) if c["sha"] == sha), None)
    if idx == 0:
        raise Oops("That is already the current state.")
    target = cs[idx] if idx is not None else None
    if target is None:
        info = api("GET", f"commits/{sha}")
        target = {"sha": sha, "title": info["commit"]["message"].split("\n")[0], "date": info["commit"]["author"]["date"]}
    undone = cs if idx is None else cs[:idx]
    lines = "\n".join(f"• <code>{c['sha'][:7]}</code> {esc(c['title'])}" for c in undone[:8]) + ("\n…" if len(undone) > 8 else "")
    count = f"<b>{idx}</b> commit(s)" if idx is not None else "<b>more than 50</b> commits"
    rows = [[("✅ Restore (new commit)", f"U|{sha}|s")], [("✖ Cancel", "X")]]
    if os.getenv("ALLOW_HARD_RESET") == "1":
        rows.insert(1, [("💥 Hard reset (rewrite history)", f"U|{sha}|h")])
    return (f"↩ Restore the site to <code>{sha[:7]}</code>\n<i>{esc(target['title'])}</i> · {fmt_date(target['date'])}\n\n"
            f"This undoes {count}:\n{lines}\n\nRestore adds a new commit with the old files and keeps history."), rows


def c_undo(chat, arg, msg):
    a = arg.strip()
    if not a or a.isdigit():
        n = int(a or 1)
        cs = commits(n + 1)
        if len(cs) <= n:
            raise Oops(f"The branch only has {len(cs)} commit(s).")
        sha = cs[n]["sha"]
    elif re.fullmatch(r"[0-9a-fA-F]{7,40}", a):
        info = api("GET", f"commits/{a}", ok404=True)
        if not info:
            raise Oops("No such commit.")
        sha = info["sha"]
    else:
        raise Oops("Usage: /undo [steps back | commit id]")
    say(chat, *undo_prompt(sha))


def restore(sha, hard):
    if hard and os.getenv("ALLOW_HARD_RESET") != "1":
        raise Oops("Hard reset is disabled. Choose Restore to preserve history.")
    cur = head()
    if cur == sha:
        raise Oops("The site is already at that commit.")
    info = api("GET", f"git/commits/{sha}")
    title = one_line(info["message"].split("\n")[0])
    if hard:
        api("PATCH", f"git/refs/heads/{GITHUB_BRANCH}", json={"sha": sha, "force": True})
        return f"💥 Hard reset to <code>{sha[:7]}</code>. Everything after it is gone from the branch.\n{DEPLOY}"
    new = api("POST", "git/commits", json={"message": cm(f"restore site to {sha[:7]}", f"Files restored exactly as in {sha}: {title}"),
                                           "tree": info["tree"]["sha"], "parents": [cur]})["sha"]
    api("PATCH", f"git/refs/heads/{GITHUB_BRANCH}", json={"sha": new})
    return (f"✅ Restored the site to <code>{sha[:7]}</code> as new commit <code>{new[:7]}</code>.\n{DEPLOY}\n"
            f"<i>Changed your mind? /history → tap ↩ on the commit before this one.</i>")


# ----------------------------------------------------------------------------- posts browser
def ref(slug):
    return hashlib.sha1(slug.encode()).hexdigest()[:8]


def qid(query):
    if not query:
        return "0"
    key = hashlib.sha1(query.encode()).hexdigest()[:6]
    QUERIES[key] = query
    return key


def post_url(slug):
    return f"{SITE_URL}/#/post/{quote(slug)}"


def post_by_ref(site, r):
    p = next((p for p in site["posts"] if ref(p["slug"]) == r), None)
    if not p:
        raise Oops("That post no longer exists. Send /posts again.")
    return p


def match(posts, query):
    """Plain words (all must match), wildcards (* ? []) or re:<regex>, over title, slug, summary and date."""
    q = query.strip()
    if not q:
        return posts
    fields = lambda p: [p["title"], p["slug"], p.get("summary", ""), p["date"]]
    if q.lower().startswith("re:"):
        try:
            rx = re.compile(q[3:], re.I)
        except re.error as e:
            raise Oops(f"Bad regular expression: {e}")
        return [p for p in posts if any(rx.search(f) for f in fields(p))]
    if any(c in q for c in "*?["):
        return [p for p in posts if any(fnmatch.fnmatch(f.lower(), q.lower()) for f in fields(p))]
    words = q.lower().split()
    return [p for p in posts if all(w in " ".join(fields(p)).lower() for w in words)]


def list_view(query, page):
    site = load_site()
    found = match(site["posts"], query)
    pages = max(1, math.ceil(len(found) / PAGE))
    page = min(max(page, 0), pages - 1)
    chunk = found[page * PAGE:(page + 1) * PAGE]
    k = qid(query)
    head_ = f"📚 <b>Posts</b> · {len(found)}" + (f" of {len(site['posts'])} matching <code>{esc(query)}</code>" if query else "")
    lines = [f"<b>{n}.</b> {esc(p['title'])}  <a href=\"{post_url(p['slug'])}\">🔗 open</a>\n"
             f"      <code>{esc(p['slug'])}</code> · {esc(p['date'])}" for n, p in enumerate(chunk, 1)]
    text = head_ + "\n\n" + ("\n\n".join(lines) if lines else "Nothing found.")
    if lines:
        text += f"\n\n<i>Tap a number to edit or delete · page {page + 1}/{pages}</i>"
    nums = [(str(n), f"P|{ref(p['slug'])}|{page}|{k}") for n, p in enumerate(chunk, 1)]
    rows = [nums[i:i + 4] for i in range(0, len(nums), 4)]
    nav = ([("⬅️ Prev", f"L|{page - 1}|{k}")] if page > 0 else []) + ([("Next ➡️", f"L|{page + 1}|{k}")] if page < pages - 1 else [])
    if nav:
        rows.append(nav)
    rows.append([("🔍 Search", "S")] + ([("✖ Clear search", "L|0|0")] if query else []))
    return text, rows


def post_view(p, page, k):
    r = ref(p["slug"])
    text = (f"📝 <b>{esc(p['title'])}</b>\n<a href=\"{post_url(p['slug'])}\">🔗 open page</a>\n\n"
            f"slug: <code>{esc(p['slug'])}</code>\ndate: <code>{esc(p['date'])}</code>\n\n<i>{esc(p.get('summary', ''))}</i>")
    rows = [[("✏️ Edit text", f"E|{r}"), ("📄 Get .md", f"G|{r}")],
            [("🏷 Title", f"M|{r}|t"), ("📝 Summary", f"M|{r}|s"), ("📅 Date", f"M|{r}|d")],
            [("🗑 Delete", f"D|{r}|{page}|{k}")], [("⬅️ Back to list", f"L|{page}|{k}")]]
    return text, rows


def c_posts(chat, arg, msg):
    exact = next((p for p in load_site()["posts"] if p["slug"] == arg.strip()), None)
    if exact:  # /editpost <slug> or /delpost <slug> opens that post directly
        return say(chat, *post_view(exact, 0, "0"))
    say(chat, *list_view(arg.strip(), 0))


def c_newpost(chat, arg, msg):
    STATE[chat] = {"k": "np_title"}
    say(chat, "✍️ <b>New post</b>\nWhat is the title? (/cancel to stop)")


META = {"t": ("title", "title"), "s": ("summary", "summary"), "d": ("date", "date (YYYY-MM-DD)")}


def publish_post(chat, st, body):
    site = load_site()
    base = re.sub(r"[^a-z0-9]+", "-", st["title"].lower()).strip("-")[:50] or "post"
    slug, n = base, 2
    while any(p["slug"] == slug for p in site["posts"]):
        slug, n = f"{base}-{n}", n + 1
    site["posts"].insert(0, {"slug": slug, "title": st["title"], "date": datetime.date.today().isoformat(), "summary": st["summary"]})
    commit({f"posts/{slug}.md": body.encode("utf-8"), **site_file(site)},
           cm(f"post: publish “{one_line(st['title'])}” [{slug}]", f"Added posts/{slug}.md and listed it in {SITE}."))
    say(chat, f"🎉 Published <b>{esc(st['title'])}</b>\n<a href=\"{post_url(slug)}\">🔗 open</a> · <code>{esc(slug)}</code>\n{DEPLOY}",
        [[("📚 Posts", "L|0|0")]])


# ----------------------------------------------------------------------------- site text and public CV
def c_site(chat, arg, msg):
    site = load_site()
    links = "\n".join(f"• <a href=\"{esc(l['url'])}\">{esc(l['label'])}</a>" for l in site.get("links", [])) or "—"
    say(chat, f"🌐 <b>{esc(site['name'])}</b>\n<i>{esc(site['headline'])}</i>\n\n<b>About</b>\n"
              + "\n\n".join(esc(p) for p in site["about"]) + f"\n\n<b>Links</b>\n{links}\n\n<b>Footer</b>\n{esc(site.get('footer', ''))}")


def c_setsite(chat, arg, msg):
    field, _, value = arg.partition(" ")
    if field not in ("name", "headline", "footer") or not value.strip():
        raise Oops("Usage: /setsite name|headline|footer <value>")
    site = load_site()
    site[field] = value.strip()
    commit(site_file(site), cm(f"site: set {field} to “{one_line(value)[:60]}”"))
    say(chat, f"✅ Site {field} updated.\n{DEPLOY}")


def c_setabout(chat, arg, msg):
    STATE[chat] = {"k": "about"}
    say(chat, "📄 Send the About text. Separate paragraphs with a blank line (<code>**bold**</code>, <code>*italic*</code> and <code>[text](https://…)</code> work).")


def c_setlinks(chat, arg, msg):
    STATE[chat] = {"k": "links"}
    say(chat, "🔗 Send one link per line as:\n<code>Label | https://url</code>")


def c_getpubcv(chat, arg, msg):
    cv = load_site()["publicCv"]
    send_file(chat, "public-cv.json", json.dumps(cv, indent=2, ensure_ascii=False),
              f"🌍 Public CV (visible to everyone)\nSections ({len(cv['sections'])}): " + ", ".join(x["title"] for x in cv["sections"])
              + "\n\nEdit it, then send it back with the caption /setpubcv")


def c_setpubcv(chat, arg, msg):
    if msg.get("document"):
        return apply_pubcv(chat, content_of(msg))
    STATE[chat] = {"k": "pubcv_file"}
    say(chat, "📎 Send the public CV JSON file (from /getpubcv).")


def apply_pubcv(chat, text):
    cv = parse_cv(text)
    allowed = {"title", "tagline", "contact", "sections", "layout", "for"}
    if set(cv) - allowed or cv.get("for"):
        raise Oops("This looks like a private export. Start with /getpubcv instead.")
    nonce = os.urandom(8).hex()
    STATE[chat] = {"k": "publish", "cv": cv, "nonce": nonce, "expires": time.monotonic() + 300}
    say(chat, f"Publish <b>{esc(cv['title'])}</b> with {len(cv['sections'])} sections? "
        "All fields, including contact details, will be public in Git history.",
        [[("Publish public CV", "publish|" + nonce), ("Cancel", "discard|" + nonce)]])


def confirm_public(chat, nonce, publish):
    pending = STATE.get(chat, {})
    if pending.get("k") != "publish" or pending["nonce"] != nonce:
        raise Oops("This confirmation is no longer active.")
    STATE.pop(chat)
    if not publish:
        return say(chat, "Publication cancelled.")
    if time.monotonic() >= pending["expires"]:
        raise Oops("Confirmation expired. Send /setpubcv again.")
    cv = pending["cv"]
    site = load_site()
    site["publicCv"] = cv
    commit(site_file(site), cm("site: update the public CV", f"{len(cv['sections'])} sections."))
    say(chat, "✅ Public CV updated.\n" + DEPLOY)


# ----------------------------------------------------------------------------- help
def c_cancel(chat, arg, msg):
    STATE.pop(chat, None)
    say(chat, "✖ Cancelled.")


HELP = """🤖 <b>Site manager</b>

📝 <b>Blog</b>
/posts — browse, search, edit and delete (tap the buttons)
/newpost — write a new post
/editpost · /delpost — open the browser, or jump to a slug

🌐 <b>Site</b>
/site — show name, headline, about and links
/setsite <code>name|headline|footer</code> <i>text</i>
/setabout · /setlinks
/getpubcv · /setpubcv — public CV as a JSON file

🔐 <b>Private CV versions</b>
<i>A key is the part after #/cv/ (or send the whole link).</i>
/pdf <i>key or link</i> — download A4 PDF, or reply to a saved key with /pdf
/getcv <i>key</i> — download as JSON (with version info)
/setcv <i>key</i> — upload the edited JSON
/cvfor <i>key</i> <i>text</i> — change the “Prepared for” line
/newcv <i>key</i> <i>[line]</i> — copy into a new version, random new key
/rekey <i>key</i> — new link, the old one stops working
/delcv <i>key</i> — remove a version
/vault — number of slots

➕ <b>Add a version</b> — <code>/addcv [newkey] [prepared-for line]</code>
• <i>reply</i> to an older version's file (or its key message) to copy it
• or attach a JSON file to the command
• or send it alone to get a blank template
No key given → a random one is created. A key that already exists is overwritten, never duplicated.

🕘 <b>Undo</b>
/history — recent commits, tap ↩ to restore one
/undo — go back one step · <code>/undo 3</code> three steps · <code>/undo abc1234</code> a commit

🔎 <b>Search tips</b> (tap to copy)
<code>german bot</code> — all words must match
<code>*bot*</code> — wildcards <code>*</code> <code>?</code>
<code>re:^2026-1[12]</code> — regular expression

🔑 I save keys under spoilers and try to delete the original messages. Spoilers do not encrypt keys.
/cancel — stop the current action"""


HOME = ("<b>Site manager</b>\nChoose what to manage. Use /cancel to stop an edit.", [
    [("Private CVs", "menu|private"), ("Public CV", "menu|public")],
    [("Browse posts", "menu|posts"), ("Write a post", "menu|newpost")],
    [("Site details", "menu|site"), ("History", "menu|history")],
    [("All commands", "menu|help")],
])


def c_start(chat, arg, msg):
    say(chat, *HOME)


def c_help(chat, arg, msg):
    say(chat, HELP)


COMMANDS = {
    "start": c_start, "help": c_help, "cancel": c_cancel, "posts": c_posts, "editpost": c_posts, "delpost": c_posts,
    "newpost": c_newpost, "site": c_site, "setsite": c_setsite, "setabout": c_setabout, "setlinks": c_setlinks,
    "getpubcv": c_getpubcv, "setpubcv": c_setpubcv, "pdf": c_pdf, "getcv": c_getcv, "setcv": c_setcv, "cvfor": c_cvfor,
    "newcv": c_newcv, "addcv": c_addcv, "rekey": c_rekey, "delcv": c_delcv, "vault": c_vault,
    "history": c_history, "undo": c_undo,
}


# ----------------------------------------------------------------------------- conversations and button presses
def on_message(chat, text, msg):
    st = STATE.get(chat)
    if not st:
        return c_start(chat, "", msg)
    k = st["k"]
    if k == "pdf_key":
        STATE.pop(chat)
        return c_pdf(chat, text, msg)
    if k == "np_title":
        st.update(k="np_summary", title=text)
        say(chat, "📝 One-line summary?")
    elif k == "np_summary":
        st.update(k="np_body", summary=text)
        say(chat, "✍️ Now the post body in Markdown (message or .md file).")
    elif k == "np_body":
        STATE.pop(chat)
        publish_post(chat, st, content_of(msg))
    elif k == "ep_body":
        STATE.pop(chat)
        site = load_site()
        p = next((x for x in site["posts"] if x["slug"] == st["slug"]), None)
        if not p:
            raise Oops("That post no longer exists.")
        commit({f"posts/{p['slug']}.md": content_of(msg).encode("utf-8")}, cm(f"post: edit text of “{one_line(p['title'])}” [{p['slug']}]"))
        say(chat, f"✅ Post updated · <a href=\"{post_url(p['slug'])}\">🔗 open</a>\n{DEPLOY}", [[("📚 Posts", "L|0|0")]])
    elif k == "meta":
        STATE.pop(chat)
        value = text.strip()
        if not value:
            raise Oops("The value cannot be empty.")
        if st["f"] == "date":
            try:
                datetime.date.fromisoformat(value)
            except ValueError:
                raise Oops("Use the date format YYYY-MM-DD.")
        site = load_site()
        p = next(x for x in site["posts"] if x["slug"] == st["slug"])
        old, p[st["f"]] = p[st["f"]], value
        commit(site_file(site), cm(f"post: change {st['f']} of [{p['slug']}]", f"“{one_line(old)[:60]}” → “{one_line(value)[:60]}”"))
        say(chat, f"✅ Updated {st['f']} of <code>{esc(st['slug'])}</code>.\n{DEPLOY}", [[("📚 Posts", "L|0|0")]])
    elif k == "search":
        STATE.pop(chat)
        say(chat, *list_view(text.strip(), 0))
    elif k == "about":
        STATE.pop(chat)
        site = load_site()
        site["about"] = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        commit(site_file(site), cm("site: update the about text", f"{len(site['about'])} paragraph(s)."))
        say(chat, "✅ About text updated.\n" + DEPLOY)
    elif k == "links":
        STATE.pop(chat)
        links = []
        for line in text.splitlines():
            label, _, url = line.partition("|")
            if line.strip() and not re.match(r"https?://\S+$", url.strip()):
                raise Oops(f"Invalid line: {line}")
            if line.strip():
                links.append({"label": label.strip(), "url": url.strip()})
        site = load_site()
        site["links"] = links
        commit(site_file(site), cm("site: update the links", f"{len(links)} link(s)."))
        say(chat, "✅ Links updated.\n" + DEPLOY)
    elif k == "cv_file":
        STATE.pop(chat)
        apply_cv(chat, st["token"], content_of(msg))
    elif k == "add_file":
        STATE.pop(chat)
        add_version(chat, st["key"], parse_cv(content_of(msg)), st["line"])
    elif k == "pubcv_file":
        STATE.pop(chat)
        apply_pubcv(chat, content_of(msg))
    else:
        STATE.pop(chat, None)


def on_callback(cb):
    chat, mid = cb["message"]["chat"]["id"], cb["message"]["message_id"]
    tg("answerCallbackQuery", callback_query_id=cb["id"])
    d = cb["data"].split("|")
    act, site = d[0], None
    if act in ("publish", "discard"):
        return confirm_public(chat, d[1], act == "publish")
    if act == "menu":
        STATE.pop(chat, None)
        if d[1] == "private":
            return say(chat, "<b>Private CVs</b>\n/getcv followed by a key or QR link downloads JSON. "
                       "Use /setcv to update it or /newcv to copy it.",
                       [[("Download PDF", "menu|pdf")], [("Add version", "menu|addcv"), ("Vault status", "menu|vault")]])
        if d[1] == "public":
            return say(chat, "<b>Public CV</b>\nAnyone can read these details.",
                       [[("Download JSON", "menu|getpubcv"), ("Upload draft", "menu|setpubcv")]])
        if d[1] in ("pdf", "posts", "newpost", "site", "history", "help", "addcv", "vault", "getpubcv", "setpubcv"):
            return COMMANDS[d[1]](chat, "", {})
        return
    if act in ("P", "E", "M", "G", "D", "Y"):
        site = load_site()
        p = post_by_ref(site, d[1])
    if act == "L":
        edit(chat, mid, *list_view(QUERIES.get(d[2], ""), int(d[1])))
    elif act == "P":
        edit(chat, mid, *post_view(p, int(d[2]), d[3]))
    elif act == "E":
        STATE[chat] = {"k": "ep_body", "slug": p["slug"]}
        say(chat, f"✏️ Send the new Markdown body for <b>{esc(p['title'])}</b> (message or .md file). It replaces the current text. /cancel to stop.")
    elif act == "M":
        field, label = META[d[2]]
        STATE[chat] = {"k": "meta", "slug": p["slug"], "f": field}
        say(chat, f"Send the new {label} for <code>{esc(p['slug'])}</code>.\nCurrent: <code>{esc(p.get(field, ''))}</code>")
    elif act == "G":
        send_file(chat, f"{p['slug']}.md", (read(f"posts/{p['slug']}.md") or b"").decode("utf-8"))
    elif act == "D":
        edit(chat, mid, f"🗑 Delete <b>{esc(p['title'])}</b>?\nThis removes the post and its Markdown file.",
             [[("✅ Yes, delete", f"Y|{d[1]}|{d[2]}|{d[3]}"), ("✖ Cancel", f"P|{d[1]}|{d[2]}|{d[3]}")]])
    elif act == "Y":
        site["posts"] = [x for x in site["posts"] if x["slug"] != p["slug"]]
        commit({**site_file(site), f"posts/{p['slug']}.md": None},
               cm(f"post: delete “{one_line(p['title'])}” [{p['slug']}]", f"Removed posts/{p['slug']}.md and its entry in {SITE}."))
        text, rows = list_view(QUERIES.get(d[3], ""), int(d[2]))
        edit(chat, mid, f"✅ Deleted <b>{esc(p['title'])}</b>. {DEPLOY}\n\n" + text, rows)
    elif act == "S":
        STATE[chat] = {"k": "search"}
        say(chat, "🔍 Type what to find: words, a wildcard like <code>*bot*</code>, or <code>re:regex</code>.")
    elif act == "K":
        pending = STATE.get(chat, {})
        if (pending.get("k") != "delete_cv" or time.monotonic() >= pending["expires"]
                or d[1:] != [pending["slot"]["id"], pending["slot"]["iv"]]):
            raise Oops("This deletion request is no longer active.")
        STATE.pop(chat)
        vault = load_vault()
        if pending["slot"] not in vault["slots"]:
            raise Oops("This version has changed. Request deletion again.")
        vault["slots"] = [x for x in vault["slots"] if x["id"] != d[1]]
        commit(vault_file(vault), cm(f"cv: remove version {d[1]}"))
        edit(chat, mid, f"🗑 Version <code>{esc(d[1])}</code> removed. Old copies of vault.json elsewhere still open with their keys.\n{DEPLOY}")
    elif act == "H":
        edit(chat, mid, *undo_prompt(d[1]))
    elif act == "U":
        edit(chat, mid, restore(d[1], d[2] == "h"))
    elif act == "X":
        STATE.pop(chat, None)
        edit(chat, mid, "✖ Cancelled.")


def handle(msg):
    chat = msg["chat"]["id"]
    text = (msg.get("text") or msg.get("caption") or "").strip()
    if text.startswith("/"):
        parts = text.split(None, 1)
        cmd = parts[0][1:].split("@")[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        STATE.pop(chat, None)
        fn = COMMANDS.get(cmd)
        return fn(chat, arg, msg) if fn else say(chat, "Unknown command. Send /help.")
    on_message(chat, text, msg)


def dispatch(update):
    cb, msg = update.get("callback_query"), update.get("message")
    m = cb.get("message") if cb else msg
    who = (cb or msg or {}).get("from", {}).get("id")
    if not ALLOWED_USER_ID or not m or who != ALLOWED_USER_ID or m["chat"]["id"] != who or m["chat"].get("type") != "private":
        return  # strangers get no reply at all
    try:
        on_callback(cb) if cb else handle(msg)
    except Oops as e:
        say(m["chat"]["id"], f"⚠️ {esc(mask(e))}")
    except Exception as e:
        print("Update failed:", type(e).__name__)
        say(m["chat"]["id"], "Request failed. Check /history before retrying a change.")


COMMAND_MENU = [("pdf", "Download a private CV as PDF"), ("start", "Open site manager"), ("help", "Show all commands"), ("posts", "Browse, search, edit, delete posts"), ("newpost", "Write a new post"),
                ("addcv", "Add a private CV version"), ("history", "Recent commits (undo)"), ("undo", "Undo the last change"),
                ("site", "Show site text"), ("cancel", "Cancel the current action")]


def main():
    parser = argparse.ArgumentParser(description="Personal site manager")
    parser.add_argument("--preview", action="store_true", help="Print the menu offline")
    parser.add_argument("--check-pdf", action="store_true", help="Render both layouts offline with sample data")
    args = parser.parse_args()
    if args.check_pdf:
        for layout in ("job", "research"):
            pdf = render_pdf(new_token(), TEMPLATE, layout, site_url="https://example.org/cv")
            if not pdf.startswith(b"%PDF-") or b"%%EOF" not in pdf[-1024:]:
                raise SystemExit(f"{layout} PDF is incomplete")
            print(f"{layout} PDF passed ({len(pdf)} bytes)")
        return
    if args.preview:
        text, rows = HOME
        print(re.sub("<[^>]+>", "", text))
        for row in rows:
            print("  ".join(f"[ {title} ]" for title, _ in row))
        return
    validate_config()
    tg("setMyCommands", commands=[{"command": c, "description": t} for c, t in COMMAND_MENU])
    offset = None
    skipped = tg("getUpdates", offset=-1, timeout=0).get("result", [])  # ignore anything sent while offline
    if skipped:
        offset = skipped[-1]["update_id"] + 1
    print("Bot is running. Press Ctrl+C to stop.")
    while True:
        try:
            params = {"timeout": 30, "allowed_updates": ["message", "callback_query"]}
            if offset is not None:
                params["offset"] = offset
            r = tg("getUpdates", **params)
            for u in r.get("result", []):
                offset = u["update_id"] + 1
                dispatch(u)
        except KeyboardInterrupt:
            break
        except Exception as e:
            print("Polling failed:", type(e).__name__)
            time.sleep(3)


if __name__ == "__main__":
    try:
        main()
    except (requests.RequestException, Oops, ValueError):
        raise SystemExit("Could not start Telegram polling. Check the connection and bot settings.")
