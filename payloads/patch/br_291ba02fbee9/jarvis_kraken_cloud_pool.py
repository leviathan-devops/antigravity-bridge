#!/usr/bin/env python3
"""jarvis_kraken_cloud_pool.py — Octopus-Biology Multi-Agent Async Kraken Pool v2.0.

Architecture (Central Brain / Brachial Nerve Ring / 8 Autonomous Peripheral Arms):
  1. Central Brain (Primary Neon): policy, sealed PRs, strictly Primary-locked edits.
  2. Brachial Nerve Ring (kraken_octopus_core + Paragon :8090 + CNS):
     - Batched :8090 `noul` semantic routing over structured `ownership_record`
       (repos, branches, tickets, work summaries — ZERO timestamp noise, ZERO regexes).
     - Exact affinity order: explicit pin > same ticket > same git repo/branch > Paragon p>=0.65.
     - Fair least-used idle desk fallback (`select_fair_idle_slot` — kills #1/#2 skew!).
     - Cross-tier surge spillover when requested tier is saturated (never downgrades medium->light).
     - Atomic SQLite CAS ticket lease (`cas_claim_ticket`) — kills double-runs (dc_7432).
     - Lossless 5-Brain Handoff Manifest v2 (parallel B1/B2/B3/B4/P5 hydration, zero 2K/6.5K chops).
     - Zero `force_steal=True` / `force=True` Fabric overrides.
     - Zero silent `except: pass` swallows (loud `TelemetryLog` JSONL + stderr).
  3. 8 Persistent Cloud Arms (`Tentacle #1..#8`, 6 light + 2 medium):
     - True async parallel multi-ticket fan-out (`run-batch` / `drain-queues` via ThreadPoolExecutor).
     - Crash-safe per-arm queues (failures never orphan queued tickets).
     - Unified `{body, attachments[], journal_delta, decision_proposals[]}` delivery
       with auto-chunking (`<=1900c`) and RFC 7578 multipart file uploads.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import fcntl
import json
import os
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

CF_ROOT = Path("/home/leviathan/JARVIS_WORKSPACE/Antigravity/repos/antigravity-cloud-factory")
if CF_ROOT.is_dir() and str(CF_ROOT) not in sys.path:
    sys.path.insert(0, str(CF_ROOT))

LOCAL_BIN = "/home/leviathan/.local/bin"
if Path(LOCAL_BIN).is_dir() and LOCAL_BIN not in sys.path:
    sys.path.insert(0, LOCAL_BIN)

import kraken_octopus_core as core  # noqa: E402

TELEMETRY = core.TelemetryLog()

try:
    from orchestrator import DEFAULT_PROJECT, cloud_fleet, cloud_steer, resolve_model_tier, spawn_worker  # noqa: E402
    from orchestrator.jam_agy_runtime import http_json, resolve_connection  # noqa: E402
except Exception as _orch_exc:
    TELEMETRY.emit("init", "ORCHESTRATOR_UNAVAILABLE", str(_orch_exc), level="WARN")
    DEFAULT_PROJECT = ""
    cloud_fleet = None  # type: ignore[assignment]
    cloud_steer = None  # type: ignore[assignment]
    resolve_model_tier = None  # type: ignore[assignment]
    spawn_worker = None  # type: ignore[assignment]
    http_json = None  # type: ignore[assignment]
    resolve_connection = None  # type: ignore[assignment]

try:
    import jarvis_kraken_cns as cns  # noqa: E402
except Exception as _cns_exc:
    TELEMETRY.emit("init", "CNS_MODULE_UNAVAILABLE", str(_cns_exc), level="WARN")
    cns = None  # type: ignore[assignment]

FABRIC_DIR = "/home/leviathan/JARVIS_WORKSPACE/Shared_Workspace/JARVIS_DISCORD/packages/discord-context-fabric"
if Path(FABRIC_DIR).is_dir() and FABRIC_DIR not in sys.path:
    sys.path.insert(0, FABRIC_DIR)
try:
    import fabric_core as _fabric  # noqa: E402
except Exception as _fab_exc:
    TELEMETRY.emit("init", "FABRIC_MODULE_UNAVAILABLE", str(_fab_exc), level="WARN")
    _fabric = None  # type: ignore[assignment]

POOL_STATE_PATH = Path(
    os.environ.get(
        "JARVIS_CLOUD_COWORKER_POOL_PATH",
        "/home/leviathan/.omp/run/jarvis-inbox/cloud-coworkers.json",
    )
).expanduser()
POOL_LOCK_PATH = POOL_STATE_PATH.with_suffix(".lock")
MAX_CLOUD_COWORKERS = int(os.environ.get("JARVIS_MAX_CLOUD_COWORKERS", "8"))
TENTACLES_ROOT = Path(
    os.environ.get(
        "JARVIS_TENTACLES_ROOT",
        "/home/leviathan/JARVIS_WORKSPACE/Shared_Workspace/JARVIS_DISCORD/tentacles",
    )
).expanduser()
DEFAULT_TICKETS_DB = Path(
    os.environ.get(
        "JARVIS_TICKETS_DB",
        "/home/leviathan/JARVIS_WORKSPACE/Shared_Workspace/JARVIS_DISCORD/packages/discord-ticket-phone/discord-tickets.sqlite",
    )
).expanduser()
DEFAULT_TOKEN_FILE = Path(
    os.environ.get(
        "JARVIS_DISCORD_TOKEN_FILE",
        "/home/leviathan/JARVIS_WORKSPACE/Shared_Workspace/JARVIS_DISCORD/config/.discord-token",
    )
).expanduser()
DEFAULT_SYNC_FILE = Path(
    os.environ.get(
        "JARVIS_TENTACLE_SYNC_FILE",
        "/home/leviathan/.omp/run/jarvis-inbox/tentacle-sync.jsonl",
    )
).expanduser()
DISCORD_API_BASE = os.environ.get("JARVIS_DISCORD_API_BASE", "https://discord.com/api/v10").rstrip("/")
SOPK_URL = os.environ.get("JEV_JUDGE_URL", "http://127.0.0.1:8090/v1/systemone")
SEMANTIC_MATCH_THRESHOLD = float(os.environ.get("JARVIS_TENTACLE_SEMANTIC_THRESHOLD", "0.65"))
JARVIS_DISCORD_CLOUD_PROJECT_ID = "ee8e30d2-3918-476a-824f-c563e36baab7"
CLOUD_PROJECT_ID = os.environ.get("JARVIS_CLOUD_PROJECT_ID", JARVIS_DISCORD_CLOUD_PROJECT_ID)
COWORKER_BUSY_STALE_SEC = 1800
DEFAULT_IDLE_STALE_SEC = int(os.environ.get("JARVIS_CLOUD_IDLE_STALE_SEC", "1800"))
LIVENESS_PROBE_INTERVAL_SEC = 60.0
HEARTBEAT_FRESH_SEC = 600.0
ALLOW_TIER_SPILL = os.environ.get("JARVIS_ALLOW_TIER_SPILL", "1") != "0"


def _now_iso() -> str:
    return core.now_iso()


def _allowed_upload_roots() -> tuple[Path, ...]:
    raw = os.environ.get("JARVIS_UPLOAD_ROOTS", "").strip()
    if raw:
        return tuple(Path(p).expanduser() for p in raw.split(os.pathsep) if p.strip())
    return (
        TENTACLES_ROOT,
        Path("/home/leviathan/JARVIS_WORKSPACE/Shared_Workspace/JARVIS_DISCORD/state/downloads"),
        Path("/home/leviathan/JARVIS_WORKSPACE/Antigravity/reports"),
        Path("/tmp/kraken-uploads"),
    )


@contextmanager
def _pool_lock() -> Iterator[None]:
    POOL_LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    with POOL_LOCK_PATH.open("a+", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _default_tier_for_slot(idx: int) -> tuple[str, str]:
    if idx <= 4:
        return "light", "primary_frontline"
    if idx <= 6:
        return "light", "overflow_frontline"
    return "medium", "senior_specialist"


def _default_slot(idx: int) -> dict[str, Any]:
    ws = TENTACLES_ROOT / f"tentacle-{idx}"
    ws.mkdir(parents=True, exist_ok=True)
    tier, role_band = _default_tier_for_slot(idx)
    return {
        "index": idx,
        "name": f"Tentacle #{idx}",
        "worker_id": f"kraken-tentacle-{idx}",
        "conversation_id": "",
        "tdai_agent_id": "",
        "cloud_workspace": f"$HOME/workspace/tentacle-{idx}",
        "host_audit_dir": str(ws),
        "workspace": str(ws),
        "journal_slug": f"jarvis-tentacle-{idx}-context",
        "tier": tier,
        "role_band": role_band,
        "effort": "high",
        "model": "",
        "state": "IDLE",
        "current_ticket_id": "",
        "current_repo_key": "",
        "current_branch": "",
        "busy_since_ts": 0,
        "collector_pid": 0,
        "queue": [],
        "channels": [],
        "ownership_record": {"repos": [], "branches": [], "channels": [], "tickets": [], "summaries": []},
        "ownership_summary": "",
        "recent_tickets": [],
        "active_branches": {},
        "tickets_handled": 0,
        "created_at": _now_iso(),
        "last_used_at": "",
    }


def _normalize_roster(data: dict[str, Any]) -> dict[str, Any]:
    prev_schema = int(data.get("schema_version") or 0)
    existing_by_idx: dict[int, dict[str, Any]] = {}
    for cw in data.get("coworkers", []) if isinstance(data.get("coworkers"), list) else []:
        if not isinstance(cw, dict):
            continue
        idx = int(cw.get("index") or 0)
        if 1 <= idx <= MAX_CLOUD_COWORKERS:
            existing_by_idx[idx] = cw

    slots: list[dict[str, Any]] = []
    for idx in range(1, MAX_CLOUD_COWORKERS + 1):
        base = _default_slot(idx)
        prev = existing_by_idx.get(idx)
        if prev:
            for k in (
                "conversation_id",
                "tdai_agent_id",
                "tier",
                "role_band",
                "effort",
                "model",
                "state",
                "current_ticket_id",
                "current_repo_key",
                "current_branch",
                "busy_since_ts",
                "collector_pid",
                "queue",
                "channels",
                "ownership_record",
                "ownership_summary",
                "recent_tickets",
                "active_branches",
                "tickets_handled",
                "created_at",
                "last_used_at",
            ):
                if k in prev and prev[k] is not None:
                    base[k] = prev[k]
        if prev_schema < 3:
            def_tier, def_band = _default_tier_for_slot(idx)
            base["tier"] = def_tier
            base["role_band"] = def_band
            base["effort"] = "high"
        if not isinstance(base.get("ownership_record"), dict):
            base["ownership_record"] = {"repos": [], "branches": [], "channels": [], "tickets": [], "summaries": []}
        if not isinstance(base.get("active_branches"), dict):
            base["active_branches"] = {}
        for lk in ("queue", "recent_tickets", "channels"):
            if not isinstance(base.get(lk), list):
                base[lk] = []
        slots.append(base)
    return {
        "schema_version": 4,
        "backend": "jam-agy-v3-cloud-only-octopus-cns-v2",
        "topology": "6-light(#1..#6) + 2-medium(#7..#8)",
        "project_folder": str(TENTACLES_ROOT),
        "cloud_project_id": CLOUD_PROJECT_ID,
        "cloud_project_name": "Jarvis Discord",
        "max_coworkers": MAX_CLOUD_COWORKERS,
        "coworkers": slots,
        "updated_at": data.get("updated_at") or _now_iso(),
    }


def _load_pool_unlocked() -> dict[str, Any]:
    if not POOL_STATE_PATH.is_file():
        return _normalize_roster({})
    try:
        d = json.loads(POOL_STATE_PATH.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            return _normalize_roster(d)
        TELEMETRY.emit("pool_state", "INVALID_POOL_SCHEMA", f"Expected dict, got {type(d).__name__}")
    except Exception as exc:
        TELEMETRY.emit("pool_state", "POOL_LOAD_FAILED", str(exc))
    return _normalize_roster({})


def _save_pool_unlocked(data: dict[str, Any]) -> None:
    POOL_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    norm = _normalize_roster(data)
    norm["updated_at"] = _now_iso()
    tmp = POOL_STATE_PATH.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(norm, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, POOL_STATE_PATH)


def _ensure_tentacle_tdai_agents() -> dict[int, str]:
    if cns is None:
        return {}
    meta = cns.ensure_kraken_team()
    if not meta.get("ok"):
        TELEMETRY.emit("tdai", "TEAM_ENSURE_FAILED", str(meta.get("error") or meta))
        return {}
    existing: dict[str, str] = {}
    try:
        alisted = cns._post_tdai(
            meta,
            "/v3/meta/agent/list",
            {"team_id": meta["team_id"], "owner_user_id": meta["user_id"], "page_num": 1, "page_size": 100},
            timeout=10.0,
        )
        ad = alisted.get("data") or {}
        for a in (ad.get("agents") or ad.get("items") or ad.get("list") or []):
            if isinstance(a, dict):
                nm = str(a.get("name") or "").strip().lower()
                aid = str(a.get("agent_id") or a.get("id") or "")
                if nm and aid:
                    existing[nm] = aid
    except Exception as exc:
        TELEMETRY.emit("tdai", "AGENT_LIST_FAILED", str(exc))

    resolved: dict[int, str] = {}
    for idx in range(1, MAX_CLOUD_COWORKERS + 1):
        name = f"Tentacle #{idx}"
        aid = existing.get(name.lower(), "")
        if not aid:
            try:
                created = cns._post_tdai(
                    meta,
                    "/v3/meta/agent/create",
                    {
                        "team_id": meta["team_id"],
                        "name": name,
                        "owner_user_id": meta["user_id"],
                        "description": f"Dedicated Brain-1 memory for Cloud {name} (journal: antigravity/jarvis-tentacle-{idx}-context).",
                    },
                    timeout=10.0,
                )
                acd = created.get("data") or {}
                aid = str(acd.get("agent_id") or acd.get("id") or "")
            except Exception as exc:
                TELEMETRY.emit("tdai", "AGENT_CREATE_FAILED", f"{name}: {exc}")
        if aid:
            resolved[idx] = aid
    return resolved


def init_roster() -> dict[str, Any]:
    tdai_map = _ensure_tentacle_tdai_agents()
    with _pool_lock():
        data = _load_pool_unlocked()
        for cw in data["coworkers"]:
            idx = int(cw["index"])
            if idx in tdai_map:
                cw["tdai_agent_id"] = tdai_map[idx]
            ws = Path(cw["workspace"])
            ws.mkdir(parents=True, exist_ok=True)
            (ws / "TENTACLE.json").write_text(
                json.dumps(
                    {
                        "name": cw["name"],
                        "worker_id": cw["worker_id"],
                        "tdai_agent_id": cw["tdai_agent_id"],
                        "journal_slug": cw["journal_slug"],
                        "backend": "jam-agy-v3-cloud-only-octopus-cns-v2",
                        "updated_at": _now_iso(),
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
        _save_pool_unlocked(data)
    return {
        "ok": len(tdai_map) == MAX_CLOUD_COWORKERS,
        "count": len(data["coworkers"]),
        "tdai_agents_minted": len(tdai_map),
        "tentacles": [
            {
                "index": cw["index"],
                "name": cw["name"],
                "worker_id": cw["worker_id"],
                "tdai_agent_id": cw["tdai_agent_id"],
                "journal_slug": cw["journal_slug"],
                "state": cw["state"],
                "queue_depth": len(cw.get("queue") or []),
            }
            for cw in data["coworkers"]
        ],
    }


def _write_tentacle_tdai(agent_id: str, tentacle_name: str, ticket_id: str, text: str) -> dict[str, Any]:
    if cns is None:
        return {"ok": False, "code": "CNS_UNAVAILABLE"}
    meta = cns.ensure_kraken_team()
    if not meta.get("ok"):
        return meta
    target_agent = agent_id or meta["agent_id"]
    day_bucket = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    clean = core.redact_secrets(text)[:1800]
    payload = {
        "team_id": meta["team_id"],
        "agent_id": target_agent,
        "user_id": meta["user_id"],
        "session_id": f"tentacle-mem-{target_agent}-{day_bucket}",
        "messages": [{"role": "assistant", "content": f"[{_now_iso()} | {tentacle_name} | ticket={ticket_id}]\n{clean}"}],
    }
    try:
        resp = cns._post_tdai(meta, "/v3/conversation/add", payload, timeout=8.0)
        d = resp.get("data") or {}
        ids = d.get("accepted_ids") or d.get("message_ids") or []
        return {"ok": bool(resp.get("code") in (0, 200, None)), "agent_id": target_agent, "accepted_ids": ids}
    except Exception as exc:
        TELEMETRY.emit("tdai", "WRITE_FAILED", str(exc), ticket_id=ticket_id, worker_id=tentacle_name)
        return {"ok": False, "agent_id": target_agent, "error": str(exc)}


def _read_tentacle_tdai(agent_id: str, query: str, limit: int = 8) -> str:
    if not agent_id or cns is None:
        return ""
    meta = cns.ensure_kraken_team()
    if not meta.get("ok"):
        return ""
    try:
        resp = cns._post_tdai(
            meta,
            "/v3/conversation/search",
            {
                "team_id": meta["team_id"],
                "agent_id": agent_id,
                "user_id": meta["user_id"],
                "query": (query or "durable ownership and recent work")[:400],
                "limit": limit,
            },
            timeout=4.0,
        )
        rows = (resp.get("data") or {}).get("items") or (resp.get("data") or {}).get("messages") or []
        items = []
        for r in rows[:limit]:
            if isinstance(r, dict):
                txt = str(r.get("content") or r.get("memory") or r.get("text") or "").strip()
                if txt:
                    items.append(f"- {txt[:600]}")
        return "\n".join(items)
    except Exception as exc:
        TELEMETRY.emit("tdai", "READ_FAILED", str(exc), worker_id=agent_id)
        return ""


def _score_semantic_ownership_paragon(ticket_id: str, ticket_text: str, coworkers: list[dict[str, Any]]) -> dict[str, Any]:
    """Batched Paragon Mecha Core (:8090) noul matcher over clean structured ownership (ZERO regexes)."""
    owned = []
    for cw in coworkers:
        rec = cw.get("ownership_record") or {}
        summary = core.format_ownership_summary(rec) or str(cw.get("ownership_summary") or "").strip()
        if summary:
            owned.append((cw, summary))
    if not owned:
        return {"ok": True, "stage": "no_owned_tentacles", "scores": {}, "best_index": None, "best_score": 0.0}

    roster_lines = []
    questions: dict[str, Any] = {}
    for cw, summary in owned:
        idx = int(cw["index"])
        state = cw.get("state", "IDLE")
        roster_lines.append(f"Tentacle #{idx} (tier={cw.get('tier','light')}, state={state}, handled={cw.get('tickets_handled',0)}): {summary[:600]}")
        questions[f"match_t{idx}"] = {
            "type": "noul",
            "instructions": (
                f"Is the INCOMING TICKET semantically part of Tentacle #{idx}'s durable repo/domain "
                f"ownership scope or a direct follow-up to Tentacle #{idx}'s prior work?"
            ),
            "criteria": {
                "true": f"clearly continues Tentacle #{idx}'s repo, branch, tool, or ongoing workstream",
                "false": f"unrelated topic or better handled by a different tentacle",
            },
        }

    state_text = (
        "PARAGON_OCTOPUS_STAGE1_SEMANTIC_ROUTER_V2\n"
        "DURABLE ARM OWNERSHIP ROSTER:\n"
        + "\n".join(roster_lines)
        + f"\n\nINCOMING TICKET ({ticket_id}):\n{ticket_text[:4500]}"
    )
    req_payload: dict[str, Any] = {"state": state_text, "questions": questions}
    req_model = os.environ.get("JEV_JUDGE_MODEL", "").strip()
    if req_model:
        req_payload["model"] = req_model
    req = urllib.request.Request(
        SOPK_URL,
        data=json.dumps(req_payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=6.0) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        answers = data.get("answers") or {}
        scores: dict[int, float] = {}
        for cw, _ in owned:
            idx = int(cw["index"])
            ans = answers.get(f"match_t{idx}") or {}
            p = ans.get("noul")
            if isinstance(p, (int, float)) and not isinstance(p, bool) and 0.0 <= float(p) <= 1.0:
                scores[idx] = round(float(p), 4)
        if not scores:
            return {"ok": True, "stage": "no_scores", "scores": {}, "best_index": None, "best_score": 0.0}
        by_idx = {int(cw["index"]): cw for cw, _ in owned}
        best_idx, best_score = sorted(
            scores.items(),
            key=lambda kv: (-kv[1], 0 if by_idx[kv[0]].get("state") == "IDLE" else 1, int(by_idx[kv[0]].get("tickets_handled") or 0), kv[0]),
        )[0]
        return {
            "ok": True,
            "stage": "scored",
            "scores": {f"Tentacle #{k}": v for k, v in sorted(scores.items())},
            "best_index": best_idx,
            "best_score": best_score,
        }
    except Exception as exc:
        TELEMETRY.emit("paragon", "STAGE1_ROUTER_ERROR", str(exc), ticket_id=ticket_id)
        return {"ok": False, "stage": "paragon_error", "error": str(exc), "scores": {}, "best_index": None, "best_score": 0.0}


def route_to_tentacle(
    ticket_id: str,
    ticket_text: str,
    coworkers: list[dict[str, Any]],
    requested_tier: str = "light",
    *,
    repo_key: str = "",
) -> dict[str, Any]:
    """Octopus-Biology Multi-Stage Router:
      0. Sticky Exact Affinity: same `current_ticket_id` OR BUSY arm holding exact `repo_key` (git collision lock!).
      1. Paragon :8090 Semantic Override (`p >= 0.65`) — queues on busy owner ONLY if same ticket/repo or no idle sibling.
      2. Fair Least-Used Idle Desk (`select_fair_idle_slot`) — kills #1/#2 skew!
      3. Cross-Tier Surge Spillover (light -> idle medium when all light arms are busy; never downgrades medium->light).
      4. Shortest-Queue Fallback across eligible arms.
    """
    norm_tier = "medium" if str(requested_tier or "light").strip().lower() == "medium" else "light"
    detected_repo = (repo_key or "").strip() or core.detect_repo_key(ticket_text)
    tier_pool = [cw for cw in coworkers if str(cw.get("tier") or "light").lower() == norm_tier] or list(coworkers)

    def _mk(cw: dict[str, Any], stage: str, reason: str, sem_score: float = 0.0, all_scores: dict[str, Any] | None = None) -> dict[str, Any]:
        will_q = cw.get("state") == "BUSY"
        gp = core.plan_git_branch(int(cw["index"]), ticket_id, ticket_text, explicit_repo=detected_repo)
        return {
            "ok": True,
            "stage": stage,
            "requested_tier": norm_tier,
            "index": int(cw["index"]),
            "name": cw["name"],
            "tier": cw.get("tier", norm_tier),
            "role_band": cw.get("role_band", ""),
            "worker_id": cw["worker_id"],
            "was_busy": will_q,
            "will_queue": will_q,
            "semantic_score": sem_score,
            "all_scores": all_scores or {},
            "git_plan": gp,
            "reason": reason,
        }

    # Stage 0a: Same ticket already live on an arm (dedup/reopen continuity)
    for cw in coworkers:
        if cw.get("state") == "BUSY" and str(cw.get("current_ticket_id") or "") == ticket_id:
            return _mk(cw, "stage0_same_ticket", f"Ticket already active on {cw['name']}")

    # Stage 0b: Git repo collision guard — serialize same repo behind the busy owner arm
    if detected_repo:
        for cw in coworkers:
            if cw.get("state") == "BUSY" and str(cw.get("current_repo_key") or "") == detected_repo:
                return _mk(cw, "stage0_repo_lock_serialize", f"Git repo `{detected_repo}` locked on {cw['name']} — queued to prevent merge collision")

    # Stage 1: Paragon :8090 semantic ownership match
    sem = _score_semantic_ownership_paragon(ticket_id, ticket_text, tier_pool)
    best_idx = sem.get("best_index")
    best_score = float(sem.get("best_score") or 0.0)
    if best_idx is not None and best_score >= SEMANTIC_MATCH_THRESHOLD:
        target = next(cw for cw in tier_pool if int(cw["index"]) == int(best_idx))
        has_idle = any(cw.get("state", "IDLE") == "IDLE" for cw in tier_pool)
        same_repo_owned = bool(detected_repo and detected_repo in (target.get("ownership_record") or {}).get("repos", []))
        if target.get("state") != "BUSY" or same_repo_owned or not has_idle:
            return _mk(
                target,
                "stage1_paragon_semantic_override",
                f"Paragon semantic match -> {target['name']} (p={best_score:.2f}" + (", queued" if target.get("state") == "BUSY" else ", immediate") + ")",
                best_score,
                sem.get("scores", {}),
            )

    # Stage 2: Fair least-used IDLE desk in requested tier
    fair = core.select_fair_idle_slot(tier_pool)
    if fair is not None:
        return _mk(
            fair,
            "stage2_fair_least_used",
            f"Fair idle {norm_tier} arm -> {fair['name']} (handled={fair.get('tickets_handled', 0)})",
            best_score,
            sem.get("scores", {}),
        )

    # Stage 3: Surge spillover (light -> idle medium ONLY; never downgrade medium -> light)
    if ALLOW_TIER_SPILL and norm_tier == "light":
        medium_pool = [cw for cw in coworkers if str(cw.get("tier") or "").lower() == "medium"]
        spill = core.select_fair_idle_slot(medium_pool)
        if spill is not None:
            return _mk(
                spill,
                "stage3_surge_spillover_to_medium",
                f"All light arms busy -> surge spillover to idle {spill['name']} (medium)",
                best_score,
                sem.get("scores", {}),
            )

    # Stage 4: Shortest queue in requested tier
    least_loaded = sorted(tier_pool, key=lambda cw: (len(cw.get("queue") or []), int(cw.get("tickets_handled") or 0), int(cw["index"])))[0]
    return _mk(
        least_loaded,
        "stage4_all_busy_queue",
        f"All eligible {norm_tier} arms busy -> queued on {least_loaded['name']} (queue={len(least_loaded.get('queue') or []) + 1})",
        best_score,
        sem.get("scores", {}),
    )


def _pid_alive(pid: Any) -> bool:
    try:
        p = int(pid or 0)
        return p > 1 and os.path.exists(f"/proc/{p}")
    except (TypeError, ValueError):
        return False


def _reclaim_stale_unlocked(coworkers: list[dict[str, Any]], now: float) -> list[int]:
    """Reclaim BUSY slots ONLY if collector PID died or exceeded stale floor; returns slots with stranded queues."""
    stranded_queues: list[int] = []
    for cw in coworkers:
        if cw.get("state") == "BUSY":
            cpid = cw.get("collector_pid")
            if _pid_alive(cpid):
                continue
            if cpid or (now - float(cw.get("busy_since_ts") or 0)) > COWORKER_BUSY_STALE_SEC:
                cw["state"] = "IDLE"
                cw["current_ticket_id"] = ""
                cw["current_repo_key"] = ""
                cw["current_branch"] = ""
                cw["busy_since_ts"] = 0
                cw["collector_pid"] = 0
        if cw.get("state") == "IDLE" and (cw.get("queue") or []):
            stranded_queues.append(int(cw["index"]))
    return stranded_queues


def _lookup_ticket_meta(db_path: Path, ticket_id: str) -> dict[str, str]:
    if not db_path.is_file():
        return {}
    try:
        con = sqlite3.connect(str(db_path), timeout=3.0)
        try:
            row = con.execute(
                "SELECT channel_id, message_id, COALESCE(channel_name,''), status, COALESCE(response,''), COALESCE(response_message_id,'') FROM tickets WHERE ticket_id = ?",
                (ticket_id,),
            ).fetchone()
        finally:
            con.close()
        if row:
            return {
                "channel_id": str(row[0] or ""),
                "message_id": str(row[1] or ""),
                "channel_name": str(row[2] or ""),
                "status": str(row[3] or ""),
                "response": str(row[4] or ""),
                "response_message_id": str(row[5] or ""),
            }
    except Exception as exc:
        TELEMETRY.emit("tickets_db", "LOOKUP_FAILED", str(exc), ticket_id=ticket_id)
    return {}


def _post_discord_and_resolve(db_path: Path, ticket_id: str, raw_answer: str, worker_id: str = "") -> dict[str, Any]:
    """Deliver unified `{body, attachments[]}` envelope losslessly (auto-chunked + multipart) and resolve atomically."""
    meta = _lookup_ticket_meta(db_path, ticket_id)
    if not meta.get("channel_id"):
        return {"ok": False, "error": f"TICKET_NOT_FOUND:{ticket_id}"}
    envelope = core.parse_delivery_envelope(raw_answer)
    body_text = envelope["body"]
    prev_resp = meta.get("response", "").strip()
    if prev_resp and body_text and body_text == prev_resp:
        return {"ok": False, "error": "DUPLICATE_PRIOR_RESPONSE_BLOCKED", "ticket_id": ticket_id}

    tok = DEFAULT_TOKEN_FILE.read_text(encoding="utf-8").strip()
    sent = core.deliver_discord_envelope(
        api_base=DISCORD_API_BASE,
        bot_token=tok,
        channel_id=meta["channel_id"],
        reply_to_msg_id=meta.get("message_id", ""),
        envelope=envelope,
        allowed_roots=_allowed_upload_roots(),
        telemetry=TELEMETRY,
    )
    if not sent.get("ok"):
        return sent

    msg_id = str(sent.get("message_id") or "")
    now = _now_iso()
    con = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None)
    try:
        con.execute("BEGIN IMMEDIATE")
        core.ensure_cas_schema(con)
        con.execute(
            "UPDATE tickets SET status='resolved', response=?, resolved_at=?, response_message_id=? WHERE ticket_id=?",
            (body_text or f"[uploaded {sent.get('attachments_uploaded')}]", now, msg_id, ticket_id),
        )
        for mid in sent.get("message_ids") or [msg_id]:
            if mid:
                con.execute(
                    "INSERT OR REPLACE INTO outbound_messages(message_id, ticket_id, created_at) VALUES(?,?,?)",
                    (mid, ticket_id, now),
                )
        if worker_id:
            con.execute(
                "UPDATE kraken_ticket_leases SET state='RESOLVED', expires_at=? WHERE ticket_id=? AND worker_id=?",
                (time.time(), ticket_id, worker_id),
            )
        con.execute("COMMIT")
    except sqlite3.Error as exc:
        try:
            con.execute("ROLLBACK")
        except sqlite3.Error as rb_exc:
            TELEMETRY.emit("tickets_db", "ROLLBACK_FAILED", str(rb_exc), ticket_id=ticket_id)
        TELEMETRY.emit("tickets_db", "RESOLVE_COMMIT_FAILED", str(exc), ticket_id=ticket_id, worker_id=worker_id)
        return {"ok": False, "error": f"DB_RESOLVE_FAILED:{exc}", "discord": sent}
    finally:
        con.close()
    return {**sent, "envelope_structured": envelope["structured"], "body_stored": body_text}


def _safe_resolve_model(tier: str, effort: str) -> str:
    if resolve_model_tier is None:
        return f"{tier}-{effort}"
    try:
        return resolve_model_tier(tier, effort=effort)
    except Exception as exc:
        TELEMETRY.emit("model_resolver", "RESOLVE_FALLBACK", str(exc), level="WARN")
        return f"{tier}-{effort}"


def pool_status() -> dict[str, Any]:
    with _pool_lock():
        data = _load_pool_unlocked()
        stranded = _reclaim_stale_unlocked(data["coworkers"], time.time())
        _save_pool_unlocked(data)
    fleet: dict[str, Any] = {}
    if cloud_fleet is not None:
        try:
            fleet = cloud_fleet()
        except Exception as exc:
            TELEMETRY.emit("fleet", "STATUS_QUERY_FAILED", str(exc), level="WARN")
            fleet = {"ok": False, "error": str(exc)}
    return {
        "ok": True,
        "schema_version": 4,
        "backend": "jam-agy-v3-cloud-only-octopus-cns-v2",
        "topology": data.get("topology", "6-light(#1..#6) + 2-medium(#7..#8)"),
        "max_coworkers": MAX_CLOUD_COWORKERS,
        "stranded_queue_arms": stranded,
        "telemetry": TELEMETRY.summary(),
        "coworkers": [
            {
                "index": cw["index"],
                "name": cw["name"],
                "tier": cw.get("tier", "light"),
                "role_band": cw.get("role_band", ""),
                "default_effort": cw.get("effort", "high"),
                "resolved_model": _safe_resolve_model(str(cw.get("tier") or "light"), str(cw.get("effort") or "high")),
                "worker_id": cw["worker_id"],
                "state": cw["state"],
                "current_ticket_id": cw["current_ticket_id"],
                "current_repo_key": cw.get("current_repo_key", ""),
                "current_branch": cw.get("current_branch", ""),
                "queue_depth": len(cw.get("queue") or []),
                "tickets_handled": cw["tickets_handled"],
                "journal_slug": cw["journal_slug"],
                "ownership_repos": (cw.get("ownership_record") or {}).get("repos", []),
            }
            for cw in data["coworkers"]
        ],
        "jam_agy_fleet_ok": bool(fleet.get("ok")),
    }


def configure_tentacle(index: int, *, tier: str | None = None, effort: str | None = None) -> dict[str, Any]:
    if not (1 <= index <= MAX_CLOUD_COWORKERS):
        return {"ok": False, "error": f"INVALID_TENTACLE_INDEX:{index}"}
    with _pool_lock():
        data = _load_pool_unlocked()
        slot = next(s for s in data["coworkers"] if int(s["index"]) == index)
        if tier in ("light", "medium"):
            slot["tier"] = tier
            slot["role_band"] = "senior_specialist" if tier == "medium" else ("primary_frontline" if index <= 4 else "overflow_frontline")
        if effort in ("low", "medium", "high", "xhigh"):
            slot["effort"] = effort
        resolved = _safe_resolve_model(str(slot["tier"]), str(slot["effort"]))
        slot["model"] = resolved
        _save_pool_unlocked(data)
        return {"ok": True, "index": index, "name": slot["name"], "tier": slot["tier"], "default_effort": slot["effort"], "resolved_model": resolved}


def _extract_latest_reply(formatted: str) -> str:
    parts = [p.strip() for p in formatted.split("\n---\n") if p.strip()]
    return parts[-1] if parts else formatted.strip()


def _build_tentacle_prompt(
    cw: dict[str, Any],
    ticket_id: str,
    formatted: str,
    ic_channel: str,
    handoff_digest_md: str,
    git_plan: dict[str, Any],
) -> str:
    cloud_ws = str(cw.get("cloud_workspace") or f"$HOME/workspace/tentacle-{cw['index']}")
    return (
        f"You are **{cw['name']}** (`{cw['worker_id']}`), autonomous Arm #{cw['index']}/8 of the Octopus CNS Cloud Kraken.\n"
        f"- Cloud Workspace: `{cloud_ws}` | Git Branch: `{git_plan['branch']}` (repo: `{git_plan['repo_key']}`, NEVER push `main`)\n"
        f"- TDAI Agent: `{cw['tdai_agent_id']}` | Scoped Journal: `antigravity/{cw['journal_slug']}`\n"
        f"- Progress Heartbeat: `[PROGRESS] <status>` -> `{ic_channel}` (resets watchdog, hidden from Discord)\n"
        f"- Delivery Envelope: Return either concise Discord markdown (`<=1,100` chars, `<=36`-col ASCII, zero PIDs/SHAs/msg IDs/ms) "
        f"OR JSON `{{\"body\": \"...\", \"attachments\": [\"/path/to/file\"], \"journal_delta\": \"...\", \"decision_proposals\": []}}` "
        f"to `{ic_channel}` via `jam-agy send --from {cw['worker_id']} --channel {ic_channel} \"...\"`.\n"
        f"- Fail-Closed Laws: No `force_steal`, no silent swallows, live E2E dogfood proof required.\n\n"
        f"{handoff_digest_md}\n\n"
        f"VERBATIM TICKET (`{ticket_id}`):\n{formatted}"
    )


def _dispatch_to_slot(
    cw: dict[str, Any],
    *,
    ticket_id: str,
    prompt: str,
    tier: str,
    effort: str,
    ic_channel: str,
    dry_run: bool = False,
) -> dict[str, Any]:
    existing_cid = str(cw.get("conversation_id") or "").strip()
    if dry_run or spawn_worker is None or cloud_steer is None:
        return {
            "ok": dry_run,
            "dry_run": dry_run,
            "action": "steer_persistent_tentacle" if existing_cid else "spawn_persistent_tentacle",
            "index": cw["index"],
            "name": cw["name"],
            "worker_id": cw["worker_id"],
            "session_id": existing_cid or cw["worker_id"],
            "channel": ic_channel,
            "error": "" if dry_run else "ORCHESTRATOR_UNAVAILABLE",
        }
    if existing_cid:
        res = cloud_steer(session_id=existing_cid, message=prompt, channel=ic_channel, use_cli_resume=True, model_tier=tier, effort=effort)
        err_code = str(res.get("code") or "")
        handoff_cid = str((res.get("handoff") or {}).get("conversation_id") or "")
        if not res.get("ok") and (err_code in ("STEER_RESUME_UNAVAILABLE", "INVALID_STEER_ARGS") or (err_code == "STEER_HANDOFF_FAILED" and not handoff_cid)):
            res = cloud_steer(session_id=existing_cid, message=prompt, channel=ic_channel, use_cli_resume=False, model_tier=tier, effort=effort)
        return {
            "ok": bool(res.get("ok")),
            "action": "steer_persistent_tentacle",
            "index": cw["index"],
            "name": cw["name"],
            "worker_id": cw["worker_id"],
            "session_id": existing_cid,
            "model": str(res.get("resolved_model") or cw.get("model") or f"{tier}-{effort}"),
            "channel": ic_channel,
            "raw": res,
        }

    res = spawn_worker(title=cw["name"], brief=prompt, project=CLOUD_PROJECT_ID, role="worker", model_tier=tier, effort=effort, worker_id=cw["worker_id"], channel=ic_channel, dry_run=False)
    if res.get("ok"):
        conv_id = str(res.get("conversation_id") or "")
        with _pool_lock():
            data = _load_pool_unlocked()
            for slot in data["coworkers"]:
                if slot["worker_id"] == cw["worker_id"]:
                    if conv_id:
                        slot["conversation_id"] = conv_id
                    slot["model"] = str(res.get("resolved_model") or res.get("model") or "")
                    slot["tier"] = tier
                    slot["effort"] = effort
            _save_pool_unlocked(data)
    return {
        "ok": bool(res.get("ok")),
        "action": "spawn_persistent_tentacle",
        "index": cw["index"],
        "name": cw["name"],
        "worker_id": cw["worker_id"],
        "session_id": str(res.get("conversation_id") or cw["worker_id"]),
        "model": str(res.get("resolved_model") or res.get("model") or f"{tier}-{effort}"),
        "channel": ic_channel,
        "raw": res,
    }


def _update_tentacle_memory_and_ownership(
    idx: int,
    ticket_id: str,
    channel_id: str,
    git_plan: dict[str, Any],
    ticket_preview: str,
    answer: str,
    elapsed_s: float,
) -> None:
    clean_sum = core.redact_secrets(f"{ticket_preview[:120]} -> {answer[:160]}").replace("\n", " ")
    tdai_agent_id = ""
    name = f"Tentacle #{idx}"
    ws = TENTACLES_ROOT / f"tentacle-{idx}"
    with _pool_lock():
        data = _load_pool_unlocked()
        for cw in data["coworkers"]:
            if int(cw["index"]) == idx:
                name = cw["name"]
                tdai_agent_id = str(cw.get("tdai_agent_id") or "")
                ws = Path(cw["workspace"])
                rec = core.sanitize_ownership_record(
                    cw.get("ownership_record"),
                    ticket_id=ticket_id,
                    repo_key=str(git_plan.get("repo_key") or ""),
                    branch=str(git_plan.get("branch") or ""),
                    channel_id=channel_id,
                    summary_line=clean_sum,
                )
                cw["ownership_record"] = rec
                cw["ownership_summary"] = core.format_ownership_summary(rec)
                cw["active_branches"][ticket_id] = str(git_plan.get("branch") or "")
                recents = [x for x in (cw.get("recent_tickets") or []) if isinstance(x, str)]
                recents.append(clean_sum[:240])
                cw["recent_tickets"] = recents[-6:]
                cw["tickets_handled"] = int(cw.get("tickets_handled") or 0) + 1
                cw["last_used_at"] = _now_iso()
                break
        _save_pool_unlocked(data)

    ws.mkdir(parents=True, exist_ok=True)
    with (ws / "journal-delta.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "at": _now_iso(),
                    "tentacle": name,
                    "journal_slug": f"jarvis-tentacle-{idx}-context",
                    "ticket_id": ticket_id,
                    "repo_key": git_plan.get("repo_key"),
                    "branch": git_plan.get("branch"),
                    "elapsed_s": elapsed_s,
                    "summary": core.redact_secrets(answer)[:500],
                },
                ensure_ascii=False,
            )
            + "\n"
        )
    _write_tentacle_tdai(tdai_agent_id, name, ticket_id, f"[RESOLVED {elapsed_s}s branch={git_plan.get('branch')}] {clean_sum}")
    if cns is not None:
        try:
            cns.write_cns_event(
                source=f"cloud-tentacle-{idx}",
                ticket_id=ticket_id,
                text=f"[{name} CLOUD {elapsed_s}s repo={git_plan.get('repo_key')} branch={git_plan.get('branch')}] {answer[:450]}",
                tags=f"kraken_cloud_tentacle,tentacle_{idx},jam_agy",
            )
        except Exception as exc:
            TELEMETRY.emit("cns", "WRITE_EVENT_FAILED", str(exc), ticket_id=ticket_id, worker_id=f"kraken-tentacle-{idx}")


def _is_progress_message(subject: str, body: str) -> bool:
    if (subject or "").strip().lower() in ("progress", "heartbeat", "status", "keepalive"):
        return True
    b_up = (body or "").lstrip().upper()
    return b_up.startswith("[PROGRESS]") or b_up.startswith("[HEARTBEAT]") or b_up.startswith("[STATUS]")


def _probe_cloud_worker_liveness(base_url: str, token: str, worker_id: str, conversation_id: str) -> tuple[bool, bool, str]:
    now = time.time()
    identities = {x for x in (worker_id.strip(), conversation_id.strip()) if x}
    if not identities or http_json is None:
        return False, False, "no_identity_or_http"
    try:
        code, resp = http_json(base_url, token, "GET", "/intercom/sessions", timeout=6.0)
        if code == 200 and isinstance(resp, dict):
            for s in (resp.get("sessions") or []):
                sid = str(s.get("session_id") or "")
                if sid in identities or any(ident in sid for ident in identities):
                    hb = float(s.get("last_heartbeat_ts") or 0)
                    if hb > 0 and (now - hb) <= HEARTBEAT_FRESH_SEC:
                        return True, False, f"intercom_hb_age={int(now - hb)}s"
    except Exception as exc:
        TELEMETRY.emit("liveness", "INTERCOM_PROBE_FAILED", str(exc), worker_id=worker_id, level="WARN")
    if cloud_fleet is not None:
        try:
            fl = cloud_fleet()
            for s in (fl.get("sessions") or fl.get("fleet") or []):
                wid = str(s.get("worker_id") or "")
                cid = str(s.get("conversation_id") or s.get("session_id") or "")
                if wid in identities or cid in identities:
                    st = str(s.get("state") or "").strip().lower()
                    if st == "dead":
                        return False, True, "do_state=dead"
                    hb_raw = s.get("last_heartbeat_at")
                    hb_ts = float(hb_raw) / 1000.0 if isinstance(hb_raw, (int, float)) and hb_raw > 1e11 else float(hb_raw or 0)
                    if hb_ts > 0 and (now - hb_ts) <= HEARTBEAT_FRESH_SEC:
                        return True, False, f"do_hb_age={int(now - hb_ts)}s state={st}"
                    if st in ("working", "booting", "spawning", "reviewing"):
                        return True, False, f"do_state={st}"
        except Exception as exc:
            TELEMETRY.emit("liveness", "DO_FLEET_PROBE_FAILED", str(exc), worker_id=worker_id, level="WARN")
    return False, False, "quiet"


def _snapshot_channel_head_seq(channel: str) -> int:
    if resolve_connection is None or http_json is None:
        return 0
    try:
        base_url, token = resolve_connection("", target="bridge")
        qs = urllib.parse.urlencode({"session_id": "kraken-host-collector", "channel": channel, "after_seq": 0, "wait_sec": 0})
        code, resp = http_json(base_url, token, "GET", f"/intercom/poll?{qs}", timeout=6.0)
        if code == 200 and isinstance(resp, dict):
            return int(resp.get("head_seq") or resp.get("next_after_seq") or 0)
    except Exception as exc:
        TELEMETRY.emit("intercom", "HEAD_SEQ_SNAPSHOT_FAILED", str(exc), level="WARN")
    return 0


def poll_cloud_answer(
    channel: str,
    timeout_sec: int = 0,
    *,
    worker_id: str = "",
    conversation_id: str = "",
    tickets_db: Path | None = None,
    ticket_id: str = "",
    idle_stale_sec: int = DEFAULT_IDLE_STALE_SEC,
    initial_after_seq: int = 0,
) -> dict[str, Any]:
    if resolve_connection is None or http_json is None:
        return {"ok": False, "error": "INTERCOM_TRANSPORT_UNAVAILABLE", "answer": ""}
    base_url, token = resolve_connection("", target="bridge")
    started = time.time()
    last_activity_ts = started
    last_liveness_probe_ts = started
    hard_deadline = (started + timeout_sec) if (timeout_sec and timeout_sec > 0) else 0.0
    after_seq = max(0, int(initial_after_seq or 0))

    while True:
        now = time.time()
        if hard_deadline > 0.0 and now >= hard_deadline:
            return {"ok": False, "error": f"CLOUD_COLLECTOR_HARD_CAP_{timeout_sec}s", "answer": ""}
        poll_wait = 20
        if idle_stale_sec > 0:
            poll_wait = max(1, min(poll_wait, int(idle_stale_sec)))
        if hard_deadline > 0.0:
            poll_wait = max(1, min(poll_wait, int(hard_deadline - now)))
        try:
            qs = urllib.parse.urlencode({"session_id": "kraken-host-collector", "channel": channel, "after_seq": after_seq, "wait_sec": poll_wait})
            code, resp = http_json(base_url, token, "GET", f"/intercom/poll?{qs}", timeout=float(poll_wait + 10))
            if code == 200 and isinstance(resp, dict):
                for m in (resp.get("messages") or resp.get("items") or []):
                    seq = int(m.get("seq") or 0)
                    if seq > after_seq:
                        after_seq = seq
                    sender = str(m.get("from_session") or "")
                    subject = str(m.get("subject") or "")
                    body = str(m.get("body") or m.get("message") or "").strip()
                    if sender == "kraken-host-collector" or not body:
                        continue
                    last_activity_ts = time.time()
                    if _is_progress_message(subject, body):
                        continue
                    if len(body) >= 10:
                        return {"ok": True, "answer": body}
        except Exception as exc:
            TELEMETRY.emit("intercom", "POLL_ERROR", str(exc), ticket_id=ticket_id, worker_id=worker_id, level="WARN")
            time.sleep(2.0)

        now = time.time()
        if (now - last_liveness_probe_ts) >= LIVENESS_PROBE_INTERVAL_SEC:
            last_liveness_probe_ts = now
            if tickets_db is not None and ticket_id:
                if _lookup_ticket_meta(tickets_db, ticket_id).get("status") == "resolved":
                    return {"ok": True, "already_resolved": True, "answer": ""}
            alive, dead, detail = _probe_cloud_worker_liveness(base_url, token, worker_id, conversation_id)
            if dead:
                return {"ok": False, "error": f"CLOUD_WORKER_DEAD:{detail}", "answer": ""}
            if alive:
                last_activity_ts = now
        if idle_stale_sec > 0 and (now - last_activity_ts) >= idle_stale_sec:
            return {"ok": False, "error": f"CLOUD_WORKER_IDLE_STALE_{idle_stale_sec}s", "answer": ""}


def _execute_slot_item(
    idx: int,
    *,
    ticket_id: str,
    ticket_file: Path,
    tier: str,
    effort: str,
    tickets_db: Path,
    sync_file: Path,
    timeout_sec: int,
    idle_stale_sec: int = DEFAULT_IDLE_STALE_SEC,
    dry_run: bool = False,
    allow_reopen: bool = False,
    git_plan: dict[str, Any] | None = None,
    worker_exec_fn: Any = None,
) -> dict[str, Any]:
    started = time.time()
    formatted = ticket_file.read_text(encoding="utf-8", errors="replace") if ticket_file.is_file() else ""
    with _pool_lock():
        data = _load_pool_unlocked()
        cw = next(s for s in data["coworkers"] if int(s["index"]) == idx)
        slot_snapshot = dict(cw)

    raw_without_mount = formatted.split("=== [CONTEXT_FABRIC_MOUNT] ===", 1)[0].strip()
    latest_query = _extract_latest_reply(raw_without_mount)[:500]
    tmeta = _lookup_ticket_meta(tickets_db, ticket_id)
    ch_id = tmeta.get("channel_id", "")
    ch_name = tmeta.get("channel_name", "")
    active_git_plan = git_plan or core.plan_git_branch(idx, ticket_id, raw_without_mount or formatted)

    # Atomic CAS ticket claim (prevents double-execution races like dc_1798373004642_7432!)
    cas_res = {"ok": True, "skipped": True}
    if not dry_run and tickets_db.is_file():
        cas_res = core.cas_claim_ticket(
            tickets_db,
            ticket_id,
            slot_snapshot["worker_id"],
            idx,
            branch_name=active_git_plan["branch"],
            repo_key=active_git_plan["repo_key"],
            allow_reopen=allow_reopen,
            telemetry=TELEMETRY,
        )
        if not cas_res.get("ok"):
            return {
                "ok": cas_res.get("code") == "CAS_ALREADY_RESOLVED",
                "skipped_by_cas": True,
                "cas": cas_res,
                "index": idx,
                "name": slot_snapshot["name"],
                "worker_id": slot_snapshot["worker_id"],
                "ticket_id": ticket_id,
            }

    try:
        # Lossless 5-Brain Handoff Manifest v2 (NO force_steal, NO 2K/6.5K blind slicing!)
        bridge_url = os.environ.get("JARVIS_BRIDGE_BASE_URL", os.environ.get("LOCAL_BRIDGE_URL", "")).strip()
        bridge_tok = os.environ.get("LOCAL_BRIDGE_TOKEN", "").strip()

        def _fabric_fetch() -> dict[str, Any]:
            if _fabric is None or not ch_id:
                return {"ok": False, "code": "B1_FABRIC_UNAVAILABLE"}
            _fabric.ingest_event(
                channel_id=ch_id,
                channel_name=ch_name,
                ticket_id=ticket_id,
                author_id="operator",
                author_name="operator",
                owner_bot_id="1477807558621270190",
                content=latest_query or raw_without_mount[:1200],
            )
            return _fabric.mount_context(
                channel_id=ch_id,
                ticket_id=ticket_id,
                agent_id=slot_snapshot["worker_id"],
                model_ctx=262144 if tier == "light" else 1000000,
                query=latest_query,
                channel_name=ch_name,
                force_steal=False,
                enable_tdai=True,
            )

        handoff = core.build_5brain_handoff_bundle(
            ticket_id=ticket_id,
            channel_id=ch_id,
            query=latest_query,
            raw_ticket=raw_without_mount or formatted,
            worker_id=slot_snapshot["worker_id"],
            arm_index=idx,
            journal_slug=slot_snapshot["journal_slug"],
            git_plan=active_git_plan,
            out_dir=Path(slot_snapshot["workspace"]) / "handoffs",
            model_ctx=262144 if tier == "light" else 1000000,
            fabric_fetcher=_fabric_fetch,
            tdai_fetcher=lambda: _read_tentacle_tdai(str(slot_snapshot.get("tdai_agent_id") or ""), latest_query, limit=8),
            cns_fetcher=(lambda: str(cns.read_cns_context(latest_query, limit=6).get("context_text") or "")) if cns is not None else None,
            bridge_base_url=bridge_url,
            bridge_token=bridge_tok,
            telemetry=TELEMETRY,
        )

        # Refuse dispatch only if Fabric explicitly detected an active sibling lease conflict!
        b1_fab = handoff["manifest"]["planes"]["brain1_fabric"]
        if isinstance(b1_fab, dict) and str(b1_fab.get("error") or "") == "LEASE_HELD_BY_OTHER_AGENT":
            TELEMETRY.emit("fabric", "LEASE_HELD_BY_OTHER_AGENT", str(b1_fab), ticket_id=ticket_id, worker_id=slot_snapshot["worker_id"])
            return {"ok": False, "error": "FABRIC_LEASE_HELD_BY_OTHER_AGENT", "detail": b1_fab, "index": idx, "ticket_id": ticket_id}

        turn_nonce = int(started * 1000)
        ic_channel = f"#kraken-{ticket_id}-t{turn_nonce}"
        pre_dispatch_seq = 0 if (dry_run or worker_exec_fn is not None) else _snapshot_channel_head_seq(ic_channel)
        prompt = _build_tentacle_prompt(slot_snapshot, ticket_id, raw_without_mount or formatted, ic_channel, handoff["digest_md"], active_git_plan)

        if worker_exec_fn is not None:
            # Test / embedded custom worker execution hook (real runtime function, zero sleeps/mocks in core)
            disp = {"ok": True, "action": "custom_worker_exec", "session_id": slot_snapshot["worker_id"], "model": f"{tier}-{effort}"}
            poll_res = worker_exec_fn(slot_snapshot, ticket_id, prompt, handoff, active_git_plan)
        else:
            disp = _dispatch_to_slot(slot_snapshot, ticket_id=ticket_id, prompt=prompt, tier=tier, effort=effort, ic_channel=ic_channel, dry_run=dry_run)
            if dry_run or not disp.get("ok"):
                return {**disp, "git_plan": active_git_plan, "handoff_manifest": handoff["manifest_path"]}
            poll_res = poll_cloud_answer(
                ic_channel,
                timeout_sec=timeout_sec,
                worker_id=str(slot_snapshot.get("worker_id") or ""),
                conversation_id=str(disp.get("session_id") or slot_snapshot.get("conversation_id") or ""),
                tickets_db=tickets_db,
                ticket_id=ticket_id,
                idle_stale_sec=idle_stale_sec,
                initial_after_seq=pre_dispatch_seq,
            )

        elapsed_s = round(time.time() - started, 2)
        if poll_res.get("already_resolved"):
            return {"ok": True, "already_resolved": True, "index": idx, "name": slot_snapshot["name"], "worker_id": slot_snapshot["worker_id"], "ticket_id": ticket_id, "elapsed_s": elapsed_s}

        answer = str(poll_res.get("answer") or "").strip()
        if not poll_res.get("ok") or not answer:
            return {"ok": False, "index": idx, "name": slot_snapshot["name"], "worker_id": slot_snapshot["worker_id"], "ticket_id": ticket_id, "error": str(poll_res.get("error") or "CLOUD_COLLECTOR_NO_ANSWER"), "elapsed_s": elapsed_s}

        sent = _post_discord_and_resolve(tickets_db, ticket_id, answer, worker_id=slot_snapshot["worker_id"])
        if sent.get("ok"):
            body_stored = str(sent.get("body_stored") or answer)
            _update_tentacle_memory_and_ownership(idx, ticket_id, ch_id, active_git_plan, raw_without_mount[:220] or formatted[:220], body_stored, elapsed_s)
            if _fabric is not None and ch_id:
                try:
                    _fabric.commit_resolution(
                        ticket_id=ticket_id,
                        agent_id=slot_snapshot["worker_id"],
                        outcome_card_md=body_stored[:4000],
                        channel_id=ch_id,
                        enable_tdai=True,
                        force=False,
                    )
                except Exception as exc:
                    TELEMETRY.emit("fabric", "COMMIT_RESOLUTION_FAILED", str(exc), ticket_id=ticket_id, worker_id=slot_snapshot["worker_id"])

        sync_file.parent.mkdir(parents=True, exist_ok=True)
        with sync_file.open("a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {
                        "at": _now_iso(),
                        "ticket_id": ticket_id,
                        "backend": "jam-agy-v3-cloud-only-octopus-cns-v2",
                        "tentacle": slot_snapshot["name"],
                        "worker_id": slot_snapshot["worker_id"],
                        "repo_key": active_git_plan["repo_key"],
                        "branch": active_git_plan["branch"],
                        "reuse_action": disp["action"],
                        "model": disp.get("model") or f"{tier}-{effort}",
                        "elapsed_s": elapsed_s,
                        "resolved": bool(sent.get("ok")),
                        "attachments_uploaded": sent.get("attachments_uploaded", []),
                        "chunks_sent": sent.get("chunks_sent", 0),
                        "handoff_manifest": handoff["manifest_path"],
                        "summary": core.redact_secrets(str(sent.get("body_stored") or answer))[:360] if sent.get("ok") else f"BLOCKED_OR_FAILED: {sent.get('error', 'unknown')}"[:360],
                        "consumed_by_primary": False,
                    }
                )
                + "\n"
            )
        return {
            "ok": bool(sent.get("ok")),
            "index": idx,
            "name": slot_snapshot["name"],
            "worker_id": slot_snapshot["worker_id"],
            "ticket_id": ticket_id,
            "action": disp["action"],
            "git_plan": active_git_plan,
            "handoff_manifest": handoff["manifest_path"],
            "elapsed_s": elapsed_s,
            "discord": sent,
        }
    finally:
        if not dry_run and cas_res.get("ok") and not cas_res.get("skipped") and tickets_db.is_file():
            # Only releases if still in CLAIMED state; RESOLVED stays RESOLVED
            meta_post = _lookup_ticket_meta(tickets_db, ticket_id)
            if meta_post.get("status") != "resolved":
                core.cas_release_ticket(tickets_db, ticket_id, slot_snapshot["worker_id"], final_state="RELEASED", telemetry=TELEMETRY)


def run_cloud_ticket(
    *,
    ticket_id: str,
    ticket_file: Path,
    tier: str = "light",
    effort: str = "high",
    forced_tentacle: int | None = None,
    tickets_db: Path = DEFAULT_TICKETS_DB,
    sync_file: Path = DEFAULT_SYNC_FILE,
    timeout_sec: int = 0,
    idle_stale_sec: int = DEFAULT_IDLE_STALE_SEC,
    dry_run: bool = False,
    allow_reopen: bool = False,
    explicit_repo: str = "",
    worker_exec_fn: Any = None,
) -> dict[str, Any]:
    formatted = ticket_file.read_text(encoding="utf-8", errors="replace") if ticket_file.is_file() else ""
    tmeta = _lookup_ticket_meta(tickets_db, ticket_id)
    if not dry_run and not allow_reopen and (tmeta.get("status") == "resolved" or tmeta.get("response_message_id")):
        return {"ok": True, "skipped_by_cas": True, "code": "CAS_ALREADY_RESOLVED", "ticket_id": ticket_id}

    ch_id = tmeta.get("channel_id", "")
    repo_key = (explicit_repo or "").strip() or core.detect_repo_key(formatted)

    with _pool_lock():
        data = _load_pool_unlocked()
        _reclaim_stale_unlocked(data["coworkers"], time.time())
        coworkers_copy = [dict(c) for c in data["coworkers"]]

    if forced_tentacle is not None and 1 <= forced_tentacle <= MAX_CLOUD_COWORKERS:
        target = next(c for c in coworkers_copy if int(c["index"]) == forced_tentacle)
        tier = str(target.get("tier") or tier)
        decision = {
            "ok": True,
            "stage": "direct_desk_assignment",
            "requested_tier": tier,
            "index": forced_tentacle,
            "name": target["name"],
            "tier": tier,
            "role_band": target.get("role_band", ""),
            "worker_id": target["worker_id"],
            "was_busy": target.get("state") == "BUSY",
            "will_queue": target.get("state") == "BUSY",
            "git_plan": core.plan_git_branch(forced_tentacle, ticket_id, formatted, explicit_repo=repo_key),
            "reason": f"Direct arm assignment -> {target['name']}",
        }
    else:
        decision = route_to_tentacle(ticket_id, formatted, coworkers_copy, requested_tier=tier, repo_key=repo_key)
    idx = int(decision["index"])
    git_plan = decision["git_plan"]

    if dry_run:
        res = _execute_slot_item(
            idx,
            ticket_id=ticket_id,
            ticket_file=ticket_file,
            tier=tier,
            effort=effort,
            tickets_db=tickets_db,
            sync_file=sync_file,
            timeout_sec=timeout_sec,
            idle_stale_sec=idle_stale_sec,
            dry_run=True,
            git_plan=git_plan,
        )
        res["routing"] = decision
        return res

    queued_instead = False
    already_active: dict[str, Any] | None = None
    with _pool_lock():
        data = _load_pool_unlocked()
        _reclaim_stale_unlocked(data["coworkers"], time.time())
        for existing in data["coworkers"]:
            if existing.get("state") == "BUSY" and existing.get("current_ticket_id") == ticket_id:
                already_active = {"index": existing["index"], "name": existing["name"], "worker_id": existing["worker_id"]}
                break
            if any(q.get("ticket_id") == ticket_id for q in (existing.get("queue") or [])):
                already_active = {"index": existing["index"], "name": existing["name"], "worker_id": existing["worker_id"], "queued": True}
                break
        if already_active is None:
            same_repo_busy = None
            if git_plan["repo_key"] and git_plan["repo_key"] != "general":
                for existing in data["coworkers"]:
                    if existing.get("state") == "BUSY" and str(existing.get("current_repo_key") or "") == git_plan["repo_key"]:
                        same_repo_busy = existing
                        break
            if same_repo_busy is not None:
                idx = int(same_repo_busy["index"])
                slot = same_repo_busy
                git_plan = core.plan_git_branch(idx, ticket_id, formatted, explicit_repo=git_plan["repo_key"])
                decision.update({
                    "stage": "stage0_repo_lock_serialize",
                    "index": idx,
                    "name": slot["name"],
                    "worker_id": slot["worker_id"],
                    "was_busy": True,
                    "will_queue": True,
                    "git_plan": git_plan,
                    "reason": f"Git repo `{git_plan['repo_key']}` locked on {slot['name']} — queued under lock to prevent collision",
                })
            else:
                slot = next(s for s in data["coworkers"] if int(s["index"]) == idx)
                can_repick = (
                    forced_tentacle is None
                    and decision.get("stage") in (
                        "stage2_fair_least_used",
                        "stage3_surge_spillover_to_medium",
                        "stage4_all_busy_queue",
                    )
                )
                if slot["state"] == "BUSY" and can_repick:
                    norm_tier = "medium" if str(tier or "light").strip().lower() == "medium" else "light"
                    tier_pool_lock = [c for c in data["coworkers"] if str(c.get("tier") or "light").lower() == norm_tier] or list(data["coworkers"])
                    alt = core.select_fair_idle_slot(tier_pool_lock)
                    if alt is None and ALLOW_TIER_SPILL and norm_tier == "light":
                        med_pool_lock = [c for c in data["coworkers"] if str(c.get("tier") or "").lower() == "medium"]
                        alt = core.select_fair_idle_slot(med_pool_lock)
                    if alt is not None:
                        slot = alt
                        idx = int(slot["index"])
                        git_plan = core.plan_git_branch(idx, ticket_id, formatted, explicit_repo=repo_key)
                        decision.update({
                            "index": idx,
                            "name": slot["name"],
                            "tier": slot.get("tier", norm_tier),
                            "role_band": slot.get("role_band", ""),
                            "worker_id": slot["worker_id"],
                            "was_busy": False,
                            "will_queue": False,
                            "git_plan": git_plan,
                            "reselected_under_lock": True,
                            "reason": f"Concurrent fan-out reassigned under lock -> idle {slot['name']}",
                        })
            if slot["state"] == "BUSY":
                slot.setdefault("queue", []).append(
                    {
                        "ticket_id": ticket_id,
                        "ticket_file": str(ticket_file),
                        "tier": tier,
                        "effort": effort,
                        "repo_key": git_plan["repo_key"],
                        "allow_reopen": allow_reopen,
                        "enqueued_at": _now_iso(),
                        "reason": decision["reason"],
                    }
                )
                queued_instead = True
            else:
                slot["state"] = "BUSY"
                slot["current_ticket_id"] = ticket_id
                slot["current_repo_key"] = git_plan["repo_key"]
                slot["current_branch"] = git_plan["branch"]
                slot["busy_since_ts"] = time.time()
                slot["collector_pid"] = os.getpid()
                slot["last_used_at"] = _now_iso()
                if ch_id and ch_id not in (slot.get("channels") or []):
                    slot.setdefault("channels", []).append(ch_id)
            _save_pool_unlocked(data)

    if already_active is not None:
        return {"ok": True, "dedup_already_assigned": True, **already_active, "routing": decision}
    if queued_instead:
        return {"ok": True, "queued_on_tentacle": True, "index": idx, "name": f"Tentacle #{idx}", "worker_id": f"kraken-tentacle-{idx}", "routing": decision}

    # Crash-safe drain loop: an exception on item K logs loudly, NEVER drops remaining queued items!
    results: list[dict[str, Any]] = []
    cur_item: dict[str, Any] = {
        "ticket_id": ticket_id,
        "ticket_file": str(ticket_file),
        "tier": tier,
        "effort": effort,
        "allow_reopen": allow_reopen,
        "git_plan": git_plan,
    }
    try:
        while True:
            try:
                step_res = _execute_slot_item(
                    idx,
                    ticket_id=str(cur_item["ticket_id"]),
                    ticket_file=Path(str(cur_item["ticket_file"])),
                    tier=str(cur_item.get("tier") or "light"),
                    effort=str(cur_item.get("effort") or "high"),
                    tickets_db=tickets_db,
                    sync_file=sync_file,
                    timeout_sec=timeout_sec,
                    idle_stale_sec=idle_stale_sec,
                    dry_run=False,
                    allow_reopen=bool(cur_item.get("allow_reopen", False)),
                    git_plan=cur_item.get("git_plan"),
                    worker_exec_fn=worker_exec_fn,
                )
            except Exception as item_exc:
                TELEMETRY.emit("arm_loop", "ITEM_EXECUTION_EXCEPTION", str(item_exc), ticket_id=str(cur_item["ticket_id"]), worker_id=f"kraken-tentacle-{idx}")
                step_res = {"ok": False, "index": idx, "ticket_id": str(cur_item["ticket_id"]), "error": str(item_exc)}
            results.append(step_res)

            with _pool_lock():
                data = _load_pool_unlocked()
                slot = next(s for s in data["coworkers"] if int(s["index"]) == idx)
                q = slot.get("queue") or []
                if q:
                    nxt = q.pop(0)
                    slot["queue"] = q
                    nxt_repo = str(nxt.get("repo_key") or "")
                    nxt_gp = core.plan_git_branch(idx, str(nxt["ticket_id"]), "", explicit_repo=nxt_repo)
                    slot["current_ticket_id"] = str(nxt["ticket_id"])
                    slot["current_repo_key"] = nxt_gp["repo_key"]
                    slot["current_branch"] = nxt_gp["branch"]
                    slot["busy_since_ts"] = time.time()
                    slot["collector_pid"] = os.getpid()
                    _save_pool_unlocked(data)
                    cur_item = {**nxt, "git_plan": nxt_gp}
                    continue
                slot["state"] = "IDLE"
                slot["current_ticket_id"] = ""
                slot["current_repo_key"] = ""
                slot["current_branch"] = ""
                slot["busy_since_ts"] = 0
                slot["collector_pid"] = 0
                _save_pool_unlocked(data)
                break
    finally:
        with _pool_lock():
            data = _load_pool_unlocked()
            slot = next(s for s in data["coworkers"] if int(s["index"]) == idx)
            if slot.get("collector_pid") == os.getpid():
                slot["state"] = "IDLE"
                slot["current_ticket_id"] = ""
                slot["current_repo_key"] = ""
                slot["current_branch"] = ""
                slot["busy_since_ts"] = 0
                slot["collector_pid"] = 0
                _save_pool_unlocked(data)

    first = dict(results[0])
    first["routing"] = decision
    if len(results) > 1:
        first["drained_followup_count"] = len(results) - 1
        first["drained_results"] = results[1:]
    return first


def run_batch_async(
    items: list[dict[str, Any]],
    *,
    tickets_db: Path = DEFAULT_TICKETS_DB,
    sync_file: Path = DEFAULT_SYNC_FILE,
    timeout_sec: int = 0,
    idle_stale_sec: int = DEFAULT_IDLE_STALE_SEC,
    dry_run: bool = False,
    worker_exec_fn: Any = None,
) -> dict[str, Any]:
    """True async parallel multi-agent fan-out across all 8 Kraken arms simultaneously."""
    if not items:
        return {"ok": True, "count": 0, "results": []}
    started = time.time()
    max_w = max(1, min(MAX_CLOUD_COWORKERS, len(items)))

    def _run_one(item: dict[str, Any]) -> dict[str, Any]:
        return run_cloud_ticket(
            ticket_id=str(item["ticket_id"]),
            ticket_file=Path(str(item["ticket_file"])),
            tier=str(item.get("tier") or "light"),
            effort=str(item.get("effort") or "high"),
            forced_tentacle=item.get("forced_tentacle"),
            tickets_db=tickets_db,
            sync_file=sync_file,
            timeout_sec=timeout_sec,
            idle_stale_sec=idle_stale_sec,
            dry_run=dry_run,
            allow_reopen=bool(item.get("allow_reopen", False)),
            explicit_repo=str(item.get("repo_key") or ""),
            worker_exec_fn=worker_exec_fn,
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_w) as pool:
        futs = [pool.submit(_run_one, it) for it in items]
        results = [f.result() for f in futs]

    # Drain any items queued behind busy arms/repo locks until every arm queue is empty!
    drained = drain_all_queues(
        tickets_db=tickets_db,
        sync_file=sync_file,
        timeout_sec=timeout_sec,
        idle_stale_sec=idle_stale_sec,
        dry_run=dry_run,
        worker_exec_fn=worker_exec_fn,
    )
    return {
        "ok": all(bool(r.get("ok")) for r in results) and bool(drained.get("ok")),
        "count": len(results),
        "elapsed_s": round(time.time() - started, 2),
        "results": results,
        "drained": drained,
    }


def drain_all_queues(
    *,
    tickets_db: Path = DEFAULT_TICKETS_DB,
    sync_file: Path = DEFAULT_SYNC_FILE,
    timeout_sec: int = 0,
    idle_stale_sec: int = DEFAULT_IDLE_STALE_SEC,
    dry_run: bool = False,
    worker_exec_fn: Any = None,
) -> dict[str, Any]:
    """Recover and execute any stranded queued tickets across idle arms in parallel."""
    pending: list[tuple[int, dict[str, Any]]] = []
    with _pool_lock():
        data = _load_pool_unlocked()
        _reclaim_stale_unlocked(data["coworkers"], time.time())
        for cw in data["coworkers"]:
            if cw.get("state") == "IDLE" and (cw.get("queue") or []):
                q = list(cw["queue"])
                cw["queue"] = []
                for it in q:
                    pending.append((int(cw["index"]), it))
        _save_pool_unlocked(data)
    if not pending:
        return {"ok": True, "drained_count": 0, "results": []}

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(MAX_CLOUD_COWORKERS, len(pending))) as pool:
        futs = [
            pool.submit(
                run_cloud_ticket,
                ticket_id=str(it["ticket_id"]),
                ticket_file=Path(str(it["ticket_file"])),
                tier=str(it.get("tier") or "light"),
                effort=str(it.get("effort") or "high"),
                forced_tentacle=idx,
                tickets_db=tickets_db,
                sync_file=sync_file,
                timeout_sec=timeout_sec,
                idle_stale_sec=idle_stale_sec,
                dry_run=dry_run,
                allow_reopen=bool(it.get("allow_reopen", False)),
                explicit_repo=str(it.get("repo_key") or ""),
                worker_exec_fn=worker_exec_fn,
            )
            for idx, it in pending
        ]
        results = [f.result() for f in futs]
    return {"ok": all(bool(r.get("ok")) for r in results), "drained_count": len(results), "results": results}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Octopus-Biology Multi-Agent Async Kraken Pool v2.0")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-roster")
    sub.add_parser("status")
    sub.add_parser("health")
    pcfg = sub.add_parser("configure")
    pcfg.add_argument("--tentacle", type=int, required=True, choices=range(1, MAX_CLOUD_COWORKERS + 1))
    pcfg.add_argument("--tier", choices=["light", "medium"], default=None)
    pcfg.add_argument("--effort", choices=["low", "medium", "high", "xhigh"], default=None)
    proute = sub.add_parser("route")
    proute.add_argument("--ticket-id", required=True)
    proute.add_argument("--text", required=True)
    proute.add_argument("--tier", default="light", choices=["light", "medium"])
    proute.add_argument("--repo", default="")
    pgit = sub.add_parser("git-plan")
    pgit.add_argument("--arm", type=int, default=1, choices=range(1, MAX_CLOUD_COWORKERS + 1))
    pgit.add_argument("--ticket-id", required=True)
    pgit.add_argument("--text", default="")
    pgit.add_argument("--repo", default="")
    phand = sub.add_parser("handoff")
    phand.add_argument("--ticket-id", required=True)
    phand.add_argument("--ticket-file", required=True)
    phand.add_argument("--arm", type=int, default=2, choices=range(1, MAX_CLOUD_COWORKERS + 1))
    phand.add_argument("--tickets-db", default=str(DEFAULT_TICKETS_DB))
    passign = sub.add_parser("assign")
    passign.add_argument("--tentacle", type=int, required=True, choices=range(1, MAX_CLOUD_COWORKERS + 1))
    passign.add_argument("--ticket-id", required=True)
    passign.add_argument("--ticket-file", required=True)
    passign.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh"])
    passign.add_argument("--dry-run", action="store_true")
    pr = sub.add_parser("run")
    pr.add_argument("--ticket-id", required=True)
    pr.add_argument("--ticket-file", required=True)
    pr.add_argument("--tier", default="light", choices=["light", "medium"])
    pr.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh"])
    pr.add_argument("--tickets-db", default=str(DEFAULT_TICKETS_DB))
    pr.add_argument("--sync-file", default=str(DEFAULT_SYNC_FILE))
    pr.add_argument("--timeout-sec", type=int, default=0)
    pr.add_argument("--idle-stale-sec", type=int, default=DEFAULT_IDLE_STALE_SEC)
    pr.add_argument("--allow-reopen", action="store_true")
    pr.add_argument("--repo", default="")
    pr.add_argument("--dry-run", action="store_true")
    pb = sub.add_parser("run-batch")
    pb.add_argument("--manifest", required=True)
    pb.add_argument("--tickets-db", default=str(DEFAULT_TICKETS_DB))
    pb.add_argument("--sync-file", default=str(DEFAULT_SYNC_FILE))
    pb.add_argument("--timeout-sec", type=int, default=0)
    pb.add_argument("--dry-run", action="store_true")
    pd = sub.add_parser("drain-queues")
    pd.add_argument("--tickets-db", default=str(DEFAULT_TICKETS_DB))
    pd.add_argument("--sync-file", default=str(DEFAULT_SYNC_FILE))
    pd.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    if args.cmd == "init-roster":
        res = init_roster()
    elif args.cmd == "status":
        res = pool_status()
    elif args.cmd == "health":
        res = {"ok": True, "telemetry": TELEMETRY.summary(), "schema_version": 4}
    elif args.cmd == "configure":
        res = configure_tentacle(args.tentacle, tier=args.tier, effort=args.effort)
    elif args.cmd == "route":
        with _pool_lock():
            data = _load_pool_unlocked()
            _reclaim_stale_unlocked(data["coworkers"], time.time())
            coworkers_copy = [dict(c) for c in data["coworkers"]]
        res = route_to_tentacle(args.ticket_id, args.text, coworkers_copy, requested_tier=args.tier, repo_key=args.repo)
    elif args.cmd == "git-plan":
        res = {"ok": True, **core.plan_git_branch(args.arm, args.ticket_id, args.text, explicit_repo=args.repo)}
    elif args.cmd == "handoff":
        tfile = Path(args.ticket_file)
        raw = tfile.read_text(encoding="utf-8", errors="replace") if tfile.is_file() else ""
        meta = _lookup_ticket_meta(Path(args.tickets_db), args.ticket_id)
        gp = core.plan_git_branch(args.arm, args.ticket_id, raw)
        res = core.build_5brain_handoff_bundle(
            ticket_id=args.ticket_id,
            channel_id=meta.get("channel_id", ""),
            query=_extract_latest_reply(raw)[:400],
            raw_ticket=raw,
            worker_id=f"kraken-tentacle-{args.arm}",
            arm_index=args.arm,
            journal_slug=f"jarvis-tentacle-{args.arm}-context",
            git_plan=gp,
            out_dir=TENTACLES_ROOT / f"tentacle-{args.arm}" / "handoffs",
            bridge_base_url=os.environ.get("LOCAL_BRIDGE_URL", ""),
            bridge_token=os.environ.get("LOCAL_BRIDGE_TOKEN", ""),
            telemetry=TELEMETRY,
        )
        res.pop("manifest", None)
    elif args.cmd == "assign":
        res = run_cloud_ticket(ticket_id=args.ticket_id, ticket_file=Path(args.ticket_file), effort=args.effort, forced_tentacle=args.tentacle, dry_run=args.dry_run)
    elif args.cmd == "run-batch":
        items = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
        res = run_batch_async(items, tickets_db=Path(args.tickets_db), sync_file=Path(args.sync_file), timeout_sec=args.timeout_sec, dry_run=args.dry_run)
    elif args.cmd == "drain-queues":
        res = drain_all_queues(tickets_db=Path(args.tickets_db), sync_file=Path(args.sync_file), dry_run=args.dry_run)
    else:
        res = run_cloud_ticket(
            ticket_id=args.ticket_id,
            ticket_file=Path(args.ticket_file),
            tier=args.tier,
            effort=args.effort,
            tickets_db=Path(args.tickets_db),
            sync_file=Path(args.sync_file),
            timeout_sec=args.timeout_sec,
            idle_stale_sec=args.idle_stale_sec,
            dry_run=args.dry_run,
            allow_reopen=args.allow_reopen,
            explicit_repo=args.repo,
        )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
