#!/usr/bin/env python3
"""Recent changes: deletions are journaled and can be undone; an entry is not undone twice; later edits are kept."""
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


def main():
    with tempfile.TemporaryDirectory(prefix='litlib-journal-') as tmp:
        t = Path(tmp)
        env = {k: v for k, v in os.environ.items() if not k.startswith('LITLIB_')}
        env.update(LITLIB_DATA=str(t / 'data'), LITLIB_PDF_DIR=str(t / 'pdfs'), LITLIB_PORT='0',
                   LITLIB_READY_FILE=str(t / 'ready'), PYTHONDONTWRITEBYTECODE='1')
        proc = subprocess.Popen([sys.executable, str(ROOT / 'server/server.py')], env=env, stdout=(t / 'log').open('wb'), stderr=subprocess.STDOUT)
        opener = build_opener(ProxyHandler({}))

        def call(path, body=None, method=None, want=200):
            req = Request(base + path, None if body is None else json.dumps(body).encode(), {'Content-Type': 'application/json', 'X-Litlib': '1'}, method=method)
            try:
                with opener.open(req, timeout=5) as r:
                    assert r.status == want, (path, r.status)
                    return json.load(r)
            except HTTPError as e:
                with e:
                    assert e.code == want, (path, e.code, e.read().decode())
                    return json.load(e)
        try:
            for _ in range(100):
                if (t / 'ready').exists():
                    break
                time.sleep(.05)
            base = 'http://127.0.0.1:%d' % json.loads((t / 'ready').read_bytes())['port']
            call('/api/doc/papers/a', {'key': 'Wald:1993nt', 'title': 'Black hole entropy', 'notes': 'keep me'}, 'PUT')
            call('/api/doc/papers/b', {'key': 'Iyer:1994ys', 'title': 'Noether charge'}, 'PUT')
            r = call('/api/doc/papers/a', method='DELETE')
            assert r['journal'], r
            j = call('/api/journal')['journal'][0]
            assert j['id'] == r['journal'] and j['label'] == '删除文献「Wald:1993nt」' and j['n'] == 1, j
            u = call('/api/journal/%d/undo' % j['id'], {}, 'POST')
            assert u['restored'] == 1 and not u['skipped'], u
            assert call('/api/all')['papers']['a']['notes'] == 'keep me'
            call('/api/journal/%d/undo' % j['id'], {}, 'POST', want=400)            # only once
            # a document recreated after the deletion is not overwritten by an undo
            r = call('/api/doc/papers/b', method='DELETE')
            call('/api/doc/papers/b', {'key': 'Iyer:1994ys', 'title': 'Written again'}, 'PUT')
            u = call('/api/journal/%d/undo' % r['journal'], {}, 'POST')
            assert u['restored'] == 0 and u['skipped'] == ['删除文献 Iyer:1994ys'], u
            assert call('/api/all')['papers']['b']['title'] == 'Written again'
            assert call('/api/doc/papers/none', method='DELETE')['journal'] is None
            call('/api/journal/9999/undo', {}, 'POST', want=404)
            # tags: rename, merge, delete on every paper, each one undoable
            call('/api/doc/papers/c', {'key': 'A:1', 'tags': '领域/宇宙学, SIGW, 二阶扰动'}, 'PUT')
            call('/api/doc/papers/d', {'key': 'B:2', 'tags': 'sigw；二阶扰动'}, 'PUT')
            call('/api/doc/papers/e', {'key': 'C:3', 'tags': '其他'}, 'PUT')
            r = call('/api/tags/retag', {'from': ['SIGW', 'sigw'], 'to': '标量诱导引力波'}, 'POST')
            assert r['changed'] == 2, r
            P = call('/api/all')['papers']
            assert P['c']['tags'] == '领域/宇宙学, 标量诱导引力波, 二阶扰动' and P['d']['tags'] == '标量诱导引力波, 二阶扰动', P
            assert call('/api/journal')['journal'][0]['label'] == '合并标签「SIGW」、「sigw」为「标量诱导引力波」（2 篇）'
            r2 = call('/api/tags/retag', {'from': ['二阶扰动'], 'to': '标量诱导引力波'}, 'POST')   # merge into a tag the paper already has
            assert call('/api/all')['papers']['d']['tags'] == '标量诱导引力波', r2
            r3 = call('/api/tags/retag', {'from': ['其他'], 'to': ''}, 'POST')
            assert call('/api/all')['papers']['e']['tags'] == '' and '删除标签「其他」' in call('/api/journal')['journal'][0]['label']
            for x in (r3, r2, r):
                call('/api/journal/%d/undo' % x['journal'], {}, 'POST')
            P = call('/api/all')['papers']
            assert P['c']['tags'] == '领域/宇宙学, SIGW, 二阶扰动' and P['d']['tags'] == 'sigw；二阶扰动' and P['e']['tags'] == '其他', P
            assert call('/api/tags/retag', {'from': ['nope'], 'to': 'x'}, 'POST')['changed'] == 0
            call('/api/tags/retag', {'from': ['其他'], 'to': 'a, b'}, 'POST', want=400)
            print('PASS: deletions journaled and undone once; later edits kept; unknown entries refused; tags renamed, merged, deleted and undone')
        finally:
            proc.terminate()
            proc.wait(timeout=8)


if __name__ == '__main__':
    main()
