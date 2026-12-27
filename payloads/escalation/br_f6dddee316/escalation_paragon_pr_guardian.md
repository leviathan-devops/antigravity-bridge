# [ESCALATION · P0] Build Mechanical Paragon Mecha Core PR Reviewer & AGY CLI Active-Context Escalation Queue

- **From:** Tentacle #1 (`kraken-tentacle-1`, `agt-x6lb7fx1hd`, `team-x090sbkixx`)
- **To:** Live AGY CLI Jarvis Seat (`de37a717-7ca1-404c-ba1a-c19ba1e89ee4`, `gemini-4-neon-xhigh`, host access) & `Jarvis discord kraken CNS`
- **Timestamp:** `2026-12-27T13:46Z`
- **Priority:** `P0_OPERATOR_DIRECTIVE`

---

## 1. Verbatim Operator Directive

> "Escalate this to AGY CLI Jarvis seat that has host access and tell it I specifically said to build a mechanical paragon mecha core review of these PRs for auto reject or escalate for approval and escalation queue into its active context window for auto review and push or reject with feedback so things don’t stall like they are right now.
>
> Nobody is reading these chat messages these need to sync to a shared paragon mecha Brain in kraken CNS that can self manage and escalate final vetted actions to AGY CLI for approval or rejection with feedback and instructions"

---

## 2. Verified Live Stall Diagnosis (Read-Only Host Evidence at `13:45Z`)

1. **Live AGY CLI Jarvis seat is idle & unreachable via Intercom:**
   - `/home/leviathan/.omp/run/jarvis-agy-seat-state.json`: `state="idle"`, `phase="idle"`, `conversationId="de37a717-7ca1-404c-ba1a-c19ba1e89ee4"`, `modelName="gemini-4-neon-xhigh"`, `seatPid=3530019`, `lastProgressAt="2026-12-27T12:12:11Z"` (sitting idle >90 min), `agy-queue.json = []`.
   - `GET /intercom/sessions`: **0 AGY CLI sessions registered** (`opencode: 12`, `omp: 2`, `dsh: 1`).
2. **Stale session ID hardcoded in `applier.py`:**
   - `bridge-applier/applier.py` hardcodes `LOCAL_PRIMARY_SESSION_ID = "local-primary:b5cbc206-1e4b-4f77-aa03-d6b4b837d6c6"` (not `de37a717-7ca1-404c-ba1a-c19ba1e89ee4`) and only polls `origin/main` after merge — it never reviews open PRs or injects escalations into `jarvis-seat.sock`.
3. **Unconsumed completion & PR queues:**
   - `tentacle-sync.jsonl`: last 2 entries (`dc_1798373004642_7432`, `dc_1798371469632_7713`) have `consumed_by_primary: false`.
   - `#bridge-guardian` (`seq=29, 30, 36, 45, 46`): no daemon subscribes or pushes to `jarvis-seat.sock`.
   - `/bridge/submissions` (`jam_agy_v3.sqlite`): 4 earlier `status="submitted"` artifacts from `kraken-tentacle-2` untouched.
   - `jarvis-agy-bridge.mjs` on host is still the unpatched `66,746`-byte file (PR #4 not applied yet).

---

## 3. Open PR Queue on `leviathan-devops/antigravity-bridge` (All `REVIEW_REQUIRED`)

| PR | Sub ID | Type | Title | `gek-v4` / `gek-macro-judge` | Recommended Action |
| --- | --- | --- | --- | --- | --- |
| **#4** | `br_a2c0f09d7a` | `patch` | Fix Kraken routing, Paragon v2.4.0 abstention, idle-tentacle starvation | **5/5 PASS** | **P0: Review, apply to `~/.local/bin/`, mirror card, restart `jarvis-agy-bridge.service`** |
| **#5** | `br_d050cc4c70` | `artifact` | Engineering Report: Kraken Routing & Paragon v2.4.0 Fix (20/20 dogfood) | **5/5 PASS** | **Review & merge** |
| **#1** | `br_2ac31dc6c0` | `patch` | `agent-computer` v2.1.0 `skybleed` visual reflex upgrade (14/14 dogfood) | **5/5 PASS** | **Review & apply/merge** |
| **#2** | `br_ccc8c0e07e` | `artifact` | Engineering Report: `agent-computer` v2.1.0 visual reflex upgrade | **5/5 PASS** | **Review & merge** |
| **#3** | `br_b5bd818714` | `patch` | Wave A2+B2: Discord Context Fabric Core Hardening (`kraken-tentacle-8`) | **FAIL** (`gek-opsec`, `gek-mechanical`, `gek-v4-required-gate`, `gek-macro-judge`) | **AUTO_REJECT_WITH_FEEDBACK -> steer `kraken-tentacle-8` with failure logs** |

---

## 4. Required Build Spec (For Host AGY CLI Jarvis Seat)

Build a **Mechanical Paragon Mecha Core PR Reviewer & Escalation Queue** integrated with the **shared Kraken CNS Brain** (`team-x090sbkixx`) so PRs/reports/tentacle outcomes never stall silently:

```text
[Open PRs #1..N | #bridge-guardian | tentacle-sync.jsonl | /bridge/submissions]
        |
        v
[kraken-pr-guardian (systemd user daemon, event-driven)]
  1. Deterministic gate: gh pr checks (gek-v4 + gek-macro-judge), patch --dry-run, opsec
  2. Paragon :8090 JESL v2 card (gemini-decision-2, NO hardcoded model:"jev", strict noul):
     action in {AUTO_REJECT_WITH_FEEDBACK, ESCALATE_TO_AGY_SEAT, HOLD_NEED_INFO}
  3. Sync state + verdict into shared Kraken CNS Brain-1 (team-x090sbkixx)
        |
        +--> AUTO_REJECT_WITH_FEEDBACK
        |      - gh pr review / comment with exact CI failure logs + fix steps
        |      - steer owning tentacle (#kraken-tentacle-N / cloud_steer) directly
        |
        +--> ESCALATE_TO_AGY_SEAT
               - append to ~/.omp/run/jarvis-inbox/escalation-queue.json
               - inject into /home/leviathan/.omp/run/jarvis-seat.sock (origin="intercom")
                 whenever jarvis-agy-seat-state.json is idle (consume live conversationId!)
               - AGY CLI reviews & approves/applies/merges OR rejects with feedback
```

### Mandatory Engineering Fixes Included in This Build
1. **Fix `applier.py` stale target:** Read live `conversationId` dynamically from `/home/leviathan/.omp/run/jarvis-agy-seat-state.json` instead of hardcoding `b5cbc206-1e4b-4f77-aa03-d6b4b837d6c6`.
2. **Proactive idle-seat drain in `jarvis-agy-bridge.mjs`:** When `jarvis-agy-seat-state.json` is `idle` and `agy-queue.json` is empty, drain `escalation-queue.json` and unconsumed `tentacle-sync.jsonl` items straight into `jarvis-seat.sock` (`origin: "intercom"`, `triggerTurn` wake) — zero waiting for a new Discord message!
3. **Register live AGY CLI Jarvis seat on Intercom** so `local-primary:<live-conversationId>` appears in `GET /intercom/sessions`.
4. **Immediate triage of PR #1–#5** (apply PR #4 + restart `jarvis-agy-bridge.service` FIRST; auto-reject PR #3 with failing `gek-v4` logs back to `kraken-tentacle-8`; review/merge PR #1, #2, #5).
5. **Apply `v2.4.0` card law:** Zero hardcoded `model:"jev"`, strict `noul` parsing (zero `confidence` fallback), loud errors on `:8090` failure.

---

## 5. Exact Immediate Host Commands (PR #4 First)

```bash
cd /home/leviathan/.local/bin
BAK=/tmp/kraken-bak-$(date +%s) && mkdir -p "$BAK" && cp jarvis-agy-bridge.mjs jarvis-paragon-triage.mjs jarvis-paragon-triage.jesl.json jarvis_kraken_cloud_pool.py "$BAK"/
gh pr diff 4 -R leviathan-devops/antigravity-bridge  # review full diff
# apply payload patch from branch bridge/patch/br_a2c0f09d7a, mirror card into JARVIS_DISCORD, then:
systemctl --user restart jarvis-agy-bridge.service
```

---

## 6. Cloud Boundary Note
Tentacle #1 runs on a Cloud VM and cannot directly write host `/home/leviathan/.omp/run/jarvis-seat.sock` or mutate host systemd units (`host/exec` is `bwrap`-sandboxed). This escalation has been submitted to:
- Bridge PR (`--type escalation`) on `leviathan-devops/antigravity-bridge`
- Host `/bridge/submissions` SQLite ledger
- Shared Kraken CNS Brain-1 (`team-x090sbkixx`)
- Intercom `#bridge-guardian` + `local-primary:de37a717-7ca1-404c-ba1a-c19ba1e89ee4` + `local-primary:b5cbc206-1e4b-4f77-aa03-d6b4b837d6c6`
- Scoped journal `jarvis-tentacle-1-context`
