"""Run real wrappers with local stub tools only; never contact a provider."""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

TEMPLATE = Path(__file__).parents[1] / "openclaw-lancedb-knowledge/assets/knowledge-lancedb-template"
INDEX = "reports/managed-index-closeout.json"
SNAPSHOT = "reports/managed-snapshot-closeout.json"


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    path.chmod(0o600)


@pytest.fixture
def rig(tmp_path):
    root = tmp_path / "index"
    for folder in ("scripts", "config", "data", "reports", "bin"):
        (root / folder).mkdir(parents=True)
    for name in ("knowledge_index_incremental.sh", "knowledge_snapshot_daily.sh", "managed_backup_closeout.py"):
        shutil.copy(TEMPLATE / "scripts" / name, root / "scripts" / name)
    stamp = datetime.now(timezone.utc) - timedelta(seconds=2)
    c = {"schema": "backup-daily-chain-context.v1", "guildId": "guild-one", "declarationKey": "guild-one:core", "date": stamp.astimezone(ZoneInfo("Asia/Taipei")).date().isoformat(), "runId": "run-one", "coreCompletedAt": (stamp - timedelta(seconds=1)).isoformat(), "rawCompletedAt": stamp.isoformat()}
    put(root / "context.json", c)
    put(root / "config/managed-backup-chain.json", {"schema": "managed-backup-chain-policy.v1", "guildId": c["guildId"], "declarationKey": c["declarationKey"], "timezone": "Asia/Taipei"})
    put(root / "audit.json", {"ok": True, "rows": 2, "rowsSha256": "a" * 64, "metadataExactMatch": True, "embeddingIdentityMatch": True})
    (root / "scripts/gemini_embedding_keychain.py").write_text('''import json, os, time
from pathlib import Path
from datetime import datetime, timezone
assert Path("data/index.lock").is_dir()
Path("indexed").write_text("yes")
if os.getenv("INDEX_SLEEP"):
    Path("sleeping").touch()
    time.sleep(2)
if os.getenv("INDEX_FAIL"): raise SystemExit(int(os.environ["INDEX_FAIL"]))
m = {"mode":"incremental", "indexedAt":datetime.now(timezone.utc).isoformat(), "rowsAfter":2, "chunksAvailable":2, "embedding":{"provider":"google-gemini", "model":"gemini-embedding-001"}}
Path("reports/incremental-manifest.latest.json").write_text(json.dumps(m))
''')
    (root / "bin/node").write_text('''#!/usr/bin/env python3
import json, sys
from pathlib import Path
assert Path("data/index.lock").is_dir()
if "-p" in sys.argv: print("data/cache.jsonl")
else: print(Path("audit.json").read_text())
''')
    (root / "bin/npm").write_text('''#!/usr/bin/env python3
import os
from pathlib import Path
assert Path("data/index.lock").is_dir()
Path("compacted").touch()
raise SystemExit(int(os.getenv("COMPACT_FAIL", "0")))
''')
    (root / "scripts/snapshot_knowledge_assets.py").write_text('''import json, sys, shutil, os, time
from pathlib import Path
assert Path("data/index.lock").is_dir()
args = sys.argv[1:]
Path("snapshot-args.json").write_text(json.dumps(args))
if os.getenv("SNAPSHOT_SLEEP"):
    Path("snapshot-sleeping").touch()
    time.sleep(2)
if os.getenv("SNAPSHOT_FAIL"): raise SystemExit(9)
p = Path(args[args.index("--backup-root")+1]) / "snapshots" / args[args.index("--snapshot-name")+1]
created = not p.exists()
(p / "reports").mkdir(parents=True, exist_ok=True)
shutil.copy("reports/managed-index-closeout.json", p / "reports/managed-index-closeout.json")
r = {"ok":True, "snapshot":str(p), "manifestSha256":"b"*64, "created":created, "reused":not created, "freshness":{"pass":True}, "restoreCanary":{"restoreCanary":True}, "database":{"databaseOpenPass":True,"rowCountPass":True,"rows":2}, "retention":{}, "transientRetention":{}}
if os.getenv("BAD_GATE"): r.pop(os.environ["BAD_GATE"])
print(json.dumps(r))
''')
    for f in (root / "bin").iterdir():
        f.chmod(0o700)
    env = {**os.environ, "PATH": str(root / "bin") + os.pathsep + os.environ["PATH"], "TZ": "Asia/Taipei", "OPENCLAW_LANCEDB_ROOT": str(root), "OPENCLAW_LANCEDB_SNAPSHOT_ROOT": str(tmp_path / "snapshots"), "OPENCLAW_BACKUP_CHAIN_CONTEXT": str(root / "context.json")}
    return root, env, c


def run(rig, which="index", **extra):
    root, env, _ = rig
    script = "knowledge_index_incremental.sh" if which == "index" else "knowledge_snapshot_daily.sh"
    return subprocess.run(["bash", str(root / "scripts" / script)], env={**env, **extra}, text=True, capture_output=True, timeout=10)


def success(rig):
    result = run(rig)
    assert result.returncode == 0, result.stdout + result.stderr


def test_index_then_snapshot_and_reentry(rig):
    root, _, c = rig
    success(rig)
    r = json.loads((root / INDEX).read_text())
    assert r["context"] == c and r["rows"] == 2 and r["rowsSha256"] == "a" * 64
    assert (root / INDEX).stat().st_mode & 0o777 == 0o600
    (root / "indexed").unlink()
    success(rig)
    assert not (root / "indexed").exists()
    result = run(rig, "snapshot")
    assert result.returncode == 0, result.stderr
    snap = json.loads((root / SNAPSHOT).read_text())
    assert snap["indexCloseout"]["completedAt"] == r["completedAt"]
    args = json.loads((root / "snapshot-args.json").read_text())
    assert args.count("--require-after") == 3
    assert r["completedAt"] in args and c["rawCompletedAt"] in args and c["coreCompletedAt"] in args
    assert run(rig, "snapshot").returncode == 0
    assert json.loads((root / SNAPSHOT).read_text())["snapshot"]["reused"] is True
    assert not (root / "data/index.lock").exists()


@pytest.mark.parametrize("which", ["index", "snapshot"])
def test_busy_lock_is_not_completion(rig, which):
    root, _, _ = rig
    (root / "data/index.lock").mkdir()
    assert run(rig, which).returncode == 75
    assert (root / "data/index.lock").is_dir()
    assert not (root / INDEX).exists() and not (root / SNAPSHOT).exists()


@pytest.mark.parametrize("code", [1, 124])
def test_incremental_failure_or_timeout_no_receipt(rig, code):
    root, _, _ = rig
    assert run(rig, INDEX_FAIL=str(code)).returncode != 0
    assert not (root / INDEX).exists()
    assert not (root / "data/index.lock").exists()


def test_compact_failure_after_manifest_is_not_success(rig):
    root, _, _ = rig
    with (root / "data/cache.jsonl").open("wb") as handle:
        handle.truncate(201 * 1024 * 1024)
    assert run(rig, COMPACT_FAIL="8").returncode != 0
    assert (root / "compacted").exists()
    assert (root / "reports/incremental-manifest.latest.json").exists()
    assert not (root / INDEX).exists()
    assert run(rig, "snapshot").returncode != 0


@pytest.mark.parametrize("key,value", [("guildId", "other"), ("declarationKey", "other:core"), ("runId", "../bad"), ("date", "2000-01-01"), ("schema", "wrong")])
def test_bad_context_rejected_before_index(rig, key, value):
    root, _, c = rig
    put(root / "context.json", {**c, key: value})
    assert run(rig).returncode != 0
    assert not (root / "indexed").exists()


@pytest.mark.parametrize("hours", [-25, 1])
def test_expired_or_future_context(rig, hours):
    root, _, c = rig
    c["coreCompletedAt"] = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()
    put(root / "context.json", c)
    assert run(rig).returncode != 0


@pytest.mark.parametrize("mode", ["missing", "relative", "public", "symlink", "empty", "wrong-tz"])
def test_context_path_privacy_and_timezone(rig, mode):
    root, env, _ = rig
    if mode == "missing": env.pop("OPENCLAW_BACKUP_CHAIN_CONTEXT")
    if mode == "relative": env["OPENCLAW_BACKUP_CHAIN_CONTEXT"] = "context.json"
    if mode == "empty": env["OPENCLAW_BACKUP_CHAIN_CONTEXT"] = ""
    if mode == "public": (root / "context.json").chmod(0o644)
    if mode == "symlink":
        (root / "linked.json").symlink_to(root / "context.json")
        env["OPENCLAW_BACKUP_CHAIN_CONTEXT"] = str(root / "linked.json")
    if mode == "wrong-tz": env["TZ"] = "UTC"
    assert run(rig, "snapshot").returncode != 0
    if mode != "missing": assert run(rig).returncode != 0


@pytest.mark.parametrize("change", ["run", "guild", "key", "rows", "rowhash", "manifest", "old-complete", "future-complete", "producer"])
def test_snapshot_rejects_wrong_or_stale_index_identity(rig, change):
    root, _, c = rig
    success(rig)
    if change in {"run", "guild", "key"}:
        c[{"run": "runId", "guild": "guildId", "key": "declarationKey"}[change]] = "other"
        put(root / "context.json", c)
    elif change in {"rows", "rowhash"}:
        a = json.loads((root / "audit.json").read_text())
        a["rows" if change == "rows" else "rowsSha256"] = 3 if change == "rows" else "b" * 64
        put(root / "audit.json", a)
    elif change == "manifest":
        p = root / "reports/incremental-manifest.latest.json"
        p.write_text(p.read_text() + " ")
    else:
        r = json.loads((root / INDEX).read_text())
        if change == "producer": r["producer"]["owner"] = "other"
        else: r["completedAt"] = (datetime.now(timezone.utc) + timedelta(hours=-25 if change == "old-complete" else 1)).isoformat()
        put(root / INDEX, r)
    assert run(rig, "snapshot").returncode != 0
    assert not (root / SNAPSHOT).exists()


@pytest.mark.parametrize("failure", ["error", "freshness", "restoreCanary", "database", "retention", "transientRetention"])
def test_snapshot_failure_cannot_leave_success(rig, failure):
    root, _, _ = rig
    success(rig)
    assert run(rig, "snapshot").returncode == 0
    result = run(rig, "snapshot", **({"SNAPSHOT_FAIL": "1"} if failure == "error" else {"BAD_GATE": failure}))
    assert result.returncode != 0
    assert not (root / SNAPSHOT).exists()
    assert not (root / "data/index.lock").exists()


def test_new_chain_does_not_reuse_old_daily(rig):
    root, _, c = rig
    success(rig)
    assert run(rig, "snapshot").returncode == 0
    c["runId"] = "run-two"
    put(root / "context.json", c)
    success(rig)
    assert run(rig, "snapshot").returncode == 0
    args = json.loads((root / "snapshot-args.json").read_text())
    assert args[args.index("--snapshot-name") + 1].startswith("repair-")


def test_manual_incremental_without_context_still_works(rig):
    root, env, _ = rig
    env.pop("OPENCLAW_BACKUP_CHAIN_CONTEXT")
    success(rig)
    assert not (root / INDEX).exists()


@pytest.mark.parametrize("which,marker", [("index", "sleeping"), ("snapshot", "snapshot-sleeping")])
def test_signal_cleanup_without_success(rig, which, marker):
    root, env, _ = rig
    if which == "snapshot": success(rig)
    env["INDEX_SLEEP" if which == "index" else "SNAPSHOT_SLEEP"] = "1"
    script = "knowledge_index_incremental.sh" if which == "index" else "knowledge_snapshot_daily.sh"
    proc = subprocess.Popen(["bash", str(root / "scripts" / script)], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    deadline = time.monotonic() + 5
    while not (root / marker).exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert (root / marker).exists()
    os.killpg(proc.pid, signal.SIGTERM)
    proc.communicate(timeout=5)
    assert proc.returncode != 0
    assert not (root / (INDEX if which == "index" else SNAPSHOT)).exists()
    assert not (root / "data/index.lock").exists()


def test_compaction_and_rotation_complete_before_receipt(rig):
    root, _, _ = rig
    with (root / "data/cache.jsonl").open("wb") as handle:
        handle.truncate(201 * 1024 * 1024)
    for i in range(20):
        (root / "reports" / f"incremental-manifest.20260101-{i:02}.json").touch()
    success(rig)
    assert (root / "compacted").exists()
    assert len(list((root / "reports").glob("incremental-manifest.2*.json"))) == 14
    assert (root / INDEX).exists()


def test_rotation_failure_does_not_publish_receipt(rig):
    root, _, _ = rig
    for i in range(20):
        (root / "reports" / f"incremental-manifest.20260101-{i:02}.json").mkdir()
    assert run(rig).returncode != 0
    assert not (root / INDEX).exists()


@pytest.mark.parametrize("which,marker", [("index", "sleeping"), ("snapshot", "snapshot-sleeping")])
def test_parent_only_term_preserves_mutex_until_children_stop(rig, which, marker):
    root, env, _ = rig
    if which == "snapshot": success(rig)
    env["INDEX_SLEEP" if which == "index" else "SNAPSHOT_SLEEP"] = "1"
    script = "knowledge_index_incremental.sh" if which == "index" else "knowledge_snapshot_daily.sh"
    proc = subprocess.Popen(["bash", str(root / "scripts" / script)], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    deadline = time.monotonic() + 5
    while not (root / marker).exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert (root / marker).exists()
    assert run(rig).returncode == 75
    assert run(rig, "snapshot").returncode == 75
    proc.terminate()
    proc.communicate(timeout=5)
    assert proc.returncode != 0
    assert not (root / (INDEX if which == "index" else SNAPSHOT)).exists()
    assert not (root / "data/index.lock").exists()


def test_context_cannot_change_during_index(rig):
    root, env, c = rig
    env["INDEX_SLEEP"] = "1"
    proc = subprocess.Popen(["bash", str(root / "scripts/knowledge_index_incremental.sh")], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    deadline = time.monotonic() + 5
    while not (root / "sleeping").exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    c["runId"] = "run-replaced"
    put(root / "context.json", c)
    proc.communicate(timeout=5)
    assert proc.returncode != 0
    assert not (root / INDEX).exists()


@pytest.mark.parametrize("field,value", [("metadataExactMatch", False), ("embeddingIdentityMatch", False), ("rowsSha256", "not-a-hash")])
def test_audit_failure_never_closes_index(rig, field, value):
    root, _, _ = rig
    a = json.loads((root / "audit.json").read_text())
    a[field] = value
    put(root / "audit.json", a)
    assert run(rig).returncode != 0
    assert not (root / INDEX).exists()


def test_real_snapshot_tool_closes_restorable_private_fixture(rig):
    root, _, _ = rig
    shutil.copy(TEMPLATE / "scripts/snapshot_knowledge_assets.py", root / "scripts/snapshot_knowledge_assets.py")
    put(root / "config/source-map.json", {"sources": []})
    put(root / "package.json", {"name": "offline-fixture"})
    (root / "src").mkdir()
    (root / "src/metadata.js").write_text("export {};\n")
    (root / "data/lancedb").mkdir()
    (root / "data/lancedb/synthetic-db").write_text("fixture, no private data")
    node = root / "bin/node"
    text = node.read_text().replace('if "-p" in sys.argv:', 'if "--input-type=module" in sys.argv: print("2")\nelif "-p" in sys.argv:')
    node.write_text(text)
    success(rig)
    result = run(rig, "snapshot")
    assert result.returncode == 0, result.stdout + result.stderr
    r = json.loads((root / SNAPSHOT).read_text())
    assert r["snapshot"]["database"]["rows"] == 2
    assert r["snapshot"]["restoreCanary"]["ok"] is True
    path = Path(r["snapshot"]["snapshot"])
    assert (path / INDEX).read_bytes() == (root / INDEX).read_bytes()
    assert (path / "config/managed-backup-chain.json").exists()
    assert run(rig, "snapshot").returncode == 0
    assert json.loads((root / SNAPSHOT).read_text())["snapshot"]["reused"] is True


def test_same_context_row_hash_drift_never_silently_reindexes(rig):
    root, _, _ = rig
    success(rig)
    (root / 'indexed').unlink()
    audit = json.loads((root / 'audit.json').read_text())
    audit['rowsSha256'] = 'c' * 64
    put(root / 'audit.json', audit)
    assert run(rig).returncode != 0
    assert not (root / 'indexed').exists()


def test_raw_must_follow_core_in_daily_chain(rig):
    root, _, c = rig
    c['rawCompletedAt'], c['coreCompletedAt'] = c['coreCompletedAt'], c['rawCompletedAt']
    put(root / 'context.json', c)
    assert run(rig).returncode != 0
    assert not (root / 'indexed').exists()


def test_wrapper_index_failure_surfaces_bounded_error_tail(rig):
    root, env, _ = rig
    p = root / 'scripts/gemini_embedding_keychain.py'
    p.write_text(p.read_text()+ '\nprint("SPECIFIC_INDEX_FAILURE", flush=True)\nraise SystemExit(9)\n')
    result = run(rig)
    assert result.returncode != 0
    assert 'SPECIFIC_INDEX_FAILURE' in result.stderr
    assert 'bounded log tail' in result.stderr
    assert not (root / 'data/index.lock').exists()
    assert not (root / INDEX).exists()


def test_wrapper_finish_audit_failure_surfaces_error_without_reindex(rig):
    root, _, _ = rig
    put(root / 'audit.json', {'ok': False, 'rows': 2})
    result = run(rig)
    assert result.returncode != 0
    assert 'row identity audit failed' in result.stderr or 'row count mismatch' in result.stderr
    assert 'bounded log tail' in result.stderr
    assert (root / 'indexed').exists()
    assert not (root / INDEX).exists()


def test_failure_tail_is_bounded_and_complete_log_is_preserved(rig):
    root, _, _ = rig
    p = root / 'scripts/gemini_embedding_keychain.py'
    p.write_text(p.read_text()+'\nprint("x"*40000 + "TAIL_MARKER", flush=True)\nraise SystemExit(9)\n')
    result = run(rig)
    assert result.returncode == 9
    assert 'TAIL_MARKER' in result.stderr
    assert len(result.stderr.encode()) <= 16640
    assert next((root / 'reports/cron-logs').glob('incremental-*')).stat().st_size > 40000
