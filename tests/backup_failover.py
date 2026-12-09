#!/usr/bin/env python3
"""A failed external backup must not suppress the separate local backup."""
from pathlib import Path
from unittest.mock import patch
import os
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'server'))
import server as S

class Done(BaseException):
    pass

class Store:
    readonly = False
    def backup(self, dest):
        Path(dest).write_bytes(b'synthetic database snapshot')

with tempfile.TemporaryDirectory(prefix='litlib-backup-failover-') as tmp:
    root = Path(tmp)
    external, local = root / 'external', root / 'local'
    external.mkdir(); local.mkdir()
    # A file blocks the external backups/ directory, as an inaccessible volume can.
    (external / 'backups').write_text('unavailable')
    old_store, old_data, old_home = S.Handler.store, S.DATA_DIR, S.HOME_DATA
    try:
        S.Handler.store, S.DATA_DIR, S.HOME_DATA = Store(), str(external), str(local)
        with patch.object(S.time, 'sleep', side_effect=Done):
            try:
                S.backup_loop()
            except Done:
                pass
        assert list((local / 'backups').glob('litlib-*.sqlite')), 'local backup was skipped after external failure'
    finally:
        S.Handler.store, S.DATA_DIR, S.HOME_DATA = old_store, old_data, old_home
print('PASS: local backup survives external backup failure')
