#!/usr/bin/env python3
"""Offline tests for the daily arXiv feed and the optional model calls.

No network: the RSS listing comes from tests/fixtures, and the model CLIs are small fake scripts.
Run: /usr/bin/python3 tests/feed_ai.py
"""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

HERE = Path(__file__).resolve().parent
SERVER = HERE.parent / "server" / "server.py"
SECRET = "test-secret-0123456789"

FAKE_CODEX = r'''#!/usr/bin/env python3
import json, os, re, sys, time
a = sys.argv[1:]
if a[:1] == ["--version"]:
    print("codex-cli 0.0.0 (test)"); sys.exit(0)
assert a[0] == "exec" and "--sandbox" in a and a[a.index("--sandbox") + 1] == "read-only" and a[-1] == "-", a
assert not any(k.startswith("LITLIB_") for k in os.environ), "secrets leaked into the CLI environment"
assert not os.listdir(".") or set(os.listdir(".")) <= {"schema.json", "prompt.txt", "stdout.txt", "stderr.txt"}, os.listdir(".")
schema = json.load(open(a[a.index("--output-schema") + 1]))
prompt = sys.stdin.read()
if "SLOW" in os.path.basename(os.path.dirname(os.path.abspath(sys.argv[0]))):
    time.sleep(60)
props = schema["properties"]
if "items" in props:
    res = {"items": [{"id": i, "score": 9, "why": "test", "projects": []} for i in re.findall(r'<paper id="([^"]+)"', prompt)]}
elif "tldr" in props:
    res = {"tldr": "t", "result": "r", "method": "m", "relevance": "x"}
else:
    res = {"ok": True, "note": "fake codex"}
open(a[a.index("-o") + 1], "w").write(json.dumps(res))
'''


def main():
    with tempfile.TemporaryDirectory(prefix="litlib-feedai-") as tmp:
        root = Path(tmp)
        for d in ("bin", "SLOWbin"):
            (root / d).mkdir()
            exe = root / d / "codex"
            exe.write_text(FAKE_CODEX, encoding="utf-8")
            exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
        unit(root)
        http(root)
    print("PASS: RSS parsing, keyword and author matching, ranking tiers, states, AI settings guard, CLI run, cancel")


def unit(root):
    """Parse the fixture and rank it against a tiny library, in-process."""
    os.environ["LITLIB_DATA"] = str(root / "unit")
    sys.path.insert(0, str(SERVER.parent))
    import server as S
    import litlib_ai as A
    import litlib_feed as F
    os.makedirs(root / "unit", exist_ok=True)
    S.Handler.store = S.Store(str(root / "unit" / "litlib.sqlite"))
    day, items = F.parse_rss((HERE / "fixtures" / "arxiv-rss.xml").read_bytes())
    assert day == "2026-12-04" and len(items) == 4, (day, items)
    assert items[0]["id"] == "2612.90001" and items[0]["kind"] == "new" and "Robert M. Wald" in items[0]["authors"]
    assert items[2]["kind"] == "replace" and items[2]["ver"] == 3
    assert F.name_key("Robert M. Wald") == F.name_key("R. Wald") == F.name_key("Wald, Robert") == ("wald", "r")
    kws = F.kw_groups(["SIGW | scalar-induced gravitational wave", "covariant phase space", "holograph*"])
    seq = F.useq(items[0]["title"] + " " + items[0]["abstract"])
    assert F.has_seq(seq, kws[0][1][1][0]) and F.has_seq(seq, kws[1][1][0][0])
    assert F.has_seq(F.useq("Holographic entanglement"), kws[2][1][0][0], True)
    S.Handler.store.put("papers", "Lib:2026aa", {"key": "Lib:2026aa", "title": "A library paper", "eprint": "2601.00001", "tags": "领域/宇宙学"})
    S.Handler.store.put("meta", "feed", dict(F.DEFAULTS, enabled=True, keywords=["SIGW | scalar-induced gravitational wave"], authors=["R. M. Wald"]))
    lib = {"2601.00001"}
    n = F.store_items(items, day, lib, F.settings())
    assert n == 3, n  # the unrelated replacement is dropped
    F.rescore([day])
    rows = {r["id"]: r for r in F.listing(day)["items"]}
    assert rows["2612.90001"]["tier"] == "must", rows["2612.90001"]
    assert {r["t"] for r in rows["2612.90001"]["reasons"]} >= {"author", "kw"}
    assert rows["2601.00001"]["tier"] == "lib"
    assert rows["2612.90002"]["tier"] == "rest"
    F.set_state("2612.90002", "dismissed")
    assert F.listing(state="dismissed")["items"][0]["id"] == "2612.90002"
    S.Handler.store.close()
    model_redirect(A)


def model_redirect(ai):
    requests = []

    class Model(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_POST(self):
            requests.append(self.path)
            self.send_response(302)
            self.send_header("Location", "/unexpected-provider")
            self.end_headers()

        def do_GET(self):
            requests.append(self.path)
            self.send_error(500)

    with HTTPServer(("127.0.0.1", 0), Model) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            try:
                ai._post_json("http://127.0.0.1:%d/chat/completions" % server.server_port,
                              {"prompt": "synthetic"}, {"Authorization": "Bearer non-secret-test"}, 3)
            except HTTPError as error:
                assert error.code == 302
                error.close()
            else:
                raise AssertionError("model endpoint redirect was followed")
            assert requests == ["/chat/completions"], requests
        finally:
            server.shutdown()
            thread.join(2)


def http(root):
    data = root / "data"
    ready = root / "ready.json"
    env = {k: v for k, v in os.environ.items() if not k.startswith("LITLIB_")}
    env.update(LITLIB_DATA=str(data), LITLIB_HOST="127.0.0.1", LITLIB_PORT="0", LITLIB_READY_FILE=str(ready),
               LITLIB_UI_SECRET=SECRET, PYTHONDONTWRITEBYTECODE="1")
    with (root / "server.log").open("wb") as log:
        proc = subprocess.Popen([sys.executable, str(SERVER)], env=env, stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 10
            while not ready.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            port = json.loads(ready.read_text())["port"]
            opener = build_opener(ProxyHandler({}))

            def call(path, body=None, secret=True, expect=200):
                h = {"X-Litlib": "1", "Content-Type": "application/json"}
                if secret:
                    h["X-Litlib-AI"] = SECRET
                req = Request("http://127.0.0.1:%d%s" % (port, path), data=None if body is None else json.dumps(body).encode(),
                              method="GET" if body is None else "POST", headers=h)
                try:
                    with opener.open(req, timeout=10) as r:
                        assert r.status == expect, (path, r.status)
                        return json.loads(r.read())
                except HTTPError as e:
                    assert e.code == expect, (path, e.code, e.read())
                    return json.loads(e.read() or b"{}")

            def wait(job):
                for _ in range(100):
                    j = call("/api/ai/jobs/" + job)
                    if j["status"] in ("done", "error", "cancelled"):
                        return j
                    time.sleep(0.1)
                raise AssertionError("job did not finish")

            rv = call("/api/rev")
            assert rv["feedRev"] == 0 and rv["feedBadge"] == 0
            assert call("/api/ai/settings")["enabled"] is False
            for path in ("settings", "detect", "log", "jobs/not-a-job"):
                call("/api/ai/" + path, secret=False, expect=403)
            call("/api/ai/settings", {"enabled": True}, secret=False, expect=403)
            call("/api/ai/settings", {"providers": [{"id": "x", "type": "codex", "path": "/bin/sh"}]}, expect=400)
            st = call("/api/ai/settings", {"enabled": True, "providers": [
                {"id": "codex", "type": "codex", "path": str(root / "bin" / "codex")},
                {"id": "slow", "type": "codex", "path": str(root / "SLOWbin" / "codex")},
                {"id": "api", "type": "openai", "baseUrl": "https://example.invalid/v1", "model": "m"}],
                "tasks": {"paper_brief": {"provider": "codex"}}})
            assert [p["id"] for p in st["providers"]] == ["codex", "slow", "api"] and st["secretMode"]
            call("/api/ai/settings", {"providers": [{"id": "api", "type": "openai", "baseUrl": "http://example.com/v1", "model": "m"}]}, expect=400)
            for url in ("https://user@example.com/v1", "https://example.com/v1?key=abc", "https://example.com/v1#anchor"):
                call("/api/ai/settings", {"providers": [{"id": "api", "type": "openai", "baseUrl": url, "model": "m"}]}, expect=400)
            j = wait(call("/api/ai/test", {"provider": "codex"})["job"])
            assert j["status"] == "done" and j["result"]["ok"] is True, j
            j = call("/api/ai/test", {"provider": "slow"})["job"]
            time.sleep(0.8)
            assert call("/api/ai/jobs/%s/cancel" % j, {})["id"] == j
            assert wait(j)["status"] == "cancelled"
            log = call("/api/ai/log")["log"]
            assert [x["status"] for x in log[:2]] == ["cancelled", "ok"], log
            assert not (data / "litlib.sqlite").read_bytes().count(b"test-secret")
            print("ok: AI guard, CLI run, cancel")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    main()
