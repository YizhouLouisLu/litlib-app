#!/usr/bin/env python3
"""Offline end-to-end regression for the assistant's plan/execute boundary."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.error import HTTPError
from urllib.request import Request, ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
HEADER = 'test-only-app-window'


def test(root, model, backend):
    ready = root / 'ready.json'
    env = {k: v for k, v in os.environ.items() if not k.startswith('LITLIB_')}
    env.update(LITLIB_DATA=str(root / 'data'), LITLIB_PDF_DIR=str(root / 'pdfs'),
               LITLIB_HOST='127.0.0.1', LITLIB_PORT='0', LITLIB_READY_FILE=str(ready),
               LITLIB_UI_SECRET=HEADER, PYTHONDONTWRITEBYTECODE='1')
    with (root / 'server.log').open('wb') as log:
        process = subprocess.Popen([sys.executable, str(backend)], env=env, stdout=log, stderr=log)
        try:
            for _ in range(100):
                if ready.is_file() or process.poll() is not None:
                    break
                time.sleep(.05)
            base = 'http://127.0.0.1:%d' % json.loads(ready.read_bytes())['port']
            opener = build_opener(ProxyHandler({}))

            def api(path, body=None, method=None, trusted=True, want=200):
                headers = {'Content-Type': 'application/json', 'X-Litlib': '1'}
                if trusted:
                    headers['X-Litlib-AI'] = HEADER
                req = Request(base + path, None if body is None else json.dumps(body).encode(), headers, method=method)
                try:
                    with opener.open(req, timeout=5) as r:
                        assert r.status == want, (path, r.status, want)
                        return json.load(r)
                except HTTPError as e:
                    with e:
                        assert e.code == want, (path, e.code, e.read().decode())
                        return json.load(e)

            def paper(id):
                return api('/api/all')['papers'][id]

            def finish(job):
                for _ in range(120):
                    r = api('/api/ai/jobs/' + job)
                    if r['status'] == 'done':
                        return r['result']
                    assert r['status'] in ('queued', 'running'), r
                    time.sleep(.05)
                raise AssertionError('model job did not finish')

            for id, title in [('p1', 'Quantum cosmology'), ('p2', 'Quantum circuits')]:
                api('/api/doc/papers/' + id, dict(title=title, year='2000', tags='', notes='PRIVATE_FOR_TEST'), 'PUT')
            path = '/api/ai/agent/turn'
            api(path, {'message': '/更新 papers p1 {"year": "2001"}'}, trusted=False, want=403)
            res = api(path, {'message': '/更新 papers p1 {"year": "2001"}'})
            assert res['applied'] and paper('p1')['year'] == '2001' and not model.prompts, res
            # the reading status was removed: neither a direct command nor a model can set it
            assert '阅读状态' in api(path, {'message': '/更新 papers p1 {"depth": "read"}'}, want=400).get('error', '')
            api('/api/ai/settings', {'enabled': True, 'providers': [{'id': 'local-test', 'type': 'openai', 'name': 'Test',
                 'model': 'offline', 'baseUrl': 'http://127.0.0.1:%d/v1' % model.server_port}]})
            msg = {'message': '给所有 Quantum 论文加标签 quantum', 'provider': 'local-test', 'share': True}
            plan = finish(api(path, msg)['job'])
            assert len(plan['changes']) == 2 and paper('p1')['tags'] == paper('p2')['tags'] == '', plan
            assert model.prompts and 'PRIVATE_FOR_TEST' not in model.prompts[-1]
            # A stale batch writes nothing: it comes back as a fresh preview, and the old plan cannot be replayed.
            api('/api/doc/papers/p2', {'title': 'Quantum circuits (new title)'}, 'PATCH')
            again = api('/api/ai/agent/confirm', {'plan': plan['plan']})
            assert again.get('plan') and len(again['changes']) == 2 and 'applied' not in again, again
            assert paper('p1')['tags'] == paper('p2')['tags'] == ''
            api('/api/ai/agent/confirm', {'plan': plan['plan']}, want=400)
            # an unrelated edit does not invalidate a confirmed plan: the same preview is written
            stale = finish(api(path, msg)['job'])
            api('/api/doc/papers/p3', dict(title='Unrelated', tags=''), 'PUT')
            done = api('/api/ai/agent/confirm', {'plan': stale['plan']})
            assert done['applied'] == 2 and paper('p1')['tags'] == paper('p2')['tags'] == 'quantum', done
            for id in ('p1', 'p2'):
                api('/api/doc/papers/' + id, {'tags': ''}, 'PATCH')
            plan = finish(api(path, msg)['job'])
            done = api('/api/ai/agent/confirm', {'plan': plan['plan']})
            assert done['applied'] == 2 and paper('p1')['tags'] == paper('p2')['tags'] == 'quantum'
            api('/api/ai/agent/confirm', {'plan': plan['plan']}, want=400)
            res = api(path, {'message': '/新建 projects test-project {"name":"My test project","next":[{"t":"既有待办","done":false}]}'})
            assert res['applied'] == 1
            res = api(path, {'message': '把 p1 归入项目「My test project」'})
            assert res['applied'] == 1 and paper('p1')['projects'] == ['test-project']
            api(path, {'message': '/更新 papers p1 {"drive":"\\/private"}'}, want=400)
            with sqlite3.connect(root / 'data' / 'litlib.sqlite') as con:
                con.execute("INSERT INTO feed(id, ver, day, kind, title, authors) VALUES(?,?,?,?,?,?)",
                            ('2612.90001', 1, '2026-12-04', 'new', 'Synthetic arXiv', 'A. Example'))
            res = api(path, {'message': '收录 arXiv:2612.90001'})
            assert res['applied'] == 2 and paper('arXiv:2612.90001')['provisional']
            assert api('/api/feed?state=accepted')['items'][0]['extra']['did'] == 'arXiv:2612.90001'
            query = dict(msg, message='需要补查')
            next = finish(api(path, query)['job'])['next']
            plan = finish(api('/api/ai/agent/continue', {'next': next})['job'])
            assert len(plan['changes']) == 2 and 'Quantum circuits (new title)' in model.prompts[-1]
            api('/api/ai/agent/continue', {'next': next}, want=400)
            # whole-library work: the model sees every record in one list and can change all of them with one rule
            for i in range(130):
                api('/api/doc/papers/bulk-%03d' % i, dict(title='Bulk paper %d' % i, tags='' if i % 2 else 'old'), 'PUT')
            plan = finish(api(path, dict(msg, message='全库测试：检查全部文献的标签'))['job'])
            assert 'bulk-129' in model.prompts[-1] and 'bulk-000' in model.prompts[-1], 'list query did not cover the library'
            untagged = [i for i, p in api('/api/all')['papers'].items() if not p.get('tags')]
            assert len(plan['changes']) == len(untagged) + 1 and len(untagged) >= 65, (len(plan['changes']), len(untagged))
            done = api('/api/ai/agent/confirm', {'plan': plan['plan']})
            papers = api('/api/all')['papers']
            assert done['applied'] == len(untagged) + 1 and all(papers[i]['tags'] == 'area/test' for i in untagged), done
            assert papers['p1']['tags'] == 'quantum, extra' and papers['bulk-000']['tags'] == 'old', papers['p1']
            # the library's 待处理 column and older unprocessed arXiv items are visible to the agent
            with sqlite3.connect(root / 'data' / 'litlib.sqlite') as con:
                con.execute("INSERT INTO feed(id, ver, day, kind, title, authors, state) VALUES(?,?,?,?,?,?,?)",
                            ('2611.90002', 1, '2026-11-20', 'new', 'Older open arXiv', 'B. Example', 'seen'))
            api('/api/doc/manuscripts/m1', {'name': 'Draft', 'cites': [{'key': 'Missing:2020abc'}]}, 'PUT')
            plan = finish(api(path, dict(msg, message='帮我处理待处理的条目'))['job'])
            prompt = json.loads(model.prompts[-1])['messages'][-1]['content']
            assert 'queue:any' in prompt and 'Older open arXiv' in prompt and 'Missing:2020abc' in prompt, prompt[-3000:]
            assert '"inbox"' in prompt and '"unchecked"' in prompt and plan.get('plan'), plan
            if os.environ.get('LITLIB_TEST_WEBKIT') == '1':
                api('/api/doc/papers/p1', {'tags': ''}, 'PATCH')
                api('/api/doc/papers/p2', {'tags': ''}, 'PATCH')
                subprocess.run(['xcrun', 'swift', str(ROOT / 'tests/startup.swift'), base + '/library', 'agent'], check=True, timeout=52)
                assert paper('p1')['tags'] == 'joint' and paper('p2')['tags'] == 'quantum'
                assert api('/api/all')['projects']['test-project']['stage'] == 'write'
        finally:
            process.terminate()
            process.wait(timeout=8)


@contextmanager
def fake_model():
    prompts = []

    class Model(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            prompts.append(json.dumps(request, ensure_ascii=False))
            result = {'reply': '计划为两篇论文添加标签。', 'changes': [
                {'op': 'patch', 'collection': 'papers', 'id': id, 'data': '{"tags":"quantum"}'} for id in ('p1', 'p2')], 'queries': []}
            if '需要补查' in prompts[-1] and 'Quantum circuits (new title)' not in prompts[-1]:
                result = {'reply': '先查找', 'changes': [], 'queries': [{'collection': 'papers', 'mode': 'search', 'query': 'Quantum'}]}
            elif '需要补查' in prompts[-1]:
                for x in result['changes']:
                    x['data'] = '{"tags":"query-tag"}'
            if '全库测试' in prompts[-1]:
                result = {'reply': '按规则处理全部未标注论文。', 'queries': [], 'changes': [
                    {'op': 'bulk', 'collection': 'papers', 'id': 'missing:tags', 'data': '{"add_tags":["area/test"]}'},
                    {'op': 'tag', 'collection': 'papers', 'id': 'p1', 'data': '{"add":["extra"],"remove":[]}'}]}
            if '跨库更新' in prompts[-1]:
                result = {'reply': '已拟定论文和项目的变更。', 'queries': [], 'changes': [
                    {'op': 'patch', 'collection': 'papers', 'id': 'p1', 'data': '{"tags":"joint"}'},
                    {'op': 'patch', 'collection': 'projects', 'id': 'test-project', 'data': '{"stage":"write"}'}]}
            content = json.dumps({'choices': [{'message': {'content': json.dumps(result)}}]}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(content)

    class FakeServer(HTTPServer):
        prompts: list

    with FakeServer(('127.0.0.1', 0), Model) as model:
        model.prompts = prompts
        worker = threading.Thread(target=model.serve_forever, daemon=True)
        worker.start()
        try:
            yield model
        finally:
            model.shutdown()
            worker.join(2)


if __name__ == '__main__':
    backend = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / 'server/server.py'
    with tempfile.TemporaryDirectory(prefix='litlib-agent-test-') as tmp, fake_model() as model:
        test(Path(tmp), model, backend)
    print('PASS: trusted chat, exact single operation, preview, stale batch atomicity, one-use confirmation and context privacy')
