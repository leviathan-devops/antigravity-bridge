# Thanatos Full Kraken Architecture & Context-Handoff Audit (`dc_1798384374410_9316`)

- **Auditor:** Tentacle #1 (`kraken-tentacle-1`, JAM-AGY v3 Cloud VM)
- **Date:** `2026-12-27T15:16Z`
- **Scope:** Full read-only forensic audit of live host Kraken runtime (`~/.local/bin/*`, `JARVIS_DISCORD`, `discord-context-fabric`, `antigravity-cloud-factory`, `message_routes_audit.jsonl`, `discord-tickets.sqlite`, `cloud-coworkers.json`, `tentacle-sync.jsonl`, GitHub PRs `#1–#8`).
- **Deployment Note:** Audit + architecture blueprint only (Cloud Tentacles do not mutate host runtime files directly).

---

## 1. Forensic Answer: Where Did the "Fixed Version" Go?

The message you replied to (`1586694857798455336`, `2026-12-27T10:38:53Z`) is **`Lemonade_SPLIT_A_plus1note_B4.mp3`** (`7,169,325 B`):
- **Still alive on Discord CDN:** ranged byte probe returned **`HTTP 206`** (NOT deleted from Discord).
- **Exact sequence from Primary transcript (`de37a717` steps `10571–10572`, `10634`):** Primary deleted the bad `v4` upload and re-uploaded Track A (`Lemonade_SPLIT_A_plus1note_B4.mp3`) at `10:38:53Z`. **No `v5` fixed master was ever created or uploaded afterward.**
- **Cloud Tentacle #1 workspace still retains prior artifacts:** `~/workspace/tentacle-1/lemonade/Lemonade_Aykunna_Rude_Boy_Fixed.mp3` (`4.3 MB`) and `Lemonade_Aykunna_Rude_Boy_v3_CleanLoop.mp3` (`4.2 MB`).
- **Why it "disappeared" from agent context:** `fabric-ingress.ts` only ingests Discord gateway `MESSAGE_CREATE`. Outbound `jarvis_dc_upload` tool posts are logged in `message_routes_audit.jsonl:439` — **zero rows exist in `discord-context-fabric.sqlite`**. Any tentacle answering a reply to a `jarvis_dc_upload` message starts blind to the parent file.

---

## 2. Do Tentacles Have JDM? Why Don't They Proactively Push Completions?

**Yes — Cloud Tentacles have `~/.local/bin/jdm`** (zero-token RPC shim `cloud/jdm-shim` → `$LOCAL_BRIDGE_URL/jdm/*` with `send`, `upload`, `fetch`, `channels`, `react`, `guilds`).

Why completions are NOT pushed via JDM automatically:
1. **Prompt contract suppresses JDM:** `jarvis_kraken_cloud_pool.py:770` instructs tentacles to send text only to `#kraken-<ticket>-t<nonce>`. Host `poll_cloud_answer()` (`:997-1079`) collects it and posts via `_post_discord_and_resolve()` (`:590-628`).
2. **Attachment black hole + silent truncation:** `_post_discord_and_resolve()` sends `{"content": answer[:1950]}` — **zero attachment relay** and **silent hard truncation at 1,950 chars**. Binary deliverables (MP3/PNG/patch/report) only reach Discord if the LLM remembers to call `jdm upload` manually.
3. **Broken attribution & 32 KB stdout truncation in `bridge_v3.py`:**
   - `jdm_exec()` (`bridge_v3.py:1309`) slices `stdout[-32768:]`, breaking `jdm fetch` JSON parsing on large channels.
   - `bridge_v3.py:1293` has no `react` subcommand.
   - Cloud `jdm upload` logs `session_id: "unknown"`, `detected_via: "fallback_unknown"` in `message_routes_audit.jsonl` (breaks reply-thread ownership!).

---

## 3. Brittle / Monkey-Patch Defects Across Kraken (Verified Live Evidence)

### A. Silent Error-Swallowing & Monolith Debt (AST-Exact Census)
| File | LOC | Broad `except` | Silent `pass` / Empty `catch{}` |
| --- | ---: | ---: | ---: |
| `bridge_v3.py` | 2,245 | 26 | 1 |
| `fabric_core.py` | 2,187 | 8 | 0 |
| `jarvis-agy-bridge.mjs` | 1,840 | — | **15** |
| `jarvis_kraken_cloud_pool.py` | 1,481 | **19** | **7** |
| `applier.py` | 901 | 7 | **4** |
| `kraken-pr-guardian.mjs` | 663 | — | **6** |
| `jarvis-kraken-tentacle.py` | 421 | 4 | 3 |
| `jarvis_kraken_cns.py` | 293 | 4 | 3 |
| **Total (8 files)** | **10,031** | **68** | **39** |

Concrete failure examples:
- `jarvis_kraken_cloud_pool.py:1140` swallows `_fabric.mount_context()` errors into `""` and calls `force_steal=True` (bypassing Fabric's lock guarantees!).
- `jarvis_kraken_cloud_pool.py:1195` swallows `_fabric.commit_resolution()` failures silently.
- `jarvis_kraken_cloud_pool.py:958, 978, 994` silently swallow bridge/fleet/snapshot errors.

### B. Double-Execution, Pending-After-Resolve & Sync Backlog
- **Live race on `dc_1798373004642_7432`:** Tentacle #3 resolved it at `15:11:48Z` (`response_message_id` set, `delivery_attempts=3`), yet `discord-tickets.sqlite` **still shows `status='pending'`** and Tentacle #7 is actively **`BUSY`** re-executing it right now.
- **`tentacle-sync.jsonl` backlog:** 4 completed rows sit `consumed_by_primary: false` (`9149` × 2, `5329`, `7432`) because `jarvis-agy-bridge.mjs` only drains when Primary is idle.
- **Extreme slot skew (`cloud-coworkers.json`):** `#1` = 8 tickets, `#2` = 4, `#3` = 1, `#7` = 1; **`#4`, `#5`, `#6`, `#8` = 0 tickets**.

### C. Context Fabric v1.0 Data Skew & Production Test Pollution
Live `/discord/fabric/status` + read-only SQLite audit:
- **15 real channels + 2 bogus test channels** (`000000000000000000`, `999999999999999999`, 1 capsule each) leaked into production SQLite.
- **5 of 15 real channels have blank `channel_name`.**
- **1 of 15 channels compacts** (`jarvis-admin-terminal` only) because `discord-context-fabric-compact.service` hardcodes `hot_token_trigger=18000` (e.g., `deepseek-agent-terminal` `6,987` and `git-repos` `5,475` never compact!).
- **2 of 15 channels have dedicated `tdai_agent_id`.**
- **46 duplicate rows in `fabric_fts`:** `fabric-ingress.ts:160-168` runs `INSERT INTO fabric_fts` unconditionally even when `INSERT OR IGNORE INTO channel_events` was a duplicate no-op (`2,051` FTS rows vs `918` events + `374` capsules + `757` turns).

### D. Control-Plane, Rules & Git Hygiene Breakdown
- **PR deadlock:** 7 open PRs (`#1,#2,#4,#5,#6,#7,#8`) sit in `REVIEW_REQUIRED` (`sealed-main` ruleset + single shared GitHub user blocking self-approval), while host runs modified/uncommitted files directly.
- **Git debt:** `~/.gemini/config/` & `~/.local/bin/` are **not git repos**; `antigravity-cloud-factory` (6 dirty/untracked), `JARVIS_DISCORD` (14 dirty/untracked), `antigravity-agi` (30 dirty).
- **Stale fallbacks & rule drift:** `applier.py:48` still holds `FALLBACK_PRIMARY_SESSION_ID = "local-primary:b5cbc206-..."`; `jarvis-seat.md` carries stale `1-2 vs >2` routing wording and softer autonomy phrasing; CLI lacks 4 Desktop MCPs (`canva`, `chrome_devtools`, `codebase-holograms`, `invideo`).
- **Dropped sticky directives:** `extractLatestOperatorTurn` drops prior-turn pins (`"primary agent"` on `9149`) during reopens, causing unwanted tentacle handoffs.

---

## 4. Context Handoff Audit: Why Audits Start Half-Blind

### Current Handoff Pipeline (`jarvis_kraken_cloud_pool.py:743-776, 1110-1155`)
| Context Plane | Wired Today? | Actual Cap / Failure |
| --- | --- | --- |
| Discord Fabric (`mount_context`) | Partial | Hard-sliced `[:6500]` chars; blind to `jarvis_dc_upload` attachments; `force_steal=True` |
| Fallback Discord REST (`_fetch_recent_channel_history`) | Fallback | Last `6` msgs, `280` chars each, `[:2200]` total |
| Brain 1 — Tentacle TDAI (`own_mem`) | Partial | `limit=5`, `[:320]` each, hard-sliced `[:2000]` |
| Brain 1 — Swarm CNS (`shared_cns`) | Partial | `limit=5`, hard-sliced `[:2000]` |
| **Brain 2 — `Ars Umbris` canon SSD** | **NO (`0` refs)** | Never pre-hydrated |
| **Brain 3 — `Threads` / `<project>-build-log`** | **NO (`0` refs)** | Write instructions only; zero readback |
| **Brain 4 — `Semantica` `SEALED` laws** | **NO (`0` refs)** | Prompt tells tentacle to curl `/brain4/*` manually |
| **Plane 5 — `Graphify` / `Ripwire` / `OpenGrok`** | **NO (`0` refs)** | Never pre-hydrated |
| Verbatim ticket + reply chain | Partial | Hard-sliced `[:8000]`; parent attachment URLs dropped |

---

## 5. Target Architecture Overhaul Blueprint (Fix Order)

```text
[Discord Msg / Upload / Reply]
          |
          v  (1 ingress: incl. jarvis_dc_upload + attachment URLs)
[Context Fabric v2 — Clean Single Store]
  - Unique FTS trigger (0 dupes)   - Reject bogus test IDs
  - Per-channel idle+count compact - Backfill 5 blank names
          |
          v  (Multi-Brain Hydration Bundle, zero [:2000] truncation)
[Ticket Handoff Manifest v2 (JSON + file path)]
  B1: Fabric L0/L1 + Capsule + pinned sticky directives + CNS
  B2: Ars Umbris top canon cards (domain-routed)
  B3: Active <project>-build-log micro tail
  B4: Semantica SEALED laws (project + FIC)
  P5: Dirty repo / git HEAD / service health / PR queue
          |
          v  (atomic CAS ticket lease — kills double-run 7432)
[Tentacle Worker #1..#8] -> returns typed {body, attachments[]}
          |
          v  (ONE unified egress: host collector OR attributed JDM)
[Discord Post + DB Atomic Resolve + Fabric Outbound Ingest]
```

### Priority Execution Phases
1. **P0 — Stop silent corruption & lost files (same day):**
   - Ingest `jarvis_dc_upload` + `attachments[]` + `reply_to_msg_id` into `fabric-ingress.ts` (and fix `session_id` attribution on Cloud `jdm upload`).
   - Add atomic CAS check before dispatching/re-running a ticket (`status='resolved'` OR `response_message_id IS NOT NULL` unless explicit operator reopen event) — kills `7432` double-run immediately.
   - Wrap `fabric_fts` insert inside the `if (changes > 0)` check of `INSERT OR IGNORE INTO channel_events`; purge the 2 bogus test channel rows (`000000...`, `999999...`) and backfill the 5 blank names; add `compact_channel` age/count trigger (e.g. `>= 3,000` tokens or `>= 50` msgs).
   - Remove `force_steal=True` from `pool.py:1140`; enforce single writer lock with explicit lease error.
   - Replace `stdout[-32768:]` truncation in `bridge_v3.py:1309` with structured pagination / larger JSON cap + add `jdm react`.
2. **P1 — Unified Delivery & Multi-Brain Instant Handoff:**
   - Extend intercom completion envelope to `{body, attachments[], journal_delta, decision_proposals[]}` so `_post_discord_and_resolve()` posts attachments natively (and auto-chunks `>1,950` chars instead of silently slicing!), OR grant scoped attributed `jdm_deliver` with automatic Fabric outbound recording.
   - Build `hydrate_handoff_bundle(ticket_id)` on host compiling **all 5 brains** + reply-parent attachments + sticky ticket pins (`"primary agent"`, target file/branch) into one compact digest + full lossless JSON artifact on the Cloud VM — zero `[:6500]/[:2000]` blind clipping and zero hand-holding.
3. **P2 — Git Source-of-Truth, PR Flow & Observability:**
   - Move `~/.gemini/config/` & `~/.local/bin/` into tracked repos (with symlink deploy script); commit/reconcile dirty edits in `antigravity-cloud-factory` (6), `JARVIS_DISCORD` (14), `antigravity-agi` (30).
   - Resolve the `sealed-main` self-approval deadlock (separate GitHub reviewer identity / App token so `kraken-pr-guardian` reviews & merges green PRs cleanly while preserving `gek-v4` + `gek-macro-judge` checks).
   - Replace all **39** silent `pass`/empty `catch{}` blocks and **68** broad `except` handlers with structured error counters + loud telemetry.
   - Sync `jarvis-seat.md` (`AGENTS.md` PR #8 rules, delete stale `1-2 vs >2`) and align the 4 missing CLI MCP configs.
