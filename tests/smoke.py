#!/usr/bin/env python3
"""Offline smoke test; optionally pass server.py from an unpacked app."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, build_opener, ProxyHandler


def test(script):
    test_webkit = os.environ.get("LITLIB_TEST_WEBKIT") == "1"
    check = Path(__file__).with_name("startup.swift")
    with tempfile.TemporaryDirectory(prefix="litlib-smoke-") as tmp:
        root = Path(tmp)
        data = root / "data"
        env = {k: v for k, v in os.environ.items() if not k.startswith("LITLIB_")}
        env.update(LITLIB_DATA=str(data), LITLIB_PDF_DIR=str(root / "pdfs"),
                   LITLIB_HOST="127.0.0.1", LITLIB_PORT="0", PYTHONDONTWRITEBYTECODE="1")
        with (root / "server.log").open("wb") as log:
            proc = subprocess.Popen([sys.executable, str(script)], env=env,
                                    stdout=log, stderr=log)
            try:
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline and proc.poll() is None:
                    text = (root / "server.log").read_text(encoding="utf-8")
                    if "http://localhost:0" in text:
                        break
                    time.sleep(0.05)
                # server.py logs the requested port (0); use lsof to obtain the
                # OS-assigned port without racing to reserve one in advance.
                ports = subprocess.run(["lsof", "-nP", "-a", "-p", str(proc.pid),
                                        "-iTCP", "-sTCP:LISTEN", "-Fn"],
                                       capture_output=True, text=True, check=True).stdout
                match = re.search(r"^n127\.0\.0\.1:(\d+)$", ports, re.MULTILINE)
                assert match, ports
                base = "http://127.0.0.1:" + match.group(1)
                opener = build_opener(ProxyHandler({}))

                def request(path, method="GET", body=None):
                    data = None if body is None else json.dumps(body).encode()
                    req = Request(base + path, data=data, method=method,
                                  headers={"X-Litlib": "1", "Content-Type": "application/json"})
                    with opener.open(req, timeout=4) as resp:
                        return resp.read()

                assert b"<html" in request("/").lower()
                assert b"<html" in request("/library").lower()
                assert json.loads(request("/static/data/equations.json")) == []
                assert len(request("/static/mathjax/tex-svg-full.js")) > 100_000
                assert b"LitFeed" in request("/static/feed.js") and b".fc{" in request("/static/feed.css")
                rev = json.loads(request("/api/rev"))
                assert rev["feedRev"] == 0 and rev["feedBadge"] == 0, rev
                assert json.loads(request("/api/feed"))["items"] == []
                assert json.loads(request("/api/info"))["counts"] == {}
                if test_webkit:
                    subprocess.run(["xcrun", "swift", str(check), base], check=True, timeout=45)
                assert (data / "litlib.sqlite").is_file()
                item = {"title": "Synthetic smoke-test paper"}
                path = "/api/doc/papers/smoke"
                request(path, "PUT", item)
                assert json.loads(request("/api/export"))["papers"]["smoke"] == item
                request(path, "DELETE")
                assert json.loads(request("/api/all"))["papers"] == {}
                if test_webkit:
                    for i in range(6):
                        request(f"/api/doc/projects/layout-{i}", "PUT", {
                            "name": f"Layout fixture {i}", "stage": "derive", "order": i,
                            "next": [{"t": f"Synthetic task {j}: a long line of card text for the layout test", "done": False}
                                     for j in range(12)],
                        })
                    for args in ([], ["narrow"]):
                        subprocess.run(["xcrun", "swift", str(check), base, "scrollbar", *args], check=True, timeout=45)
                print("PASS: board, library, MathJax, feed assets, empty DB/equations, CRUD, export")
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=4)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()


if __name__ == "__main__":
    s = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "server/server.py"
    test(s.resolve())
