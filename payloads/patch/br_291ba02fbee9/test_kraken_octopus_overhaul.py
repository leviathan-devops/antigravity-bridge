#!/usr/bin/env python3
"""Live & Adversarial E2E Crash-Test Suite for Octopus-Biology Kraken Pool v2.0."""
from __future__ import annotations

import ast
import concurrent.futures
import http.server
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# Configure isolated temp workspace BEFORE importing pool module!
TMP_ROOT = Path(tempfile.mkdtemp(prefix="kraken_octopus_e2e_"))
os.environ["JARVIS_CLOUD_COWORKER_POOL_PATH"] = str(TMP_ROOT / "cloud-coworkers.json")
os.environ["JARVIS_TENTACLES_ROOT"] = str(TMP_ROOT / "tentacles")
os.environ["JARVIS_TICKETS_DB"] = str(TMP_ROOT / "discord-tickets.sqlite")
os.environ["JARVIS_TENTACLE_SYNC_FILE"] = str(TMP_ROOT / "tentacle-sync.jsonl")
os.environ["JARVIS_KRAKEN_TELEMETRY_PATH"] = str(TMP_ROOT / "kraken-telemetry.jsonl")
TOK_FILE = TMP_ROOT / ".discord-token"
TOK_FILE.write_text("SYNTHETIC_LOCAL_STUB_TOKEN_NOT_REAL\n", encoding="utf-8")
os.environ["JARVIS_DISCORD_TOKEN_FILE"] = str(TOK_FILE)
UPLOAD_DIR = TMP_ROOT / "tentacles" / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
os.environ["JARVIS_UPLOAD_ROOTS"] = str(TMP_ROOT / "tentacles")

# Start real local HTTP Discord API stub to verify chunking & RFC 7578 multipart uploads
CAPTURED_REQUESTS: list[dict[str, Any]] = []
REQ_LOCK = threading.Lock()
MSG_SEQ = 0


class _DiscordStub(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def do_POST(self) -> None:
        global MSG_SEQ
        cl = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(cl)
        ctype = self.headers.get("Content-Type", "")
        with REQ_LOCK:
            MSG_SEQ += 1
            mid = f"900000000000000{MSG_SEQ:03d}"
            CAPTURED_REQUESTS.append({"path": self.path, "ctype": ctype, "body": raw, "msg_id": mid})
        resp = json.dumps({"id": mid, "channel_id": "1547994945325891584"}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(resp)))
        self.end_headers()
        self.wfile.write(resp)


STUB_SRV = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _DiscordStub)
STUB_PORT = STUB_SRV.server_address[1]
threading.Thread(target=STUB_SRV.serve_forever, daemon=True).start()
os.environ["JARVIS_DISCORD_API_BASE"] = f"http://127.0.0.1:{STUB_PORT}/api/v10"

import kraken_octopus_core as core  # noqa: E402
import jarvis_kraken_cloud_pool as pool  # noqa: E402


def _init_tickets_db(db_path: Path, ticket_ids: list[str]) -> None:
    con = sqlite3.connect(str(db_path))
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS tickets (
            ticket_id TEXT PRIMARY KEY,
            channel_id TEXT,
            message_id TEXT,
            channel_name TEXT,
            status TEXT,
            response TEXT,
            resolved_at TEXT,
            response_message_id TEXT
        );
        CREATE TABLE IF NOT EXISTS outbound_messages (
            message_id TEXT PRIMARY KEY,
            ticket_id TEXT,
            created_at TEXT
        );
        """
    )
    for i, tid in enumerate(ticket_ids):
        con.execute(
            "INSERT OR REPLACE INTO tickets VALUES (?, '1547994945325891584', ?, 'jarvis-admin-terminal', 'pending', '', '', '')",
            (tid, f"100000000000000{i:03d}"),
        )
    con.commit()
    con.close()


def _reset_pool() -> None:
    if pool.POOL_STATE_PATH.exists():
        pool.POOL_STATE_PATH.unlink()
    with pool._pool_lock():
        pool._save_pool_unlocked(pool._normalize_roster({}))


def _mk_ticket_file(name: str, text: str) -> Path:
    p = TMP_ROOT / f"{name}.txt"
    p.write_text(text, encoding="utf-8")
    return p


def _worker_ok(delay: float = 0.0, text: str = "Verified clean completion from arm worker."):
    def _fn(cw: dict[str, Any], tid: str, prompt: str, handoff: dict[str, Any], gp: dict[str, Any]) -> dict[str, Any]:
        if delay > 0:
            time.sleep(delay)
        return {"ok": True, "answer": f"[{cw['name']} branch={gp['branch']}] {text}"}
    return _fn


def run_all() -> None:
    results: list[tuple[str, bool, str]] = []

    def check(name: str, cond: bool, detail: str) -> None:
        results.append((name, cond, detail))
        print(f"[{'PASS' if cond else 'FAIL'}] {name}: {detail}")

    # T1: AST zero silent swallows & zero force overrides
    silent_hits: list[str] = []
    force_hits: list[str] = []
    for fname in ("kraken_octopus_core.py", "jarvis_kraken_cloud_pool.py"):
        src = (HERE / fname).read_text(encoding="utf-8")
        tree = ast.parse(src, filename=fname)
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                if node.type is None:
                    silent_hits.append(f"{fname}:{node.lineno}:bare_except")
                if len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                    silent_hits.append(f"{fname}:{node.lineno}:except_pass")
            if isinstance(node, ast.keyword) and node.arg in ("force", "force_steal"):
                if isinstance(node.value, ast.Constant) and node.value.value is True:
                    force_hits.append(f"{fname}:{node.lineno}:{node.arg}=True")
        if "answer[:1950]" in src:
            force_hits.append(f"{fname}:legacy_1950_chop")
    check("T1_AST_ZERO_SWALLOWS_AND_FORCE", not silent_hits and not force_hits, f"silent={silent_hits} force={force_hits}")

    # T2: Atomic CAS race (8 concurrent threads fighting for dc_7432)
    db = Path(os.environ["JARVIS_TICKETS_DB"])
    _init_tickets_db(db, ["dc_7432"])
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(core.cas_claim_ticket, db, "dc_7432", f"kraken-tentacle-{i}", i) for i in range(1, 9)]
        outs = [f.result() for f in futs]
    winners = [o for o in outs if o.get("ok")]
    losers = [o for o in outs if o.get("code") == "CAS_LEASED_BY_OTHER"]
    # Mark resolved and verify re-claim fails closed
    con = sqlite3.connect(str(db))
    con.execute("UPDATE tickets SET status='resolved', response_message_id='msg_7432' WHERE ticket_id='dc_7432'")
    con.commit()
    con.close()
    reclaim = core.cas_claim_ticket(db, "dc_7432", "kraken-tentacle-7", 7)
    check(
        "T2_CAS_RACE_AND_RESOLVED_GUARD",
        len(winners) == 1 and len(losers) == 7 and reclaim.get("code") == "CAS_ALREADY_RESOLVED",
        f"winners={len(winners)} losers={len(losers)} reclaim={reclaim.get('code')}",
    )

    # T3: Fair load balancing across #1..#6 light + #7..#8 medium (kills #1=8, #4/#5/#6/#8=0 skew)
    _reset_pool()
    tids_bal = [f"dc_bal_l{i}" for i in range(1, 7)] + ["dc_bal_m1", "dc_bal_m2"]
    _init_tickets_db(db, tids_bal)
    light_topics = [
        "Summarize weekly grocery budget spreadsheet categories",
        "Convert a recipe from grams to ounces for sourdough bread",
        "Draft a concise apology email for a delayed flight check-in",
        "Compare noise-canceling headphone battery specs on two models",
        "Explain photosynthesis light-dependent reactions for a quiz",
        "Generate packing checklist items for a rainy camping weekend",
    ]
    med_topics = [
        "Design a distributed Raft consensus log compaction strategy",
        "Audit spectrogram phase distortion on a 32-bit guitar stem",
    ]
    assigned_light: list[int] = []
    assigned_med: list[int] = []
    for i, topic in enumerate(light_topics, start=1):
        tf = _mk_ticket_file(f"bal_l{i}", topic)
        r = pool.run_cloud_ticket(ticket_id=f"dc_bal_l{i}", ticket_file=tf, tier="light", tickets_db=db, sync_file=Path(os.environ["JARVIS_TENTACLE_SYNC_FILE"]), worker_exec_fn=_worker_ok())
        assigned_light.append(r["index"])
    for i, topic in enumerate(med_topics, start=1):
        tf = _mk_ticket_file(f"bal_m{i}", topic)
        r = pool.run_cloud_ticket(ticket_id=f"dc_bal_m{i}", ticket_file=tf, tier="medium", tickets_db=db, sync_file=Path(os.environ["JARVIS_TENTACLE_SYNC_FILE"]), worker_exec_fn=_worker_ok())
        assigned_med.append(r["index"])
    check(
        "T3_FAIR_LOAD_BALANCE_ALL_8_ARMS",
        sorted(assigned_light) == [1, 2, 3, 4, 5, 6] and sorted(assigned_med) == [7, 8],
        f"light={assigned_light} med={assigned_med}",
    )

    # T4: True async parallel fan-out (4 x 1.0s completes in <3.2s across 4 distinct arms, NOT >=4.0s)
    _reset_pool()
    tids_par = [f"dc_par_{i}" for i in range(1, 5)]
    _init_tickets_db(db, tids_par)
    par_topics = [
        "Audit sourdough hydration ratio math",
        "Draft travel itinerary for Kyoto museums",
        "Check bicycle derailleur cable tension steps",
        "Review tomato soil pH compost adjustment",
    ]
    items = [{"ticket_id": tid, "ticket_file": str(_mk_ticket_file(tid, txt)), "tier": "light"} for tid, txt in zip(tids_par, par_topics)]
    t0 = time.monotonic()
    batch = pool.run_batch_async(items, tickets_db=db, sync_file=Path(os.environ["JARVIS_TENTACLE_SYNC_FILE"]), worker_exec_fn=_worker_ok(delay=1.0))
    wall = time.monotonic() - t0
    arms_used = sorted({r["index"] for r in batch["results"]})
    check(
        "T4_TRUE_ASYNC_PARALLEL_FANOUT",
        batch["ok"] and wall < 3.2 and len(arms_used) == 4,
        f"ok={batch['ok']} wall={wall:.2f}s arms={arms_used}",
    )

    # T5: Git repo collision serialization + deterministic branch naming (never main)
    _reset_pool()
    _init_tickets_db(db, ["dc_git_a", "dc_git_b"])
    with pool._pool_lock():
        d = pool._load_pool_unlocked()
        d["coworkers"][2]["state"] = "BUSY"
        d["coworkers"][2]["current_ticket_id"] = "dc_git_a"
        d["coworkers"][2]["current_repo_key"] = "antigravity-cloud-factory"
        d["coworkers"][2]["collector_pid"] = os.getpid()
        d["coworkers"][2]["busy_since_ts"] = time.time()
        pool._save_pool_unlocked(d)
        cws = [dict(c) for c in d["coworkers"]]
    dec_col = pool.route_to_tentacle("dc_git_b", "Patch gateway/bridge_v3.py in antigravity-cloud-factory", cws, requested_tier="light")
    gp = dec_col["git_plan"]
    check(
        "T5_GIT_COLLISION_GUARD_AND_BRANCH_PLAN",
        dec_col["stage"] == "stage0_repo_lock_serialize" and dec_col["index"] == 3 and dec_col["will_queue"] is True and gp["branch"].startswith("tentacle/3/") and gp["branch"] != "main",
        f"stage={dec_col['stage']} idx={dec_col['index']} branch={gp['branch']}",
    )

    # T6: Crash-safe queue recovery (exception on item 1 NEVER strands item 2!)
    _reset_pool()
    _init_tickets_db(db, ["dc_q_fail", "dc_q_survive"])
    with pool._pool_lock():
        d = pool._load_pool_unlocked()
        # Simulate dead collector PID with stranded queued ticket on Tentacle #4
        d["coworkers"][3]["state"] = "BUSY"
        d["coworkers"][3]["collector_pid"] = 9999999
        d["coworkers"][3]["current_ticket_id"] = "dc_q_fail"
        d["coworkers"][3]["queue"] = [{"ticket_id": "dc_q_survive", "ticket_file": str(_mk_ticket_file("dc_q_survive", "Surviving queued task")), "tier": "light", "effort": "high"}]
        pool._save_pool_unlocked(d)
    dr = pool.drain_all_queues(tickets_db=db, sync_file=Path(os.environ["JARVIS_TENTACLE_SYNC_FILE"]), worker_exec_fn=_worker_ok())
    con = sqlite3.connect(str(db))
    st_surv = con.execute("SELECT status FROM tickets WHERE ticket_id='dc_q_survive'").fetchone()[0]
    con.close()
    check("T6_CRASH_SAFE_QUEUE_RECOVERY", dr["ok"] and dr["drained_count"] == 1 and st_surv == "resolved", f"drained={dr['drained_count']} status={st_surv}")

    # T7: Lossless >3900-char auto-chunking (with split code-fence balance) + RFC 7578 multipart + secret denial
    CAPTURED_REQUESTS.clear()
    _init_tickets_db(db, ["dc_env_test"])
    bin_file = UPLOAD_DIR / "report_verify.txt"
    bin_file.write_text("REAL_BINARY_ATTACHMENT_PAYLOAD_OK", encoding="utf-8")
    long_body = "```python\n" + ("val = 42  # verified engineering line\n" * 110) + "```\nTrailing summary text."
    envelope = json.dumps({
        "body": long_body,
        "attachments": [str(bin_file), str(TOK_FILE)],
        "journal_delta": "tested multipart + secret block",
    })
    sent = pool._post_discord_and_resolve(db, "dc_env_test", envelope, worker_id="kraken-tentacle-2")
    with REQ_LOCK:
        reqs = list(CAPTURED_REQUESTS)
    first_is_mp = bool(reqs and "multipart/form-data" in reqs[0]["ctype"] and b"REAL_BINARY_ATTACHMENT_PAYLOAD_OK" in reqs[0]["body"])
    tok_blocked = any(x.get("path") == str(TOK_FILE) and x.get("reason") == "SECRET_FILENAME_DENIED" for x in sent.get("rejected_attachments", []))
    fenced_chunks = core.chunk_discord_message(long_body, limit=1900)
    fences_balanced = all(sum(1 for ln in ch.splitlines() if ln.strip().startswith("```")) % 2 == 0 for ch in fenced_chunks) and all(len(ch) <= 1900 for ch in fenced_chunks)
    check(
        "T7_MULTIPART_CHUNK_AND_UPLOAD_GUARD",
        sent["ok"] and sent["chunks_sent"] >= 3 and first_is_mp and tok_blocked and fences_balanced and sent["attachments_uploaded"] == ["report_verify.txt"],
        f"chunks={sent.get('chunks_sent')} mp={first_is_mp} tok_blocked={tok_blocked} fences_balanced={fences_balanced} uploaded={sent.get('attachments_uploaded')}",
    )

    # T8: 10/10 Secret Scrubber Matrix (dynamically assembled — zero literal secrets!)
    syn_tokens = {
        "openai": "sk-" + "proj-" + ("Z9" * 14),
        "anthropic": "sk-" + "ant-" + "api03-" + ("Q7" * 12),
        "ghp": "ghp" + "_" + ("A1b2" * 8),
        "akia": "AKIA" + "IOSFODNN7EXAMPLZ",
        "aiza": "AIza" + "Sy" + ("D8" * 14),
        "xoxb": "xoxb" + "-1111111111-" + ("B3" * 10),
        "bearer": "Bearer " + "eyJhbGciOiJIUzI1NiJ9" + "." + "eyJzdWIiOiJ0ZXN0In0" + "." + ("X" * 20),
        "discord": "MTI5ODc2NTQzMjEwOTg3NjU0" + "." + "GaBcDe" + "." + ("y" * 28),
        "pem_ml": "-----BEGIN " + "PRIVATE KEY-----\nMIIBVQIBADANBgkqhki\n-----END " + "PRIVATE KEY-----",
        "env_kv": "".join(("API", "_", "KEY", chr(61), "val_", "test_", "12345")),
    }
    leaked = []
    for k, val in syn_tokens.items():
        red = core.redact_secrets(f"sample {val} tail")
        needle = "MIIBVQIBADANBgkqhki" if k == "pem_ml" else (val.split(" ", 1)[1][:16] if k == "bearer" else (val.split("=", 1)[1] if k == "env_kv" else val))
        if needle in red:
            leaked.append(k)
    check("T8_SECRET_SCRUBBER_10_OF_10", not leaked, f"leaked={leaked} tested={len(syn_tokens)}")

    # T9: Live 5-Brain Handoff Bundle v2 (real bridge RO endpoints + sticky pin preservation)
    bridge_url = os.environ.get("LOCAL_BRIDGE_URL", "").strip()
    bridge_tok = os.environ.get("LOCAL_BRIDGE_TOKEN", "").strip()
    fake_fab = lambda: {
        "ok": True,
        "rendered_packet_md": "FABRIC_FULL_PACKET_" + ("A" * 7500),
        "ticket_capsule": {"turns": [{"role": "operator", "content": "PIN: primary agent only on antigravity-cloud-factory https://example.com/spec"}]},
    }
    h = core.build_5brain_handoff_bundle(
        ticket_id="dc_handoff_v2_test",
        channel_id="1547994945325891584",
        query="kraken",
        raw_ticket="Follow up on antigravity-cloud-factory overhaul",
        worker_id="kraken-tentacle-2",
        arm_index=2,
        journal_slug="jarvis-tentacle-2-context",
        git_plan=core.plan_git_branch(2, "dc_handoff_v2_test", "antigravity-cloud-factory"),
        out_dir=TMP_ROOT / "handoffs",
        model_ctx=262144,
        fabric_fetcher=fake_fab,
        tdai_fetcher=lambda: "TDAI_OWN_MEM_OK",
        cns_fetcher=lambda: "CNS_SHARED_OK",
        bridge_base_url=bridge_url,
        bridge_token=bridge_tok,
        telemetry=pool.TELEMETRY,
    )
    planes = h["manifest"]["planes"]
    sticky = h["manifest"]["sticky_pins"]
    mpath = Path(h["manifest_path"])
    full_preserved = len(h["digest_md"]) > 7500 and mpath.is_file()
    b4_ok = bool(planes["brain4_semantica"].get("ok"))
    b3_ok = bool(planes["brain3_threads"].get("ok"))
    check(
        "T9_5BRAIN_HANDOFF_V2_LIVE",
        full_preserved and b4_ok and b3_ok and "antigravity-cloud-factory" in sticky["repos_mentioned"],
        f"digest_len={len(h['digest_md'])} b3={b3_ok} b4={b4_ok} sticky_repos={sticky['repos_mentioned']}",
    )

    # T10: Live Paragon :8090 Stage-1 Semantic Router (real gemini-decision-2 call!)
    _reset_pool()
    with pool._pool_lock():
        d = pool._load_pool_unlocked()
        rec3 = core.sanitize_ownership_record({}, ticket_id="dc_p_prev", repo_key="plutus-vision-evolved", branch="tentacle/3/plutus", channel_id="1524672911405879388", summary_line="Plutus quantitative backtest walk-forward Sharpe optimizer")
        d["coworkers"][2]["ownership_record"] = rec3
        d["coworkers"][2]["ownership_summary"] = core.format_ownership_summary(rec3)
        rec5 = core.sanitize_ownership_record({}, ticket_id="dc_b_prev", repo_key="bloodshot", branch="tentacle/5/bloodshot", channel_id="1524731434412015706", summary_line="Bloodshot headless browser Vulkan CDP screenshot engine")
        d["coworkers"][4]["ownership_record"] = rec5
        d["coworkers"][4]["ownership_summary"] = core.format_ownership_summary(rec5)
        cws = [dict(c) for c in d["coworkers"]]
        pool._save_pool_unlocked(d)
    p_res = pool.route_to_tentacle("dc_p_new", "Debug the Sharpe drift in the quantitative walk-forward trading model", cws, requested_tier="light")
    check(
        "T10_LIVE_PARAGON_8090_ROUTING",
        p_res["stage"] == "stage1_paragon_semantic_override" and p_res["index"] == 3 and p_res["semantic_score"] >= 0.65,
        f"stage={p_res['stage']} idx={p_res['index']} score={p_res['semantic_score']} all={p_res.get('all_scores')}",
    )

    # T11: Fabric force_steal=False conflict refusal (loud error, never steals!)
    class _ConflictFabric:
        def ingest_event(self, **kw: Any) -> dict[str, Any]:
            return {"ok": True}
        def mount_context(self, **kw: Any) -> dict[str, Any]:
            assert kw.get("force_steal") is False, "MUST NOT pass force_steal=True!"
            return {"ok": False, "error": "LEASE_HELD_BY_OTHER_AGENT", "lease_holder": "kraken-tentacle-1"}
    orig_fab = pool._fabric
    pool._fabric = _ConflictFabric()
    try:
        _init_tickets_db(db, ["dc_lease_conflict"])
        cf_res = pool._execute_slot_item(
            2, ticket_id="dc_lease_conflict", ticket_file=_mk_ticket_file("lc", "Test lease conflict"),
            tier="light", effort="high", tickets_db=db, sync_file=Path(os.environ["JARVIS_TENTACLE_SYNC_FILE"]),
            timeout_sec=10, dry_run=False,
        )
    finally:
        pool._fabric = orig_fab
    check(
        "T11_FABRIC_NO_FORCE_STEAL_FAIL_CLOSED",
        not cf_res.get("ok") and cf_res.get("error") == "FABRIC_LEASE_HELD_BY_OTHER_AGENT",
        f"ok={cf_res.get('ok')} err={cf_res.get('error')}",
    )

    # T12: Drop-in CLI smoke
    cli_ok = True
    cli_detail = []
    for args in (["status"], ["health"], ["git-plan", "--arm", "2", "--ticket-id", "dc_cli_1", "--repo", "JARVIS_DISCORD"]):
        proc = subprocess.run([sys.executable, str(HERE / "jarvis_kraken_cloud_pool.py"), *args], capture_output=True, text=True, timeout=15)
        ok_p = proc.returncode == 0 and json.loads(proc.stdout).get("ok") is True
        cli_ok = cli_ok and ok_p
        cli_detail.append(f"{args[0]}={proc.returncode}")
    check("T12_CLI_DROP_IN_SMOKE", cli_ok, " ".join(cli_detail))

    STUB_SRV.shutdown()
    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\n=== FINAL E2E VERDICT: {passed}/{total} PASSED ===")
    out = HERE / "e2e_verdict.json"
    out.write_text(json.dumps({"passed": passed, "total": total, "results": results, "telemetry": pool.TELEMETRY.summary()}, indent=2), encoding="utf-8")
    if passed != total:
        sys.exit(1)


if __name__ == "__main__":
    run_all()
