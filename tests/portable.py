"""Portable smoke test for the real bundled backend process on Windows or macOS."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.request import ProxyHandler, Request, build_opener


def exercise(command):
    with tempfile.TemporaryDirectory(prefix="litlib-portable-") as tmp:
        root = Path(tmp)
        ready, stop = root / "ready.json", root / "stop"
        env = {k: v for k, v in os.environ.items() if not k.startswith("LITLIB_")}
        env.update(LITLIB_DATA=str(root / "data"), LITLIB_PDF_DIR=str(root / "参考论文"),
                   LITLIB_HOST="127.0.0.1", LITLIB_PORT="0", LITLIB_READY_FILE=str(ready),
                   LITLIB_STOP_FILE=str(stop), PYTHONIOENCODING="utf-8")
        backup = root / "备份.json"
        backup.write_text(json.dumps({"papers": {"fixture": {"title": "Portable test"}}}), encoding="utf-8")
        subprocess.run([*command, "--import", str(backup)], env=env, check=True, timeout=20)
        pdf = Path(env["LITLIB_PDF_DIR"]) / "示例.pdf"
        pdf.parent.mkdir()
        # Serve a tiny synthetic payload; the UI smoke test checks a renderable PDF separately.
        pdf.write_bytes(b"%PDF-1.4\n% portable test\n")
        with (root / "server.log").open("wb") as log:
            proc = subprocess.Popen(command, env=env, stdout=log, stderr=log)
            try:
                deadline = time.monotonic() + 12
                while not ready.exists() and proc.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.04)
                assert ready.exists(), ("server did not publish readiness", (root / "server.log").read_text(errors="replace"))
                config = json.loads(ready.read_text(encoding="utf-8"))
                assert config["pid"] == proc.pid and config["port"] > 0, config
                url = "http://127.0.0.1:" + str(config["port"])
                opener = build_opener(ProxyHandler({}))

                def fetch(path):
                    with opener.open(Request(url + path), timeout=4) as res:
                        return res.read(), res.headers.get_content_type()

                assert re.search(b"<html", fetch("/")[0], re.I)
                assert re.search(b"<html", fetch("/library")[0], re.I)
                assert json.loads(fetch("/static/data/equations.json")[0]) == []
                assert json.loads(fetch("/api/all")[0])["papers"]["fixture"]["title"] == "Portable test"
                from urllib.parse import quote
                data, content_type = fetch("/pdf/" + quote(pdf.name))
                assert data == pdf.read_bytes() and content_type == "application/pdf"
                places = json.loads(fetch("/api/fs/places")[0])["places"]
                if sys.platform == "win32":
                    assert any(re.fullmatch(r"[A-Za-z]:\\", p["path"]) for p in places), places
                stop.touch()
                assert proc.wait(timeout=10) == 0, "server did not stop cleanly"
                print("PASS: backup import, both pages, Unicode PDF path/content type, places and clean shutdown")
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=10)


if __name__ == "__main__":
    exercise(sys.argv[1:] or [sys.executable, str(Path(__file__).resolve().parents[1] / "server/server.py")])
