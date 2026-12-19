#!/usr/bin/env python3
"""Local-only closeout validation. Call only while holding data/index.lock."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

INDEX = Path("reports/managed-index-closeout.json")
SNAPSHOT = Path("reports/managed-snapshot-closeout.json")
MANIFEST = Path("reports/incremental-manifest.latest.json")
PRODUCER = {"owner": "Gemini", "provider": "google-gemini", "model": "gemini-embedding-001"}
MAX_AGE = timedelta(hours=24)
ACTIVE = None
TERMINATED = None


def interrupted(sig, _frame):
    global TERMINATED
    # Never reenter Popen.wait/communicate from a signal handler: Python 3.9
    # may already own its non-reentrant waitpid lock. Cleanup runs after return.
    TERMINATED = sig
    if ACTIVE is None:
        raise SystemExit(128 + sig)


for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
    signal.signal(sig, interrupted)


def run_active(args, capture=False):
    global ACTIVE
    ACTIVE = subprocess.Popen(args, stdout=subprocess.PIPE if capture else None,
                              text=True, start_new_session=True)
    try:
        while True:
            if TERMINATED is not None:
                try:
                    os.killpg(ACTIVE.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    ACTIVE.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(ACTIVE.pid, signal.SIGKILL)
                    ACTIVE.communicate()
                raise SystemExit(128 + TERMINATED)
            try:
                output, _ = ACTIVE.communicate(timeout=0.2)
                if TERMINATED is not None:
                    raise SystemExit(128 + TERMINATED)
                return ACTIVE.returncode, output
            except subprocess.TimeoutExpired:
                pass
    finally:
        ACTIVE = None


def command_json(args):
    code, output = run_active(args, capture=True)
    if code:
        raise subprocess.CalledProcessError(code, args)
    return json.loads(output)


def now():
    return datetime.now(timezone.utc)


def timestamp(value):
    if not isinstance(value, str) or not re.search(r"(Z|[+-][0-9]{2}:[0-9]{2})$", value):
        raise ValueError("timezone-aware timestamp required")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not now() - MAX_AGE <= result <= now():
        raise ValueError("expired or future timestamp")
    return result


def read_json(path, private=False):
    path = Path(path)
    absolute = path.absolute()
    current = Path(absolute.anchor)
    for part in absolute.parts[1:]:
        current /= part
        if current.is_symlink():
            raise ValueError("symlink JSON rejected")
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 2 * 1024 * 1024:
        raise ValueError("JSON must be a bounded regular single-link file")
    if private:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("JSON must be an owner-owned private regular file")
    return json.loads(path.read_text())


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".managed-closeout-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def context():
    raw = os.environ.get("OPENCLAW_BACKUP_CHAIN_CONTEXT", "")
    if not raw or not Path(raw).is_absolute():
        raise ValueError("OPENCLAW_BACKUP_CHAIN_CONTEXT must be an absolute private JSON path")
    c = read_json(raw, private=True)
    if set(c) != {"schema", "guildId", "declarationKey", "date", "runId", "rawCompletedAt", "coreCompletedAt"}:
        raise ValueError("unexpected chain context fields")
    if c["schema"] != "backup-daily-chain-context.v1":
        raise ValueError("wrong context schema")
    # Trusted local identity, not values self-declared by a caller-controlled context.
    policy = read_json("config/managed-backup-chain.json", private=True)
    if set(policy) != {"schema", "guildId", "declarationKey", "timezone"} or policy["schema"] != "managed-backup-chain-policy.v1":
        raise ValueError("invalid managed backup policy")
    tz = ZoneInfo(policy["timezone"])
    if os.environ.get("TZ", policy["timezone"]) != policy["timezone"]:
        raise ValueError("TZ differs from pinned backup timezone")
    for key in ("guildId", "declarationKey"):
        if not isinstance(c[key], str) or not c[key] or c[key] != policy[key]:
            raise ValueError("chain identity differs from pinned policy")
    if not isinstance(c["runId"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", c["runId"]):
        raise ValueError("invalid chain runId")
    if c["date"] != now().astimezone(tz).date().isoformat():
        raise ValueError("chain date is not today in pinned timezone")
    raw_at, core_at = timestamp(c["rawCompletedAt"]), timestamp(c["coreCompletedAt"])
    if core_at > raw_at or raw_at.astimezone(tz).date().isoformat() != c["date"] or core_at.astimezone(tz).date().isoformat() != c["date"]:
        raise ValueError("invalid Core/Raw ordering or date")
    return c


def audit_identity(c, started):
    original_hash = digest(MANIFEST)
    m = read_json(MANIFEST)
    emb = m.get("embedding", {})
    if m.get("mode") != "incremental" or any(emb.get(k) != PRODUCER[k] for k in ("provider", "model")):
        raise ValueError("incremental Gemini manifest required")
    if not max(timestamp(c["coreCompletedAt"]), timestamp(c["rawCompletedAt"])) <= timestamp(started) <= timestamp(m["indexedAt"]):
        raise ValueError("manifest predates this chain index start")
    audit = command_json(["node", "src/cli.js", "audit"])
    rows = m.get("rowsAfter")
    if type(rows) is not int or rows < 1 or m.get("chunksAvailable") != rows or audit.get("rows") != rows:
        raise ValueError("manifest/audited row count mismatch")
    if audit.get("ok") is not True or audit.get("metadataExactMatch") is not True or audit.get("embeddingIdentityMatch") is not True:
        raise ValueError("row identity audit failed")
    row_hash = audit.get("rowsSha256", "")
    if not re.fullmatch(r"[a-f0-9]{64}", row_hash):
        raise ValueError("audited rows SHA-256 required")
    if digest(MANIFEST) != original_hash:
        raise ValueError("manifest changed during audit")
    return {"manifestSha256": original_hash, "rows": rows, "rowsSha256": row_hash}


def validate_index(c):
    r = read_json(INDEX, private=True)
    if r.get("schema") != "managed-index-closeout.v1" or r.get("context") != c or r.get("producer") != PRODUCER or r.get("ok") is not True:
        raise ValueError("index closeout context/producer mismatch")
    start, end = timestamp(r["startedAt"]), timestamp(r["completedAt"])
    if not start <= timestamp(read_json(MANIFEST)["indexedAt"]) <= end:
        raise ValueError("index completion order invalid")
    identity = audit_identity(c, r["startedAt"])
    if any(r.get(k) != v for k, v in identity.items()):
        raise ValueError("index closeout manifest/row identity mismatch")
    return r


def finish_index(c, started):
    identity = audit_identity(c, started)
    if context() != c:
        raise ValueError("chain changed during index audit")
    atomic(INDEX, {"schema": "managed-index-closeout.v1", "ok": True, "context": c,
                   "producer": PRODUCER, "startedAt": started, "completedAt": now().isoformat(), **identity})


def snapshot(c):
    SNAPSHOT.unlink(missing_ok=True)
    index = validate_index(c)
    started = now().isoformat()
    index_hash = digest(INDEX)
    root = Path(os.environ["OPENCLAW_LANCEDB_SNAPSHOT_ROOT"])
    if not root.is_absolute():
        raise ValueError("snapshot root must be absolute")
    override = os.environ.get("OPENCLAW_LANCEDB_SNAPSHOT_NAME", "")
    if override and not re.fullmatch(r"(repair|incident)-[0-9]{4}-[0-9]{2}-[0-9]{2}(-[A-Za-z0-9._-]+)?", override):
        raise ValueError("manual names must use repair-* or incident-*")
    name = override or "daily-" + c["date"]
    target = root / "snapshots" / name
    def same_index(path):
        receipt = path / INDEX
        return receipt.is_file() and not receipt.is_symlink() and digest(receipt) == index_hash
    if target.exists() and not same_index(target):
        if override:
            raise ValueError("manual snapshot belongs to another closeout")
        name = "repair-" + c["date"] + "-post-index-" + index_hash[:20]
        target = root / "snapshots" / name
    if target.exists() and not same_index(target):
        raise ValueError("snapshot closeout identity mismatch")
    fallback = "repair-" + c["date"] + "-post-index-" + index_hash[:20]
    fallback_path = root / "snapshots" / fallback
    if fallback_path.exists() and not same_index(fallback_path):
        raise ValueError("repair snapshot belongs to another closeout")
    # Reuse means no recopy, not skipping checksum/restore/DB/retention verification.
    args = ["python3", "scripts/snapshot_knowledge_assets.py", "--backup-root", str(root),
            "--snapshot-name", name, "--reuse-existing", "--restore-canary", "--verify-db",
            "--table-name", "knowledge_chunks", "--expected-row-count", str(index["rows"]),
            "--retention-days", "30", "--retention-reference-date", c["date"],
            "--transient-retention-days", "14", "--transient-max-count", "8"]
    if name != fallback:
        args += ["--stale-fallback-name", fallback]
    for stamp in (c["rawCompletedAt"], c["coreCompletedAt"], index["completedAt"]):
        args += ["--require-after", stamp]
    result = command_json(args)
    target = Path(result["snapshot"])
    if target not in (root / "snapshots" / name, fallback_path):
        raise ValueError("unexpected snapshot path")
    if not re.fullmatch(r"[a-f0-9]{64}", result.get("manifestSha256", "")):
        raise ValueError("snapshot manifest SHA-256 missing")
    if result.get("ok") is not True or result.get("freshness", {}).get("pass") is not True or result.get("restoreCanary", {}).get("restoreCanary") is not True:
        raise ValueError("snapshot verification incomplete")
    db = result.get("database", {})
    if db.get("databaseOpenPass") is not True or db.get("rowCountPass") is not True or db.get("rows") != index["rows"]:
        raise ValueError("snapshot database verification failed")
    if "retention" not in result or "transientRetention" not in result or not same_index(target):
        raise ValueError("snapshot retention/index reference missing")
    # Re-read under the same mutex: no changed context/receipt can receive a closeout.
    if context() != c or digest(INDEX) != index_hash or validate_index(c) != index:
        raise ValueError("chain/index changed during snapshot")
    atomic(SNAPSHOT, {"schema": "managed-snapshot-closeout.v1", "ok": True, "context": c,
           "producer": PRODUCER, "startedAt": started, "completedAt": now().isoformat(),
           "indexCloseout": {"path": str(INDEX), "sha256": index_hash, "completedAt": index["completedAt"]},
           "manifestSha256": index["manifestSha256"], "rows": index["rows"], "rowsSha256": index["rowsSha256"],
           "snapshot": result})
    print(json.dumps({"ok": True, "receipt": str(SNAPSHOT), "snapshot": str(target)}))


def main():
    global ACTIVE
    action = sys.argv[1]
    if action in {"run-index", "run-compact"}:
        command = ([sys.executable, "scripts/gemini_embedding_keychain.py", "run", "--", "incremental"]
                   if action == "run-index" else ["npm", "run", "compact-cache"])
        code, _ = run_active(command)
        return code
    c = context()
    if action == "check":
        return 0
    if action == "begin-index":
        INDEX.unlink(missing_ok=True)
        SNAPSHOT.unlink(missing_ok=True)
        print(hashlib.sha256(json.dumps(c, sort_keys=True).encode()).hexdigest())
        return 0
    if action == "reuse-index":
        if not INDEX.exists():
            return 10
        previous = read_json(INDEX, private=True)
        if previous.get("context") != c:
            return 10
        # Same closeout with drift/failure must not silently trigger paid reindex.
        validate_index(c)
        return 0
    if action == "finish-index":
        if hashlib.sha256(json.dumps(c, sort_keys=True).encode()).hexdigest() != sys.argv[3]:
            raise ValueError("chain context changed during indexing")
        finish_index(c, sys.argv[2])
    elif action == "snapshot":
        snapshot(c)
    else:
        raise ValueError("unknown action")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        print("[managed-closeout] refused: " + str(exc), file=sys.stderr)
        sys.exit(65)
