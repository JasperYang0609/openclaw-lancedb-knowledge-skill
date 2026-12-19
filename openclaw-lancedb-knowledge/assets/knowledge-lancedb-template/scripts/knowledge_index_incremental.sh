#!/usr/bin/env bash
set -euo pipefail
umask 077
# Preserve parent stderr even when errexit fires inside the log-redirected group.
exec 3>&2
ROOT="${OPENCLAW_LANCEDB_ROOT:-$HOME/.openclaw/workspace/knowledge-lancedb}"
LOG_DIR="$ROOT/reports/cron-logs"
LOCK_DIR="$ROOT/data/index.lock"
mkdir -p "$LOG_DIR" "$ROOT/data"
STAMP="$(TZ=${TZ:-Asia/Taipei} date +%Y%m%d-%H%M%S)"
LOG="$LOG_DIR/incremental-$STAMP.log"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  echo "[knowledge-index] another indexing run is active; skip" | tee "$LOG"
  exit 75
fi
cleanup() {
  local code=$?
  if [[ "$code" != 0 && -f "$LOG" ]]; then
    echo "[knowledge-index] failed exit=$code; bounded log tail follows" >&3
    tail -c 16384 "$LOG" >&3 || true
  fi
  rmdir "$LOCK_DIR" 2>/dev/null || true
  return "$code"
}
trap cleanup EXIT
ACTIVE_PID=""
stop_child() {
  local sig="$1" code="$2"
  trap '' INT TERM HUP
  if [[ -n "$ACTIVE_PID" ]]; then
    kill -s "$sig" "$ACTIVE_PID" 2>/dev/null || true
    wait "$ACTIVE_PID" 2>/dev/null || true
  fi
  exit "$code"
}
trap 'stop_child INT 130' INT
trap 'stop_child TERM 143' TERM
trap 'stop_child HUP 129' HUP
run_guarded() {
  "$@" &
  ACTIVE_PID=$!
  wait "$ACTIVE_PID"
  ACTIVE_PID=""
}
cd "$ROOT"
MANAGED=0
CONTEXT_HASH=""
if [[ -n "${OPENCLAW_BACKUP_CHAIN_CONTEXT+x}" ]]; then
  MANAGED=1
  python3 scripts/managed_backup_closeout.py check
  if python3 scripts/managed_backup_closeout.py reuse-index; then
    echo "[knowledge-index] same chain closeout and audited identity already complete"
    exit 0
  else
    code=$?
    [[ "$code" == 10 ]] || exit "$code"
  fi
  CONTEXT_HASH="$(python3 scripts/managed_backup_closeout.py begin-index)"
fi
STARTED_AT="$(python3 -c 'from datetime import datetime,timezone; print(datetime.now(timezone.utc).isoformat())')"

# Auto-compact the embedding cache when it exceeds 200MB (rewrites the JSONL only; no API calls).
compact_cache_if_oversized() {
  local cache_rel cache_file cache_bytes
  cache_rel="$(node -p "JSON.parse(require('fs').readFileSync('config/source-map.json','utf8')).embedding.cachePath || ''")"
  [ -n "$cache_rel" ] || return 0
  case "$cache_rel" in
    /*) cache_file="$cache_rel" ;;
    *) cache_file="$ROOT/${cache_rel#./}" ;;
  esac
  [ -f "$cache_file" ] || return 0
  cache_bytes="$(stat -f%z "$cache_file" 2>/dev/null || stat -c%s "$cache_file")"
  if [ "$cache_bytes" -gt $((200 * 1024 * 1024)) ]; then
    echo "[knowledge-index] embedding cache ${cache_bytes} bytes > 200MB; running compact-cache"
    run_guarded python3 scripts/managed_backup_closeout.py run-compact
  fi
}

# Rotate reports: keep the 14 most recent manifests and cron logs; *.latest.json is always kept.
rotate_reports() {
  python3 - <<'PYROTATE'
from pathlib import Path
for folder, patterns in [(Path('reports'), ('incremental-manifest.2*.json', 'index-manifest.2*.json', 'source-scan.2*.json')), (Path('reports/cron-logs'), ('incremental-*.log',))]:
    for pattern in patterns:
        files = sorted(folder.glob(pattern), key=lambda p: p.stat().st_mtime_ns, reverse=True)
        for path in files[14:]:
            path.unlink()
PYROTATE
}

{
  echo "[knowledge-index] started_at=$STARTED_AT"
  echo "[knowledge-index] context_sha256=$CONTEXT_HASH"
  run_guarded python3 scripts/managed_backup_closeout.py run-index
  compact_cache_if_oversized
  echo "[knowledge-index] incremental_and_compact_completed_at=$(date +%Y-%m-%dT%H:%M:%S%z)"
  rotate_reports
  echo "[knowledge-index] rotation_completed_at=$(date +%Y-%m-%dT%H:%M:%S%z)"
  if [[ "$MANAGED" == 1 ]]; then
    run_guarded python3 scripts/managed_backup_closeout.py finish-index "$STARTED_AT" "$CONTEXT_HASH"
  fi
  echo "[knowledge-index] finished_at=$(date +%Y-%m-%dT%H:%M:%S%z)"
} >"$LOG" 2>&1
cat "$LOG"
