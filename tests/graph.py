#!/usr/bin/env python3
"""Relation graph: the page loads graph.js, project links and the saved layout round-trip through the API."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory(prefix='litlib-graph-') as tmp:
        t = Path(tmp)
        env = {k: v for k, v in os.environ.items() if not k.startswith('LITLIB_')}
        env.update(LITLIB_DATA=str(t / 'data'), LITLIB_PDF_DIR=str(t / 'pdfs'), LITLIB_PORT='0',
                   LITLIB_READY_FILE=str(t / 'ready'), PYTHONDONTWRITEBYTECODE='1')
        proc = subprocess.Popen([sys.executable, str(ROOT / 'server/server.py')], env=env, stdout=(t / 'log').open('wb'), stderr=subprocess.STDOUT)
        opener = build_opener(ProxyHandler({}))

        def call(path, body=None, method=None, raw=False):
            req = Request(base + path, None if body is None else json.dumps(body).encode(), {'Content-Type': 'application/json', 'X-Litlib': '1'}, method=method)
            with opener.open(req, timeout=5) as r:
                return r.read() if raw else json.load(r)
        try:
            for _ in range(100):
                if (t / 'ready').exists():
                    break
                time.sleep(.05)
            base = 'http://127.0.0.1:%d' % json.loads((t / 'ready').read_bytes())['port']
            board = call('/', raw=True).decode()
            assert '/static/graph.js' in board and 'data-kg=' in board and "'graph'" in board
            js = call('/static/graph.js', raw=True).decode()
            assert 'class KGraph' in js and 'window.KGraph' in js
            call('/api/doc/projects/a', {'name': 'A', 'related': ['b']}, 'PUT')
            call('/api/doc/projects/b', {'name': 'B', 'related': ['a']}, 'PUT')
            call('/api/doc/papers/x', {'title': 'X', 'projects': ['a', 'b'], 'tags': '领域/宇宙学'}, 'PUT')
            call('/api/doc/manuscripts/m', {'name': 'M', 'project': 'a', 'cites': [{'key': 'X'}]}, 'PUT')
            call('/api/doc/meta/graph-layout', {'pins': {'p:a': [10, -20]}}, 'PUT')
            a = call('/api/all')
            assert a['projects']['a']['related'] == ['b'] and a['manuscripts']['m']['project'] == 'a'
            assert a['meta']['graph-layout']['pins'] == {'p:a': [10, -20]}
            print('PASS: graph page and script served; related projects, manuscript project and saved layout stored')
        finally:
            proc.terminate()
            proc.wait(timeout=8)


if __name__ == '__main__':
    main()
