#!/usr/bin/env node
import fs from "node:fs/promises";
import path from "node:path";

const root = path.resolve(new URL("..", import.meta.url).pathname);
const checks = [];

function record(name, ok, detail = "") {
  checks.push({ name, ok, detail });
}

async function exists(rel) {
  try {
    await fs.access(path.join(root, rel));
    return true;
  } catch {
    return false;
  }
}

async function readJson(rel) {
  return JSON.parse(await fs.readFile(path.join(root, rel), "utf8"));
}

record("required files exist", await exists("src/cli.js") && await exists("src/security.js") && await exists("src/metadata.js") && await exists("src/enrichment.js") && await exists("config/source-map.example.json"));

const pkg = await readJson("package.json");
record("package exposes post-run check", pkg.scripts?.["postrun:check"] === "node scripts/post_run_check.mjs");
record("core scripts present", ["scan", "index", "search", "status", "test", "incremental", "sync-state", "compact-cache", "enrich:prepare", "enrich:validate", "benchmark", "profile", "audit", "snapshot:backup"].every((key) => pkg.scripts?.[key]));

const sourceMap = await readJson("config/source-map.example.json");
record("source map has sources", Array.isArray(sourceMap.sources) && sourceMap.sources.length > 0);
record("Gemini edition provider is pinned", sourceMap.embedding?.provider === "google-gemini" && sourceMap.embedding?.model === "gemini-embedding-001" && sourceMap.embedding?.dimensions === 768);
record("Gemini approval placeholders are explicit", sourceMap.embedding?.privacyApprovedAt === null && sourceMap.embedding?.privacyApprovedBy === null);
record("source map excludes common secret paths", JSON.stringify(sourceMap).includes("secret") && JSON.stringify(sourceMap).includes(".env"));
record("AI enrichment is opt-in", sourceMap.enrichment?.enabled === false);
record("Discord raw is opt-in", !sourceMap.sources.some((source) => source.sourceType === "discord_raw"));
record("Discord raw privacy gate is explicit", sourceMap.privacy?.discordRawApproval === "NOT_CONFIRMED" && sourceMap.privacy?.exactMessageIdValidation === "SKIPPED_PRIVACY_GATE");
record("synthetic summary indexes are excluded", JSON.stringify(sourceMap).includes("_inventory-index"));
record("snapshot tool exists", await exists("scripts/snapshot_knowledge_assets.py"));
record("cron tooling audit exists", await exists("scripts/audit_cron_tooling.py"));
record("dedicated Gemini Keychain wrapper exists", await exists("scripts/gemini_embedding_keychain.py"));
const shadowCommand = ["shadow", "index"].join(":");
const legacyEmbedder = ["src/embed", "local.js"].join("-");
const localModelEmbedder = ["src/embed", "qwen.js"].join("-");
const shadowEntry = ["src/shadow", "index.js"].join("-");
record("local and shadow product commands are absent", !pkg.scripts?.[shadowCommand] && !await exists(legacyEmbedder) && !await exists(localModelEmbedder) && !await exists(shadowEntry));

const benchmark = await readJson("config/benchmark.example.json");
record("release benchmark scaffold has at least 20 cases", Array.isArray(benchmark.cases) && benchmark.cases.length >= 20);
record("enrichment contract exists", await exists("config/enrichment-contract.md"));

const wrapper = await fs.readFile(path.join(root, "scripts/knowledge_index_incremental.sh"), "utf8");
record("incremental wrapper uses lock", wrapper.includes("index.lock") && wrapper.includes("mkdir \"$LOCK_DIR\""));
record("incremental wrapper rotates reports", wrapper.includes("rotate_reports"));
const managedHelper = await fs.readFile(path.join(root, "scripts/managed_backup_closeout.py"), "utf8");
record("incremental wrapper uses dedicated Keychain", wrapper.includes("managed_backup_closeout.py run-index") && managedHelper.includes('"scripts/gemini_embedding_keychain.py", "run", "--", "incremental"'));
const searchWrapper = await fs.readFile(path.join(root, "scripts/knowledge_search.sh"), "utf8");
record("search wrapper uses dedicated Keychain", searchWrapper.includes("gemini_embedding_keychain.py run -- search"));

const testDir = path.join(root, "test");
const testFiles = (await fs.readdir(testDir)).filter((name) => name.endsWith(".test.js"));
record("test suite is present", pkg.scripts?.test === "node --test" && testFiles.length >= 8, `${testFiles.length} test files`);
record("post-run check does not execute commands", true, "run npm test explicitly before this check");

const failed = checks.filter((check) => !check.ok);
for (const check of checks) {
  console.log(`${check.ok ? "PASS" : "FAIL"} ${check.name}${check.detail ? ` - ${check.detail}` : ""}`);
}

if (failed.length) {
  console.error(`post-run check failed: ${failed.length} issue(s)`);
  process.exit(1);
}

console.log("post-run check passed");
