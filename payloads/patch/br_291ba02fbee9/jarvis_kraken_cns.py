#!/usr/bin/env python3
"""jarvis_kraken_cns.py — Dedicated Brain-1 TDAI Team (`Jarvis discord kraken CNS`) Octopus CNS Shared Memory.

v2.0 hardening (Octopus CNS Overhaul):
  - Zero silent `except Exception: pass` swallows (loud stderr diagnostics).
  - Defense-in-depth secret redaction via `kraken_octopus_core.redact_secrets` (AKIA/PEM/JWT/API_KEY=).
  - Per-line resilient JSONL tail parsing (1 corrupt line never drops healthy deltas).
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

try:
    import kraken_octopus_core as _octopus_core  # noqa: E402
except ImportError as _core_exc:
    sys.stderr.write(f"[jarvis_kraken_cns] WARN core_unavailable: {_core_exc}\n")
    _octopus_core = None  # type: ignore[assignment]

TDAI_SCRIPTS = "/home/leviathan/.gemini/config/plugins/tencentdb-memory/scripts"
if TDAI_SCRIPTS not in sys.path:
    sys.path.insert(0, TDAI_SCRIPTS)

import tencentdb_client  # noqa: E402

KRAKEN_TEAM_META_PATH = Path(
    os.environ.get(
        "JARVIS_KRAKEN_TDAI_META",
        "/home/leviathan/.gemini/config/state/tdai-kraken-team.json",
    )
).expanduser()
KRAKEN_TEAM_NAME = "Jarvis discord kraken CNS"
KRAKEN_AGENT_NAME = "Jarvis discord kraken CNS"
SYNC_JSONL_PATH = Path("/home/leviathan/.omp/run/jarvis-inbox/tentacle-sync.jsonl")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _scrub(text: str) -> str:
    out = tencentdb_client.redact(text)
    if _octopus_core is not None:
        out = _octopus_core.redact_secrets(out)
    return out


def _post_tdai(cfg: dict[str, Any], path: str, body: dict[str, Any], timeout: float = 10.0) -> dict[str, Any]:
    key = Path(cfg["admin_key_file"]).expanduser().read_text(encoding="utf-8").strip()
    core = str(cfg["core"]).rstrip("/")
    svc = str(cfg.get("service_id") or "default")
    req = urllib.request.Request(
        core + path,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
            "x-tdai-user-key": key,
            "x-tdai-service-id": svc,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def ensure_kraken_team(force_refresh: bool = False) -> dict[str, Any]:
    """Ensure dedicated `Jarvis discord kraken CNS` TDAI team & CNS agent exist on :8420."""
    if not force_refresh and KRAKEN_TEAM_META_PATH.is_file():
        try:
            meta = json.loads(KRAKEN_TEAM_META_PATH.read_text(encoding="utf-8"))
            if meta.get("team_id") and meta.get("agent_id") and meta.get("core"):
                return {"ok": True, **meta}
        except Exception as exc:
            sys.stderr.write(f"[jarvis_kraken_cns] WARN meta_cache_read_failed: {exc}\n")

    base_cfg = tencentdb_client.load_config()
    user_id = str(base_cfg["user_id"])

    team_id = ""
    listed = _post_tdai(base_cfg, "/v3/meta/team/list", {"user_id": user_id})
    d = listed.get("data") or {}
    teams = d.get("items") or d.get("teams") or d.get("list") or []
    for t in teams:
        if isinstance(t, dict) and str(t.get("name") or "").strip().lower() in (
            KRAKEN_TEAM_NAME.lower(),
            "jarvis discord kraken",
        ):
            team_id = str(t.get("team_id") or t.get("id") or "")
            if str(t.get("name") or "").strip() != KRAKEN_TEAM_NAME:
                try:
                    _post_tdai(
                        base_cfg,
                        "/v3/meta/team/update",
                        {"team_id": team_id, "owner_user_id": user_id, "name": KRAKEN_TEAM_NAME},
                    )
                except Exception as exc:
                    sys.stderr.write(f"[jarvis_kraken_cns] WARN team_rename_failed: {exc}\n")
            break

    if not team_id:
        created = _post_tdai(
            base_cfg,
            "/v3/meta/team/create",
            {
                "name": KRAKEN_TEAM_NAME,
                "owner_user_id": user_id,
                "description": "Dedicated Octopus CNS shared context window owned by JARVIS Admin (Neon XHigh) and all concurrent Kraken tentacles (dynamic Light XHigh).",
            },
        )
        cd = created.get("data") or {}
        team_id = str(cd.get("team_id") or cd.get("id") or "")
        if not team_id:
            return {"ok": False, "error": f"TDAI_TEAM_CREATE_FAILED: {str(created)[:300]}"}

    agent_id = ""
    alisted = _post_tdai(
        base_cfg,
        "/v3/meta/agent/list",
        {"team_id": team_id, "owner_user_id": user_id, "page_num": 1, "page_size": 100},
    )
    ad = alisted.get("data") or {}
    agents = ad.get("agents") or ad.get("items") or ad.get("list") or []
    for a in agents:
        if isinstance(a, dict) and str(a.get("name") or "").strip().lower() == KRAKEN_AGENT_NAME.lower():
            agent_id = str(a.get("agent_id") or a.get("id") or "")
            break

    if not agent_id:
        acreated = _post_tdai(
            base_cfg,
            "/v3/meta/agent/create",
            {
                "team_id": team_id,
                "name": KRAKEN_AGENT_NAME,
                "owner_user_id": user_id,
                "description": "Shared Octopus CNS memory plane across Primary Neon and all autonomous Kraken tentacles.",
            },
        )
        acd = acreated.get("data") or {}
        agent_id = str(acd.get("agent_id") or acd.get("id") or "")
        if not agent_id:
            return {"ok": False, "error": f"TDAI_AGENT_CREATE_FAILED: {str(acreated)[:300]}"}

    meta = {
        "team_id": team_id,
        "team_name": KRAKEN_TEAM_NAME,
        "agent_id": agent_id,
        "agent_name": KRAKEN_AGENT_NAME,
        "user_id": user_id,
        "core": str(base_cfg["core"]).rstrip("/"),
        "service_id": str(base_cfg.get("service_id") or "default"),
        "admin_key_file": str(base_cfg["admin_key_file"]),
        "updated_at": _now_iso(),
    }
    KRAKEN_TEAM_META_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = KRAKEN_TEAM_META_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, KRAKEN_TEAM_META_PATH)
    return {"ok": True, **meta}


def write_cns_event(source: str, ticket_id: str, text: str, tags: str = "") -> dict[str, Any]:
    """Store a concise CNS sync event in the dedicated `Jarvis discord kraken CNS` TDAI team."""
    meta = ensure_kraken_team()
    if not meta.get("ok"):
        return meta
    clean = _scrub(text)[:1800]
    tag_list = [t.strip() for t in f"kraken_cns,{source},{ticket_id},{tags}".split(",") if t.strip()]
    msg_content = f"[{_now_iso()} | src={source} | ticket={ticket_id} | tags={','.join(tag_list)}]\n{clean}"
    day_bucket = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    payload = {
        "team_id": meta["team_id"],
        "agent_id": meta["agent_id"],
        "user_id": meta["user_id"],
        "session_id": f"kraken-cns-{meta['team_id']}-{day_bucket}",
        "messages": [{"role": "assistant", "content": msg_content}],
    }
    resp = _post_tdai(meta, "/v3/conversation/add", payload, timeout=10.0)
    data = resp.get("data") or {}
    ids = data.get("accepted_ids") or data.get("message_ids") or []
    ok = bool(resp.get("code") in (0, 200, None) and (ids or data.get("status") == "ok" or resp.get("ok") is True))
    return {
        "ok": ok,
        "team_id": meta["team_id"],
        "team_name": meta["team_name"],
        "agent_id": meta["agent_id"],
        "accepted_ids": ids,
        "raw_code": resp.get("code"),
    }


def read_cns_context(query: str, limit: int = 6) -> dict[str, Any]:
    """Recall shared swarm context from `Jarvis discord kraken CNS` TDAI team + recent tentacle-sync.jsonl."""
    meta = ensure_kraken_team()
    tdai_items: list[str] = []
    if meta.get("ok"):
        q = (query or "recent kraken discord swarm tasks")[:400]

        def _search_ep(ep: str) -> list[str]:
            out: list[str] = []
            try:
                resp = _post_tdai(
                    meta,
                    ep,
                    {
                        "team_id": meta["team_id"],
                        "agent_id": meta["agent_id"],
                        "user_id": meta["user_id"],
                        "query": q,
                        "limit": limit,
                    },
                    timeout=3.5,
                )
                data = resp.get("data") or {}
                rows = data.get("items") or data.get("memories") or data.get("results") or data.get("messages") or []
                for r in rows[:limit]:
                    if isinstance(r, dict):
                        txt = str(r.get("content") or r.get("memory") or r.get("fact") or r.get("text") or "").strip()
                        if txt:
                            out.append(txt[:360])
            except Exception as exc:
                sys.stderr.write(f"[jarvis_kraken_cns] WARN search {ep}: {exc}\n")
            return out

        with ThreadPoolExecutor(max_workers=2) as pool:
            for batch in pool.map(_search_ep, ("/v3/conversation/search", "/v3/atomic/search")):
                for item in batch:
                    if item not in tdai_items:
                        tdai_items.append(item)

    recent_jsonl: list[str] = []
    if SYNC_JSONL_PATH.is_file():
        try:
            lines = SYNC_JSONL_PATH.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
        except OSError as exc:
            sys.stderr.write(f"[jarvis_kraken_cns] WARN sync_jsonl_read_failed: {exc}\n")
            lines = []
        for idx, ln in enumerate(lines, start=1):
            if not ln.strip():
                continue
            try:
                rec = json.loads(ln)
            except json.JSONDecodeError as exc:
                sys.stderr.write(f"[jarvis_kraken_cns] WARN sync_jsonl_corrupt_line_{idx}: {exc}\n")
                continue
            recent_jsonl.append(
                f"- {rec.get('at','?')} ticket={rec.get('ticket_id','?')} model={rec.get('model','?')} resolved={rec.get('resolved')} :: {str(rec.get('summary',''))[:220]}"
            )
    blocks: list[str] = []
    if tdai_items:
        blocks.append("TDAI TEAM `Jarvis Discord Kraken`:\n" + "\n".join(f"- {x}" for x in tdai_items))
    if recent_jsonl:
        blocks.append("RECENT TENTACLE DELTAS:\n" + "\n".join(recent_jsonl))
    return {
        "ok": bool(meta.get("ok")),
        "team_id": meta.get("team_id", ""),
        "team_name": meta.get("team_name", KRAKEN_TEAM_NAME),
        "agent_id": meta.get("agent_id", ""),
        "tdai_hits": len(tdai_items),
        "jsonl_hits": len(recent_jsonl),
        "context_text": "\n\n".join(blocks),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    pe = sub.add_parser("ensure")
    pe.add_argument("--force-refresh", action="store_true")
    pw = sub.add_parser("write")
    pw.add_argument("--source", default="jarvis-admin")
    pw.add_argument("--ticket-id", default="general")
    pw.add_argument("--text", required=True)
    pw.add_argument("--tags", default="")
    pr = sub.add_parser("recall")
    pr.add_argument("--query", default="recent kraken swarm tasks")
    pr.add_argument("--limit", type=int, default=6)
    args = ap.parse_args(argv)

    if args.cmd == "ensure":
        res = ensure_kraken_team(force_refresh=bool(getattr(args, "force_refresh", False)))
    elif args.cmd == "write":
        res = write_cns_event(args.source, args.ticket_id, args.text, args.tags)
    else:
        res = read_cns_context(args.query, args.limit)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
