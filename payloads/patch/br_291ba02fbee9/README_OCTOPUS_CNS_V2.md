# Octopus-Biology Kraken Cloud Pool v2.0 (`dc_1798384374410_9316`)

Authored & E2E-verified by **Tentacle #2 (`kraken-tentacle-2`)** on dedicated Cloud VM hardware.

## Architecture Mapping (Real Octopus Neurobiology)
```text
[Central Brain · Primary Neon]
  policy · sealed PRs · host edits
           |
           v
[Brachial Nerve Ring]
  kraken_octopus_core.py
  + Paragon :8090 (gemini-decision-2)
  + jarvis_kraken_cns.py (Brain-1)
  - Atomic SQLite CAS ticket leases
  - Git repo lock + branch planner
  - Fair least-used idle selector
  - 5-Brain Handoff Manifest v2
  - Loud TelemetryLog JSONL + stderr
           |
   +-------+-------+
   v               v
[6 Light Arms]  [2 Medium Arms]
 #1..#6 async    #7..#8 async
   |               |
   +-> {body, attachments[],
        journal_delta,
        decision_proposals[]}
       -> auto-chunk <=1900c
       -> RFC 7578 multipart upload
```

## Root Causes Eliminated from Live Host v1
1. **Double-run race (`dc_1798373004642_7432`):** Added SQLite `BEGIN IMMEDIATE` CAS lease table (`kraken_ticket_leases`) checking `status='resolved'` and `response_message_id` prior to dispatch.
2. **Concurrent fan-out starvation:** Added `run-batch` / `drain-queues` via `ThreadPoolExecutor` AND re-checked repo locks + idle arm re-selection *inside* `_pool_lock()` so 4+ simultaneous tickets fan out across distinct idle arms immediately.
3. **Arm skew (`#1=8, #4/#5/#6/#8=0`):** Replaced lowest-index Stage-2 selection with `select_fair_idle_slot` `(tickets_handled, last_used_at, index)`.
4. **Git collisions:** Added deterministic `detect_repo_key` + `plan_git_branch` (`tentacle/<arm>/<ticket_suffix>`, never `main`) + Stage-0b repo-lock serialization.
5. **Force overrides:** Removed `force_steal=True` (v1 line 1127) and `force=True` (v1 line 1203); fails closed loudly on `LEASE_HELD_BY_OTHER_AGENT`.
6. **Dropped attachments & `[:1950]` truncation:** Replaced with `parse_delivery_envelope` + fence-preserving `chunk_discord_message(limit=1900)` + `validate_attachment_paths` (blocks `.discord-token`, `.env`, `.pem`, `.key`, outside-root symlinks) + stdlib RFC 7578 `encode_multipart_discord`.
7. **Lossy `[:6500]/[:2000]` handoffs:** Added parallel `build_5brain_handoff_bundle` (B1 Fabric + TDAI + CNS, B2 Ars Umbris, B3 Threads, B4 Semantica, P5 Git/Graphify) with `extract_sticky_pins`, full JSON manifest on disk, and proportional inline budget (`16K..180K` chars). Graphify HTTP 404 `PROJECT_NOT_FOUND` returns explicit `P5_PROJECT_NOT_INDEXED` (zero log spam).
8. **Silent swallows (19 broad / 7 pass in `pool.py`, 4/3 in `cns.py`):** Zero bare `except:` / `except: pass` across all 3 modules (`TelemetryLog` JSONL + stderr).
9. **Corrupt JSONL / secret leaks in `cns.py`:** Per-line resilient JSONL tail parsing + defense-in-depth `redact_secrets` (10 patterns: OpenAI/Anthropic, GitHub, AWS `AKIA*`, Google `AIza*`, Slack `xox*`, Bearer/JWT, Discord bot token, PEM headers/blocks, `API_KEY=`/`TOKEN=`/`SECRET=`).
10. **Orphaned queues after crash:** `_reclaim_stale_unlocked` + crash-safe arm drain loop + `drain-queues` recover stranded tickets on dead collector PIDs.
11. **Timestamp-polluted Paragon routing:** Structured `ownership_record` (`repos`, `branches`, `channels`, `tickets`, `summaries`) fed to `:8090` `gemini-decision-2`.

## Verified Live E2E Suite (`12/12 PASSED`)
Run: `python3 test_kraken_octopus_overhaul.py` (receipt: `e2e_verdict.json`).
- `T1_AST_ZERO_SWALLOWS_AND_FORCE`: `silent=[] force=[]` (also verified on `jarvis_kraken_cns.py`)
- `T2_CAS_RACE_AND_RESOLVED_GUARD`: 8-thread race `winners=1 losers=7 reclaim=CAS_ALREADY_RESOLVED`
- `T3_FAIR_LOAD_BALANCE_ALL_8_ARMS`: `light=[1,2,3,4,5,6] med=[7,8]`
- `T4_TRUE_ASYNC_PARALLEL_FANOUT`: 4 × 1.0s + live bridge handoff in `2.52s` across `arms=[1,2,3,4]`
- `T5_GIT_COLLISION_GUARD_AND_BRANCH_PLAN`: `stage0_repo_lock_serialize idx=3 branch=tentacle/3/dc_git_b`
- `T6_CRASH_SAFE_QUEUE_RECOVERY`: dead PID recovered, `drained=1 status=resolved`
- `T7_MULTIPART_CHUNK_AND_UPLOAD_GUARD`: `chunks=3 mp=True tok_blocked=True fences_balanced=True`
- `T8_SECRET_SCRUBBER_10_OF_10`: `leaked=[] tested=10` (runtime-assembled synthetics)
- `T9_5BRAIN_HANDOFF_V2_LIVE`: `digest_len=10238 b3=True b4=True sticky_repos=['antigravity-cloud-factory']`
- `T10_LIVE_PARAGON_8090_ROUTING`: live `:8090` `gemini-decision-2` `idx=3 score=0.9896` vs `#5=0.0049`
- `T11_FABRIC_NO_FORCE_STEAL_FAIL_CLOSED`: `ok=False err=FABRIC_LEASE_HELD_BY_OTHER_AGENT`
- `T12_CLI_DROP_IN_SMOKE`: `status=0 health=0 git-plan=0`

## Host Install & Verification
1. Back up `/home/leviathan/.local/bin/{jarvis_kraken_cloud_pool.py,jarvis_kraken_cns.py}`.
2. Copy `kraken_octopus_core.py`, `jarvis_kraken_cloud_pool.py`, `jarvis_kraken_cns.py` into `/home/leviathan/.local/bin/` (or apply `jarvis_kraken_cloud_pool_v2.patch` + `jarvis_kraken_cns_v2.patch` — byte-exact round-trip verified!).
3. Verify: `python3 /home/leviathan/.local/bin/jarvis_kraken_cloud_pool.py status` and `health`.
4. Note separate pending host PRs/items: merge `tentacle/2/persistent` in `antigravity-cloud-factory` (fixes live `/brains/recall` `POST /v3/recall` 404 + `jdm` front-truncation), PR #7 Fabric hardening, and `fabric-ingress.ts` outbound upload ingestion.
