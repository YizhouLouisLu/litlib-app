"""Daily arXiv feed for 文献库: fetch the day's listings, rank them against the library and projects, and let the
user take papers into the library. Off until the user subscribes in the page.

Python 3.8+ standard library only. Sources:
  arXiv RSS   https://rss.arxiv.org/rss/<cat>+<cat>   one request per refresh, at most every 3 hours
  arXiv API   https://export.arxiv.org/api/query      only to fill days missed while the app was closed (≤ 7 days)
  INSPIRE     abstracts and record ids of library papers (once per paper), and new papers that cite them (twice a day)
Everything is ranked on this machine. Model calls (litlib_ai) are optional extras.
"""
import datetime
import email.utils
import json
import math
import re
import threading
import time
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from collections import Counter

S = None
AI = None
DEFAULTS = {"enabled": False, "cats": ["gr-qc", "hep-th", "astro-ph.CO"], "kinds": {"new": True, "cross": True, "replace": False},
            "keywords": [], "authors": [], "interests": "", "citations": True, "keepDays": 60}
CAT_RE = re.compile(r"^[a-z][a-z-]*(\.[A-Za-z-]+)?$")
AX_RE = re.compile(r"^(\d{4}\.\d{4,5}|[a-z][a-z.-]*(?:\.[A-Z]{2})?/\d{7})$")
FETCH_EVERY = 3 * 3600
CITE_EVERY = 12 * 3600
DAILY_CITATION_LIMIT = 20
STATUS = {"running": False, "stage": "", "error": "", "started": 0}
_run_lock = threading.Lock()
_api_last = [0.0]


def setup(server_module, ai_module):
    global S, AI
    S, AI = server_module, ai_module
    register_ai_tasks()


def log(msg):
    S.log("feed: " + msg)


# ---------- tables ----------
def ensure_tables(con):
    con.execute("CREATE TABLE IF NOT EXISTS feed(id TEXT PRIMARY KEY, ver INTEGER, day TEXT, kind TEXT, cats TEXT, title TEXT,"
                " authors TEXT, abstract TEXT, added REAL, score REAL DEFAULT 0, tier TEXT DEFAULT 'rest', reasons TEXT DEFAULT '[]',"
                " extra TEXT DEFAULT '{}', ai TEXT DEFAULT '{}', state TEXT DEFAULT '', seen INTEGER DEFAULT 0, cites TEXT DEFAULT '[]')")
    con.execute("CREATE INDEX IF NOT EXISTS feed_day ON feed(day)")
    con.execute("CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS libx(did TEXT PRIMARY KEY, key TEXT, recid TEXT, eprint TEXT, abstract TEXT, fetched REAL, cc INTEGER)")
    try:
        con.execute("ALTER TABLE libx ADD COLUMN cc INTEGER")
    except Exception:
        pass  # already there


def db(fn, write=False):
    st = S.Handler.store
    with st.lock:
        if write and st.readonly:
            raise PermissionError("数据库只读，订阅内容不会保存。")
        r = fn(st.con)
        if write:
            st.con.commit()
        return r


def kv_get(k, d=None):
    row = db(lambda c: c.execute("SELECT v FROM kv WHERE k = ?", (k,)).fetchone())
    return json.loads(row[0]) if row else d


def kv_set(k, v):
    db(lambda c: c.execute("INSERT OR REPLACE INTO kv VALUES(?, ?)", (k, json.dumps(v, ensure_ascii=False))), write=True)


def update_json(aid, col, fn):
    """Read-modify-write one JSON column of a feed row (no reliance on SQLite's JSON functions)."""
    def f(c):
        row = c.execute("SELECT %s, day FROM feed WHERE id = ?" % col, (aid,)).fetchone()
        if not row:
            return None
        v = fn(json.loads(row[0] or "{}"))
        c.execute("UPDATE feed SET %s = ? WHERE id = ?" % col, (json.dumps(v, ensure_ascii=False), aid))
        return row[1]
    return db(f, write=True)


def bump():
    def f(c):
        row = c.execute("SELECT v FROM kv WHERE k = 'feed.rev'").fetchone()
        n = (json.loads(row[0]) if row else 0) + 1
        c.execute("INSERT OR REPLACE INTO kv VALUES('feed.rev', ?)", (json.dumps(n),))
        return n
    try:
        return db(f, write=True)
    except Exception:
        return 0


def feed_rev():
    try:
        return kv_get("feed.rev", 0)
    except Exception:
        return 0


def badge():
    """Unseen, unhandled papers worth a look from the last week."""
    since = (datetime.date.today() - datetime.timedelta(days=7)).isoformat()
    try:
        base = db(lambda c: c.execute("SELECT COUNT(*) FROM feed WHERE seen = 0 AND state = '' AND tier IN ('lib','must','rel') AND day >= ?",
                                      (since,)).fetchone()[0])
        return base + sum(citation_unseen(since).values())
    except Exception:
        return 0


# ---------- settings (stored in the library as meta/feed, so backups keep them) ----------
def get_doc(col, did):
    row = db(lambda c: c.execute("SELECT data FROM docs WHERE col = ? AND id = ?", (col, did)).fetchone())
    return json.loads(row[0]) if row else None


def settings():
    d = get_doc("meta", "feed") or {}
    out = json.loads(json.dumps(DEFAULTS))
    for k in DEFAULTS:
        if k in d:
            out[k] = d[k]
    out["kinds"] = dict(DEFAULTS["kinds"], **(out.get("kinds") or {}))
    return out


def clean_lines(v, n, size):
    if isinstance(v, str):
        v = v.splitlines()
    out = []
    for x in v or []:
        x = re.sub(r"\s+", " ", str(x)).strip()[:size]
        if x and x not in out:
            out.append(x)
    return out[:n]


def save_settings(body):
    cur = settings()
    if "enabled" in body:
        cur["enabled"] = bool(body["enabled"])
    if "cats" in body:
        cats = clean_lines(body["cats"] if isinstance(body["cats"], list) else re.split(r"[\s,+，]+", str(body["cats"])), 12, 40)
        bad = [c for c in cats if not CAT_RE.match(c)]
        if bad or not cats:
            raise ValueError("分类写法不对：%s（例如 gr-qc、hep-th、astro-ph.CO）" % "、".join(bad or ["（空）"]))
        cur["cats"] = cats
    if "kinds" in body and isinstance(body["kinds"], dict):
        cur["kinds"] = {k: bool(body["kinds"].get(k, cur["kinds"][k])) for k in ("new", "cross", "replace")}
    if "keywords" in body:
        cur["keywords"] = clean_lines(body["keywords"], 200, 120)
    if "authors" in body:
        cur["authors"] = clean_lines(body["authors"], 300, 80)
    if "interests" in body:
        cur["interests"] = str(body["interests"] or "").strip()[:2000]
    if "citations" in body:
        cur["citations"] = bool(body["citations"])
    if "keepDays" in body:
        cur["keepDays"] = max(7, min(365, int(body["keepDays"] or 60)))
    S.Handler.store.put("meta", "feed", cur)
    threading.Thread(target=lambda: _safe(rescore), daemon=True).start()
    return cur


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception as e:
        log("%s failed: %r" % (getattr(fn, "__name__", "task"), e))


# ---------- fetching ----------
def lname(tag):
    return tag.rsplit("}", 1)[-1]


def kids(el, name):
    return [c for c in el if lname(c.tag) == name]


def text_of(el, name):
    for c in el:
        if lname(c.tag) == name:
            return (c.text or "").strip()
    return ""


def norm_ws(s):
    return re.sub(r"\s+", " ", s or "").strip()


def parse_rss(xml_bytes):
    """-> (day 'YYYY-MM-DD' or '', [item dicts])"""
    root = ET.fromstring(xml_bytes)
    ch = root.find("channel")
    if ch is None:
        ch = next((c for c in root.iter() if lname(c.tag) == "channel"), root)
    day = ""
    pd = text_of(ch, "pubDate")
    if pd:
        try:
            day = email.utils.parsedate_to_datetime(pd).date().isoformat()
        except Exception:
            day = ""
    items = []
    for it in kids(ch, "item"):
        desc = text_of(it, "description")
        m = re.match(r"\s*arXiv:(\S+?)v(\d+)\s+Announce Type:\s*([\w-]+)", desc)
        if not m:
            continue
        aid, ver, kind = m.group(1), int(m.group(2)), m.group(3).lower()
        ab = desc.split("Abstract:", 1)[1] if "Abstract:" in desc else ""
        items.append({"id": aid, "ver": ver, "kind": kind, "title": norm_ws(text_of(it, "title")),
                      "authors": norm_ws(text_of(it, "creator")), "abstract": norm_ws(ab),
                      "cats": [norm_ws(c.text) for c in kids(it, "category") if c.text]})
    return day, items


def next_weekday(d):
    d += datetime.timedelta(days=1)
    while d.weekday() >= 5:
        d += datetime.timedelta(days=1)
    return d


def parse_atom(xml_bytes, cats):
    root = ET.fromstring(xml_bytes)
    out = []
    for e in kids(root, "entry"):
        m = re.search(r"/abs/(.+?)v(\d+)$", text_of(e, "id"))
        if not m:
            continue
        aid, ver = m.group(1), int(m.group(2))
        allc = [c.get("term") for c in kids(e, "category") if c.get("term")]
        prim = next((c.get("term") for c in kids(e, "primary_category")), allc[0] if allc else "")
        try:
            pub = datetime.date.fromisoformat(text_of(e, "published")[:10])
        except ValueError:
            continue
        primary_in = prim in cats or any(prim.startswith(c + ".") for c in cats)
        kind = ("new" if primary_in else "cross") if ver == 1 else ("replace" if primary_in else "replace-cross")
        out.append({"id": aid, "ver": ver, "kind": kind, "title": norm_ws(text_of(e, "title")),
                    "authors": ", ".join(norm_ws(text_of(a, "name")) for a in kids(e, "author")),
                    "abstract": norm_ws(text_of(e, "summary")), "cats": allc, "day": next_weekday(pub).isoformat()})
    return out


def arxiv_get(url, timeout=40):
    """Keep to arXiv's one request every three seconds for its APIs."""
    wait = 3.1 - (time.time() - _api_last[0])
    if wait > 0:
        time.sleep(wait)
    try:
        return S.http_get(url, timeout=timeout, limit=20 * 1024 * 1024)
    finally:
        _api_last[0] = time.time()


def keep_item(it, st, lib_eprints):
    k = it["kind"]
    if k.startswith("replace"):
        return st["kinds"]["replace"] or it["id"] in lib_eprints
    if k == "cross":
        return st["kinds"]["cross"]
    return st["kinds"]["new"] or k not in ("new",)


def store_items(items, day_default, lib_eprints, st):
    now = time.time()
    n = 0

    def f(c):
        nonlocal n
        for it in items:
            if not keep_item(it, st, lib_eprints):
                continue
            day = it.get("day") or day_default
            row = c.execute("SELECT ver, state FROM feed WHERE id = ?", (it["id"],)).fetchone()
            if row and row[0] >= it["ver"]:
                continue
            if row:
                c.execute("UPDATE feed SET ver = ?, day = ?, kind = ?, cats = ?, title = ?, authors = ?, abstract = ?, seen = 0 WHERE id = ?",
                          (it["ver"], day, it["kind"], json.dumps(it["cats"]), it["title"], it["authors"], it["abstract"], it["id"]))
            else:
                c.execute("INSERT INTO feed(id, ver, day, kind, cats, title, authors, abstract, added) VALUES(?,?,?,?,?,?,?,?,?)",
                          (it["id"], it["ver"], day, it["kind"], json.dumps(it["cats"]), it["title"], it["authors"], it["abstract"], now))
            n += 1
    db(f, write=True)
    return n


def catch_up(st, from_day, to_day, lib_eprints):
    """Fill listings missed while the app was closed, from the arXiv API (new submissions only)."""
    if to_day <= from_day:
        return 0
    a = max(from_day, to_day - datetime.timedelta(days=7))
    q = "(%s) AND submittedDate:[%s0000 TO %s2359]" % (" OR ".join("cat:" + c for c in st["cats"]),
                                                      (a - datetime.timedelta(days=1)).strftime("%Y%m%d"), (to_day - datetime.timedelta(days=1)).strftime("%Y%m%d"))
    n = 0
    for start in (0, 200, 400):
        url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode(
            {"search_query": q, "sortBy": "submittedDate", "sortOrder": "descending", "start": start, "max_results": 200})
        items = parse_atom(arxiv_get(url), st["cats"])
        items = [it for it in items if it["day"] < to_day.isoformat()]
        n += store_items(items, "", lib_eprints, st)
        if len(items) < 150:
            break
    return n


def refresh(force=False):
    if not _run_lock.acquire(blocking=False):
        return False
    STATUS.update(running=True, error="", stage="arXiv", started=time.time())
    try:
        st = settings()
        if not st["enabled"] or S.Handler.store.readonly:
            return False
        last = kv_get("feed.lastFetch", 0)
        if not force and time.time() - last < FETCH_EVERY:
            return False
        docs, _ = S.Handler.store.all()
        lib_eprints = {S.norm_eprint(p.get("eprint")) for p in docs["papers"].values() if p.get("eprint")}
        url = "https://rss.arxiv.org/rss/" + "+".join(st["cats"])
        day, items = parse_rss(arxiv_get(url))
        n = store_items(items, day or datetime.date.today().isoformat(), lib_eprints, st)
        last_day = kv_get("feed.lastDay", "")
        if day and last_day and day > last_day:
            try:
                n += catch_up(st, datetime.date.fromisoformat(last_day) + datetime.timedelta(days=1), datetime.date.fromisoformat(day), lib_eprints)
            except Exception as e:
                log("catch-up failed: %r" % e)
        if day and day > (last_day or ""):
            kv_set("feed.lastDay", day)
        kv_set("feed.lastFetch", time.time())
        kv_set("feed.lastCats", st["cats"])
        STATUS["stage"] = "INSPIRE"
        _safe(sync_library, docs)
        if st["citations"] and (force or time.time() - kv_get("feed.citeCheck", 0) > CITE_EVERY):
            _safe(check_citations)
        _safe(refresh_provisional, docs)
        STATUS["stage"] = "排序"
        rescore()
        prune(st)
        log("refresh: %d new or updated (day %s)" % (n, day or "?"))
        STATUS["stage"] = ""
        bump()
        _safe(auto_ai, day)
        return True
    except Exception as e:
        STATUS["error"] = "更新失败：%s" % (getattr(e, "reason", None) or e)
        log("refresh failed: %r" % e)
        return False
    finally:
        STATUS.update(running=False, stage="")
        _run_lock.release()


def refresh_async(force=False):
    if STATUS["running"]:
        return
    threading.Thread(target=refresh, args=(force,), daemon=True, name="litlib-feed").start()


def scheduler():
    _safe(upgrade_citation_ranking)
    time.sleep(20)
    while True:
        try:
            if settings()["enabled"]:
                refresh()
        except Exception as e:
            log("scheduler: %r" % e)
        time.sleep(900)


def prune(st):
    cut = (datetime.date.today() - datetime.timedelta(days=st["keepDays"])).isoformat()
    cut_later = (datetime.date.today() - datetime.timedelta(days=max(180, st["keepDays"]))).isoformat()
    db(lambda c: c.execute("DELETE FROM feed WHERE (day < ? AND state NOT IN ('later','accepted')) OR (day < ? AND state = 'later')",
                           (cut, cut_later)), write=True)


# ---------- INSPIRE: library abstracts, citations, provisional papers ----------
def inspire_json(q, fields, size=25):
    url = "https://inspirehep.net/api/literature?" + urllib.parse.urlencode({"q": q, "size": size, "fields": fields, "sort": "mostrecent"})
    data = json.loads(S.http_get(url, timeout=30).decode("utf-8"))
    time.sleep(1.0)
    return data.get("hits", {}).get("hits", [])


def sync_library(docs):
    """Fetch record id and abstract once for each library paper (used for similarity and citation checks)."""
    have = {r[0]: r for r in db(lambda c: c.execute("SELECT did, key, recid, eprint, fetched, cc FROM libx").fetchall())}
    todo = []
    for did, p in docs["papers"].items():
        key, ep = str(p.get("key") or ""), S.norm_eprint(p.get("eprint"))
        h = have.get(did)
        if h and h[1] == key and ((h[2] and h[5] is not None and time.time() - (h[4] or 0) < 30 * 86400) or (not h[2] and time.time() - (h[4] or 0) < 14 * 86400)):
            continue
        if re.fullmatch(r"[^\s:\"]+:\d{4}[a-z]{2,3}", key):
            todo.append((did, key, ep, "texkeys:" + key))
        elif ep and AX_RE.match(ep):
            todo.append((did, key, ep, "arxiv:" + ep))
        else:
            db(lambda c, did=did, key=key: c.execute("INSERT OR REPLACE INTO libx(did, key, recid, eprint, abstract, fetched, cc) VALUES(?,?,?,?,?,?,?)",
                                                     (did, key, "", "", "", time.time(), 0)), write=True)
    for i in range(0, len(todo), 20):
        chunk = todo[i:i + 20]
        hits = inspire_json(" or ".join(t[3] for t in chunk), "control_number,texkeys,arxiv_eprints.value,abstracts.value,citation_count", size=40)
        by_key, by_ep = {}, {}
        for h in hits:
            m = h.get("metadata", {})
            rec = (str(m.get("control_number") or ""), ((m.get("abstracts") or [{}])[0].get("value") or "")[:4000], int(m.get("citation_count") or 0))
            for k in m.get("texkeys") or []:
                by_key[k] = rec
            for e in m.get("arxiv_eprints") or []:
                by_ep[S.norm_eprint(e.get("value"))] = rec

        def f(c, chunk=chunk):
            for did, key, ep, _ in chunk:
                rec = by_key.get(key) or by_ep.get(ep) or ("", "", 0)
                c.execute("INSERT OR REPLACE INTO libx(did, key, recid, eprint, abstract, fetched, cc) VALUES(?,?,?,?,?,?,?)",
                          (did, key, rec[0], ep, rec[1], time.time(), rec[2]))
        db(f, write=True)


def check_citations():
    rows = db(lambda c: c.execute("SELECT key, recid FROM libx WHERE recid != ''").fetchall())
    by_rec = {r[1]: r[0] for r in rows}
    since = (datetime.date.today() - datetime.timedelta(days=14)).isoformat()
    found = kv_get("feed.cites", {}) or {}
    recs = list(by_rec)
    for i in range(0, len(recs), 25):
        chunk = recs[i:i + 25]
        q = "(%s) and de >= %s" % (" or ".join("refersto:recid:" + r for r in chunk), since)
        for h in inspire_json(q, "arxiv_eprints,references.record,titles.title,abstracts.value,authors.full_name,earliest_date", size=100):
            m = h.get("metadata", {})
            refs = {str(r["record"]["$ref"]).rsplit("/", 1)[-1] for r in m.get("references") or [] if isinstance(r.get("record"), dict) and r["record"].get("$ref")}
            hit = [by_rec[x] for x in chunk if x in refs]
            for e in m.get("arxiv_eprints") or []:
                aid = S.norm_eprint(e.get("value"))
                if hit and aid:
                    found[aid] = sorted(set(found.get(aid, [])) | set(hit))
                    add_citing(aid, m, e.get("categories") or [])
    cutoff = (datetime.date.today() - datetime.timedelta(days=60)).strftime("%y%m")
    found = {k: v for k, v in found.items() if not re.match(r"^\d{4}\.", k) or k[:4] >= cutoff}
    kv_set("feed.cites", found)
    kv_set("feed.citeCheck", time.time())


def add_citing(aid, m, cats):
    """A new paper that cites the library but was not in the listings we fetched: add it with INSPIRE's metadata."""
    if not AX_RE.match(aid):
        return
    names = []
    for a in (m.get("authors") or [])[:60]:
        fn = str(a.get("full_name") or "")
        names.append((fn.split(",", 1)[1].strip() + " " + fn.split(",", 1)[0].strip()) if "," in fn else fn)
    day = kv_get("feed.lastDay", "") or datetime.date.today().isoformat()  # shown with the listing in which it was found
    it = {"id": aid, "ver": 1, "kind": "cite", "title": norm_ws(((m.get("titles") or [{}])[0]).get("title", "")),
          "authors": ", ".join(names), "abstract": norm_ws(((m.get("abstracts") or [{}])[0]).get("value", "")), "cats": cats, "day": day}

    def f(c):
        if not c.execute("SELECT 1 FROM feed WHERE id = ?", (aid,)).fetchone():
            c.execute("INSERT INTO feed(id, ver, day, kind, cats, title, authors, abstract, added) VALUES(?,?,?,?,?,?,?,?,?)",
                      (aid, 1, it["day"], "cite", json.dumps(cats), it["title"], it["authors"], it["abstract"], time.time()))
    db(f, write=True)


def refresh_provisional(docs):
    """Papers taken in before INSPIRE knew them: fill in the INSPIRE record once it exists (the document id stays)."""
    for did, p in list(docs["papers"].items()):
        if not p.get("provisional") or not p.get("eprint"):
            continue
        try:
            es = S.parse_bib(S.inspire("arxiv:" + S.norm_eprint(p["eprint"])))
        except Exception as e:
            log("provisional %s: %r" % (did, e))
            continue
        time.sleep(0.5)
        if not es:
            continue
        f = es[0]["f"]
        jr = S.clean(f.get("journal", ""))
        if jr and f.get("volume"):
            jr += " " + f["volume"]
        meta = {"key": es[0]["key"], "bibtex": es[0]["raw"], "title": S.clean(f.get("title")) or p.get("title", ""),
                "authors": S.fmt_authors(f.get("author")) or p.get("authors", ""), "year": f.get("year", "") or p.get("year", ""),
                "doi": f.get("doi", ""), "journal": jr, "checked": datetime.date.today().isoformat(), "provisional": False}
        S.Handler.store.patch("papers", did, meta)
        log("provisional %s now %s" % (did, es[0]["key"]))


# ---------- ranking on this machine ----------
STOP = set("""a about above after again against all also although among an and any are as at be because been before being below
between both but by can could did do does doing done down during each either et etc few for from further had has have having
here how however i if in into is it its itself just less many may might more most much must no nor not now of off on once only
or other our ours out over own per rather same several should since so some such than that the their them then there these
they this those through thus to too under until up upon us using very via was we were what when where whether which while who
whom why will with within without would yet al paper work show shows shown study studies studied present presents propose
proposed find found results result use used based approach new also novel recent recently furthermore moreover here
consider considered obtain obtained investigate investigated discuss discussed provide provides analysis method methods
two one three first second via respectively given general particular different various well large small""".split())


def stem(w):
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and w.endswith(("ses", "xes", "ches", "shes")):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def ascii_fold(s):
    return "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))


def _words(text):
    t = ascii_fold(text or "")
    t = re.sub(r"\\([A-Za-z]+)", r" \1 ", t)
    return re.findall(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", t.lower())


def tokens(text):
    """Stemmed content words for similarity; hyphenated words count whole and by parts."""
    out = []
    for w in _words(text):
        parts = w.split("-")
        for x in ([w.replace("-", "")] + parts) if len(parts) > 1 else parts:
            x = stem(x)
            if len(x) > 1 and x not in STOP:
                out.append(x)
    return out


def useq(text):
    """Stemmed words in reading order, hyphens split, for phrase matching of keywords."""
    return [x for x in (stem(p) for w in _words(text) for p in w.split("-")) if len(x) > 1 and x not in STOP]


def has_seq(seq, kw, prefix=False):
    n = len(kw)
    if not n:
        return False
    for i in range(len(seq) - n + 1):
        if seq[i:i + n - 1] == kw[:-1] and (seq[i + n - 1].startswith(kw[-1]) if prefix else seq[i + n - 1] == kw[-1]):
            return True
    return False


class Space:
    def __init__(self, docs_tokens):
        n = max(1, len(docs_tokens))
        df = Counter()
        for toks in docs_tokens:
            df.update(set(toks))
        self.idf = {w: math.log((n + 1) / (c + 0.5)) for w, c in df.items()}
        self.default = math.log(n + 1)

    def vec(self, toks):
        tf = Counter(toks)
        v = {w: (1 + math.log(c)) * self.idf.get(w, self.default) for w, c in tf.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {w: x / norm for w, x in v.items()}


def cos(a, b):
    if len(a) > len(b):
        a, b = b, a
    return sum(x * b.get(w, 0.0) for w, x in a.items())


def centroid(vs):
    acc = Counter()
    for v in vs:
        acc.update(v)
    norm = math.sqrt(sum(x * x for x in acc.values())) or 1.0
    return {w: x / norm for w, x in acc.items()}


def name_key(name):
    """'Robert M. Wald' / 'R. M. Wald' / 'Wald, Robert M.' -> ('wald', 'r')"""
    s = ascii_fold(str(name or "")).strip().lower()
    s = re.sub(r"\s+(jr|sr|ii|iii)\.?$", "", s)
    if not s or "collaboration" in s or s in ("et al.", "others"):
        return None
    if "," in s:
        last, first = [x.strip() for x in s.split(",", 1)]
    else:
        w = s.replace(".", ". ").split()
        last, first = (w[-1], " ".join(w[:-1])) if w else ("", "")
    last = re.sub(r"[^a-z' -]", "", last).strip()
    fi = re.sub(r"[^a-z]", "", first)[:1]
    return (last, fi) if last else None


def split_authors(s):
    s = str(s or "")
    return [x.strip() for x in re.split(r",\s*|\s+and\s+", s) if x.strip()]


def kw_groups(lines):
    """'SIGW | scalar-induced gravitational wave' -> ('SIGW', [(seq, prefix), ...]); a trailing * matches word starts."""
    out = []
    for ln in lines:
        alts = [a.strip() for a in ln.split("|") if a.strip()]
        pats = [(useq(a.rstrip("*")), a.endswith("*")) for a in alts]
        pats = [(q, pf) for q, pf in pats if q]
        if pats:
            out.append((alts[0], pats))
    return out


def upgrade_citation_ranking():
    """Rebuild saved citation-weighted scores once, locally, without fetching new data."""
    if S is None or S.Handler.store.readonly or kv_get("feed.citationRankVersion", 0) >= 1:
        return
    days = db(lambda c: c.execute("SELECT DISTINCT day FROM feed WHERE cites NOT IN ('', '[]') ORDER BY day DESC").fetchall())
    for (day,) in days:
        rescore([day])
    kv_set("feed.citationRankVersion", 1)


def rescore(days=None):
    assert S is not None
    st = settings()
    docs, _ = S.Handler.store.all()
    papers = docs["papers"]
    libx = {r[0]: r for r in db(lambda c: c.execute("SELECT did, key, recid, eprint, abstract FROM libx").fetchall())}
    if days is None:  # recent days only: older listings keep their last ranking
        since = (datetime.date.today() - datetime.timedelta(days=10)).isoformat()
        days = [r[0] for r in db(lambda c: c.execute("SELECT DISTINCT day FROM feed WHERE day >= ?", (since,)).fetchall())]
        if not days:
            return 0
    q = "SELECT id, ver, day, kind, cats, title, authors, abstract, ai, state, extra FROM feed"
    rows = db(lambda c: c.execute(q + (" WHERE day IN (%s)" % ",".join("?" * len(days)) if days else ""), tuple(days or ())).fetchall())
    if not rows:
        return 0
    cites = (kv_get("feed.cites", {}) or {}) if st["citations"] else {}
    lib_keys = {}
    for did, paper in papers.items():
        key = paper.get("key")
        meta = libx.get(did)
        if key:
            recid = meta[2] if meta and meta[1] == key else ""
            ep = S.norm_eprint(paper.get("eprint"))
            lib_keys[key] = ("recid", recid) if recid else (("arxiv", ep) if ep else ("key", key))
    lib_by_ep = {S.norm_eprint(p.get("eprint")): did for did, p in papers.items() if p.get("eprint")}

    lib_toks = {did: tokens((p.get("title") or "") + " " + (p.get("title") or "") + " " + (libx.get(did, [""] * 5)[4] or "")) for did, p in papers.items()}
    item_toks = {r[0]: tokens((r[5] or "") + " " + (r[5] or "") + " " + (r[7] or "")) for r in rows}
    space = Space(list(lib_toks.values()) + list(item_toks.values()))
    lib_vec = {did: space.vec(t) for did, t in lib_toks.items() if t}

    projects = docs.get("projects") or {}
    claims_by = {}
    for c in (docs.get("claims") or {}).values():
        if c.get("project"):
            claims_by.setdefault(c["project"], []).append(str(c.get("text") or ""))
    proj = {}
    for pid, p in projects.items():
        if not (p.get("name") or p.get("short")):
            continue
        tv = space.vec(tokens(" ".join([str(p.get("name") or ""), str(p.get("short") or ""), str(p.get("goal") or "")] + claims_by.get(pid, []))))
        members = [lib_vec[did] for did, x in papers.items() if pid in (x.get("projects") or []) and did in lib_vec]
        proj[pid] = (p.get("short") or p.get("name"), tv, centroid(members) if len(members) >= 2 else None)

    dismissed = db(lambda c: c.execute("SELECT title, abstract FROM feed WHERE state = 'dismissed' ORDER BY added DESC LIMIT 300").fetchall())
    neg = centroid([space.vec(tokens((t or "") + " " + (a or ""))) for t, a in dismissed]) if len(dismissed) >= 5 else None

    watch = {}
    for a in st["authors"]:
        k = name_key(a)
        if k:
            watch.setdefault(k[0], []).append((k[1], a))
    kws = kw_groups(st["keywords"])

    out = []
    for r in rows:
        aid, ver, day, kind, cats, title, authors, abstract, ai, state, extra = r
        ai = json.loads(ai or "{}")
        extra = json.loads(extra or "{}")
        v = space.vec(item_toks[aid])
        reasons, score, tier = [], 0.0, "rest"
        # library paper updated
        in_lib = lib_by_ep.get(aid)
        if in_lib:
            if kind.startswith("replace"):
                reasons.append({"t": "lib", "text": "库内论文更新到 v%d" % ver, "did": in_lib})
                tier = "lib"
            else:
                reasons.append({"t": "inlib", "text": "已在文献库", "did": in_lib})
        # citations of library papers
        unique = {}
        for key in sorted(set(cites.get(aid) or [])):
            if key in lib_keys:
                unique.setdefault(lib_keys[key], key)
        ck = list(unique.values())
        if ck:
            label = "引用库内 %d 篇：%s%s" % (len(ck), "、".join(ck[:3]), "…" if len(ck) > 3 else "")
            reasons.append({"t": "cite", "text": label, "keys": ck})
        # followed authors
        hits = []
        for nm in split_authors(authors):
            k = name_key(nm)
            if k and k[0] in watch and any(not fi or not k[1] or fi == k[1] for fi, _ in watch[k[0]]):
                hits.append(nm)
        if hits:
            reasons.append({"t": "author", "text": "关注作者 " + "、".join(hits[:3]), "names": hits})
            score += 8 + 2 * min(len(hits) - 1, 2)
        # keywords
        ft, fa, kwh = useq(title), useq(abstract), []
        for label, pats in kws:
            if any(has_seq(ft, q, pf) for q, pf in pats):
                kwh.append(label); score += 4
            elif any(has_seq(fa, q, pf) for q, pf in pats):
                kwh.append(label); score += 2.5
        if kwh:
            reasons.append({"t": "kw", "text": "关键词 " + "、".join(kwh[:4]), "kws": kwh})
        # similar library papers
        sims = sorted(((cos(v, lv), did) for did, lv in lib_vec.items()), reverse=True)[:6]
        top = [(s, did) for s, did in sims if s >= 0.15]
        if top:
            reasons.append({"t": "sim", "text": "相似 " + "、".join(papers[d].get("key") or d for s, d in top[:2]),
                            "dids": [d for s, d in top[:3]], "sim": round(top[0][0], 3)})
        if sims and sims[0][0] >= 0.1:
            score += 30 * sims[0][0]
        tagscore = Counter()
        for s, did in sims[:5]:
            if s >= 0.1:
                for t in S_tags(papers[did]):
                    tagscore[t] += s
        sug_tags = [t for t, s in tagscore.most_common(5) if s >= 0.18]
        # projects
        pscores = []
        for pid, (nm, tv, cv) in proj.items():
            s = max(0.8 * cos(v, tv), cos(v, cv) if cv else 0.0)
            if s >= 0.15:
                pscores.append((s, pid, nm))
        pscores.sort(reverse=True)
        if pscores:
            reasons.append({"t": "proj", "text": "可能与 " + "、".join(n for s, p, n in pscores[:2]) + " 有关", "pids": [p for s, p, n in pscores[:2]]})
            score += 15 * pscores[0][0]
        if neg:
            score -= 8 * max(0.0, cos(v, neg) - 0.1)
        # model ranking, if any
        if isinstance(ai.get("score"), (int, float)):
            a = max(0, min(10, ai["score"]))
            score = 0.6 * score + 1.2 * a
            if ai.get("why"):
                reasons.append({"t": "ai", "text": ai["why"], "by": ai.get("by", "")})
        if tier != "lib":
            if hits:
                tier = "must"
            elif kwh or (top and top[0][0] >= 0.22) or (pscores and pscores[0][0] >= 0.22) or score >= 8 or ai.get("score", 0) >= 7:
                tier = "rel"
            if ai.get("score") is not None and ai["score"] <= 2 and not hits:
                tier = "rest"
        extra.update({"tags": sug_tags, "projects": [p for s, p, n in pscores[:3]]})
        out.append((round(score, 3), tier, json.dumps(reasons, ensure_ascii=False), json.dumps(extra, ensure_ascii=False), json.dumps(ck), aid))
    db(lambda c: c.executemany("UPDATE feed SET score = ?, tier = ?, reasons = ?, extra = ?, cites = ? WHERE id = ?", out), write=True)
    bump()
    return len(out)


def S_tags(p):
    return [t for t in re.split(r"\s*[,，;；]\s*", str(p.get("tags") or "")) if t.strip()]


def author_suggestions(limit=40):
    docs, _ = S.Handler.store.all()
    c, show = Counter(), {}
    for p in docs["papers"].values():
        for nm in split_authors(p.get("authors")):
            k = name_key(nm)
            if k and len(k[0]) > 1:
                c[k] += 1
                show.setdefault(k, nm)
    have = {name_key(a) for a in settings()["authors"]}
    return [{"name": show[k], "n": n} for k, n in c.most_common(limit * 2) if n >= 2 and k not in have][:limit]


# ---------- reading and acting ----------
COLS = ("id", "ver", "day", "kind", "cats", "title", "authors", "abstract", "score", "tier", "reasons", "extra", "ai", "state", "seen", "cites")


def row_dict(r):
    d = dict(zip(COLS, r))
    for k in ("cats", "reasons", "extra", "ai", "cites"):
        d[k] = json.loads(d[k] or ("{}" if k in ("extra", "ai") else "[]"))
    return d


def citation_top(rows):
    return sorted(rows, key=lambda r: (-r[1], -r[2], r[0]))[:DAILY_CITATION_LIMIT]


def citation_unseen(since):
    if not settings()["citations"]:
        return {}
    rows = db(lambda c: c.execute("SELECT day, id, cites, score, tier, seen, state FROM feed WHERE day >= ?"
                                  " AND state IN ('', 'seen') AND tier != 'lib' AND cites NOT IN ('', '[]')", (since,)).fetchall())
    by_day = {}
    for day, aid, cites, score, tier, seen, state in rows:
        n = len(json.loads(cites))
        if n:
            by_day.setdefault(day, []).append((aid, n, score, tier == 'rest' and not seen and not state))
    return {day: sum(r[3] for r in citation_top(v)) for day, v in by_day.items()}


def listing(day=None, state="open"):
    days = [{"day": d, "n": n, "unseen": u} for d, n, u in db(lambda c: c.execute(
        "SELECT day, COUNT(*), SUM(CASE WHEN seen = 0 AND state = '' AND tier IN ('lib','must','rel') THEN 1 ELSE 0 END) FROM feed GROUP BY day ORDER BY day DESC LIMIT 90").fetchall())]
    if days:
        unseen = citation_unseen(days[-1]["day"])
        for d in days:
            d["unseen"] += unseen.get(d["day"], 0)
    counts = dict(db(lambda c: c.execute("SELECT state, COUNT(*) FROM feed GROUP BY state").fetchall()))
    sel = "SELECT %s FROM feed" % ", ".join(COLS)
    if state in ("later", "accepted", "dismissed"):
        rows = db(lambda c: c.execute(sel + " WHERE state = ? ORDER BY day DESC, score DESC LIMIT 500", (state,)).fetchall())
        day = ""
    else:
        if not day or day == "latest":
            day = days[0]["day"] if days else ""
        rows = db(lambda c: c.execute(sel + " WHERE day = ? AND state IN ('', 'seen') ORDER BY score DESC, id", (day,)).fetchall())
    items = [row_dict(r) for r in rows]
    if state not in ("later", "accepted", "dismissed") and settings()["citations"]:
        top = citation_top((r["id"], len(r["cites"]), r["score"], r) for r in items if r["cites"] and r["tier"] != "lib")
        selected = {r[0]: i for i, r in enumerate(top)}
        for _, _, _, item in top:
            item["tier"] = "cite"
        items.sort(key=lambda r: selected.get(r["id"], DAILY_CITATION_LIMIT))
    return {"days": days, "day": day, "state": state, "items": items,
            "counts": {"later": counts.get("later", 0), "accepted": counts.get("accepted", 0), "dismissed": counts.get("dismissed", 0)},
            "status": status()}


def status():
    st = settings()
    return {"enabled": st["enabled"], "running": STATUS["running"], "stage": STATUS["stage"], "error": STATUS["error"],
            "lastFetch": kv_get("feed.lastFetch", 0), "lastDay": kv_get("feed.lastDay", ""), "citeCheck": kv_get("feed.citeCheck", 0),
            "rev": feed_rev(), "badge": badge()}


def set_state(aid, state):
    if state not in ("", "later", "dismissed"):
        raise ValueError("状态只能是 later / dismissed / 空")
    n = db(lambda c: c.execute("UPDATE feed SET state = ?, seen = 1 WHERE id = ?", (state, aid)).rowcount, write=True)
    if not n:
        raise KeyError(aid)
    bump()
    return {"ok": True}


def mark_seen(day):
    db(lambda c: c.execute("UPDATE feed SET seen = 1 WHERE day = ? AND seen = 0", (str(day),)), write=True)
    bump()
    return {"ok": True}


def get_item(aid):
    row = db(lambda c: c.execute("SELECT %s FROM feed WHERE id = ?" % ", ".join(COLS), (aid,)).fetchone())
    if not row:
        raise KeyError(aid)
    return row_dict(row)


def accept(aid, project=None, tags=None):
    """Take a feed paper into the library: INSPIRE record if INSPIRE knows it already, otherwise a provisional
    entry from the arXiv metadata that is completed from INSPIRE on a later refresh."""
    it = get_item(aid)
    store = S.Handler.store
    tags = [t for t in (tags or []) if isinstance(t, str) and t.strip()][:12]
    res = S.add_papers(store, [aid], project or None)[0]
    docs, _ = store.all()
    if res["status"] in ("added", "updated"):
        did = S.id_of(res["key"])
    else:
        did = S.id_of("arXiv:" + aid)
        if did not in docs["papers"]:
            pid = S.find_project(docs, project) if project else None
            names = split_authors(it["authors"])
            d = S.blank_paper("arXiv:" + aid)
            d.update({"title": it["title"], "authors": S.fmt_authors(" and ".join(names[:30]) + (" and others" if len(names) > 30 else "")),
                      "year": ("20" + aid[:2]) if re.match(r"^\d{4}\.", aid) else "", "eprint": aid, "pub": "arxiv",
                      "projects": [pid] if pid else [], "provisional": True, "abstract": it["abstract"][:4000]})
            store.put("papers", did, d)
            if S.autopdf_enabled(store):
                S.pdf_queue(store, [did])
        res = {"input": aid, "status": "provisional", "key": "arXiv:" + aid, "title": it["title"],
               "note": "INSPIRE 还没有收录，先用 arXiv 信息建了条目，之后自动补全"}
        docs, _ = store.all()
    p = docs["papers"].get(did) or {}
    if tags:
        cur = S_tags(p)
        new = cur + [t for t in tags if t not in cur]
        if new != cur:
            store.patch("papers", did, {"tags": ", ".join(new)})
    update_json(aid, "extra", lambda e: dict(e, did=did))
    db(lambda c: c.execute("UPDATE feed SET state = 'accepted', seen = 1 WHERE id = ?", (aid,)), write=True)
    bump()
    res["did"] = did
    return res


# ---------- model tasks ----------
def project_context(st_ai, with_goals=None):
    docs, _ = S.Handler.store.all()
    goals = st_ai.get("sendGoals") if with_goals is None else with_goals
    lines = []
    for pid, p in sorted((docs.get("projects") or {}).items(), key=lambda kv: float(kv[1].get("order") or 0)):
        if not (p.get("name") or p.get("short")):
            continue
        s = "- id=%s：%s" % (pid, p.get("short") or p.get("name"))
        if p.get("name") and p.get("name") != p.get("short"):
            s += "（%s）" % p["name"]
        if goals and p.get("goal"):
            s += "；目标：" + str(p["goal"])[:300]
        lines.append(s)
    return "\n".join(lines) or "（没有项目）"


RANK_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"], "properties": {"items": {
    "type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["id", "score", "why", "projects"],
                               "properties": {"id": {"type": "string"}, "score": {"type": "integer"}, "why": {"type": "string"},
                                              "projects": {"type": "array", "items": {"type": "string"}}}}}}}
BRIEF_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["tldr", "result", "method", "relevance"],
                "properties": {"tldr": {"type": "string"}, "result": {"type": "string"}, "method": {"type": "string"}, "relevance": {"type": "string"}}}


def candidates(day, n=30):
    rows = db(lambda c: c.execute("SELECT id FROM feed WHERE day = ? AND state IN ('', 'seen') AND kind NOT LIKE 'replace%' ORDER BY score DESC LIMIT ?",
                                  (day, n)).fetchall())
    return [r[0] for r in rows]


def build_rank(payload, st_ai):
    ids = [str(x) for x in (payload.get("ids") or [])][:40]
    if not ids:
        raise ValueError("没有要排序的论文")
    fs = settings()
    items = [get_item(i) for i in ids]
    parts = []
    for it in items:
        au = split_authors(it["authors"])
        loc = "；".join(r["text"] for r in it["reasons"] if r["t"] != "ai")
        parts.append("<paper id=\"%s\">\n标题：%s\n作者：%s\n分类：%s\n本地线索：%s\n摘要：%s\n</paper>" % (
            it["id"], it["title"], ", ".join(au[:6]) + (" 等" if len(au) > 6 else ""), " ".join(it["cats"]), loc or "无", it["abstract"][:1500]))
    prompt = ("下面是今天 arXiv 上的 %d 篇候选论文。请按“这位研究者值得读的程度”给每篇打 0–10 的整数分（10 = 必须马上读；"
              "0 = 与其研究无关），并用一句不超过 50 字的中文说明理由，理由要具体到和哪个研究兴趣或项目有关。"
              "projects 里只填下面项目清单里出现的 id，没有就给空数组。每篇都要返回，id 原样照抄。\n\n"
              "<data>\n研究兴趣：%s\n关键词：%s\n项目：\n%s\n\n%s\n</data>") % (
        len(items), fs["interests"] or "（未填写）", "；".join(fs["keywords"]) or "（未填写）", project_context(st_ai), "\n\n".join(parts))
    return prompt, RANK_SCHEMA, {"ids": ids}


def apply_rank(payload, res, meta):
    ok = set(meta["ids"])
    pids = set((get_doc_projects()))
    who = payload.get("_by", "")
    n, days = 0, set()
    for x in res.get("items") or []:
        if x.get("id") not in ok:
            continue
        ai = {"score": max(0, min(10, int(x.get("score") or 0))), "why": str(x.get("why") or "")[:160],
              "projects": [p for p in x.get("projects") or [] if p in pids][:3], "by": who, "at": time.time()}
        d = update_json(x["id"], "ai", lambda old, ai=ai: dict(old, **ai))
        if d:
            days.add(d)
        n += 1
    if days:
        rescore(sorted(days))
    return {"ranked": n}


def get_doc_projects():
    return [r[0] for r in db(lambda c: c.execute("SELECT id FROM docs WHERE col = 'projects'").fetchall())]


def build_brief(payload, st_ai):
    it = get_item(str(payload.get("id") or ""))
    fs = settings()
    prompt = ("请为下面这篇 arXiv 论文写一份给理论物理研究者的速读卡：tldr 一句话结论；result 主要结果（可用 LaTeX）；"
              "method 方法与关键假设；relevance 与这位研究者的兴趣或项目可能有什么关系（没有就直说没有）。每项不超过 120 字。\n\n"
              "<data>\n研究兴趣：%s\n项目：\n%s\n\n标题：%s\n作者：%s\n摘要：%s\n</data>") % (
        fs["interests"] or "（未填写）", project_context(st_ai), it["title"], it["authors"][:400], it["abstract"][:3000])
    return prompt, BRIEF_SCHEMA, {"id": it["id"]}


def apply_brief(payload, res, meta):
    brief = {k: str(res.get(k) or "")[:600] for k in ("tldr", "result", "method", "relevance")}
    brief.update(by=payload.get("_by", ""), at=time.time())
    update_json(meta["id"], "ai", lambda old: dict(old, brief=brief))
    bump()
    return brief


def register_ai_tasks():
    AI.register_task("feed_rank", "每日 arXiv 精排",
                     "当天候选论文（最多 30 篇）的标题、作者、分类和摘要；你的研究兴趣、关键词和项目名称（打开“发送项目目标”时再加项目目标）",
                     build_rank, apply_rank, timeout=420, auto=True)
    AI.register_task("paper_brief", "单篇速读卡",
                     "这一篇的标题、作者和摘要；你的研究兴趣和项目名称（打开“发送项目目标”时再加项目目标）",
                     build_brief, apply_brief, timeout=240)


def submit_rank(day, provider_id=None):
    st = settings()
    ids = candidates(day or kv_get("feed.lastDay", ""))
    if not ids:
        raise ValueError("这一天没有候选论文")
    pid = provider_id or (AI.load_settings()["tasks"].get("feed_rank") or {}).get("provider")
    return AI.submit("feed_rank", {"day": day, "ids": ids, "_by": pid or ""}, pid)


def submit_brief(aid, provider_id=None):
    get_item(aid)
    pid = provider_id or (AI.load_settings()["tasks"].get("paper_brief") or {}).get("provider")
    return AI.submit("paper_brief", {"id": aid, "_by": pid or ""}, pid)


def auto_ai(day):
    pid = AI.auto_provider("feed_rank")
    if not pid or not day:
        return
    ids = [i for i in candidates(day) if not isinstance(get_item(i)["ai"].get("score"), int)]
    if ids:
        AI.submit("feed_rank", {"day": day, "ids": ids, "_by": pid}, pid, origin="auto")
