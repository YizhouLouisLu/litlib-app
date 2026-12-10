#!/usr/bin/env python3
"""文献库 local server.

Python 3.8+ standard library only. Serves the page, keeps the library in SQLite,
proxies INSPIRE-HEP, downloads arXiv PDFs and serves PDFs from a folder.

Configuration (environment variables):
  LITLIB_DATA          data folder (SQLite database, backups)   default: ./data
  LITLIB_PDF_DIR       PDF folder                               default: <data>/pdfs
  LITLIB_ARXIV_SUBDIR  subfolder of the PDF folder for arXiv downloads   default: arxiv
  LITLIB_IMPORT_SUBDIR subfolder for PDFs picked on this computer        default: imported
  LITLIB_HOST          bind address                             default: 127.0.0.1
  LITLIB_PORT          port                                     default: 8787
  LITLIB_TOKEN         password; required when LITLIB_HOST is not a loopback address
  LITLIB_BACKUP_KEEP   number of daily database backups kept    default: 14
  LITLIB_UI_SECRET     set by the app shell; model calls (/api/ai/*) then need it in the X-Litlib-AI header

Command line:
  python3 server.py                     run the server
  python3 server.py --export FILE.json  write every document to a JSON file
  python3 server.py --import FILE.json  merge documents from a JSON file (same format)
  python3 server.py --add ID [ID ...] [--project P] [--json]
                                        add papers from INSPIRE by arXiv number, DOI, texkey or INSPIRE link
  python3 server.py --projects          list project ids and names

HTTP for agents: POST /api/add {"ids": [...], "project": "..."}.
Send "X-Litlib: 1", or "Authorization: Bearer <LITLIB_TOKEN>" when a password is set.
"""
import argparse
import datetime
import fnmatch
import hashlib
import hmac
import json
import os
import re
import sqlite3
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import litlib_ai as AI  # noqa: E402  optional model calls (off by default)
import litlib_feed as FEED  # noqa: E402  daily arXiv feed (off until subscribed)
import litlib_agent as AGENT  # noqa: E402  bounded chat and library operations

VERSION = "2.0"
ROOT = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(ROOT, "static")


def env(key, default=""):
    return os.environ.get(key, default)


DATA_DIR = os.path.abspath(os.path.expanduser(env("LITLIB_DATA", os.path.join(ROOT, "data"))))
PDF_DIR = os.path.abspath(os.path.expanduser(env("LITLIB_PDF_DIR", os.path.join(DATA_DIR, "pdfs"))))
ARXIV_SUB = env("LITLIB_ARXIV_SUBDIR", "arxiv").strip("/")
IMPORT_SUB = env("LITLIB_IMPORT_SUBDIR", "imported").strip("/")
MAX_PDF = 500 * 1024 * 1024
HOST = env("LITLIB_HOST", "127.0.0.1")
PORT = int(env("LITLIB_PORT", "8787"))
TOKEN = env("LITLIB_TOKEN", "")
BACKUP_KEEP = int(env("LITLIB_BACKUP_KEEP", "14"))
UI_SECRET = env("LITLIB_UI_SECRET", "")
COLS = ("papers", "manuscripts", "meta", "projects", "claims", "subs", "equations", "conventions")

# ---------- user-chosen folders ----------
# HOME_DATA is where the app points LITLIB_DATA (~/Library/Application Support/litlib). It always keeps
# location.json, which may move the database and the PDF folder somewhere else (another disk, a NAS, a synced folder).
HOME_DATA = DATA_DIR
LOC_FILE = os.path.join(HOME_DATA, "location.json")
ENV_PDF = env("LITLIB_PDF_DIR", "")
DATA_MISSING = ""   # set when the chosen data folder cannot be reached
PORTABLE_NAME = "文献库数据"


def portable_dir():
    """Portable mode: a folder named 文献库数据 holding litlib.sqlite next to 文献库.app (for example both on an
    external drive). Any Mac that opens that copy of the app then uses the same library."""
    p = ROOT
    while p and os.path.dirname(p) != p:
        if p.endswith(".app"):
            d = os.path.join(os.path.dirname(p), PORTABLE_NAME)
            return d if os.path.isfile(os.path.join(d, "litlib.sqlite")) else ""
        p = os.path.dirname(p)
    return ""


PORTABLE = portable_dir()
PORTABLE_FILE = os.path.join(PORTABLE, "portable.json") if PORTABLE else ""


def read_portable():
    try:
        with open(PORTABLE_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def write_portable(d):
    tmp = PORTABLE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, PORTABLE_FILE)


def portable_pdf(path):
    """Store the PDF folder relative to the data folder when both are on the same disk, so it survives a different
    mount point or drive name on another Mac."""
    try:
        if os.stat(path).st_dev == os.stat(PORTABLE).st_dev:
            # Paths may reach the same volume through different symlink aliases
            # (e.g. /var versus /private/var on macOS). Canonicalize both ends
            # before computing a portable relative path.
            return os.path.relpath(os.path.realpath(path), os.path.realpath(PORTABLE))
    except OSError:
        pass
    return path


def read_location():
    try:
        with open(LOC_FILE, encoding="utf-8") as f:
            loc = json.load(f)
        return loc if isinstance(loc, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception:
        return {}


def write_location(loc):
    os.makedirs(HOME_DATA, exist_ok=True)
    tmp = LOC_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(loc, f, ensure_ascii=False, indent=1)
    os.replace(tmp, LOC_FILE)


def apply_location():
    """Resolve DATA_DIR / PDF_DIR from location.json. A PDF folder set in the page wins over the app menu's
    setting until the app menu's setting changes again."""
    global DATA_DIR, PDF_DIR, DATA_MISSING
    loc = read_location()
    d = loc.get("data")
    if d:
        DATA_DIR = d
        if not os.path.isfile(os.path.join(d, "litlib.sqlite")):
            DATA_MISSING = d
    pd = loc.get("pdf")
    if pd and loc.get("pdfEnv", "") == ENV_PDF:
        PDF_DIR = pd
    if PORTABLE:
        # the folder beside the app wins over this Mac's own settings
        DATA_DIR, DATA_MISSING = PORTABLE, ""
        port = read_portable()
        if port.get("pdf"):
            PDF_DIR = os.path.normpath(os.path.join(PORTABLE, os.path.expanduser(port["pdf"])))
        elif pd and os.path.isdir(pd):
            # first start in portable mode: take this Mac's PDF folder along
            try:
                write_portable(dict(port, pdf=portable_pdf(pd)))
            except OSError:
                pass


apply_location()
ID_RE = re.compile(r"^[A-Za-z0-9_\-.~:@+]{1,200}$")
ARXIV_RE = re.compile(r"^(\d{4}\.\d{4,5}|[a-z][a-z.-]*(\.[A-Z]{2})?/\d{7})(v\d+)?$")
TERM_RE = re.compile(r"^[A-Za-z0-9._*-]{3,80}$")
UA = "litlib/%s (personal literature manager)" % VERSION
MAX_BODY = 8 * 1024 * 1024
COOKIE = "litlib_auth"


def merge(a, b):
    """Objects merge recursively; anything else (arrays included) replaces."""
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(a.get(k), dict):
            merge(a[k], v)
        else:
            a[k] = v
    return a


COL_NAMES = {"papers": "文献", "projects": "项目", "claims": "结论", "subs": "投稿", "equations": "方程", "manuscripts": "稿件",
             "conventions": "约定", "meta": "设置", "arxiv": "arXiv 条目"}
JOURNAL_KEEP = 300


def describe_change(x):
    d = x.get("after") or x.get("before") or {}
    name = d.get("key") or d.get("short") or d.get("name") or d.get("title") or d.get("label") or x["id"]
    verb = "新建" if x.get("before") is None else "删除" if x.get("after") is None else "修改"
    return "%s%s %s" % (verb, COL_NAMES.get(x["col"], x["col"]), str(name)[:80])


class Store:
    def __init__(self, path):
        self.path = path
        self.readonly = False
        self.lock = threading.Lock()
        self.con = sqlite3.connect(path, check_same_thread=False)
        self.con.execute("PRAGMA journal_mode=WAL")
        # macOS: make a commit reach the disk itself, not only the drive's cache (matters for external drives)
        self.con.execute("PRAGMA fullfsync=ON")
        self.con.execute("PRAGMA checkpoint_fullfsync=ON")
        self.con.execute(
            "CREATE TABLE IF NOT EXISTS docs(col TEXT NOT NULL, id TEXT NOT NULL, data TEXT NOT NULL,"
            " updated REAL NOT NULL, PRIMARY KEY(col, id))")
        self.con.execute("CREATE TABLE IF NOT EXISTS state(k INTEGER PRIMARY KEY CHECK(k = 1), rev INTEGER NOT NULL)")
        self.con.execute("INSERT OR IGNORE INTO state VALUES(1, 0)")
        AI.ensure_tables(self.con)
        FEED.ensure_tables(self.con)
        AGENT.ensure_tables(self.con)
        # where each PDF was last read; kept apart from docs so scrolling does not bump the library revision
        self.con.execute("CREATE TABLE IF NOT EXISTS reading(id TEXT PRIMARY KEY, data TEXT NOT NULL, updated REAL NOT NULL)")
        # recent batch changes and deletions, each undoable on its own (see journal_add / undo)
        self.con.execute("CREATE TABLE IF NOT EXISTS journal(id INTEGER PRIMARY KEY AUTOINCREMENT, t REAL NOT NULL, label TEXT NOT NULL,"
                         " changes TEXT NOT NULL, undone REAL)")
        self.con.commit()

    def _rev(self):
        return self.con.execute("SELECT rev FROM state").fetchone()[0]

    def rev(self):
        with self.lock:
            return self._rev()

    def _commit(self):
        self.con.execute("UPDATE state SET rev = rev + 1")
        self.con.commit()
        return self._rev()

    def all(self):
        with self.lock:
            out = {c: {} for c in COLS}
            for col, did, data in self.con.execute("SELECT col, id, data FROM docs"):
                out.setdefault(col, {})[did] = json.loads(data)
            return out, self._rev()

    def count(self):
        with self.lock:
            return dict(self.con.execute("SELECT col, COUNT(*) FROM docs GROUP BY col").fetchall())

    def put(self, col, did, data):
        with self.lock:
            self.check_writable()
            self.con.execute("INSERT OR REPLACE INTO docs VALUES(?, ?, ?, ?)",
                             (col, did, json.dumps(data, ensure_ascii=False), time.time()))
            return self._commit()

    def patch(self, col, did, part):
        with self.lock:
            self.check_writable()
            row = self.con.execute("SELECT data FROM docs WHERE col = ? AND id = ?", (col, did)).fetchone()
            if row is None:
                raise KeyError(did)
            data = merge(json.loads(row[0]), part)
            self.con.execute("UPDATE docs SET data = ?, updated = ? WHERE col = ? AND id = ?",
                             (json.dumps(data, ensure_ascii=False), time.time(), col, did))
            return self._commit()

    def delete(self, col, did, with_journal=False):
        with self.lock:
            self.check_writable()
            row = self.con.execute("SELECT data FROM docs WHERE col = ? AND id = ?", (col, did)).fetchone()
            self.con.execute("DELETE FROM docs WHERE col = ? AND id = ?", (col, did))
            jid = None
            if row:
                d = json.loads(row[0])
                name = d.get("key") or d.get("short") or d.get("name") or d.get("title") or d.get("label") or did
                jid = self.journal_add("删除%s「%s」" % (COL_NAMES.get(col, col), str(name)[:60]), [{"col": col, "id": did, "before": d, "after": None}])
            rev = self._commit()
            return (rev, jid) if with_journal else rev

    def retag(self, froms, to):
        """Rename (one tag), merge (several tags into one) or delete (to == "") tags on every paper, as one undoable change."""
        froms = [t for t in dict.fromkeys(str(x).strip() for x in froms) if t]
        to = str(to or "").strip()
        if not froms:
            raise ValueError("没有选标签")
        if re.search(r"[,，;；]", to) or len(to) > 80:
            raise ValueError("新标签名不能含逗号或分号，且不超过 80 字")
        drop = set(froms)
        with self.lock:
            self.check_writable()
            changes = []
            for did, data in self.con.execute("SELECT id, data FROM docs WHERE col = 'papers'").fetchall():
                d = json.loads(data)
                tags = [t.strip() for t in re.split(r"[,，;；]", str(d.get("tags") or "")) if t.strip()]
                if not drop.intersection(tags):
                    continue
                new = []
                for t in tags:
                    t = to if t in drop else t
                    if t and t not in new:
                        new.append(t)
                nd = dict(d, tags=", ".join(new))
                self.con.execute("UPDATE docs SET data = ?, updated = ? WHERE col = 'papers' AND id = ?",
                                 (json.dumps(nd, ensure_ascii=False), time.time(), did))
                changes.append({"col": "papers", "id": did, "before": d, "after": nd})
            if not changes:
                return {"rev": self._rev(), "journal": None, "changed": 0}
            names = "、".join("「%s」" % t for t in froms[:4]) + ("等 %d 个标签" % len(froms) if len(froms) > 4 else "")
            label = ("删除标签%s" % names if not to else
                     "标签%s改名为「%s」" % (names, to) if len(froms) == 1 else "合并标签%s为「%s」" % (names, to))
            jid = self.journal_add("%s（%d 篇）" % (label, len(changes)), changes)
            return {"rev": self._commit(), "journal": jid, "changed": len(changes)}

    # ---------- journal: undo a batch change or a deletion ----------
    def journal_add(self, label, changes):
        """Record changes ({col, id, before, after}; None = absent) inside the caller's transaction. Returns the entry id."""
        if not changes:
            return None
        cur = self.con.execute("INSERT INTO journal(t, label, changes) VALUES(?, ?, ?)",
                               (time.time(), label[:200], json.dumps(changes, ensure_ascii=False)))
        self.con.execute("DELETE FROM journal WHERE id <= ?", (cur.lastrowid - JOURNAL_KEEP,))
        return cur.lastrowid

    def journal(self, limit=60):
        with self.lock:
            rows = self.con.execute("SELECT id, t, label, changes, undone FROM journal ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for jid, t, label, ch, undone in rows:
            ch = json.loads(ch)
            out.append({"id": jid, "t": t, "label": label, "n": len(ch), "undone": undone,
                        "items": [describe_change(c) for c in ch[:8]]})
        return out

    def undo(self, jid):
        """Put back what an entry changed. Items edited again since then are left alone and reported."""
        with self.lock:
            self.check_writable()
            row = self.con.execute("SELECT changes, undone, label FROM journal WHERE id = ?", (jid,)).fetchone()
            if not row:
                raise KeyError(jid)
            if row[1]:
                raise ValueError("这条改动已经撤销过了")
            changes, restored, skipped = json.loads(row[0]), 0, []
            c = self.con
            try:
                c.execute("BEGIN IMMEDIATE")
                for x in reversed(changes):
                    col, did = x["col"], x["id"]
                    if col == "arxiv":
                        cur = c.execute("SELECT state FROM feed WHERE id = ?", (did,)).fetchone()
                        if cur and cur[0] == (x["after"] or {}).get("state"):
                            c.execute("UPDATE feed SET state = ? WHERE id = ?", ((x["before"] or {}).get("state", ""), did))
                            restored += 1
                        else:
                            skipped.append(describe_change(x))
                        continue
                    cur = c.execute("SELECT data FROM docs WHERE col = ? AND id = ?", (col, did)).fetchone()
                    if (json.loads(cur[0]) if cur else None) != x["after"]:
                        skipped.append(describe_change(x))
                        continue
                    if x["before"] is None:
                        c.execute("DELETE FROM docs WHERE col = ? AND id = ?", (col, did))
                    else:
                        c.execute("INSERT OR REPLACE INTO docs VALUES (?, ?, ?, ?)", (col, did, json.dumps(x["before"], ensure_ascii=False), time.time()))
                    restored += 1
                c.execute("UPDATE journal SET undone = ? WHERE id = ?", (time.time(), jid))
                rev = self._commit()
            except BaseException:
                c.rollback()
                raise
        if any(x["col"] == "arxiv" for x in changes):
            FEED.bump()
        return {"rev": rev, "restored": restored, "skipped": skipped, "label": row[2]}

    def import_docs(self, docs):
        n = 0
        with self.lock:
            self.check_writable()
            for col in COLS:
                for did, data in (docs.get(col) or {}).items():
                    if ID_RE.match(did) and isinstance(data, dict):
                        self.con.execute("INSERT OR REPLACE INTO docs VALUES(?, ?, ?, ?)",
                                         (col, did, json.dumps(data, ensure_ascii=False), time.time()))
                        n += 1
            self._commit()
        return n

    def get(self, col, did):
        with self.lock:
            row = self.con.execute("SELECT data FROM docs WHERE col = ? AND id = ?", (col, did)).fetchone()
            if row is None:
                raise KeyError(did)
            return json.loads(row[0]), self._rev()

    def append(self, col, did, part):
        """Add text to a paper's notes or one equation card, against the current stored version."""
        with self.lock:
            self.check_writable()
            row = self.con.execute("SELECT data FROM docs WHERE col = ? AND id = ?", (col, did)).fetchone()
            if row is None:
                raise KeyError(did)
            data = json.loads(row[0])
            text = part.get("notes")
            if isinstance(text, str) and text.strip():
                old = str(data.get("notes") or "").rstrip("\n")
                data["notes"] = (old + "\n\n" if old else "") + text.strip("\n")[:20000]
            eq = part.get("eq")
            if isinstance(eq, dict):
                card = {k: str(eq.get(k) or "")[:4000] for k in ("num", "ver", "tex", "status", "file", "note")}
                card["status"] = card["status"] if card["status"] in ("copied", "checked", "rederived") else "copied"
                page = eq.get("page")
                if isinstance(page, int) and 0 < page < 100000:
                    card["page"] = page
                data["eqs"] = list(data.get("eqs") or []) + [card]
            if data == json.loads(row[0]):
                raise ValueError("没有要添加的内容")
            self.con.execute("UPDATE docs SET data = ?, updated = ? WHERE col = ? AND id = ?",
                             (json.dumps(data, ensure_ascii=False), time.time(), col, did))
            return self._commit(), data

    def reading(self, did=None):
        with self.lock:
            if did is not None:
                row = self.con.execute("SELECT data FROM reading WHERE id = ?", (did,)).fetchone()
                return json.loads(row[0]) if row else None
            return {i: json.loads(d) for i, d in self.con.execute("SELECT id, data FROM reading")}

    def set_reading(self, did, b):
        page, pages = b.get("page"), b.get("pages")
        if not (isinstance(page, int) and isinstance(pages, int) and 0 < page <= pages < 100000):
            raise ValueError("页码不对")
        num = lambda v: round(float(v), 2) if isinstance(v, (int, float)) and abs(v) < 1e6 else None
        scale = b.get("scale")
        data = {"page": page, "pages": pages, "top": num(b.get("top")), "left": num(b.get("left")),
                "scale": scale if isinstance(scale, str) and re.fullmatch(r"page-width|page-fit|auto|[0-9.]{1,6}", scale) else None,
                "t": int(time.time())}
        with self.lock:
            self.con.execute("INSERT OR REPLACE INTO reading VALUES(?, ?, ?)", (did, json.dumps(data), time.time()))
            self.con.commit()
        return data

    def check_writable(self):
        if self.readonly:
            raise PermissionError(("数据文件夹 %s 现在连不上（外接硬盘或网络盘没连上？），改动不会保存。连上以后会自动重新打开。" % DATA_MISSING)
                                  if DATA_MISSING else "数据库只读，改动不会保存。")

    def close(self):
        with self.lock:
            try:
                self.con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                pass
            self.con.close()

    def backup(self, dest):
        with self.lock:
            target = sqlite3.connect(dest)
            self.con.backup(target)
            target.close()


def ensure_pdf_dir():
    """Create the PDF folder when its parent exists. A folder on an external or network drive that is not
    connected is left alone: the library still starts, and PDFs open again once the drive is back."""
    if os.path.isdir(PDF_DIR):
        return True
    parts = PDF_DIR.split(os.sep)
    volume = os.sep.join(parts[:3]) if PDF_DIR.startswith("/Volumes/") else ""
    if not volume or os.path.isdir(volume):   # never create folders under /Volumes for a drive that is not mounted
        try:
            os.makedirs(PDF_DIR, exist_ok=True)
            return True
        except OSError as e:
            log("PDF 文件夹无法创建：%s（%s）" % (PDF_DIR, e))
            return False
    log("PDF 文件夹现在不可用：%s。外置硬盘或网络盘连上后，PDF 会自动恢复。" % PDF_DIR)
    return False


def backup_loop(store=None):
    while True:
        try:
            store = Handler.store
            if store.readonly:
                time.sleep(600); continue
            name = "litlib-%s.sqlite" % datetime.date.today().isoformat()
            # one copy beside the data; when the data lives elsewhere (external drive, portable copy) a second copy
            # stays on this Mac, so losing the drive does not lose the backups too
            places = [(os.path.join(DATA_DIR, "backups"), BACKUP_KEEP)]
            if os.path.realpath(DATA_DIR) != os.path.realpath(HOME_DATA):
                places.append((os.path.join(HOME_DATA, "backups"), BACKUP_KEEP))
            for folder, keep in places:
                try:
                    os.makedirs(folder, exist_ok=True)
                    dest = os.path.join(folder, name)
                    if not os.path.exists(dest):
                        store.backup(dest)
                        old = sorted(f for f in os.listdir(folder) if f.startswith("litlib-") and f.endswith(".sqlite"))
                        for f in old[:-keep] if keep > 0 else []:
                            os.remove(os.path.join(folder, f))
                except Exception as e:
                    log("backup failed in %s: %s" % (folder, e))
        except Exception as e:  # keep serving even if a backup fails
            log("backup failed: %s" % e)
        time.sleep(3600)


def log(msg):
    sys.stderr.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))


def safe_path(rel):
    """Resolve rel inside PDF_DIR; refuse anything that escapes it."""
    base = os.path.realpath(PDF_DIR)
    p = os.path.realpath(os.path.join(base, rel.lstrip("/")))
    try:
        inside = os.path.normcase(os.path.commonpath([p, base])) == os.path.normcase(base)
    except ValueError:  # Windows paths may be on different drives.
        inside = False
    if not inside:
        raise PermissionError("path outside the PDF folder")
    return p


def http_get(url, timeout=30, limit=80 * 1024 * 1024):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(limit)


def inspire(q):
    url = "https://inspirehep.net/api/literature?" + urllib.parse.urlencode({"q": q, "format": "bibtex", "size": "3"})
    return http_get(url, timeout=25).decode("utf-8", "replace")


# ---------- BibTeX and identifiers (mirrors the page's JavaScript) ----------
ACC = {'"': "\u0308", "'": "\u0301", "`": "\u0300", "^": "\u0302", "~": "\u0303", "=": "\u0304", ".": "\u0307",
       "c": "\u0327", "v": "\u030C", "u": "\u0306", "H": "\u030B", "k": "\u0328"}


def accents(s):
    s = re.sub(r"\\([\"'`^~=.])\s*\{?\\?([A-Za-z])\}?", lambda m: ("ı" if m.group(2) == "i" else m.group(2)) + ACC[m.group(1)], s)
    s = re.sub(r"\\([cvuHk])\s*\{\\?([A-Za-z])\}", lambda m: m.group(2) + ACC[m.group(1)], s)
    s = re.sub(r"\\([cvuHk])\s+([A-Za-z])", lambda m: m.group(2) + ACC[m.group(1)], s)
    s = re.sub(r"\{?\\ss\}?", "ß", s)
    s = re.sub(r"\{?\\([oO])\}?(?![A-Za-z])", lambda m: "ø" if m.group(1) == "o" else "Ø", s)
    s = re.sub(r"\{?\\([lL])\}?(?![A-Za-z])", lambda m: "ł" if m.group(1) == "l" else "Ł", s)
    return unicodedata.normalize("NFC", s)


def clean(s):
    out = []
    for x in re.split(r"(\$[^$]*\$)", s or ""):
        if x.startswith("$") and len(x) > 1:
            out.append(x)
        else:
            y = accents(x).replace("\\{", "\x01").replace("\\}", "\x02")
            y = re.sub(r"[{}]", "", y).replace("\x01", "{").replace("\x02", "}").replace("\\&", "&").replace("~", " ")
            out.append(y)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def fmt_authors(a):
    if not a:
        return ""
    res = []
    for x in re.split(r"\s+and\s+", a):
        x = clean(x)
        if x == "others":
            res.append("et al.")
            continue
        if "," in x:
            i = x.index(",")
            last, first = x[:i].strip(), x[i + 1:].strip()
        else:
            w = x.split(" ")
            last, first = w[-1], " ".join(w[:-1])
        ini = " ".join("-".join((p[0] + ".") if p else "" for p in w.split("-")) for w in re.split(r"[\s.]+", first) if w)
        res.append((ini + " " if ini else "") + last)
    return ", ".join(res)


def bib_fields(b):
    f, pos, rx = {}, 0, re.compile(r"([A-Za-z][\w-]*)\s*=\s*")
    while True:
        m = rx.search(b, pos)
        if not m:
            break
        p = m.end()
        c = b[p:p + 1]
        if c == "{":
            d, q = 0, p
            while q < len(b):
                ch = b[q]
                if ch == "\\":
                    q += 2
                    continue
                if ch == "{":
                    d += 1
                elif ch == "}":
                    d -= 1
                    if d == 0:
                        break
                q += 1
            v, pos = b[p + 1:q], q + 1
        elif c == '"':
            q = p + 1
            while q < len(b) and not (b[q] == '"' and b[q - 1] != "\\"):
                q += 1
            v, pos = b[p + 1:q], q + 1
        else:
            mm = re.match(r"[^,}\s]+", b[p:])
            v = mm.group(0) if mm else ""
            pos = p + len(v) + 1
        f[m.group(1).lower()] = re.sub(r"\s+", " ", v).strip()
    return f


def parse_bib(src):
    out, i = [], 0
    while True:
        i = src.find("@", i)
        if i < 0:
            break
        m = re.match(r"@(\w+)\s*\{\s*([^,\s{}]+)\s*,", src[i:])
        if not m or m.group(1).lower() in ("comment", "string", "preamble"):
            i += 1
            continue
        k = src.find("{", i)
        d, p = 0, k
        while p < len(src):
            c = src[p]
            if c == "\\":
                p += 2
                continue
            if c == "{":
                d += 1
            elif c == "}":
                d -= 1
                if d == 0:
                    break
            p += 1
        out.append({"type": m.group(1).lower(), "key": m.group(2), "f": bib_fields(src[i + m.end():p]), "raw": src[i:p + 1].strip()})
        i = p + 1
    return out


def ident(s):
    s = re.sub(r"^arxiv:\s*", "", str(s or "").strip(), flags=re.I)
    if not s:
        return None
    m = re.search(r"arxiv\.org/(?:abs|pdf)/([^\s?#]+?)(?:\.pdf)?$", s, re.I)
    if m:
        s = m.group(1)
    m = re.search(r"inspirehep\.net/(?:api/)?literature/(\d+)", s)
    if m:
        return "recid:" + m.group(1)
    m = re.search(r"doi\.org/(10\.\S+)$", s, re.I)
    if m:
        s = m.group(1)
    if re.fullmatch(r'10\.\d{4,9}/[^\s"]+', s):
        return 'doi:"%s"' % s
    if re.fullmatch(r"\d{4}\.\d{4,5}(v\d+)?", s) or re.fullmatch(r"[a-z][a-z.-]*(\.[A-Z]{2})?/\d{7}(v\d+)?", s):
        return "arxiv:" + re.sub(r"v\d+$", "", s)
    if re.fullmatch(r'[^\s:"]+:\d{4}[a-z]{2,3}', s):
        return 'texkey:"%s"' % s
    return None


def id_of(k):
    s = re.sub(r"[^A-Za-z0-9_\-.~:@+]", "_", str(k).strip())[:180]
    if not s or re.fullmatch(r"\.+", s):
        s = "_" + s
    return s


def project_list(docs):
    """Projects shared with the 项目台 pages; the old 文献库 list is the fallback before an import."""
    out = [{"id": k, "name": v.get("short") or v.get("name") or k, "full": v.get("name") or ""}
           for k, v in sorted((docs.get("projects") or {}).items(), key=lambda kv: (float(kv[1].get("order") or 0), kv[0]))
           if v.get("name") or v.get("short")]
    if out:
        return out
    return (((docs.get("meta") or {}).get("projects") or {}).get("list")) or []


def find_project(docs, project):
    plist = project_list(docs)
    for p in plist:
        if project == p.get("id") or project.strip().lower() in (str(p.get("name", "")).strip().lower(), str(p.get("full", "")).strip().lower()):
            return p["id"]
    raise ValueError("没有这个项目：%s。现有项目：%s" % (project, "；".join("%s（id: %s）" % (p.get("name"), p.get("id")) for p in plist) or "无"))


def upsert(store, docs, e, pid):
    f, did = e["f"], id_of(e["key"])
    ex = docs["papers"].get(did)
    jr = clean(f.get("journal", ""))
    if jr and f.get("volume"):
        jr += " " + f["volume"]
    if jr and f.get("pages"):
        jr += ", " + re.sub(r"-{2,}", "–", f["pages"])
    meta = {"key": e["key"], "title": clean(f.get("title")),
            "authors": ((clean(f["collaboration"]) + " Collaboration: ") if f.get("collaboration") else "") + fmt_authors(f.get("author")),
            "year": f.get("year", ""), "eprint": f.get("eprint", ""), "doi": f.get("doi", ""), "journal": jr,
            "checked": datetime.date.today().isoformat()}
    if e.get("raw"):
        meta["bibtex"] = e["raw"]
    if ex:
        meta = {k: v for k, v in meta.items() if v != ""}
        if f.get("journal") and (ex.get("pub") or "arxiv") == "arxiv":
            meta["pub"] = "published"
        if pid and pid not in (ex.get("projects") or []):
            meta["projects"] = list(ex.get("projects") or []) + [pid]
        store.patch("papers", did, meta)
        merge(ex, meta)
        return "updated"
    doc = {"bibtex": "", "checked": ""}
    doc.update(meta)
    doc.update({"pub": "published" if f.get("journal") else "arxiv", "projects": [pid] if pid else [],
                "tags": "", "drive": "", "skeleton": {}, "conv": {}, "eqs": [], "notes": "", "rel": [], "added": int(time.time() * 1000)})
    store.put("papers", did, doc)
    docs["papers"][did] = doc
    return "added"


def add_papers(store, ids, project=None):
    """Look each identifier up on INSPIRE and add or update it. Returns one result per identifier."""
    docs, _ = store.all()
    pid = find_project(docs, project) if project else None
    results = []
    for raw in ids:
        raw = str(raw).strip()
        if not raw:
            continue
        q = ident(raw)
        if not q:
            results.append({"input": raw, "status": "unrecognized"})
            continue
        try:
            es = parse_bib(inspire(q))
        except Exception as ex:
            results.append({"input": raw, "status": "error", "error": str(ex)})
            continue
        if not es:
            results.append({"input": raw, "status": "not_found"})
        else:
            e = es[0]
            status = upsert(store, docs, e, pid)
            r = {"input": raw, "status": status, "key": e["key"], "title": clean(e["f"].get("title"))}
            if status == "added" and autopdf_enabled(store):
                r["pdfQueued"] = pdf_queue(store, [id_of(e["key"])]) > 0
            if len(es) > 1:
                r["note"] = "INSPIRE 返回多条匹配，取第一条"
            results.append(r)
        time.sleep(0.4)  # INSPIRE allows about 15 requests per 5 seconds
    return results


# ---------- one-time import of the 科研项目台 (claude.ai) export ----------


def norm_eprint(e):
    return re.sub(r"v\d+$", "", str(e or "").strip().lower().replace("arxiv:", ""))


def blank_paper(key):
    return {"key": key, "title": "", "authors": "", "year": "", "eprint": "", "doi": "", "journal": "", "bibtex": "", "checked": "",
            "pub": "arxiv", "projects": [], "tags": "", "drive": "", "skeleton": {}, "conv": {}, "eqs": [],
            "notes": "", "rel": [], "added": int(time.time() * 1000)}


def import_board(store, S, lookup=True):
    """Merge a 科研项目台 export (the object its “导出 JSON” copies) into this database.
    Board projects/claims/subs/conventions are written as they are; references become papers
    (matched to existing papers by arXiv number, DOI or texkey); equation states become overrides."""
    if not isinstance(S, dict) or not isinstance(S.get("projects"), list):
        raise ValueError("这不是科研项目台导出的 JSON（缺少 projects 列表）")
    rep = {"projects": 0, "claims": 0, "subs": 0, "conventions": 0, "equations": 0, "papers_new": 0, "papers_matched": 0,
           "papers_inspire": 0, "papers_provisional": [], "project_map": {}, "skipped": []}
    ok = lambda i: isinstance(i, str) and ID_RE.match(i)
    board_ids = set()
    for p in S["projects"]:
        pid = p.get("id")
        if not ok(pid):
            rep["skipped"].append("项目 %r" % pid); continue
        if not any(p.get(k) for k in ("name", "short", "goal", "next", "milestones")):
            continue  # empty card left over from “新建”
        d = {k: v for k, v in p.items() if k != "id"}
        store.put("projects", pid, d); board_ids.add(pid); rep["projects"] += 1
    for col in ("subs", "conventions"):
        for it in S.get(col) or []:
            if ok(it.get("id")):
                store.put(col, it["id"], {k: v for k, v in it.items() if k != "id"}); rep[col] += 1
    for e in S.get("equations") or []:
        if ok(e.get("id")):
            store.put("equations", e["id"], {"project": e.get("project", ""), "eqstatus": e.get("eqstatus", ""), "note": e.get("note", ""),
                                             "updatedAt": e.get("updatedAt", "")})
            rep["equations"] += 1
    # old 文献库 projects → board projects
    docs, _ = store.all()
    old = (((docs.get("meta") or {}).get("projects") or {}).get("list")) or []
    names = {pid: str((docs["projects"][pid].get("short") or "") + " " + (docs["projects"][pid].get("name") or "")).lower() for pid in docs["projects"]}
    pmap, top = {}, max([float(v.get("order") or 0) for v in docs["projects"].values()] or [0])
    for lp in old:
        lid, lname = lp.get("id"), str(lp.get("name") or "").strip()
        tgt = lid if lid in docs["projects"] else None
        if not tgt:
            tgt = next((pid for pid, nm in names.items() if lname and lname.lower() in nm), None)
        if not tgt:
            top += 1; tgt = lid
            store.put("projects", tgt, {"name": lname or lid, "short": lname or lid, "stage": "idea", "goal": "", "next": [], "milestones": [],
                                         "venue": "", "version": "", "path": "", "order": top, "updatedAt": datetime.date.today().isoformat()})
        pmap[lid] = tgt
    rep["project_map"] = pmap
    for did, pa in list(docs["papers"].items()):
        pr = pa.get("projects") or []
        nu = list(dict.fromkeys(pmap.get(x, x) for x in pr))
        if nu != pr:
            store.patch("papers", did, {"projects": nu}); pa["projects"] = nu
    # board references → papers
    by_e = {norm_eprint(p.get("eprint")): did for did, p in docs["papers"].items() if p.get("eprint")}
    by_d = {str(p.get("doi")).lower(): did for did, p in docs["papers"].items() if p.get("doi")}
    by_k = {p.get("key"): did for did, p in docs["papers"].items() if p.get("key")}
    tnorm = lambda t: re.sub(r"[^0-9a-z]+", "", clean(t or "").lower())
    by_t = {tnorm(p.get("title")): did for did, p in docs["papers"].items() if len(tnorm(p.get("title"))) >= 12}
    refmap = {}
    for r in S.get("refs") or []:
        rid = r.get("id"); key, ax, doi = (r.get("key") or "").strip(), norm_eprint(r.get("arxiv")), str(r.get("doi") or "").strip().lower()
        did = by_k.get(key) if key else None
        did = did or (by_e.get(ax) if ax else None) or (by_d.get(doi) if doi else None) or by_t.get(tnorm(r.get("title")))
        if did:
            rep["papers_matched"] += 1
        elif lookup and (ax or doi or key or r.get("journal")):
            q = ident(r.get("arxiv") or "") or (ident(r.get("doi") or "") if doi else None) or (ident(key) if key else None)
            try:
                es = parse_bib(inspire(q)) if q else []
            except Exception as ex:
                es = []; log("import: INSPIRE lookup %s failed: %r" % (q, ex))
            if not es and r.get("journal"):
                m = re.match(r"^\s*(.*?\S)\s+(\d+)\s*,\s*([A-Za-z]?\d+)", r["journal"])
                if m:
                    pub = "%s,%s,%s" % (re.sub(r"\.\s+", ".", m.group(1)), m.group(2), m.group(3))
                    try:
                        cand = parse_bib(inspire('j "%s"' % pub))
                    except Exception as ex:
                        cand = []; log("import: INSPIRE journal lookup %s failed: %r" % (pub, ex))
                    want = tnorm(r.get("title"))
                    cand = [e for e in cand if want and tnorm(e["f"].get("title")) == want]
                    es = cand[:1]
                    time.sleep(0.4)
            if es and es[0]["key"] in by_k:
                did = by_k[es[0]["key"]]; rep["papers_matched"] += 1; es = []
            if es:
                upsert(store, docs, es[0], None, None); did = id_of(es[0]["key"]); rep["papers_inspire"] += 1
                by_k[es[0]["key"]] = did
                time.sleep(0.4)
        if not did:
            k = key or ("ref-" + str(rid))
            did = id_of(k)
            if did not in docs["papers"]:
                d = blank_paper(k)
                d.update({"title": r.get("title", ""), "authors": r.get("authors", ""), "year": str(r.get("year") or ""),
                          "eprint": r.get("arxiv", ""), "doi": r.get("doi", ""), "journal": r.get("journal", ""),
                          "pub": "published" if r.get("journal") else "arxiv"})
                store.put("papers", did, d); docs["papers"][did] = d; rep["papers_new"] += 1
                if not key:
                    rep["papers_provisional"].append(k)
        pa = docs["papers"][did]
        ch = {}
        pr = list(dict.fromkeys(list(pa.get("projects") or []) + [x for x in (r.get("projects") or []) if x in board_ids]))
        if pr != (pa.get("projects") or []):
            ch["projects"] = pr
        if r.get("bib") == "checked" and not pa.get("checked") and not key.startswith("ref-") and key:
            ch["checked"] = str(r.get("updatedAt") or "")[:10]
        if r.get("bib") == "mismatch":
            ch["bibFlag"] = "mismatch"
        for f in ("summary", "relevance"):
            if r.get(f) and not pa.get(f):
                ch[f] = r[f]
        if r.get("note") and r["note"] not in (pa.get("notes") or ""):
            ch["notes"] = ((pa.get("notes") or "") + ("\n\n" if pa.get("notes") else "") + r["note"]).strip()
        if ch:
            store.patch("papers", did, ch); merge(pa, ch)
        if ok(rid):
            refmap[rid] = did
    for c in S.get("claims") or []:
        if not ok(c.get("id")):
            continue
        d = {k: v for k, v in c.items() if k != "id"}
        if d.get("refs"):
            d["refs"] = [refmap.get(x, x) for x in d["refs"]]
        store.put("claims", c["id"], d); rep["claims"] += 1
    store.put("meta", "board", {"imported": datetime.datetime.now().isoformat(timespec="seconds"), "projectMap": pmap, "refMap": refmap})
    return rep


# ---------- folder picker and switching ----------
def fs_places():
    h = os.path.expanduser("~")
    out = [("主目录", h), ("文稿", os.path.join(h, "Documents")), ("桌面", os.path.join(h, "Desktop")), ("下载", os.path.join(h, "Downloads"))]
    if sys.platform == "win32":
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        out = [("文献库默认位置", HOME_DATA)] + out
        if env("OneDrive"):
            out.append(("OneDrive", env("OneDrive")))
        for i in range(26):
            if mask & (1 << i):
                root = chr(65 + i) + ":\\"
                out.append(("磁盘：" + root, root))
        return [{"label": a, "path": b} for a, b in out if os.path.isdir(b)]
    out.append(("iCloud 云盘", os.path.join(h, "Library", "Mobile Documents", "com~apple~CloudDocs")))
    cs = os.path.join(h, "Library", "CloudStorage")
    try:
        for n in sorted(os.listdir(cs)):
            if not n.startswith("."):
                out.append((n.split("-")[0].replace("GoogleDrive", "Google Drive") + ("（" + n.split("-", 1)[1] + "）" if "-" in n else ""), os.path.join(cs, n)))
    except Exception:
        pass
    try:
        for n in sorted(os.listdir("/Volumes")):
            if not n.startswith(".") and n != "Macintosh HD":
                out.append(("磁盘：" + n, os.path.join("/Volumes", n)))
    except Exception:
        pass
    out += [("文献库默认位置", HOME_DATA)]
    return [{"label": a, "path": b} for a, b in out if os.path.isdir(b)]


def fs_list(path):
    path = os.path.realpath(os.path.expanduser(path or "~"))
    if not os.path.isdir(path):
        raise ValueError("文件夹不存在：%s" % path)
    try:
        names = os.listdir(path)
    except PermissionError:
        if sys.platform == "darwin":
            raise PermissionError("macOS 没有允许文献库读取这个文件夹。到“系统设置 → 隐私与安全性 → 文件与文件夹”里给文献库授权，或者换一个文件夹。")
        raise PermissionError("没有权限读取这个文件夹。请检查访问权限，或选择另一个文件夹。")
    dirs, pdfs = [], 0
    for n in sorted(names, key=lambda x: x.lower()):
        if n.startswith("."):
            continue
        fp = os.path.join(path, n)
        if os.path.isdir(fp) and not n.endswith((".app", ".photoslibrary")):
            dirs.append({"name": n, "path": fp})
        elif n.lower().endswith(".pdf"):
            pdfs += 1
    parent = os.path.dirname(path)
    return {"path": path, "parent": parent if parent != path else "", "dirs": dirs[:500], "pdfs": pdfs,
            "hasLibrary": os.path.isfile(os.path.join(path, "litlib.sqlite")), "writable": os.access(path, os.W_OK),
            "synced": any(k in path.replace(os.sep, "/").lower() for k in ("/library/cloudstorage/", "/mobile documents/", "/dropbox", "/onedrive"))}


def fs_mkdir(path, name):
    name = str(name or "").strip()
    if not name or "/" in name or name.startswith(".") or (sys.platform == "win32" and ("\\" in name or ":" in name)):
        raise ValueError("文件夹名不合法")
    p = os.path.join(os.path.realpath(os.path.expanduser(path)), name)
    os.makedirs(p, exist_ok=False)
    return p


def set_pdf_dir(path):
    global PDF_DIR
    path = os.path.realpath(os.path.expanduser(str(path or "").strip()))
    if not os.path.isdir(path):
        raise ValueError("文件夹不存在：%s" % path)
    loc = read_location()
    loc.update({"pdf": path, "pdfEnv": ENV_PDF})
    write_location(loc)
    if PORTABLE:
        write_portable(dict(read_portable(), pdf=portable_pdf(path)))
    PDF_DIR = path
    log("PDF folder set to %s" % path)
    return {"pdfDir": PDF_DIR}


def set_data_dir(path, mode):
    """mode "move": copy the current database into an empty folder and continue there;
    mode "use": open the database that is already in that folder."""
    global DATA_DIR, DATA_MISSING
    new = os.path.realpath(os.path.expanduser(str(path or "").strip()))
    if not os.path.isdir(new):
        raise ValueError("文件夹不存在：%s" % new)
    if not os.access(new, os.W_OK):
        raise ValueError("这个文件夹不能写入：%s" % new)
    cur, old = os.path.realpath(DATA_DIR), Handler.store
    if PORTABLE and new != cur:
        raise ValueError("这份文献库是便携式的：数据固定在 app 旁边的「%s」文件夹里。要换位置，先退出文献库，把那个文件夹移走或改名。" % PORTABLE_NAME)
    target = os.path.join(new, "litlib.sqlite")
    if new == cur and not DATA_MISSING:
        return {"data": DATA_DIR, "changed": False}
    if mode == "move":
        if old.readonly:
            raise ValueError("当前数据文件夹连不上，没有可以移动的数据。请选“使用这里已有的数据”。")
        if os.path.exists(target):
            raise ValueError("这个文件夹里已经有一个文献库数据库（litlib.sqlite）。要用它请选“使用这里已有的数据”，或者换一个空文件夹。")
        old.backup(target)
        ns = Store(target)
        if ns.count() != old.count() or ns.rev() != old.rev():
            ns.close()
            os.replace(target, target + ".failed")
            raise ValueError("复制后的数据库和原来的不一致，已放弃移动，原数据没有改动。")
        old.readonly = True
        Handler.store = ns
        old.close()
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        moved = old.path + ".moved-" + stamp
        try:
            os.replace(old.path, moved)
            for ext in ("-wal", "-shm"):
                if os.path.exists(old.path + ext):
                    os.replace(old.path + ext, moved + ext)
        except Exception as e:
            log("could not rename the old database: %r" % e)
            moved = old.path
    elif mode == "use":
        if not os.path.isfile(target):
            raise ValueError("这个文件夹里没有文献库数据库（litlib.sqlite）。要把现有数据搬过去，请选“把现有数据移到这里”。")
        ns = Store(target)
        Handler.store = ns
        if not old.readonly:
            old.readonly = True
        old.close()
        moved = ""
    else:
        raise ValueError("mode 只能是 move 或 use")
    DATA_DIR, DATA_MISSING = new, ""
    loc = read_location()
    if os.path.realpath(new) == os.path.realpath(HOME_DATA):
        loc.pop("data", None)
    else:
        loc["data"] = new
    write_location(loc)
    log("data folder set to %s (%s)" % (new, mode))
    return {"data": DATA_DIR, "changed": True, "oldCopy": moved}


def reconnect_data():
    """Called when the chosen data folder was missing at start-up: open it once it is back."""
    global DATA_MISSING
    if DATA_MISSING and os.path.isfile(os.path.join(DATA_MISSING, "litlib.sqlite")):
        old = Handler.store
        Handler.store = Store(os.path.join(DATA_MISSING, "litlib.sqlite"))
        old.close()
        log("data folder %s is back" % DATA_MISSING)
        DATA_MISSING = ""
        return True
    return False


ARX_LOCK = threading.Lock()
ARX_LAST = [0.0]
PDF_IMPORT_LOCK = threading.Lock()


def import_pdf(stream, length, key, filename):
    """Copy a PDF the user picked into the PDF folder, named after the paper's texkey. An identical file already there
    is reused; a different file with the same name gets a numbered name instead of being overwritten."""
    if not os.path.isdir(PDF_DIR):
        raise ValueError("PDF 文件夹现在不可用：%s（外置硬盘或网络盘没有连接？）" % PDF_DIR)
    if not 0 < length <= MAX_PDF:
        raise ValueError("文件为空或超过 500 MB")
    base = os.path.splitext(os.path.basename(str(filename or "")))[0]
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", key or base).strip("_.")[:120] or "paper"
    sub = (IMPORT_SUB + "/") if IMPORT_SUB else ""
    folder = safe_path(sub or ".")
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".import-", suffix=".part", dir=folder)
    digest, got = hashlib.sha256(), 0
    try:
        with os.fdopen(fd, "wb") as f:
            while got < length:
                chunk = stream.read(min(1 << 20, length - got))
                if not chunk:
                    raise ValueError("文件没有传完整")
                if got == 0 and b"%PDF-" not in chunk[:1024]:
                    raise ValueError("这不是 PDF 文件")
                f.write(chunk); digest.update(chunk); got += len(chunk)
            f.flush(); os.fsync(f.fileno())
        # The HTTP server handles requests concurrently. Serialize the choice
        # and rename so simultaneous imports cannot overwrite each other.
        with PDF_IMPORT_LOCK:
            for n in range(1, 100):
                rel = sub + stem + ("" if n == 1 else "-%d" % n) + ".pdf"
                dest = safe_path(rel)
                if not os.path.exists(dest):
                    os.replace(tmp, dest)
                    return rel, True
                if os.path.getsize(dest) == got and file_sha256(dest) == digest.hexdigest():
                    os.remove(tmp)
                    return rel, False
        raise ValueError("同名文件太多：%s" % stem)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def arxiv_pdf(eprint, key):
    eprint = eprint.strip()
    if not ARXIV_RE.match(eprint):
        raise ValueError("不是有效的 arXiv 号：%s" % eprint)
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", key or eprint).strip("_.") or "paper"
    rel = (ARXIV_SUB + "/" if ARXIV_SUB else "") + stem + ".pdf"
    dest = safe_path(rel)
    if os.path.exists(dest):
        return rel, False
    if not os.path.isdir(PDF_DIR):
        raise ValueError("PDF 文件夹现在不可用：%s（外置硬盘或网络盘没有连接？）" % PDF_DIR)
    with ARX_LOCK:  # arXiv asks automated downloads to stay slow
        wait = 3.0 - (time.time() - ARX_LAST[0])
        if wait > 0:
            time.sleep(wait)
        try:
            data = http_get("https://arxiv.org/pdf/" + eprint, timeout=90)
        finally:
            ARX_LAST[0] = time.time()
    if not data.startswith(b"%PDF"):
        raise ValueError("arXiv 没有返回 PDF（可能是这篇只有其他格式，或被限流）")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, dest)
    return rel, True


# ---------- automatic arXiv PDF download for newly added papers (one background worker, arXiv-paced) ----------
PDFQ = {"q": [], "busy": None, "done": 0, "failed": [], "cv": threading.Condition(), "thread": None}


def autopdf_enabled(store):
    try:
        with store.lock:
            row = store.con.execute("SELECT data FROM docs WHERE col = 'meta' AND id = 'prefs'").fetchone()
        return bool(json.loads(row[0]).get("autoPdf", True)) if row else True
    except Exception:
        return True


def pdf_queue(store, ids):
    """Queue papers that have an arXiv number and no PDF yet. Returns how many were queued."""
    n = 0
    with PDFQ["cv"]:
        for did in ids:
            if not isinstance(did, str) or not ID_RE.match(did) or did in PDFQ["q"] or did == PDFQ["busy"]:
                continue
            with store.lock:
                row = store.con.execute("SELECT data FROM docs WHERE col = 'papers' AND id = ?", (did,)).fetchone()
            if not row:
                continue
            d = json.loads(row[0])
            if d.get("pdfPath") or not ARXIV_RE.match(str(d.get("eprint") or "").strip()):
                continue
            PDFQ["q"].append(did)
            n += 1
        if n and not (PDFQ["thread"] and PDFQ["thread"].is_alive()):
            PDFQ["thread"] = threading.Thread(target=pdf_worker, args=(store,), daemon=True, name="litlib-pdf-queue")
            PDFQ["thread"].start()
        PDFQ["cv"].notify()
    return n


def pdf_worker(store):
    while True:
        with PDFQ["cv"]:
            if not PDFQ["q"]:
                PDFQ["busy"] = None
                if not PDFQ["cv"].wait(timeout=60) and not PDFQ["q"]:
                    PDFQ["thread"] = None
                    return
                continue
            did = PDFQ["q"].pop(0)
            PDFQ["busy"] = did
        try:
            with store.lock:
                row = store.con.execute("SELECT data FROM docs WHERE col = 'papers' AND id = ?", (did,)).fetchone()
            d = json.loads(row[0]) if row else None
            if d and not d.get("pdfPath"):
                rel, _ = arxiv_pdf(str(d.get("eprint") or ""), d.get("key") or did)
                with store.lock:
                    row = store.con.execute("SELECT data FROM docs WHERE col = 'papers' AND id = ?", (did,)).fetchone()
                if row and not json.loads(row[0]).get("pdfPath"):
                    store.patch("papers", did, {"pdfPath": rel})
                PDFQ["done"] += 1
        except Exception as e:
            log("auto PDF %s failed: %r" % (did, e))
            PDFQ["failed"] = (PDFQ["failed"] + [{"id": did, "error": str(e)[:200]}])[-20:]


def pdf_queue_status():
    with PDFQ["cv"]:
        return {"pending": len(PDFQ["q"]) + (1 if PDFQ["busy"] else 0), "current": PDFQ["busy"], "done": PDFQ["done"], "failed": PDFQ["failed"][-5:]}


def find_pdfs(terms, limit=30, tmax=20.0):
    pats = ["*%s*" % t.lower() for t in terms]
    res, t0 = [], time.time()
    if not os.path.isdir(PDF_DIR):
        return res
    for dp, dn, fn in os.walk(PDF_DIR):
        dn[:] = [d for d in dn if not d.startswith((".", "@", "#"))]  # hidden, Synology @eaDir, #recycle
        for f in fn:
            fl = f.lower()
            if fl.endswith(".pdf") and any(fnmatch.fnmatchcase(fl, p) for p in pats):
                res.append(os.path.relpath(os.path.join(dp, f), PDF_DIR).replace(os.sep, "/"))
                if len(res) >= limit:
                    return res
        if time.time() - t0 > tmax:
            break
    return sorted(res)


def auth_value():
    return hmac.new(TOKEN.encode(), b"litlib-session", hashlib.sha256).hexdigest()


LOGIN_PAGE = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>文献库 · 登录</title>
<style>:root{color-scheme:light dark}body{margin:0;min-height:100vh;display:grid;place-items:center;
font:16px/1.5 ui-sans-serif,-apple-system,"PingFang SC",sans-serif;background:light-dark(#f7f7f5,#191919);color:light-dark(#37352f,#e3e2e0)}
form{background:light-dark(#fff,#202020);padding:28px;border-radius:12px;width:min(340px,90vw);box-shadow:0 8px 30px rgba(0,0,0,.12)}
h1{font-size:22px;margin:0 0 14px}input,button{font:inherit;width:100%;min-height:42px;border-radius:6px;box-sizing:border-box}
input{border:1px solid light-dark(#e9e9e7,#3a3a3a);background:transparent;color:inherit;padding:8px 10px;margin-bottom:10px}
button{border:0;background:#2383e2;color:#fff;cursor:pointer}p{color:#e03e3e;min-height:1.5em;margin:8px 0 0;font-size:14px}</style></head>
<body><form id="f"><h1>文献库</h1><input type="password" id="pw" placeholder="密码" autocomplete="current-password" autofocus aria-label="密码">
<button>登录</button><p id="m" role="status"></p></form>
<script>document.getElementById('f').addEventListener('submit',async e=>{e.preventDefault();
const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json','X-Litlib':'1'},body:JSON.stringify({password:document.getElementById('pw').value})});
if(r.ok)location.href='/';else document.getElementById('m').textContent='密码不对';});</script></body></html>"""

CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; object-src 'none'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


class Handler(BaseHTTPRequestHandler):
    server_version = "litlib/" + VERSION
    protocol_version = "HTTP/1.1"
    store = None

    def log_message(self, fmt, *args):
        pass

    # ---------- helpers ----------
    def send(self, code, body=b"", ctype="application/json; charset=utf-8", headers=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        hdrs = dict(headers or {})
        self.send_header("Cache-Control", hdrs.pop("Cache-Control", "no-store"))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        for k, v in hdrs.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json(self, obj, code=200, headers=None):
        self.send(code, json.dumps(obj, ensure_ascii=False), headers=headers)

    def error(self, code, msg):
        self.json({"error": msg}, code)

    def bearer_ok(self):
        h = self.headers.get("Authorization") or ""
        return bool(TOKEN) and h.startswith("Bearer ") and hmac.compare_digest(h[7:].strip(), TOKEN)

    def authed(self):
        if not TOKEN or self.bearer_ok():
            return True
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE and hmac.compare_digest(v, auth_value()):
                return True
        return False

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ValueError("请求太大")
        raw = self.rfile.read(n) if n else b""
        if not raw:
            return None
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            raise ValueError("需要 JSON")
        return json.loads(raw.decode("utf-8"))

    def csrf_ok(self):
        # A custom header cannot be sent cross-site without a CORS preflight, which this server never grants.
        return self.headers.get("X-Litlib") == "1" or self.bearer_ok()

    # ---------- routing ----------
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        path, qs = u.path, urllib.parse.parse_qs(u.query)
        try:
            if path == "/login":
                return self.send(200, LOGIN_PAGE, "text/html; charset=utf-8")
            if not self.authed():
                if path.startswith("/api/") or path.startswith("/pdf/"):
                    return self.error(401, "需要登录")
                return self.send(302, b"", headers={"Location": "/login"})
            if path in ("/", "/index.html", "/board"):
                return self.static("board.html")
            if path in ("/library", "/library/"):
                return self.static("index.html")
            if path == "/reader" or path.startswith("/reader/"):
                # /reader/<paper title>?id=…: the title part only names the window
                return self.static("reader.html")
            m = re.match(r"^/api/doc/([a-z]+)/([^/]+)$", path)
            if m and m.group(1) in COLS and ID_RE.match(urllib.parse.unquote(m.group(2))):
                doc, rev = self.store.get(m.group(1), urllib.parse.unquote(m.group(2)))
                return self.json({"doc": doc, "rev": rev})
            if path == "/api/reading":
                return self.json({"reading": self.store.reading()})
            if path == "/api/pdf-queue":
                return self.json(pdf_queue_status())
            if path == "/api/journal":
                return self.json({"journal": self.store.journal()})
            if path.startswith("/api/reading/"):
                did = urllib.parse.unquote(path[len("/api/reading/"):])
                if not ID_RE.match(did):
                    return self.error(400, "条目 ID 不合法")
                return self.json({"reading": self.store.reading(did)})
            if path.startswith("/static/"):
                return self.static(path[len("/static/"):])
            if path == "/api/all":
                docs, rev = self.store.all()
                docs["rev"] = rev
                return self.json(docs)
            if path == "/api/rev":
                if DATA_MISSING:
                    reconnect_data()
                return self.json({"rev": self.store.rev(), "warn": DATA_MISSING and ("数据文件夹 %s 连不上，现在显示的是空库，改动不会保存。" % DATA_MISSING),
                                  "feedRev": FEED.feed_rev(), "feedBadge": FEED.badge()})
            if path == "/api/fs/places":
                return self.json({"places": fs_places()})
            if path == "/api/fs/list":
                return self.json(fs_list((qs.get("path") or [""])[0]))
            if path == "/api/info":
                return self.json({"version": VERSION, "data": DATA_DIR, "homeData": HOME_DATA, "dataMissing": DATA_MISSING, "portable": PORTABLE, "pdfDir": PDF_DIR, "pdfDirExists": os.path.isdir(PDF_DIR),
                                  "arxivSubdir": ARXIV_SUB, "auth": bool(TOKEN), "counts": self.store.count(), "rev": self.store.rev()})
            if path == "/api/export":
                docs, rev = self.store.all()
                name = "litlib-export-%s.json" % datetime.date.today().isoformat()
                return self.send(200, json.dumps(docs, ensure_ascii=False, indent=1), "application/json; charset=utf-8",
                                 {"Content-Disposition": 'attachment; filename="%s"' % name})
            if path == "/api/inspire":
                q = (qs.get("q") or [""])[0].strip()
                if not q or len(q) > 300:
                    return self.error(400, "查询为空或太长")
                return self.send(200, inspire(q), "text/plain; charset=utf-8")
            if path == "/api/pdf-find":
                terms = [t for t in qs.get("t", []) if TERM_RE.match(t)][:6]
                if not terms:
                    return self.error(400, "没有可用的查找词")
                return self.json({"files": find_pdfs(terms)})
            if path.startswith("/pdf/"):
                return self.pdf(urllib.parse.unquote(path[len("/pdf/"):]))
            if path == "/api/feed":
                return self.json(FEED.listing((qs.get("day") or [""])[0], (qs.get("state") or ["open"])[0]))
            if path == "/api/feed/settings":
                return self.json({"settings": FEED.settings(), "status": FEED.status()})
            if path == "/api/feed/authors":
                return self.json({"authors": FEED.author_suggestions()})
            if path.startswith("/api/ai/") and not self.ai_ok():
                return self.error(403, "只能从文献库应用里访问 AI 设置和调用记录")
            if path == "/api/ai/settings":
                return self.json(AI.public_settings())
            if path == "/api/ai/detect":
                return self.json(AI.detect(bool((qs.get("refresh") or [""])[0])))
            if path == "/api/ai/log":
                return self.json({"log": AI.recent_log()})
            if path.startswith("/api/ai/jobs/"):
                job = AI.job_view(path.rsplit("/", 1)[1])
                if job["task"] == "library_agent" and not self.ai_trusted():
                    return self.error(403, "只能从文献库 App 窗口查看 Agent 对话结果")
                return self.json(job)
            return self.error(404, "没有这个地址")
        except urllib.error.URLError as e:
            return self.error(502, "外部网站连不上：%s" % getattr(e, "reason", e))
        except KeyError:
            return self.error(404, "没有找到")
        except PermissionError as e:
            return self.error(403, str(e))
        except Exception as e:
            log("GET %s failed: %r" % (path, e))
            return self.error(500, str(e))

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        try:
            if path != "/api/login" and not self.authed():
                return self.error(401, "需要登录")
            if not self.csrf_ok():
                return self.error(403, "缺少请求头")
            if path == "/api/login":
                body = self.body() or {}
                if TOKEN and hmac.compare_digest(str(body.get("password", "")), TOKEN):
                    cookie = "%s=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000" % (COOKIE, auth_value())
                    return self.json({"ok": True}, headers={"Set-Cookie": cookie})
                time.sleep(1.0)
                return self.error(401, "密码不对")
            if not self.authed():
                return self.error(401, "需要登录")
            if path == "/api/logout":
                return self.json({"ok": True}, headers={"Set-Cookie": "%s=; Path=/; Max-Age=0" % COOKIE})
            if path == "/api/add":
                body = self.body() or {}
                ids = body.get("ids") or []
                if isinstance(ids, str):
                    ids = re.split(r"[\s,;]+", ids)
                if not isinstance(ids, list) or not ids:
                    raise ValueError("ids 不能为空")
                if len(ids) > 50:
                    raise ValueError("一次最多 50 个")
                return self.json({"results": add_papers(self.store, ids, body.get("project") or None)})
            if path == "/api/settings/pdf":
                return self.json(set_pdf_dir((self.body() or {}).get("path")))
            if path == "/api/settings/data":
                b = self.body() or {}
                return self.json(set_data_dir(b.get("path"), b.get("mode")))
            if path == "/api/fs/mkdir":
                b = self.body() or {}
                return self.json({"path": fs_mkdir(b.get("path"), b.get("name"))})
            if path == "/api/import-board":
                body = self.body()
                return self.json(import_board(self.store, body, lookup=True))
            if path.startswith("/api/reading/"):
                did = urllib.parse.unquote(path[len("/api/reading/"):])
                if not ID_RE.match(did):
                    raise ValueError("条目 ID 不合法")
                return self.json({"reading": self.store.set_reading(did, self.body() or {})})
            if path == "/api/pdf-queue":
                b = self.body() or {}
                ids = b.get("ids") or []
                if not isinstance(ids, list) or len(ids) > 500:
                    raise ValueError("ids 需要是不超过 500 个的列表")
                return self.json({"queued": pdf_queue(self.store, ids), **pdf_queue_status()})
            if path == "/api/tags/retag":
                b = self.body() or {}
                return self.json(self.store.retag(b.get("from") or [], b.get("to") or ""))
            m = re.match(r"^/api/journal/(\d+)/undo$", path)
            if m:
                self.body()  # drain the request body so a kept-alive connection stays in sync
                return self.json(self.store.undo(int(m.group(1))))
            if path.startswith("/api/paper-append/"):
                did = urllib.parse.unquote(path[len("/api/paper-append/"):])
                if not ID_RE.match(did):
                    raise ValueError("条目 ID 不合法")
                rev, doc = self.store.append("papers", did, self.body() or {})
                return self.json({"rev": rev, "doc": doc})
            if path == "/api/pdf-upload":
                qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                if "application/pdf" not in (self.headers.get("Content-Type") or ""):
                    self.close_connection = True
                    raise ValueError("需要 PDF 文件")
                try:
                    rel, created = import_pdf(self.rfile, int(self.headers.get("Content-Length") or 0),
                                              (qs.get("key") or [""])[0], (qs.get("name") or [""])[0])
                except Exception:
                    self.close_connection = True   # the rest of the upload may still be unread
                    raise
                return self.json({"path": rel, "created": created})
            if path == "/api/arxiv-pdf":
                body = self.body() or {}
                rel, created = arxiv_pdf(str(body.get("eprint", "")), str(body.get("key", "")))
                return self.json({"path": rel, "created": created})
            if path.startswith("/api/feed/"):
                return self.feed_post(path[len("/api/feed/"):], self.body() or {})
            if path.startswith("/api/ai/"):
                return self.ai_post(path[len("/api/ai/"):], self.body() or {})
            return self.error(404, "没有这个地址")
        except KeyError:
            return self.error(404, "没有找到")
        except PermissionError as e:
            return self.error(403, str(e))
        except ValueError as e:
            return self.error(400, str(e))
        except urllib.error.HTTPError as e:
            return self.error(502, "外部网站返回 %s" % e.code)
        except urllib.error.URLError as e:
            return self.error(502, "外部网站连不上：%s" % getattr(e, "reason", e))
        except Exception as e:
            log("POST %s failed: %r" % (path, e))
            return self.error(500, str(e))

    # ---------- daily arXiv and model calls ----------
    def ai_trusted(self):
        """The app's own page: it alone knows the per-launch secret that the shell injected."""
        return bool(UI_SECRET) and hmac.compare_digest((self.headers.get("X-Litlib-AI") or "").encode(), UI_SECRET.encode())

    def ai_ok(self):
        if self.ai_trusted() or self.bearer_ok():
            return True
        if UI_SECRET or not is_loopback(HOST) or not self.csrf_ok():
            return False
        # Standalone browser mode is only for the literal loopback origin.
        host = self.headers.get("Host", "").lower()
        port = self.server.server_address[1]
        origins = {f"http://{name}:{port}" for name in ("127.0.0.1", "localhost", "[::1]")}
        if port == 80:
            origins.update({"http://127.0.0.1", "http://localhost", "http://[::1]"})
        origin = self.headers.get("Origin")
        return f"http://{host}" in origins and (origin is None or origin == f"http://{host}")

    def feed_post(self, op, b):
        if op == "settings":
            was = FEED.settings()["enabled"]
            cur = FEED.save_settings(b)
            if cur["enabled"] and (not was or b.get("cats")):
                FEED.refresh_async(force=True)
            return self.json({"settings": cur, "status": FEED.status()})
        if op == "refresh":
            if not FEED.settings()["enabled"]:
                raise ValueError("还没有订阅")
            FEED.refresh_async(force=True)
            time.sleep(0.2)
            return self.json(FEED.status())
        if op == "state":
            return self.json(FEED.set_state(str(b.get("id", "")), str(b.get("state", ""))))
        if op == "seen":
            return self.json(FEED.mark_seen(str(b.get("day", ""))))
        if op == "accept":
            return self.json(FEED.accept(str(b.get("id", "")), b.get("project") or None, b.get("tags") or []))
        if op in ("ai-rank", "ai-brief"):
            if not self.ai_ok():
                return self.error(403, "只能从文献库应用里调用模型")
            jid = FEED.submit_rank(str(b.get("day", "")), b.get("provider")) if op == "ai-rank" else FEED.submit_brief(str(b.get("id", "")), b.get("provider"))
            return self.json({"job": jid})
        return self.error(404, "没有这个地址")

    def ai_post(self, op, b):
        if not self.ai_ok():
            return self.error(403, "只能从文献库应用里修改 AI 设置或调用模型")
        if op.startswith("agent/"):
            if not self.ai_trusted():
                return self.error(403, "只能从文献库 App 窗口使用 Agent")
            return self.json(AGENT.dispatch(op[len("agent/"):], b))
        if op == "settings":
            AI.update_settings(b, self.ai_trusted() or self.bearer_ok())
            return self.json(AI.public_settings())
        if op == "key":
            pid = str(b.get("provider", ""))
            AI.provider(AI.load_settings(), pid)
            if b.get("key"):
                AI.key_set(pid, b["key"])
            else:
                AI.key_del(pid)
            return self.json(AI.public_settings())
        if op == "test":
            return self.json({"job": AI.submit("ping", {"t": time.time()}, str(b.get("provider", "")), origin="test")})
        m = re.match(r"^jobs/([0-9a-f]{12})/cancel$", op)
        if m:
            return self.json(AI.cancel(m.group(1)))
        return self.error(404, "没有这个地址")

    def doc_route(self):
        parts = urllib.parse.urlsplit(self.path).path.split("/")
        if len(parts) != 5 or parts[1] != "api" or parts[2] != "doc":
            raise LookupError
        col, did = parts[3], urllib.parse.unquote(parts[4])
        if col not in COLS or not ID_RE.match(did):
            raise ValueError("集合或文档名不合法")
        return col, did

    def mutate(self, fn):
        try:
            if not self.authed():
                return self.error(401, "需要登录")
            if not self.csrf_ok():
                return self.error(403, "缺少请求头")
            col, did = self.doc_route()
            return self.json({"rev": fn(col, did)})
        except LookupError:
            return self.error(404, "没有这个地址")
        except KeyError:
            return self.error(404, "文档不存在")
        except ValueError as e:
            return self.error(400, str(e))
        except Exception as e:
            log("%s %s failed: %r" % (self.command, self.path, e))
            return self.error(500, str(e))

    def do_PUT(self):
        def fn(col, did):
            data = self.body()
            if not isinstance(data, dict):
                raise ValueError("文档必须是 JSON 对象")
            return self.store.put(col, did, data)
        self.mutate(fn)

    def do_PATCH(self):
        def fn(col, did):
            data = self.body()
            if not isinstance(data, dict):
                raise ValueError("修改必须是 JSON 对象")
            return self.store.patch(col, did, data)
        self.mutate(fn)

    def do_DELETE(self):
        try:
            if not self.authed():
                return self.error(401, "需要登录")
            if not self.csrf_ok():
                return self.error(403, "缺少请求头")
            col, did = self.doc_route()
            rev, jid = self.store.delete(col, did, with_journal=True)
            return self.json({"rev": rev, "journal": jid})
        except LookupError:
            return self.error(404, "没有这个地址")
        except ValueError as e:
            return self.error(400, str(e))
        except Exception as e:
            log("%s %s failed: %r" % (self.command, self.path, e))
            return self.error(500, str(e))

    # ---------- files ----------
    def static(self, rel):
        base = os.path.realpath(STATIC)
        p = os.path.realpath(os.path.join(base, rel))
        if os.path.commonpath([p, base]) != base or not os.path.isfile(p):
            return self.error(404, "没有这个文件")
        ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".json": "application/json", ".wasm": "application/wasm",
                 ".svg": "image/svg+xml"}.get(os.path.splitext(p)[1], "application/octet-stream")
        with open(p, "rb") as f:
            data = f.read()
        # MathJax never changes between releases; the page's own scripts must not outlive an app update
        extra = {"Cache-Control": "max-age=86400"} if rel.startswith(("mathjax/", "pdfjs/")) else {}
        self.send(200, data, ctype, extra)

    def pdf(self, rel):
        p = safe_path(rel)
        if not p.lower().endswith(".pdf") or not os.path.isfile(p):
            return self.error(404, "PDF 不存在：%s" % rel)
        size = os.path.getsize(p)
        name = urllib.parse.quote(os.path.basename(p))
        self.send_response(200)
        self.send_header("Content-Type", "application/pdf")
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition", "inline; filename*=UTF-8''%s" % name)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(p, "rb") as f:
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                self.wfile.write(chunk)


def is_loopback(host):
    return host in ("127.0.0.1", "localhost", "::1")


def watch_launcher(server, stop_path, parent_pid):
    """Allow a packaged Windows launcher to shut down just its own server."""
    handle = None
    kernel = None
    if sys.platform == "win32" and parent_pid:
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x00100000, False, parent_pid)  # SYNCHRONIZE
        if not handle:
            server.shutdown()
            return
    try:
        while True:
            if (stop_path and os.path.exists(stop_path)) or (kernel and handle and kernel.WaitForSingleObject(handle, 0) != 258):
                server.shutdown()
                break
            time.sleep(0.2)
    finally:
        if kernel and handle:
            kernel.CloseHandle(handle)


def main():
    ap = argparse.ArgumentParser(description="文献库 local server")
    ap.add_argument("--import", dest="imp", metavar="FILE", help="merge documents from a JSON export")
    ap.add_argument("--export", metavar="FILE", help="write all documents to a JSON file")
    ap.add_argument("--add", nargs="+", metavar="ID", help="add papers from INSPIRE (arXiv number, DOI, texkey or INSPIRE link)")
    ap.add_argument("--project", help="with --add: project id or name")
    ap.add_argument("--depth", help=argparse.SUPPRESS)   # reading status was removed; accepted and ignored
    ap.add_argument("--json", action="store_true", help="with --add or --projects: print JSON")
    ap.add_argument("--projects", action="store_true", help="list projects")
    ap.add_argument("--import-board", metavar="FILE", help="merge a 科研项目台 JSON export (projects, claims, references, ...)")
    ap.add_argument("--offline", action="store_true", help="with --import-board: do not look references up on INSPIRE")
    args = ap.parse_args()

    if DATA_MISSING:
        log("chosen data folder %s is missing; starting read-only with an empty library" % DATA_MISSING)
        store = Store(":memory:")
        store.readonly = True
    else:
        os.makedirs(DATA_DIR, exist_ok=True)
        store = Store(os.path.join(DATA_DIR, "litlib.sqlite"))
    Handler.store = store

    seed = os.path.join(ROOT, "seed.json")
    if not store.readonly and not store.count() and os.path.exists(seed):
        with open(seed, encoding="utf-8") as f:
            log("empty library: imported %d documents from seed.json" % store.import_docs(json.load(f)))

    if DATA_MISSING and (args.add or args.imp or args.import_board):
        sys.exit("数据文件夹 %s 现在连不上（外接硬盘或网络盘没连上？），没有写入任何内容。" % DATA_MISSING)
    if args.export:
        docs, _ = store.all()
        with open(args.export, "w", encoding="utf-8") as f:
            json.dump(docs, f, ensure_ascii=False, indent=1)
        print("exported to", args.export)
        return
    if args.projects:
        docs, _ = store.all()
        plist = project_list(docs)
        if args.json:
            print(json.dumps(plist, ensure_ascii=False))
        else:
            for p in plist:
                print("%-24s %s" % (p.get("id"), p.get("name")))
        return
    if args.add:
        try:
            res = add_papers(store, args.add, args.project)
        except ValueError as e:
            sys.exit(str(e))
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=1))
        else:
            label = {"added": "已添加", "updated": "已更新", "not_found": "INSPIRE 没有找到", "unrecognized": "无法识别", "error": "出错"}
            for r in res:
                print("%-28s %s %s%s" % (r["input"], label[r["status"]], r.get("key", ""), ("  " + r["error"]) if r.get("error") else ""))
        sys.exit(0 if all(r["status"] in ("added", "updated") for r in res) else 2)
    if args.imp:
        with open(args.imp, encoding="utf-8") as f:
            print("imported", store.import_docs(json.load(f)), "documents")
        return
    if args.import_board:
        with open(args.import_board, encoding="utf-8") as f:
            print(json.dumps(import_board(store, json.load(f), lookup=not args.offline), ensure_ascii=False, indent=1))
        return

    if not is_loopback(HOST) and not TOKEN and env("LITLIB_ALLOW_NOAUTH") != "1":
        sys.exit("拒绝启动：监听 %s 时必须设置 LITLIB_TOKEN（密码）。只在可信网络里可以设 LITLIB_ALLOW_NOAUTH=1。" % HOST)

    ensure_pdf_dir()
    Handler.store = store
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.daemon_threads = True
    threading.Thread(target=backup_loop, args=(store,), daemon=True).start()
    threading.Thread(target=FEED.scheduler, daemon=True, name="litlib-feed-scheduler").start()
    ready_path, stop_path = env("LITLIB_READY_FILE"), env("LITLIB_STOP_FILE")
    parent_pid = int(env("LITLIB_PARENT_PID", "0"))
    log("文献库 %s  http://%s:%d   data=%s   pdfs=%s   auth=%s"
         % (VERSION, "localhost" if is_loopback(HOST) else HOST, PORT, DATA_DIR, PDF_DIR, "on" if TOKEN else "off"))
    try:
        if ready_path:
            tmp = ready_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"pid": os.getpid(), "port": srv.server_port}, f)
            os.replace(tmp, ready_path)
        if stop_path or parent_pid:
            threading.Thread(target=watch_launcher, args=(srv, stop_path, parent_pid), daemon=True).start()
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        current = Handler.store
        if current is not None:
            current.close()


AI.setup(sys.modules[__name__])
FEED.setup(sys.modules[__name__], AI)
AGENT.setup(sys.modules[__name__], AI, FEED)

if __name__ == "__main__":
    main()
