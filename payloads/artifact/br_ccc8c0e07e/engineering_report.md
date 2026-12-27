# Engineering Report: `agent-computer` v2.1.0 — `skybleed` Visual Reflex Upgrade

- **Ticket:** `dc_1798367720179_3280` (reopen)
- **Worker:** Tentacle #1 (`kraken-tentacle-1`, Cloud VM `devbox`)
- **Baseline:** Live host `~/.omp/agent/extensions/computer-use-v2` (12 files SHA-verified read-only via `/host/fs`, incl. `drive.sh` updated `2026-12-26T18:30:53Z` and `core/adapters/orca-browser.sh`)
- **Patch Artifact:** `agent-computer-skybleed-reflex.patch` (4 files: `core/actions.json`, `core/cli.sh`, `core/lib.sh`, new `core/reflex.py`; `0` lines changed in `mcp/server.mjs` or `index.ts`)
- **Live Dogfood Result:** **14 / 14 PASS · 0 FAIL** on real `Xvfb` + `tkinter` + `xdotool` + `import` + stdio MCP JSON-RPC + live `:8090` `gemini-decision-2` (`0` output tokens)
- **Regression Suites:** `test/mcp.sh` **23/23 PASS**, `test/state-cli.sh` **11/11 PASS**, `scoped/workspace-scoping.test.ts` **32/32 PASS**, `test/strings.sh` **0 new regressions** (fewer failures than VM baseline due to missing `weston`/`rules-disabled` on VM; `A1`, `A1b`, `A2`, `A8`, `A10`, `A11` all PASS)

---

## 1. What Was Built (Minimal, Single-Table Architecture)

All `skybleed` reflex primitives were ported behind `agent-computer`'s existing single-table contract (`core/actions.json` -> `core/cli.sh` -> `mcp/server.mjs` / `index.ts`), preserving `scoped/` session isolation, C3 (`c3_wrap`), X11 `:0/:1/:2` input fencing, CDP routing, `orca-browser` routing, and `nofocus.c`:

```text
[CLI / MCP / OMP (zero forwarder edits)]
   └─ core/actions.json (26 -> 29 actions)
       └─ core/cli.sh (c3_wrap + needs_id)
           └─ core/reflex.py (v2.1.0)
               ├─ Masked 8x8 BLAKE3 hash
               ├─ 16-entry loop ring (disk)
               ├─ edge8090 (:8090 ruler 20x15)
               ├─ liquid (d1.3) / sidecar (d1-2B)
               ├─ 2-image noul postcond check
               └─ JSONL audit journal
```

### 3 New Actions (version `2.0.0` -> `2.1.0`)
1. **`reflex_look`**: Captures via `drv_screenshot`, computes masked 8×8 BLAKE3 tile hash (ignoring `--ignore-rects`), and optionally answers batched System One visual questions (`noul`/`choice`; refuses `box`/`boxes` explicitly on `edge8090` rather than silently coercing).
2. **`reflex_run`**: Grounds up to **8 aimed referents / 32 steps** in **one** System One decision call, fails closed on ALL targets before emitting any input event, injects `click`/`double_click`/`type`/`key` atomically via `computer` CLI primitives, settles with caret/clock masking, enforces the **16-entry BLAKE3 loop-breaker ring**, optionally verifies `expect` postconditions (and exact typed text) with 2-image `noul`, and logs every transition to JSONL.
3. **`reflex_verify`**: Standalone 2-image `noul` postcondition verifier comparing a bare `.png` filename inside the instance dir against a live capture.

### Named Fail-Closed Refusal Tokens
- `REFLEX_TARGET_NOT_FOUND` (`found < found_min`, 0 stray clicks)
- `REFLEX_LOW_CONFIDENCE` (3-bin spatial mass `< conf_min`, 0 stray clicks)
- `REFLEX_NO_EFFECT` (unchanged masked pixels or `postcond_prob < postcond_min`)
- `REFLEX_LOOP_DETECTED` (repeated `(pre_hash, step_sig, cells/dist, post_hash)` in 16-entry ring)
- `REFLEX_BOX_UNSUPPORTED_ON_BACKEND` (prevents silent `box -> noul` coercion on `edge8090`)
- `REFLEX_DECIDER_UNAVAILABLE` (HTTP error / unreachable / bad JSON, 0 silent coordinate guessing)
- `REFLEX_MISSING_API_KEY` (`--decider liquid` without `LIQUID_API_KEY`)
- Existing `SESSION_FOREIGN` and `SCOPE_VIOLATION` enforced identically across all 3 actions.

---

## 2. Key Technical Findings & Bugs Caught Live

1. **Critical `:8090` schema discovery:** Live probing showed `gemini-decision-2` at `:8090/v1/systemone` supports multimodal PNG `noul`, 2-image `noul`, and `choice` (0 output tokens), **NOT native `box`** (passing `type: "box"` was silently coerced to `type: "noul"`).
   - **Solution:** Implemented a **single-call 20×15 orthogonal X/Y ruler `choice` + `noul` presence gate** with probability-weighted centroid (plus optional Stage-2 2× zoomed crop refinement) on `edge8090`, achieving `5/5` hits on the synthetic benchmark and exact live button/input hits on `Xvfb` with **0 Liquid API key needed** and **0 output tokens**. Native `liquid` (`d1.3`/`d1.3-ultra`) and local `sidecar` (`d1-2B`) `box` adapters are wired behind the same boundary.
2. **Pure-Python BLAKE3 optimization:** Official vectors verified (`""` = `af1349b9...`, `"abc"` = `6437b3ac...`). Uncached `800×600` pure-Python hashing took `2,593 ms`; per-tile byte memoization (plus native `blake3` module auto-use when installed) cut this to **`326.7 ms` (8× faster, bit-exact match)**.
3. **Dogfood Run 1 bug caught (`BOOL_FLAGS`):** `--reset-loop` and `--allow-no-effect` were missing from `core/lib.sh` `BOOL_FLAGS`, causing `BAD_ARGS` on `T4`, `T8`, `T9`. Fixed immediately.
4. **Dogfood Run 1/2 refinement (Stage-2 zoom & loop-ring jitter):**
   - Wide buttons/inputs split mode probability across adjacent `40px` ruler bands, causing redundant `zoom2x` calls and a false `REFLEX_LOW_CONFIDENCE` (`0.3849`) on the 360px-wide `Query Input` box.
   - **Fix:** Switched `edge8090` confidence to **3-bin neighborhood probability mass** around the mode (`Query Input` jumped to `0.8165`, `INCREMENT` `0.9719`), lowered `EDGE_ZOOM_BELOW` to `0.50`, and tightened `zoom2x` acceptance strictly to `zconf > conf`. Result: `T4` multi-target burst dropped to **1 single `:8090` call** (`events=['INC:1','SAVE']`).
   - Added Chebyshev distance matching (`<= grid_size`, `40px` on `edge8090` / `16px` native `box`) in the 16-entry loop ring so `1px` ruler boundary crossings (`640`/`400`) can never evade `REFLEX_LOOP_DETECTED`.
5. **Real GUI hover behavior surfaced in `T8`/`T9`:** Moving the pointer off a hovered `tkinter` widget changes pixels across the widget bbox; isolating initial pointer hover confirmed `DEAD` triggers `REFLEX_NO_EFFECT` on try 1 and `REFLEX_LOOP_DETECTED` on try 2, while `TOGGLE` triggers `REFLEX_LOOP_DETECTED` cleanly on cycle repeat (`c4`, `toggle=ALPHA`).

---

## 3. Live E2E Dogfood Matrix (`run_dogfood.py` — 14/14 PASS)

| Test | Scenario | Live Result |
|---|---|---|
| `T1` | MCP `tools/list` schema parity | **PASS** — `29` actions exposed (`mcp/server.mjs` untouched) |
| `T2` | Live `Xvfb` + `tkinter` `800×600` spawn | **PASS** — `id=10`, display `:3` |
| `T3` | BLAKE3 clock `--ignore-rects` + `noul` | **PASS** — `masked_same=True`, `inc=0.998`, `dragon=0.0032`, `out_tok=0` |
| `T4` | Single-call multi-target burst (`INCREMENT` + `SAVE`) | **PASS** — `count=1`, `saved=True`, **`calls=1`** |
| `T5` | Click + 2-image `noul` `expect` | **PASS** — `count=2`, `postcond_prob=0.9979` |
| `T6` | Ground + type `SKYBLEED` + exact text verify | **PASS** — `typed='SKYBLEED'`, `postcond=0.9970`, `field_matches=0.9965` |
| `T6b` | Small `52×40px` `CFG` button | **PASS** — `cfg_clicks=1` |
| `T6c` | Standalone `reflex_verify` (2-image `noul`) | **PASS** — `pixel_changed=True`, `prob=0.9942` |
| `T7` | Absent target negative control | **PASS** — `REFLEX_TARGET_NOT_FOUND`, `0` stray clicks |
| `T8` | Dead button (`0px` change) -> repeat | **PASS** — try1 `REFLEX_NO_EFFECT`, try2 `REFLEX_LOOP_DETECTED` |
| `T9` | Toggle oscillation (`ALPHA <-> BETA`) | **PASS** — `c4` halted with `REFLEX_LOOP_DETECTED` |
| `T10` | 6 fail-closed & isolation controls | **PASS** — `box`, `down`, `liq`, `foreign`, `png`, `jnl` all refused with exact tokens |
| `T11` | Out-of-band JSONL audit journal | **PASS** — `70` entries, 9 event types persisted |
| `T12` | Clean teardown | **PASS** — `shell_down --all`, `0` zombie processes |

Pixels inspected natively via `view_file` (`dogfood_before.png` -> `dogfood_after.png`): `COUNT: 0` -> `COUNT: 2`, red `STATUS: UNSAVED` -> green `STATUS: SAVED`, empty `Query Input` -> `SKYBLEED`, `CFG=0` -> `CFG=1`.

---

## 4. Honest Gaps & Deployment Steps

- **Not tested live on VM (external boundaries):**
  - `weston-x11` / Wayland (`weston` not installed on Cloud VM; tested live on `Xvfb`).
  - `liquid` (`d1.3`/`d1.3-ultra`) and local CUDA `d1-2B` sidecar live HTTP calls (`LIQUID_API_KEY` unset and no GPU on Cloud VM; both fail closed and are code-wired behind `DeciderClient`).
  - Embedded PsychoScript VM (`vendor/psychoscript` was **not** vendored — host already maintains `psychoscript-runtime` separately, keeping `agent-computer` lean).
  - Full `skybleed` autonomous goal-sprint loop (`desktop_do`) — deferred cleanly so outer LLM stays the planner while `agent-computer` owns fast deterministic bursts.
  - Note on model dispatch: operator requested *helium xhigh*; Cloud Tentacle #1 executed the upgrade and dogfood cleanly on the dispatched Cloud worker session.
- **How to apply on host (manual/approved merge):**
  ```bash
  cd ~/.omp/agent/extensions/computer-use-v2
  patch -p1 < agent-computer-skybleed-reflex.patch
  chmod +x core/reflex.py
  bash test/mcp.sh && bash test/state-cli.sh && bun test scoped/workspace-scoping.test.ts
  ```
  *(Re-generate `MANIFEST.sha256` after applying; zero new packages required if Pillow is installed.)*
