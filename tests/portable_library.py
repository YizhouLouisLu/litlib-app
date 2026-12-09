#!/usr/bin/env python3
"""Portable mode: 文献库.app and a 文献库数据 folder side by side (e.g. on an external drive) give every Mac the same library."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import Request, ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
OPEN = build_opener(ProxyHandler({}))


def call(base, path, body=None, method=None):
    req = Request(base + path, None if body is None else json.dumps(body).encode(), {'Content-Type': 'application/json', 'X-Litlib': '1'}, method=method)
    try:
        with OPEN.open(req, timeout=5) as r:
            return r.status, json.load(r)
    except HTTPError as e:
        with e:
            return e.code, json.load(e)


def start(script, home):
    ready = home / 'ready'
    if ready.exists():
        ready.unlink()
    env = {k: v for k, v in os.environ.items() if not k.startswith('LITLIB_')}
    env.update(LITLIB_DATA=str(home), LITLIB_PORT='0', LITLIB_READY_FILE=str(ready), PYTHONDONTWRITEBYTECODE='1')
    proc = subprocess.Popen([sys.executable, str(script)], env=env, stdout=(home / 'log').open('ab'), stderr=subprocess.STDOUT)
    for _ in range(100):
        if ready.exists() or proc.poll() is not None:
            break
        time.sleep(.05)
    return proc, 'http://127.0.0.1:%d' % json.loads(ready.read_bytes())['port']


def stop(proc):
    proc.terminate()
    proc.wait(timeout=8)


def main(source=ROOT / 'server'):
    with tempfile.TemporaryDirectory(prefix='litlib-portable-') as tmp:
        t = Path(tmp)
        drive, mac_a, mac_b = t / 'drive', t / 'macA', t / 'macB'
        server = drive / '文献库' / '文献库.app' / 'Contents' / 'Resources' / 'server'
        shutil.copytree(source, server, ignore=shutil.ignore_patterns('__pycache__'))
        (drive / 'Literature').mkdir(parents=True)
        (drive / 'Literature' / 'a.pdf').write_bytes(b'%PDF-1.4\n%%EOF\n')
        mac_a.mkdir(); mac_b.mkdir()
        script, data = server / 'server.py', drive / '文献库' / '文献库数据'
        # Mac A starts normally, then moves its library next to the app
        p, b = start(script, mac_a)
        try:
            call(b, '/api/doc/papers/p1', {'title': 'From A', 'pdfPath': 'a.pdf'}, 'PUT')
            assert call(b, '/api/settings/pdf', {'path': str(drive / 'Literature')}, 'POST')[0] == 200
            assert not call(b, '/api/info')[1]['portable']
            data.mkdir()
            st, r = call(b, '/api/settings/data', {'path': str(data), 'mode': 'move'}, 'POST')
            assert st == 200, r
        finally:
            stop(p)
        p, b = start(script, mac_a)
        try:
            info = call(b, '/api/info')[1]
            assert info['portable'] == str(data) and info['pdfDirExists'], info
            saved_pdf = json.loads((data / 'portable.json').read_text())['pdf']
            assert saved_pdf == os.path.join('..', '..', 'Literature'), (saved_pdf, str(drive), os.stat(drive / 'Literature').st_dev, os.stat(data).st_dev)
            assert call(b, '/api/settings/data', {'path': str(mac_a), 'mode': 'use'}, 'POST')[0] == 400
        finally:
            stop(p)
        # Mac B has never been set up: it gets the same library and PDF folder
        p, b = start(script, mac_b)
        try:
            info = call(b, '/api/info')[1]
            assert info['portable'] and os.path.realpath(info['pdfDir']) == os.path.realpath(drive / 'Literature'), info
            assert list(call(b, '/api/all')[1]['papers']) == ['p1']
            assert call(b, '/api/doc/papers/p2', {'title': 'From B'}, 'PUT')[0] == 200
            with OPEN.open(Request(b + '/pdf/a.pdf'), timeout=5) as r:
                assert r.read().startswith(b'%PDF')
            for _ in range(40):   # the daily backup is written right after start, on the drive and on this Mac
                if (mac_b / 'backups').is_dir() and os.listdir(mac_b / 'backups'):
                    break
                time.sleep(.1)
            assert os.listdir(mac_b / 'backups') and os.listdir(data / 'backups')
        finally:
            stop(p)
        p, b = start(script, mac_a)
        try:
            assert sorted(call(b, '/api/all')[1]['papers']) == ['p1', 'p2']
        finally:
            stop(p)
        print('PASS: portable library beside the app, shared by two Macs; relative PDF folder; backups on both disks')


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve().parent if len(sys.argv) > 1 else ROOT / 'server')
