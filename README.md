# OpenClaw LanceDB Knowledge Skill — Gemini Edition

This public repository is the Google Gemini cloud-embedding edition of the OpenClaw LanceDB knowledge skill. It is pinned to `gemini-embedding-001`; the database and cache stay local, while redacted document chunks are sent to Google for embedding only after explicit approval.

Need an offline edition with no cloud embedding API? Use [openclaw-lancedb-knowledge-embedding-local](https://github.com/JasperYang0609/openclaw-lancedb-knowledge-embedding-local).

## Install

```bash
npx skills add JasperYang0609/openclaw-lancedb-knowledge-skill@openclaw-lancedb-knowledge -g
```

If your installer expects a packaged skill file, download:

```text
https://github.com/JasperYang0609/openclaw-lancedb-knowledge-skill/raw/main/dist/openclaw-lancedb-knowledge.skill
```

## Guided onboarding (recommended)

Installing the skill does **not** mean the knowledge base is ready. Start the
installed `openclaw-lancedb-knowledge` skill and ask it to set up the knowledge
base. The agent must guide you through one resumable onboarding flow and may
report `READY` only after the live index, source-cited search, daily incremental
job, and verified restore snapshot all pass.

The agent asks for these inputs together:

- the OpenClaw workspace and approved Markdown source folders;
- whether Discord summaries are enough or raw messages are explicitly approved;
- who approved sending redacted selected chunks to Google Gemini;
- where local restore snapshots should be stored and which timezone to use;
- approval for the initial Gemini embedding usage and the two local cron jobs.

Never paste the Gemini API key into chat. On macOS, onboarding stops at a native
hidden Keychain prompt and resumes after the dedicated credential canary passes.

Manual/agent-readable flow from the installed skill directory:

```bash
# 1. Preview the exact scope. This makes no changes and calls no API.
python3 scripts/onboard_openclaw_lancedb.py plan \
  --workspace ~/.openclaw/workspace \
  --backup-root "$HOME/Desktop/<server-backup>/channel-history" \
  --project-root "$HOME/Desktop/Client_Project" \
  --snapshot-root ~/.openclaw/backups/knowledge-lancedb \
  --timezone <IANA_TIMEZONE> \
  --install-cron

# 2. Apply after privacy and cost approval. The first run bootstraps and scans,
#    then returns BLOCKED with the exact native key-entry command when needed.
python3 scripts/onboard_openclaw_lancedb.py apply \
  --workspace ~/.openclaw/workspace \
  --backup-root "$HOME/Desktop/<server-backup>/channel-history" \
  --project-root "$HOME/Desktop/Client_Project" \
  --project-name ClientProject \
  --snapshot-root ~/.openclaw/backups/knowledge-lancedb \
  --timezone <IANA_TIMEZONE> \
  --approved-by "Client approved Google embeddings on YYYY-MM-DD" \
  --accept-gemini-cost \
  --install-cron \
  --test-query "What is one documented project decision and its source?"

# 3. Enter the key only through the native hidden prompt shown by onboarding,
#    then rerun the same apply command. Finally perform a read-only verification.
python3 scripts/onboard_openclaw_lancedb.py verify
```

Onboarding writes a non-secret `reports/onboarding-receipt.json` and uses only
three terminal states:

- `READY` — every required gate passed; the RAG workflow is usable.
- `BLOCKED` — a required input or verification failed; follow `nextAction` and resume.
- `PLAN` — preview only; no installation or external embedding call occurred.

Automatic persistent credential onboarding currently supports macOS Keychain.
Other operating systems fail closed instead of saving a plaintext API key. A
reviewed credential backend is required before unattended cron can be marked
`READY` on those systems.

## Optional managed backup chain

For installations managed by the Discord backup runner, follow the [managed closeout contract](openclaw-lancedb-knowledge/SKILL.md#managed-daily-backup-closeout). Core and raw backup must finish before incremental indexing. Confirm the matching index receipt before verifying the snapshot and its restore check. Busy locks, stale receipts or changed row identities are not successful runs. The audit computes its digest incrementally, including vector values, rather than creating one large JSON string.

Standalone onboarding and snapshots remain available without a managed policy, context or receipts. Do not run both schedules. This source update does not install changes on an existing host or authorize any additional API use.

## What it includes

- Model-agnostic / Opus-readable skill instructions
- OpenClaw-specific LanceDB workflow instructions
- Portable `knowledge-lancedb` Node template using `@lancedb/lancedb`
- Google Gemini `gemini-embedding-001` after explicit privacy approval, with L2-normalized vectors and a local embedding cache
- Stable `balanced` Gemini profile (768 dimensions) plus an opt-in `high-quality` profile (3072 dimensions, separate cache, full-reindex guard)
- Paragraph-aware chunking and deterministic semantic metadata (`doc_type`, tags, importance) that never depends on an LLM
- Model-agnostic, opt-in AI enrichment via a strict JSONL contract; AI fields are auxiliary, confidence-gated, and cannot overwrite authoritative source metadata
- A source-grounded retrieval benchmark with Hit@K/MRR metrics and a 20-case release gate
- Secret redaction before embedding/indexing, covering common API keys, cloud/chat platform tokens, PEM blocks, URL credentials, and Chinese credential labels
- Incremental indexing and cron wrapper, with embedding-cache compaction and report/log rotation
- Source-map examples for memory, backup summaries, opt-in Discord raw history, project docs, and Obsidian-style vaults
- A read-only exact coverage audit for source chunks, metadata/tags, and embedding identity
- Checksummed restore snapshots containing LanceDB, index state, embedding cache, tag rules, enrichment, and config
- Safe rolling retention for 30-day daily snapshots plus a combined 7-day/10-copy `incident-*` and `repair-*` set; unrelated manual snapshots are never pruned
- Post-closeout snapshot gates for absolute-path verification, freshness, isolated restore, LanceDB open, and row-count readback
- Explicit Discord raw privacy states and real-date summary validation that rejects synthetic inventory indexes
- Cron preflight that rejects legacy `payload.toolsAllow`, requires `--clear-tools`, and verifies GPT/Codex shell access with a temporary isolated canary
- Supply-chain-safe bootstrap: fixed `npm ci --ignore-scripts` by default, explicit lifecycle-script opt-in, and a non-executing post-run checker
- Dedicated Gemini key storage in macOS Keychain, with a hidden native prompt and no fallback to general OpenClaw provider credentials
- Resumable guided onboarding with source preview, cost/privacy gates, first index, source-cited search, cron declarations, restore verification, and a machine-readable readiness receipt

## Quality and safety defaults

- Bootstrap fails closed until `--approved-by` records who approved sending redacted chunks to Google Gemini.
- Gemini uses 768 dimensions by default. Choose `--embedding-profile high-quality` only when you accept a one-time 3072-dimensional rebuild.
- AI enrichment is disabled by default and no bundled command uploads private chunks. `enrich:prepare` creates a local redacted JSONL file; a human-approved model workflow produces output; `enrich:validate` rejects malformed rows and attempted core-field overrides.
- Copy `config/benchmark.example.json` to `config/benchmark.json`, replace the 20 examples with corpus-specific ground truth, and run `npm run benchmark -- --release-gate` before claiming a quality improvement.

Example bootstrap:

```bash
python3 openclaw-lancedb-knowledge/scripts/bootstrap_openclaw_lancedb.py \
  --target ~/.openclaw/workspace/knowledge-lancedb \
  --workspace ~/.openclaw/workspace \
  --approved-by "Client approved Google embeddings on YYYY-MM-DD"
```

On macOS, store the dedicated embedding key through the native hidden prompt. Never paste the key into chat or put it on a command line:

```bash
cd ~/.openclaw/workspace/knowledge-lancedb
python3 scripts/gemini_embedding_keychain.py store
python3 scripts/gemini_embedding_keychain.py check
python3 scripts/gemini_embedding_keychain.py canary
```

The Keychain item uses a fixed service/account identity. Indexing and search receive the secret only in child-process memory:

```bash
python3 scripts/gemini_embedding_keychain.py run -- index
python3 scripts/gemini_embedding_keychain.py run -- search "project status" --limit 5
python3 scripts/gemini_embedding_keychain.py run -- incremental
```

The wrapper intentionally does not read a general Google key from OpenClaw configuration. Missing or malformed dedicated credentials fail closed.

## Maintainer use of Codex

This project is maintained as part of the OpenClaw ecosystem. We plan to use Codex to review pull requests, improve LanceDB/OpenClaw compatibility, generate tests for indexing and retrieval behavior, and keep installation and source-map documentation current.

## Development CI policy

Before pushing, accumulate a reviewable change and run `bash scripts/check_push.sh`. Non-main branches run the same focused Branch Check on GitHub. Pull requests and `main` run the complete CI suite. When a branch already has an open pull request, the branch workflow exits after a read-only PR lookup so the same commit is not tested twice. Newer runs cancel older runs on the same branch or pull request; genuine failures remain visible and notified.

API-assisted maintenance should focus on reusable open-source workflows: issue triage, regression checks, documentation updates, and release notes. Codex should not be used to index or inspect private customer memories, transcripts, backups, or project documents.
