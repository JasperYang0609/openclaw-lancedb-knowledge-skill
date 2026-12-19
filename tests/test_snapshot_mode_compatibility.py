"""Exercise both snapshot contracts with a local synthetic index, never a provider."""
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest


TEMPLATE = Path(__file__).parents[1] / 'openclaw-lancedb-knowledge/assets/knowledge-lancedb-template'


def launch(root, marker=None):
    for folder in ('scripts', 'reports', 'config', 'src'):
        (root / folder).mkdir()
    for name in ('knowledge_snapshot_daily.sh', 'managed_backup_closeout.py'):
        shutil.copy(TEMPLATE / 'scripts' / name, root / 'scripts' / name)
    (root / 'src/cli.js').write_text('console.log(JSON.stringify({ok:true, rows:7}));\n')
    (root / 'reports/incremental-manifest.latest.json').write_text(json.dumps({
        'mode': 'incremental', 'rowsAfter': 7, 'chunksAvailable': 7,
        'indexedAt': '2026-10-01T06:00:00Z',
        'embedding': {'provider': 'google-gemini', 'model': 'gemini-embedding-001'},
    }))
    (root / 'scripts/snapshot_knowledge_assets.py').write_text(
        'from pathlib import Path\nimport sys, json\n'
        'assert Path("data/index.lock").is_dir()\n'
        'Path("invocation.json").write_text(json.dumps(sys.argv[1:]))\n')
    env = {'PATH': os.environ['PATH'], 'HOME': str(root), 'TZ': 'Asia/Taipei',
           'OPENCLAW_LANCEDB_ROOT': str(root), 'OPENCLAW_LANCEDB_SNAPSHOT_ROOT': str(root / 'backups')}
    if marker == 'empty-context':
        env['OPENCLAW_BACKUP_CHAIN_CONTEXT'] = ''
    elif marker == 'broken-link':
        (root / 'config/managed-backup-chain.json').symlink_to('missing')
    elif marker:
        (root / marker).write_text('{}')
    return subprocess.run(['bash', str(root / 'scripts/knowledge_snapshot_daily.sh')],
                          env=env, capture_output=True, text=True, timeout=10)


def test_standalone_keeps_full_restore_checks(tmp_path):
    out = launch(tmp_path)
    assert out.returncode == 0, out.stderr
    args = json.loads((tmp_path / 'invocation.json').read_text())
    assert {'--restore-canary', '--verify-db', '--reuse-existing', '--stale-fallback-name'} <= set(args)
    assert args[args.index('--expected-row-count') + 1] == '7'
    assert args[args.index('--require-after') + 1] == '2026-10-01T06:00:00Z'
    assert not (tmp_path / 'reports/managed-snapshot-closeout.json').exists()
    assert not (tmp_path / 'data/index.lock').exists()


@pytest.mark.parametrize('marker', ['empty-context', 'broken-link', 'config/managed-backup-chain.json',
                                    'reports/managed-index-closeout.json', 'reports/managed-snapshot-closeout.json'])
def test_managed_markers_cannot_fall_back_to_standalone(tmp_path, marker):
    out = launch(tmp_path, marker)
    assert out.returncode == 65, out.stderr
    assert 'OPENCLAW_BACKUP_CHAIN_CONTEXT' in out.stderr
    assert not (tmp_path / 'invocation.json').exists()
    assert not (tmp_path / 'data/index.lock').exists()
