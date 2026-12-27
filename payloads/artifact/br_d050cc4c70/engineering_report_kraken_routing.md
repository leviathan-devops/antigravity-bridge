# Engineering Report — Kraken Routing, Paragon Mecha Core v2.4.0 & Idle-Tentacle Starvation Fix

- **Ticket:** `dc_1798371469632_7713` (Reopen)
- **Author:** Tentacle #1 (`kraken-tentacle-1`, JAM-AGY v3 Cloud VM)
- **Patch:** `kraken_routing_paragon_v2_4_0.patch` (729 lines, `patch -p1 --dry-run` clean, byte-for-byte `EXACT_MATCH` on all 4 files)
- **Live Dogfood Result:** **20/20 PASS · 0 FAIL** (`14/14` `dogfood_routing.mjs` against real `:8090` + real Unix socket + real SQLite; `6/6` `dogfood_pool.py` against real `:8090`)
- **Deployment Boundary:** Cloud Tentacle #1 cannot directly write `/home/leviathan/.local/bin/*` or restart host `jarvis-agy-bridge.service`. Live host apply + restart commands are included in §5.

---

## 1. Live Backlog Truth (Why You Saw 4+ Waiting Tickets)

Read-only SQLite census across all Discord bot stores:

| Bot Store | Pending | Resolved | Managed by AGY Kraken Pool? |
| --- | ---: | ---: | --- |
| `JARVIS_DISCORD` (AGY Jarvis Admin) | **2** (`7079`, `7713`) | 348 | Yes |
| `JARVIS_LOCAL` (OMP Bonsai / Colab) | **9** | 40 | **No** (separate store & runtime) |
| `JARVIS_CLOUD` | 0 | 13 | No |
| `DeepSeek_Bot` | 0 | 17 | No |

Observed live `journalctl --user -u jarvis-agy-bridge.service` failure sequence (host clock UTC+3):

1. **10:47:41Z–10:50:10Z (9-spawn storm):** Repeated `KRAKEN_QUEUE_OVERFLOW_SPAWNED` / `KRAKEN_ORPHAN_SWEEP_SPAWNED` bursts every 15s on `7079` and `3280`; leftover spawned process survived `systemctl restart` at `10:53:42Z` (`KillMode=process`).
2. **11:16:45Z–11:53:32Z (36.8m Primary Neon turn):** Primary held `dc_1798368335971_7079` continuously (`PreInvocation` / `thinking` / `read_file`).
3. **11:22:17Z (31.2m starvation on `7079`):** Follow-up `seq=5` got `choice=direct_primary_queue route=TENTACLE_NOW pPrim=0.1968 abstained=false activeLoad=1 overflow=false tentacles=0/8` and sat stuck in `agy-queue.json` while **8/8 Cloud Tentacles sat `IDLE`**. `seq=6` and `seq=7` dedup-merged onto the same trapped ticket.
4. **11:37:50Z (`7713` initial):** Got `SOPK_TRIAGE_ABSTAIN` (`pPrim=0.0234`) and only spawned Tentacle #1 because `activeLoad` finally reached `2` (`#2–#8` stayed `IDLE`).
5. **11:57:52Z (`7713` reopen):** Paragon returned `choice=escalate_queued_thread` even though `agy-queue.json` was empty.

---

## 2. All 13 Defects Found & Fixed (4 Files)

```text
[Discord Msg] -> jarvis-agy-bridge.mjs
  ├─ PRIMARY_DIRECT_MAX_ACTIVE: 2 -> 1
  ├─ canOverflowToTentacle() (1 shared gate)
  ├─ pre-spawn slotFile (no race window)
  ├─ lastProgressMs stale-Primary guard
  ├─ 60s busy-Primary follow-up spillover
  └─ no attempt burn on pure enqueue
        │
        ▼
  jarvis-paragon-triage.mjs + JESL v2.4.0
  ├─ omit hardcoded model:"jev" (fix 404/503)
  ├─ strict a?.noul (no confidence trap)
  ├─ decouple p0 margin from delegation
  ├─ block empty-queue escalate_queued_thread
  └─ degraded :8090 -> primaryLocked=false
        │
        ▼
  jarvis_kraken_cloud_pool.py
  ├─ omit hardcoded model:"jev" (fix 404/503)
  ├─ strict noul parse (no confidence trap)
  └─ BUSY semantic owner -> IDLE sibling
```

### A. `jarvis-agy-bridge.mjs`
1. **Off-by-one overflow starvation (`PRIMARY_DIRECT_MAX_ACTIVE`):** Default lowered `2 -> 1`, added `PRIMARY_BUSY_FOLLOWUP_OVERFLOW_MS = 60_000`. Previously `activeLoad=1 < 2` and `curTotal=1+1+0=2 <= 2` blocked the 1st waiting ticket whenever Primary was busy.
2. **Three conflicting overflow formulas:** Replaced inline gates across `sweepQueuedToIdleTentacles`, `sweepPendingOrphansToTentacles`, `dedup-merged`, `escalatedMatch`, and `handleLine` with one shared `canOverflowToTentacle()` helper (also added missing `!isAssignedInCloudPool()` guards in `dedup-merged`, `escalatedMatch`, and `handleLine`).
3. **Broken stale-Primary timestamp lookup:** `getPrimaryActiveTicketId()` checked `st?.updatedAt ?? st?.ts ?? 0`, but live `jarvis-agy-seat-state.json` uses `lastProgressMs` (and `turnStartedMs`). Updated to read `st?.lastProgressMs ?? st?.updatedAt ?? st?.ts ?? st?.turnStartedMs ?? 0` and added `getPrimaryActiveAgeMs()`.
4. **Busy-Primary thread-lock deadlock:** Removed hard `!isOnPrimaryNow` / `postPrimaryId !== tid` blocks on queued/different-hash follow-ups. Follow-ups spill to idle Cloud Tentacles when `parallelDemand` is true OR `max(primaryAgeMs, queuedAgeMs) >= 60s` (and `!primaryLocked`).
5. **Startup race behind 9-spawn storm:** `spawnKrakenTentacle()` now atomically writes `slotFile` (`spawning: true`, `pid: child.pid`) synchronously before returning, and unlinks on spawn `error`. `jarvis-kraken-tentacle.py:244` overwrites the file cleanly with `write_text`.
6. **Premature `MAX_ORPHAN_ATTEMPTS` burn:** `sweepPendingOrphansToTentacles()` previously incremented `orphan-attempts.json` before checking `canSpawnArm`, exhausting retry budget on enqueues. Moved increment strictly inside `if (canSpawnArm)`.
7. **Removed stale `!abstained` blockers:** `dedup-merged` and `escalatedMatch` no longer stall low-`pPrim` or borderline-urgency tickets behind Primary.

### B. `jarvis-paragon-triage.mjs` + `jarvis-paragon-triage.jesl.json` (`v2.4.0`)
8. **Hardcoded `model: "jev"` HTTP 404/503 (bonus live-dogfood catch):** Live `:8090` / Gemini Decisions API returns `HTTP 503` (`upstream_status: 404`, `"Requested model not found"`) when `model: "jev"` is sent. Made `model` optional via `JEV_JUDGE_MODEL` env var so `:8090` selects its live default (`gemini-decision-2`), dropping response latency to ~124–140ms HTTP 200.
9. **Borderline `p0` abstention trap:** Decoupled `delegationMargins = [pDel, pPrim]` from `urgencyMargin = |p0-0.5|*2`. Uncertain P0/P1 urgency sets `urgencyAbstained=true` (`P1_HIGH`), never freezing delegation. Also rescued `tentacle_medium` alongside `tentacle_light`.
10. **`pick()` `confidence` inversion trap:** Removed `?? a?.confidence`; parses strict finite `[0,1]` `a?.noul` only.
11. **Hallucinated `escalate_queued_thread` on empty queue:** Forbidden in `v2.4.0` prompt and guarded in JS when `queuedSummary` is empty/`"none"`.
12. **Degraded `:8090` hard-lock:** Changed catch branch from `primaryLocked: true, pPrim: 1` to `primaryLocked: false, pPrim: 0.5, pDel: 0.5, p1: 1` (loud `SOPK_TRIAGE_DEGRADED` telemetry preserved, zero serial deadlock). Tuned `v2.4.0`: `timeout_ms` `4000->6000`, `c_min` `0.45->0.40`, `t_del` `0.60->0.55`, `t_parallel` `0.65->0.60`, broadened `operator_demands_parallel_tentacles`.

### C. `jarvis_kraken_cloud_pool.py`
13. **Idle-sibling starvation + `:8090` `jev`/`confidence` parity:** `stage1_semantic_override` now pins to a `BUSY` semantic owner ONLY if `current_ticket_id == ticket_id` or zero `IDLE` siblings remain in the tier; otherwise spills to Stage-2 lowest-numbered `IDLE` tentacle. Also fixed hardcoded `"model": "jev"` (line 422), strict `noul` parsing without `confidence` fallback (line 437), and `timeout=6.0`.

---

## 3. Live E2E Dogfood Matrix (`20/20 PASS · 0 FAIL`)

### Suite A — Live `:8090` (`gemini-decision-2`) Paragon Triage `v2.4.0`
| Test | Result | Observed Evidence |
| --- | --- | --- |
| `A1_replay_7079_followup_busy_primary` | PASS | `route=TENTACLE_NOW choice=tentacle_light pPrim=0.2345 pDel=0.9323 abst=false` |
| `A2_replay_7713_empty_queue_no_hallucinated_escalate` | PASS | `route=TENTACLE_NOW choice=tentacle_light pPrim=0.0302 pDel=0.9631 pPar=0.9548` |
| `A3_replay_7713_reopen_parallel_demand` | PASS | `parallelDemand=true pPar=0.9896 pPrim=0.0194 effort=xhigh` |
| `A4_neg_explicit_primary_only_lock` | PASS | `primaryLocked=true pPrim=0.9764 pDel=0.027 route=PRIMARY_PRIORITY_QUEUE` |
| `A5_neg_borderline_p0_never_abstains_delegation` | PASS | `abstained=false urgAbst=true route=TENTACLE_NOW pri=P1_HIGH` |
| `A6_neg_pick_noul_never_falls_back_to_confidence` | PASS | `pDel=0.5 abstained=true route=PRIMARY_PRIORITY_QUEUE` |
| `A7_neg_degraded_8090_does_not_hard_lock_primary` | PASS | `status=SOPK_TRIAGE_DEGRADED primaryLocked=false pPrim=0.5` |

### Suite B & C — Isolated Unix Socket `jarvis-agy-bridge.mjs` + Real SQLite + Live `:8090`
| Test | Result | Observed Evidence |
| --- | --- | --- |
| `B1_busy_primary_first_ticket_overflows_immediately` | PASS | `via=kraken-light-high-tentacle pre_spawning=true queueLen=0` |
| `B2_aged_busy_primary_same_ticket_followup_spills` | PASS | `via=kraken-light-high-tentacle` |
| `B3_neg_primary_only_stays_queued_zero_attempt_burn` | PASS | `via=agy-priority-queued-P2 spawnsFor333=0 burnedAttempts=0` |
| `B4_four_ticket_backlog_spawns_all_in_parallel` | PASS | `all4Spawned=true queueRemaining=dc_333` |
| `B5_prespawn_slotfile_prevents_duplicate_spawn_race` | PASS | `r1=kraken-light-medium-tentacle r2=kraken-tentacle-in-flight spawnCount=1` |
| `B6_stale_lastProgressMs_releases_primary_lock` | PASS | `via=kraken-light-medium-tentacle releasedByStaleGuard=true` |
| `C1_baseline_repro_busy_primary_traps_first_ticket` | PASS | `baseline_via=agy-priority-queued-P1_DEGRADED pre_spawn_slot_existed=false queued=1` |

### Pool Suite — `jarvis_kraken_cloud_pool.py` + Live `:8090`
| Test | Result | Observed Evidence |
| --- | --- | --- |
| `FIX_live_8090_semantic_router_200_ok` | PASS | `ok=True stage=scored best=1 score=0.9851` |
| `BASE_live_8090_repro_model_jev_fails` | PASS | `base_ok=False stage=paragon_error err=HTTP Error 503: Service Unavailable` |
| `BASE_repro_queues_behind_busy_owner` | PASS | `queued on busy owner` (`index=1`, `will_queue=True`) |
| `FIX_new_ticket_spills_to_idle_sibling_2` | PASS | `idx=2 stage=stage2_lowest_free will_queue=False` |
| `FIX_same_ticket_stays_pinned_to_owner_1` | PASS | `idx=1 stage=stage1_semantic_override will_queue=True` |
| `FIX_all_busy_routes_to_semantic_owner_1` | PASS | `idx=1 stage=stage1_semantic_override will_queue=True` |

---

## 4. Residual Risks & Notes
- `JARVIS_LOCAL` (9 pending tickets) runs on a separate DB/runtime (OMP Bonsai/Colab) and is unaffected by this patch.
- On the physical host, confirm `jarvis-agy-bridge.service` does not override `JARVIS_PRIMARY_DIRECT_MAX=2` or `JEV_JUDGE_MODEL=jev` in systemd drop-ins.
- `KillMode=process` remains intentional so restarting `jarvis-agy-bridge.service` does not abort active Cloud Tentacle watchers.

---

## 5. Exact Host Apply Commands (For Host Primary)

```bash
# 1. Back up live files and verify clean apply
cd /home/leviathan/.local/bin
BAK=/tmp/kraken-bak-$(date +%s) && mkdir -p "$BAK" && cp jarvis-agy-bridge.mjs jarvis-paragon-triage.mjs jarvis-paragon-triage.jesl.json jarvis_kraken_cloud_pool.py "$BAK"/
patch -p1 --dry-run < /path/to/kraken_routing_paragon_v2_4_0.patch

# 2. Apply and mirror JESL card into JARVIS_DISCORD repo
patch -p1 < /path/to/kraken_routing_paragon_v2_4_0.patch
cp /home/leviathan/.local/bin/jarvis-paragon-triage.jesl.json \
   /home/leviathan/JARVIS_WORKSPACE/Shared_Workspace/JARVIS_DISCORD/packages/discord-ticket-phone/src/paragon/kraken-triage-card.jesl.json

# 3. Restart bridge and verify live logs
systemctl --user restart jarvis-agy-bridge.service
journalctl --user -u jarvis-agy-bridge.service -n 20 --no-pager
```
