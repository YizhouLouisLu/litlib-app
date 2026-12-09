#!/usr/bin/env python3
"""A PDF picked on this computer is copied into the PDF folder (imported/<texkey>.pdf) without overwriting anything."""
import json
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import Request, ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
PDF = b'%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n'


def main(backend=ROOT / 'server/server.py'):
    with tempfile.TemporaryDirectory(prefix='litlib-upload-') as tmp:
        t = Path(tmp)
        env = {k: v for k, v in os.environ.items() if not k.startswith('LITLIB_')}
        env.update(LITLIB_DATA=str(t / 'data'), LITLIB_PDF_DIR=str(t / 'pdfs'), LITLIB_PORT='0',
                   LITLIB_READY_FILE=str(t / 'ready'), PYTHONDONTWRITEBYTECODE='1')
        proc = subprocess.Popen([sys.executable, str(backend)], env=env,
                                stdout=(t / 'log').open('wb'), stderr=subprocess.STDOUT)
        opener = build_opener(ProxyHandler({}))

        def up(query, data, ctype='application/pdf'):
            req = Request(base + '/api/pdf-upload?' + query, data, {'Content-Type': ctype, 'X-Litlib': '1'}, method='POST')
            try:
                with opener.open(req, timeout=5) as r:
                    return r.status, json.load(r)
            except HTTPError as e:
                with e:
                    return e.code, json.load(e)
        try:
            for _ in range(100):
                if (t / 'ready').exists():
                    break
                time.sleep(.05)
            base = 'http://127.0.0.1:%d' % json.loads((t / 'ready').read_bytes())['port']
            assert up('key=Wald:1993nt&name=a.pdf', PDF) == (200, {'path': 'imported/Wald_1993nt.pdf', 'created': True})
            assert up('key=Wald:1993nt&name=b.pdf', PDF) == (200, {'path': 'imported/Wald_1993nt.pdf', 'created': False})
            assert up('key=Wald:1993nt&name=b.pdf', PDF + b'x') == (200, {'path': 'imported/Wald_1993nt-2.pdf', 'created': True})
            assert up('key=&name=My%20Paper.pdf', PDF)[1]['path'] == 'imported/My_Paper.pdf'
            assert up('key=../../x&name=a.pdf', PDF)[1]['path'] == 'imported/x.pdf'
            assert up('key=k&name=a.pdf', b'not a pdf')[0] == 400
            assert up('key=k&name=a.pdf', PDF, 'text/plain')[0] == 400
            files = sorted(p.name for p in (t / 'pdfs' / 'imported').iterdir())
            assert files == ['My_Paper.pdf', 'Wald_1993nt-2.pdf', 'Wald_1993nt.pdf', 'x.pdf'], files
            assert (t / 'pdfs' / 'imported' / 'Wald_1993nt.pdf').read_bytes() == PDF
            # Concurrent uploads with the same key must never replace one another.
            bodies = [PDF + ('unique-%03d' % i).encode() for i in range(20)]
            with ThreadPoolExecutor(max_workers=6) as pool:
                results = list(pool.map(lambda data: up('key=Concurrent:2026aa&name=a.pdf', data), bodies))
            assert all(status == 200 and result['created'] for status, result in results), results
            paths = [result['path'] for _, result in results]
            assert len(set(paths)) == len(bodies), paths
            assert all((t / 'pdfs' / path).read_bytes() == body for path, body in zip(paths, bodies))
            print('PASS: picked PDFs copied into imported/, identical files reused, nothing overwritten, non-PDFs refused')
        finally:
            proc.terminate()
            proc.wait(timeout=8)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / 'server/server.py')
