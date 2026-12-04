import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


def make_pdf():
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Contents 4 0 R >>",
               b"<< /Length 20 >>\nstream\n0 0 40 40 re f     \nendstream"]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return pdf


def main(zip_root):
    exe = Path(zip_root).resolve() / "LitLib.exe"
    assert exe.is_file(), exe
    home = Path(tempfile.mkdtemp(prefix="litlib-webview-"))
    try:
        (home / "fixture.json").write_text(json.dumps({"papers": {"test": {"title": "Portable UI fixture"}}}), encoding="utf-8")
        (home / "pdfs").mkdir()
        (home / "pdfs" / "示例.pdf").write_bytes(make_pdf())
        result = home / "smoke-result.txt"
        app = subprocess.Popen([str(exe), "--smoke", str(home)])
        try:
            code = app.wait(timeout=85)
        finally:
            if app.poll() is None:
                app.kill()
                app.wait(timeout=15)
        report = result.read_text(encoding="utf-8") if result.exists() else "No UI result"
        print(report)
        if (home / "litlib.log").exists():
            print((home / "litlib.log").read_text(encoding="utf-8-sig", errors="replace"))
        assert code == 0 and report.startswith("PASS:"), (code, report)
        assert not list((home / "runtime").iterdir()), "backend runtime directory was not removed"
    finally:
        # The WebView2 subprocess can still hold profile files for a moment
        # after LitLib exits. Let it finish before deleting the test profile.
        for attempt in range(30):
            try:
                shutil.rmtree(home)
                break
            except FileNotFoundError:
                break
            except OSError:
                if attempt == 29:
                    raise
                time.sleep(0.25)


if __name__ == "__main__":
    main(sys.argv[1])
