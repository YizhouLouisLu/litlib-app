#!/usr/bin/env python3
"""Offline checks for the PDF reader's server side: page, bundled pdf.js, reading position, notes and equation cards."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import Request, ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]


def synthetic_pdf():
    """A valid one-page PDF; built from bytes, with no user documents."""
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>',
               b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    stream = b'BT /F1 18 Tf 72 700 Td (Synthetic PDF reader test.) Tj ET'
    objects.append(b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream')
    data = bytearray(b'%PDF-1.4\n'); offsets = [0]
    for i, obj in enumerate(objects, 1):
        offsets.append(len(data)); data.extend(b'%d 0 obj\n' % i + obj + b'\nendobj\n')
    xref = len(data)
    data.extend(b'xref\n0 %d\n0000000000 65535 f \n' % len(offsets))
    for pos in offsets[1:]:
        data.extend(b'%010d 00000 n \n' % pos)
    data.extend(b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(offsets), xref))
    return bytes(data)


def main(backend):
    with tempfile.TemporaryDirectory(prefix='litlib-reader-') as tmp:
        root = Path(tmp)
        ready = root / 'ready.json'
        env = {k: v for k, v in os.environ.items() if not k.startswith('LITLIB_')}
        env.update(LITLIB_DATA=str(root / 'data'), LITLIB_PDF_DIR=str(root / 'pdfs'), LITLIB_HOST='127.0.0.1',
                   LITLIB_PORT='0', LITLIB_READY_FILE=str(ready), PYTHONDONTWRITEBYTECODE='1')
        with (root / 'server.log').open('wb') as log:
            proc = subprocess.Popen([sys.executable, str(backend)], env=env, stdout=log, stderr=log)
            try:
                for _ in range(100):
                    if ready.is_file() or proc.poll() is not None:
                        break
                    time.sleep(.05)
                base = 'http://127.0.0.1:%d' % json.loads(ready.read_bytes())['port']
                opener = build_opener(ProxyHandler({}))

                def raw(path):
                    with opener.open(Request(base + path), timeout=5) as r:
                        return r.status, r.headers.get('Content-Type', ''), r.read()

                def api(path, body=None, method=None, want=200):
                    req = Request(base + path, None if body is None else json.dumps(body).encode(),
                                  {'Content-Type': 'application/json', 'X-Litlib': '1'}, method=method)
                    try:
                        with opener.open(req, timeout=5) as r:
                            assert r.status == want, (path, r.status)
                            return json.load(r)
                    except HTTPError as e:
                        with e:
                            assert e.code == want, (path, e.code, e.read().decode())
                            return json.load(e)

                st, ct, body = raw('/reader/Some%20paper%20title?id=p1')
                assert st == 200 and 'text/html' in ct and b'/static/reader.js' in body
                for path, kind in [('/static/pdfjs/pdf.min.mjs', 'javascript'), ('/static/pdfjs/pdf.worker.min.mjs', 'javascript'),
                                   ('/static/pdfjs/web/pdf_viewer.mjs', 'javascript'), ('/static/pdfjs/web/pdf_viewer.css', 'css'),
                                   ('/static/pdfjs/wasm/openjpeg.wasm', 'wasm'), ('/static/reader.js', 'javascript')]:
                    st, ct, _ = raw(path)
                    assert st == 200 and kind in ct, (path, ct)
                # scanned PDFs (CCITT/JBIG2, JPEG 2000) are decoded in WebAssembly: the page must allow it, with a JS fallback
                with opener.open(Request(base + '/reader/x?id=p1'), timeout=5) as r:
                    assert "'wasm-unsafe-eval'" in r.headers.get('Content-Security-Policy', ''), r.headers.get('Content-Security-Policy')
                for path in ('/static/pdfjs/wasm/jbig2.wasm', '/static/pdfjs/wasm/jbig2_nowasm_fallback.js', '/static/pdfjs/wasm/openjpeg_nowasm_fallback.js'):
                    assert raw(path)[0] == 200, path
                api('/api/doc/papers/p1', dict(title='T', notes='', eqs=[], pdfPath='a.pdf'), 'PUT')
                if os.environ.get('LITLIB_TEST_WEBKIT') == '1':
                    (root / 'pdfs').mkdir(exist_ok=True)
                    (root / 'pdfs' / 'a.pdf').write_bytes(synthetic_pdf())
                    subprocess.run(['xcrun', 'swift', str(ROOT / 'tests/reader_ui.swift'), base + '/reader/T?id=p1'], check=True, timeout=35)
                assert api('/api/doc/papers/p1')['doc']['title'] == 'T'
                api('/api/doc/papers/nope', want=404)
                # reading position: validated, stored outside the documents (the library revision does not move)
                rev = api('/api/rev')['rev']
                api('/api/reading/p1', {'page': 9, 'pages': 4}, 'POST', want=400)
                r = api('/api/reading/p1', {'page': 3, 'pages': 12, 'top': 512.4, 'left': 0, 'scale': 'page-width'}, 'POST')['reading']
                assert r['page'] == 3 and r['scale'] == 'page-width'
                assert api('/api/reading/p1')['reading']['pages'] == 12 and api('/api/reading')['reading']['p1']['top'] == 512.4
                assert api('/api/rev')['rev'] == rev
                # excerpts are appended to the stored notes; equation cards keep their page
                api('/api/paper-append/p1', {'notes': '> first [p.2]'}, 'POST')
                d = api('/api/paper-append/p1', {'notes': '> second [p.5]'}, 'POST')['doc']
                assert d['notes'] == '> first [p.2]\n\n> second [p.5]', d['notes']
                d = api('/api/paper-append/p1', {'eq': {'num': '(2.16)', 'tex': 'x', 'status': 'bogus', 'page': 7, 'evil': 1}}, 'POST')['doc']
                assert d['eqs'] == [{'num': '(2.16)', 'ver': '', 'tex': 'x', 'status': 'copied', 'file': '', 'note': '', 'page': 7}], d['eqs']
                api('/api/paper-append/p1', {}, 'POST', want=400)
                api('/api/paper-append/missing', {'notes': 'x'}, 'POST', want=404)
                print('PASS: reader page, pdf.js assets, reading position, notes excerpts, equation cards')
            finally:
                proc.terminate()
                proc.wait(timeout=8)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / 'server/server.py')
