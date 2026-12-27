#!/usr/bin/env python3
"""kraken_octopus_core.py — Modular Octopus-Biology CNS Kernel for Kraken Cloud Pool.

Maps real Octopus neurobiology cleanly onto production software primitives:
  - Central Brain (Primary Neon): policy, sealed PRs, strictly locked host edits.
  - Brachial Nerve Ring (this module + Paragon :8090): fast parallel reflex routing,
    atomic SQLite CAS claims, git-branch collision guard, advisory locks, 5-Brain
    lossless handoff manifests, and loud structured telemetry (0 silent swallows).
  - Peripheral Arm Brains (Tentacles #1..#8): independent async execution returning
    typed `{body, attachments[], journal_delta, decision_proposals[]}` envelopes.

Zero external dependencies beyond Python 3.12 stdlib (safe on both host & Cloud VMs).
"""
from __future__ import annotations

import concurrent.futures
import json
import mimetypes
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


# Deterministic wire-format patterns only (NOT semantic intent classifiers — FIC-AX-04).
_TICKET_SUFFIX_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_REPO_URL_RE = re.compile(r"github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)")
_REPO_NAME_HINT_RE = re.compile(
    r"\b(antigravity-cloud-factory|antigravity-bridge|antigravity-agi|JARVIS_DISCORD|"
    r"afmc-v2|antigravity-codemode|bloodshot|jesl-v3-kernel|mpse-pbt-kernel|"
    r"plutus-vision-evolved|psychoscript-runtime|epoch-seal)\b"
)
_SAFE_URL_RE = re.compile(r"https?://[^\s<>()]+")
_SECRET_REDACT_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile("-----BEGIN [A-Z0-9 ]*" + "PRIVATE KEY-----[\\s\\S]*?-----END [A-Z0-9 ]*" + "PRIVATE KEY-----"), "[REDACTED_PEM]"),
    (re.compile("-----BEGIN [A-Z0-9 ]*" + "PRIVATE KEY-----"), "[REDACTED_PEM_HDR]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}"), "Bearer [REDACTED]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"), "[REDACTED_JWT]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\b(?:sk|ghp|gho|glpat|xoxb|xoxp|AIza)[A-Za-z0-9_-]{16,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\b[MN][A-Za-z0-9_-]{23,28}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,38}\b"), "[REDACTED_DISCORD_TOKEN]"),
    (re.compile(r"(?i)\b(TOKEN|SECRET|PASSWORD|PASSWD|API[_-]?KEY|AUTHORIZATION|X-TDAI-USER-KEY)\b\s*[:=]\s*[^\s'\"]+"), r"\1=[REDACTED]"),
]
_DENY_UPLOAD_NAME_RE = re.compile(
    r"(?i)(?:^\.env(?:\.|$)|\.(?:key|pem|p12|pfx|discord-token|netrc|npmrc|pypirc|git-credentials|pgpass)$|"
    r"(?:credentials|oauth_tokens?|secrets?)\.json$)"
)


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def redact_secrets(text: str) -> str:
    out = str(text or "")
    for pat, repl in _SECRET_REDACT_PATTERNS:
        out = pat.sub(repl, out)
    return out


class TelemetryLog:
    """Thread-safe loud error & event telemetry replacing silent `except: pass` swallows."""

    def __init__(self, log_path: Path | None = None) -> None:
        env_path = os.environ.get("JARVIS_KRAKEN_TELEMETRY_PATH", "").strip()
        self.log_path = log_path or (
            Path(env_path).expanduser()
            if env_path
            else Path("/home/leviathan/.omp/run/jarvis-inbox/kraken-telemetry.jsonl")
        )
        self._lock = threading.Lock()
        self._counts: dict[str, int] = {}
        self._recent: list[dict[str, Any]] = []

    def emit(
        self,
        component: str,
        code: str,
        error: str,
        *,
        ticket_id: str = "",
        worker_id: str = "",
        level: str = "ERROR",
    ) -> dict[str, Any]:
        clean_err = redact_secrets(str(error or ""))[:500]
        rec = {
            "at": now_iso(),
            "level": level,
            "component": component,
            "code": code,
            "ticket_id": ticket_id,
            "worker_id": worker_id,
            "error": clean_err,
        }
        with self._lock:
            key = f"{component}:{code}"
            self._counts[key] = self._counts.get(key, 0) + 1
            self._recent.append(rec)
            self._recent = self._recent[-50:]
        sys.stderr.write(
            f"[kraken-cns:{level}] {component}:{code}"
            f"{f' tid={ticket_id}' if ticket_id else ''}"
            f"{f' wid={worker_id}' if worker_id else ''}: {clean_err}\n"
        )
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError as io_exc:
            sys.stderr.write(f"[kraken-cns:WARN] telemetry_write_failed: {io_exc}\n")
        return rec

    def summary(self) -> dict[str, Any]:
        with self._lock:
            return {
                "total_events": sum(self._counts.values()),
                "counts": dict(sorted(self._counts.items())),
                "recent": list(self._recent[-10:]),
                "log_path": str(self.log_path),
            }


def ensure_cas_schema(con: sqlite3.Connection) -> None:
    """Ensure idempotent ticket CAS claim table exists alongside `tickets`."""
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS kraken_ticket_leases (
            ticket_id TEXT PRIMARY KEY,
            worker_id TEXT NOT NULL,
            arm_index INTEGER NOT NULL DEFAULT 0,
            branch_name TEXT NOT NULL DEFAULT '',
            repo_key TEXT NOT NULL DEFAULT '',
            lease_version INTEGER NOT NULL DEFAULT 1,
            claimed_at TEXT NOT NULL,
            expires_at REAL NOT NULL,
            state TEXT NOT NULL DEFAULT 'CLAIMED'
        )
        """
    )


def cas_claim_ticket(
    db_path: Path,
    ticket_id: str,
    worker_id: str,
    arm_index: int,
    *,
    branch_name: str = "",
    repo_key: str = "",
    lease_ttl_sec: int = 1800,
    allow_reopen: bool = False,
    telemetry: TelemetryLog | None = None,
) -> dict[str, Any]:
    """Atomically claim `ticket_id` via SQLite BEGIN IMMEDIATE (kills double-run races like dc_7432)."""
    if not db_path.is_file():
        if telemetry:
            telemetry.emit("cas", "TICKETS_DB_MISSING", str(db_path), ticket_id=ticket_id, worker_id=worker_id)
        return {"ok": False, "code": "TICKETS_DB_MISSING", "ticket_id": ticket_id}

    now_ts = time.time()
    expires_ts = now_ts + max(60, min(86400, int(lease_ttl_sec)))
    now_s = now_iso()
    con = sqlite3.connect(str(db_path), timeout=10.0, isolation_level=None)
    try:
        con.execute("PRAGMA busy_timeout=5000")
        con.execute("BEGIN IMMEDIATE")
        ensure_cas_schema(con)

        row = con.execute(
            "SELECT status, COALESCE(response_message_id, ''), COALESCE(resolved_at, '') FROM tickets WHERE ticket_id = ?",
            (ticket_id,),
        ).fetchone()
        if row is not None:
            status_val, resp_mid, resolved_at = str(row[0] or "").lower(), str(row[1] or ""), str(row[2] or "")
            if not allow_reopen and (status_val == "resolved" or resp_mid):
                con.execute("ROLLBACK")
                return {
                    "ok": False,
                    "code": "CAS_ALREADY_RESOLVED",
                    "ticket_id": ticket_id,
                    "status": status_val,
                    "response_message_id": resp_mid,
                    "resolved_at": resolved_at,
                }

        lease = con.execute(
            "SELECT worker_id, arm_index, lease_version, expires_at, state FROM kraken_ticket_leases WHERE ticket_id = ?",
            (ticket_id,),
        ).fetchone()
        if lease is not None:
            cur_wid, cur_idx, cur_ver, cur_exp, cur_state = (
                str(lease[0]),
                int(lease[1]),
                int(lease[2]),
                float(lease[3]),
                str(lease[4]),
            )
            is_live_other = cur_state == "CLAIMED" and cur_wid != worker_id and cur_exp > now_ts
            if is_live_other:
                con.execute("ROLLBACK")
                return {
                    "ok": False,
                    "code": "CAS_LEASED_BY_OTHER",
                    "ticket_id": ticket_id,
                    "holder": cur_wid,
                    "holder_index": cur_idx,
                    "lease_version": cur_ver,
                }
            new_ver = cur_ver + 1
            con.execute(
                """
                UPDATE kraken_ticket_leases
                SET worker_id=?, arm_index=?, branch_name=?, repo_key=?,
                    lease_version=?, claimed_at=?, expires_at=?, state='CLAIMED'
                WHERE ticket_id=?
                """,
                (worker_id, arm_index, branch_name, repo_key, new_ver, now_s, expires_ts, ticket_id),
            )
        else:
            new_ver = 1
            con.execute(
                """
                INSERT INTO kraken_ticket_leases(
                    ticket_id, worker_id, arm_index, branch_name, repo_key,
                    lease_version, claimed_at, expires_at, state
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'CLAIMED')
                """,
                (ticket_id, worker_id, arm_index, branch_name, repo_key, new_ver, now_s, expires_ts),
            )
        con.execute("COMMIT")
        return {
            "ok": True,
            "ticket_id": ticket_id,
            "worker_id": worker_id,
            "arm_index": arm_index,
            "branch_name": branch_name,
            "repo_key": repo_key,
            "lease_version": new_ver,
            "expires_at": expires_ts,
        }
    except sqlite3.Error as exc:
        try:
            con.execute("ROLLBACK")
        except sqlite3.Error as rb_exc:
            sys.stderr.write(f"[kraken-cns:WARN] cas_rollback_failed: {rb_exc}\n")
        if telemetry:
            telemetry.emit("cas", "CAS_SQLITE_ERROR", str(exc), ticket_id=ticket_id, worker_id=worker_id)
        return {"ok": False, "code": "CAS_SQLITE_ERROR", "error": str(exc)}
    finally:
        con.close()


def cas_release_ticket(
    db_path: Path,
    ticket_id: str,
    worker_id: str,
    *,
    final_state: str = "RELEASED",
    telemetry: TelemetryLog | None = None,
) -> dict[str, Any]:
    """Release or mark resolved ONLY if `worker_id` holds the lease."""
    if not db_path.is_file():
        return {"ok": False, "code": "TICKETS_DB_MISSING"}
    con = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None)
    try:
        con.execute("BEGIN IMMEDIATE")
        ensure_cas_schema(con)
        cur = con.execute(
            "UPDATE kraken_ticket_leases SET state=?, expires_at=? WHERE ticket_id=? AND worker_id=?",
            (final_state, time.time(), ticket_id, worker_id),
        )
        changed = cur.rowcount
        con.execute("COMMIT")
        return {"ok": changed > 0, "changed": changed, "state": final_state}
    except sqlite3.Error as exc:
        try:
            con.execute("ROLLBACK")
        except sqlite3.Error as rb_exc:
            sys.stderr.write(f"[kraken-cns:WARN] cas_release_rollback_failed: {rb_exc}\n")
        if telemetry:
            telemetry.emit("cas", "CAS_RELEASE_ERROR", str(exc), ticket_id=ticket_id, worker_id=worker_id)
        return {"ok": False, "code": "CAS_RELEASE_ERROR", "error": str(exc)}
    finally:
        con.close()


def detect_repo_key(text: str) -> str:
    """Deterministically extract repository name token from URL or known repo token."""
    raw = str(text or "")
    m_url = _REPO_URL_RE.search(raw)
    if m_url:
        return m_url.group(1).removesuffix(".git")
    m_tok = _REPO_NAME_HINT_RE.search(raw)
    if m_tok:
        return m_tok.group(1)
    return ""


def plan_git_branch(arm_index: int, ticket_id: str, ticket_text: str, explicit_repo: str = "") -> dict[str, Any]:
    """Assign deterministic git branch + worktree key per tentacle ticket (never `main`)."""
    repo_key = (explicit_repo or "").strip() or detect_repo_key(ticket_text)
    safe_tid = _TICKET_SUFFIX_RE.sub("-", str(ticket_id or "ticket")).strip("-").lower()
    if len(safe_tid) > 28:
        safe_tid = safe_tid[-28:].lstrip("-")
    branch = f"tentacle/{int(arm_index)}/{safe_tid or 'task'}"
    return {
        "arm_index": int(arm_index),
        "repo_key": repo_key or "general",
        "branch": branch,
        "worktree_dir": f"$HOME/workspace/tentacle-{int(arm_index)}/worktrees/{safe_tid or 'task'}",
        "forbid_direct_main": True,
    }


def extract_sticky_pins(capsule_turns: list[dict[str, Any]] | None, raw_ticket: str) -> dict[str, Any]:
    """Extract structural metadata references & operator pins across ALL capsule turns (never latest-only)."""
    texts: list[str] = []
    for t in (capsule_turns or []):
        if isinstance(t, dict) and str(t.get("role") or "").lower() in ("operator", "user", ""):
            c = str(t.get("content") or "").strip()
            if c:
                texts.append(c)
    if raw_ticket.strip():
        texts.append(raw_ticket.strip())
    joined = "\n".join(texts)
    urls = list(dict.fromkeys(_SAFE_URL_RE.findall(joined)))[:16]
    repos = list(dict.fromkeys(r for r in (detect_repo_key(t) for t in texts) if r))[:8]
    # Keep verbatim unquoted operator turn snippets (up to 6 turns) so Paragon/worker sees sticky directives
    operator_pins = [t[:320] for t in texts if t][:6]
    return {
        "repos_mentioned": repos,
        "urls_mentioned": urls,
        "operator_turn_count": len(texts),
        "operator_turns_preserved": operator_pins,
    }


def sanitize_ownership_record(
    prev_record: dict[str, Any] | None,
    *,
    ticket_id: str,
    repo_key: str,
    branch: str,
    channel_id: str,
    summary_line: str,
) -> dict[str, Any]:
    """Build clean structured ownership metadata (NO raw ISO timestamps or Discord boilerplate)."""
    rec = dict(prev_record or {})
    repos = [str(x) for x in (rec.get("repos") or []) if x]
    branches = [str(x) for x in (rec.get("branches") or []) if x]
    channels = [str(x) for x in (rec.get("channels") or []) if x]
    tickets = [str(x) for x in (rec.get("tickets") or []) if x]
    summaries = [str(x) for x in (rec.get("summaries") or []) if x]

    if repo_key and repo_key != "general" and repo_key not in repos:
        repos.append(repo_key)
    if branch and branch not in branches:
        branches.append(branch)
    if channel_id and channel_id not in channels:
        channels.append(channel_id)
    if ticket_id and ticket_id not in tickets:
        tickets.append(ticket_id)
    clean_sum = re.sub(r"\s+", " ", redact_secrets(summary_line)).strip()[:200]
    if clean_sum:
        summaries.append(clean_sum)

    rec["repos"] = repos[-8:]
    rec["branches"] = branches[-12:]
    rec["channels"] = channels[-12:]
    rec["tickets"] = tickets[-12:]
    rec["summaries"] = summaries[-6:]
    return rec


def format_ownership_summary(rec: dict[str, Any]) -> str:
    """Render concise high-signal ownership summary for Paragon :8090 Stage-1 routing."""
    parts: list[str] = []
    if rec.get("repos"):
        parts.append("repos=" + ",".join(rec["repos"][-5:]))
    if rec.get("branches"):
        parts.append("branches=" + ",".join(rec["branches"][-5:]))
    if rec.get("tickets"):
        parts.append("recent_tickets=" + ",".join(rec["tickets"][-5:]))
    if rec.get("summaries"):
        parts.append("work=" + " ; ".join(rec["summaries"][-3:]))
    return " | ".join(parts)[:1200]


def select_fair_idle_slot(tier_pool: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Select least-used IDLE desk in tier (fixes #1/#2 skew leaving #4/#5/#6/#8 at 0 tickets)."""
    idles = [cw for cw in tier_pool if cw.get("state", "IDLE") == "IDLE"]
    if not idles:
        return None
    idles.sort(
        key=lambda cw: (
            int(cw.get("tickets_handled") or 0),
            str(cw.get("last_used_at") or ""),
            int(cw.get("index") or 99),
        )
    )
    return idles[0]


def parse_delivery_envelope(raw_body: str) -> dict[str, Any]:
    """Accept either structured JSON `{body, attachments[], journal_delta, decision_proposals[]}` or plain text."""
    s = (raw_body or "").strip()
    parse_note = ""
    if s.startswith("{") and s.endswith("}"):
        try:
            obj = json.loads(s)
            if isinstance(obj, dict) and isinstance(obj.get("body"), str):
                atts = obj.get("attachments") or []
                return {
                    "structured": True,
                    "body": str(obj["body"]).strip(),
                    "attachments": [a for a in atts if isinstance(a, (str, dict))],
                    "journal_delta": str(obj.get("journal_delta") or ""),
                    "decision_proposals": list(obj.get("decision_proposals") or []),
                }
        except json.JSONDecodeError as exc:
            parse_note = f"plain_text_non_json:{exc.msg}"
    return {
        "structured": False,
        "body": s,
        "attachments": [],
        "journal_delta": "",
        "decision_proposals": [],
        **({"parse_note": parse_note} if parse_note else {}),
    }


def chunk_discord_message(text: str, limit: int = 1900) -> list[str]:
    """Losslessly split long text into <=limit Discord chunks without slicing mid-word or breaking fences."""
    clean = str(text or "").strip()
    if not clean:
        return []
    lim = max(200, min(2000, int(limit)))
    if len(clean) <= lim:
        return [clean]

    chunks: list[str] = []
    remaining = clean
    open_fence = ""
    while remaining:
        reserve = (len(open_fence) + 5) if open_fence else 4
        if len(remaining) + reserve <= lim:
            raw_chunk = remaining
            remaining = ""
        else:
            window = remaining[: max(100, lim - reserve)]
            cut = window.rfind("\n\n")
            if cut < lim // 3:
                cut = window.rfind("\n")
            if cut < lim // 3:
                cut = window.rfind(" ")
            if cut <= 0:
                cut = len(window)
            raw_chunk = remaining[:cut].rstrip()
            remaining = remaining[cut:].lstrip()

        reopened = open_fence
        # Walk fences on raw_chunk only to compute exact post-chunk fence state.
        for ln in raw_chunk.splitlines():
            st = ln.strip()
            if st.startswith("```"):
                open_fence = "" if open_fence else st
        chunk = (reopened + "\n" + raw_chunk) if reopened else raw_chunk
        if open_fence:
            chunk += "\n```"
        chunks.append(chunk)
    return [c for c in chunks if c.strip()]


def validate_attachment_paths(
    attachments: list[Any],
    allowed_roots: tuple[Path, ...],
    telemetry: TelemetryLog | None = None,
) -> tuple[list[Path], list[dict[str, str]]]:
    """Allow only real non-secret files resolved inside `allowed_roots` (blocks `.discord-token` / `.env` exfil)."""
    safe: list[Path] = []
    rejected: list[dict[str, str]] = []
    resolved_roots = [r.resolve() for r in allowed_roots]
    for item in attachments:
        raw_path = item.get("path", "") if isinstance(item, dict) else str(item)
        if not raw_path:
            continue
        p = Path(raw_path).expanduser()
        if not p.exists() or not p.is_file():
            rejected.append({"path": raw_path, "reason": "FILE_NOT_FOUND"})
            continue
        rp = p.resolve()
        if _DENY_UPLOAD_NAME_RE.search(rp.name):
            rejected.append({"path": raw_path, "reason": "SECRET_FILENAME_DENIED"})
            if telemetry:
                telemetry.emit("delivery", "ATTACHMENT_SECRET_DENIED", rp.name)
            continue
        if not any(rp == root or root in rp.parents for root in resolved_roots):
            rejected.append({"path": raw_path, "reason": "OUTSIDE_ALLOWED_ROOT"})
            if telemetry:
                telemetry.emit("delivery", "ATTACHMENT_ROOT_DENIED", str(rp))
            continue
        if rp.stat().st_size > 25 * 1024 * 1024:
            rejected.append({"path": raw_path, "reason": "EXCEEDS_25MB_LIMIT"})
            continue
        safe.append(rp)
    return safe, rejected


def encode_multipart_discord(payload_json: dict[str, Any], files: list[Path]) -> tuple[bytes, str]:
    """Build RFC 7578 multipart/form-data payload using stdlib only."""
    boundary = f"----KrakenBoundary{uuid.uuid4().hex}"
    parts: list[bytes] = []

    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="payload_json"\r\n'
            f"Content-Type: application/json\r\n\r\n"
            f"{json.dumps(payload_json, ensure_ascii=False)}\r\n"
        ).encode("utf-8")
    )
    for idx, fp in enumerate(files):
        ctype = mimetypes.guess_type(fp.name)[0] or "application/octet-stream"
        data = fp.read_bytes()
        header = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="files[{idx}]"; filename="{fp.name}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n"
        ).encode("utf-8")
        parts.append(header + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def deliver_discord_envelope(
    *,
    api_base: str,
    bot_token: str,
    channel_id: str,
    reply_to_msg_id: str,
    envelope: dict[str, Any],
    allowed_roots: tuple[Path, ...],
    telemetry: TelemetryLog | None = None,
    timeout_sec: float = 15.0,
) -> dict[str, Any]:
    """Deliver complete `{body, attachments[]}` losslessly via auto-chunking + real multipart upload."""
    chunks = chunk_discord_message(envelope.get("body", ""), limit=1900)
    safe_files, rejected_files = validate_attachment_paths(
        list(envelope.get("attachments") or []),
        allowed_roots=allowed_roots,
        telemetry=telemetry,
    )
    if not chunks and not safe_files:
        return {"ok": False, "code": "EMPTY_DELIVERY_ENVELOPE", "rejected_attachments": rejected_files}
    if not chunks:
        chunks = ["Attached output file(s):"]

    url = f"{api_base.rstrip('/')}/channels/{channel_id}/messages"
    sent_ids: list[str] = []
    for i, chunk in enumerate(chunks):
        payload: dict[str, Any] = {"content": chunk}
        if i == 0 and reply_to_msg_id:
            payload["message_reference"] = {"message_id": reply_to_msg_id, "fail_if_not_exists": False}
        attach_batch = safe_files if i == 0 else []
        if attach_batch:
            body_bytes, content_type = encode_multipart_discord(payload, attach_batch)
        else:
            body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            content_type = "application/json"
        req = urllib.request.Request(
            url,
            data=body_bytes,
            headers={
                "Authorization": f"Bot {bot_token}",
                "Content-Type": content_type,
                "User-Agent": "DiscordBot (https://discord.com, 1.0)",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            sent = json.loads(resp.read().decode("utf-8", errors="replace"))
        sent_ids.append(str(sent.get("id") or ""))

    return {
        "ok": True,
        "channel_id": channel_id,
        "message_id": sent_ids[0],
        "message_ids": sent_ids,
        "chunks_sent": len(sent_ids),
        "attachments_uploaded": [p.name for p in safe_files],
        "rejected_attachments": rejected_files,
    }


def _http_json_get(base_url: str, token: str, path: str, timeout: float = 5.0) -> dict[str, Any]:
    hdrs = {"User-Agent": "kraken-octopus-cns/2.0"}
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(base_url.rstrip("/") + path, headers=hdrs, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _probe_git_state(repo_dir: Path | None) -> dict[str, Any]:
    if repo_dir is None or not (repo_dir / ".git").exists():
        return {"ok": False, "code": "GIT_REPO_NOT_MOUNTED"}
    try:
        br = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, timeout=4.0,
        )
        hd = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=4.0,
        )
        st = subprocess.run(
            ["git", "-C", str(repo_dir), "status", "--porcelain"],
            capture_output=True, text=True, timeout=4.0,
        )
        return {
            "ok": br.returncode == 0,
            "branch": br.stdout.strip(),
            "head": hd.stdout.strip(),
            "dirty_count": len([ln for ln in st.stdout.splitlines() if ln.strip()]),
        }
    except Exception as exc:
        return {"ok": False, "code": "GIT_PROBE_ERROR", "error": str(exc)}


def build_5brain_handoff_bundle(
    *,
    ticket_id: str,
    channel_id: str,
    query: str,
    raw_ticket: str,
    worker_id: str,
    arm_index: int,
    journal_slug: str,
    git_plan: dict[str, Any],
    out_dir: Path,
    model_ctx: int = 262144,
    fabric_fetcher: Callable[[], dict[str, Any]] | None = None,
    tdai_fetcher: Callable[[], str] | None = None,
    cns_fetcher: Callable[[], str] | None = None,
    bridge_base_url: str = "",
    bridge_token: str = "",
    repo_dir: Path | None = None,
    telemetry: TelemetryLog | None = None,
) -> dict[str, Any]:
    """Hydrate ALL 5 brains in parallel into a lossless JSON manifest + proportional inline digest."""
    repo_key = str(git_plan.get("repo_key") or "general")
    project_tok = repo_key.split("/")[-1] if repo_key != "general" else "jarvis-kraken-systems"
    q_enc = urllib.parse.quote((query or project_tok)[:240])
    p_enc = urllib.parse.quote(project_tok)

    def _run_b1_fabric() -> dict[str, Any]:
        if fabric_fetcher is None:
            return {"ok": False, "code": "B1_FABRIC_UNAVAILABLE"}
        try:
            return fabric_fetcher()
        except Exception as exc:
            if telemetry:
                telemetry.emit("handoff:b1", "FABRIC_MOUNT_FAILED", str(exc), ticket_id=ticket_id, worker_id=worker_id)
            return {"ok": False, "code": "B1_FABRIC_ERROR", "error": str(exc)}

    def _run_b1_mem() -> dict[str, Any]:
        own = ""
        shared = ""
        if tdai_fetcher is not None:
            try:
                own = tdai_fetcher()
            except Exception as exc:
                if telemetry:
                    telemetry.emit("handoff:b1", "TDAI_OWN_FAILED", str(exc), ticket_id=ticket_id, worker_id=worker_id)
        if cns_fetcher is not None:
            try:
                shared = cns_fetcher()
            except Exception as exc:
                if telemetry:
                    telemetry.emit("handoff:b1", "CNS_READ_FAILED", str(exc), ticket_id=ticket_id, worker_id=worker_id)
        return {"ok": bool(own or shared), "own_memory": own, "shared_cns": shared}

    def _run_b2_au() -> dict[str, Any]:
        if not bridge_base_url:
            return {"ok": False, "code": "B2_BRIDGE_URL_UNSET"}
        try:
            return _http_json_get(bridge_base_url, bridge_token, f"/brains/recall?q={q_enc}&limit=5")
        except Exception as exc:
            if telemetry:
                telemetry.emit("handoff:b2", "AU_RECALL_FAILED", str(exc), ticket_id=ticket_id, worker_id=worker_id)
            return {"ok": False, "code": "B2_AU_ERROR", "error": str(exc)}

    def _run_b3_threads() -> dict[str, Any]:
        if not bridge_base_url:
            return {"ok": False, "code": "B3_BRIDGE_URL_UNSET"}
        out: dict[str, Any] = {"ok": False, "build_log": [], "journal_tail": []}
        try:
            bl = _http_json_get(bridge_base_url, bridge_token, f"/threads/search?q={p_enc}&limit=5")
            out["build_log"] = (bl.get("matches") or [])[:5]
            jr = _http_json_get(bridge_base_url, bridge_token, f"/threads/search?q={urllib.parse.quote(journal_slug)}&limit=3")
            out["journal_tail"] = (jr.get("matches") or [])[:3]
            out["ok"] = True
        except Exception as exc:
            out["code"] = "B3_THREADS_ERROR"
            out["error"] = str(exc)
            if telemetry:
                telemetry.emit("handoff:b3", "THREADS_READ_FAILED", str(exc), ticket_id=ticket_id, worker_id=worker_id)
        return out

    def _run_b4_semantica() -> dict[str, Any]:
        if not bridge_base_url:
            return {"ok": False, "code": "B4_BRIDGE_URL_UNSET"}
        try:
            fic = _http_json_get(bridge_base_url, bridge_token, "/brain4/decisions?project=fractal-intelligence-core&state=SEALED&limit=8")
            prj = _http_json_get(bridge_base_url, bridge_token, f"/brain4/decisions?project={p_enc}&limit=8")
            return {
                "ok": True,
                "fic_sealed_count": len(fic.get("decisions") or []),
                "fic_sealed": (fic.get("decisions") or [])[:8],
                "project": project_tok,
                "project_decisions": (prj.get("decisions") or [])[:8],
            }
        except Exception as exc:
            if telemetry:
                telemetry.emit("handoff:b4", "SEMANTICA_READ_FAILED", str(exc), ticket_id=ticket_id, worker_id=worker_id)
            return {"ok": False, "code": "B4_SEMANTICA_ERROR", "error": str(exc)}

    def _run_p5_struct() -> dict[str, Any]:
        res: dict[str, Any] = {"ok": True, "git": _probe_git_state(repo_dir), "graphify": None}
        if bridge_base_url:
            try:
                gr = _http_json_get(bridge_base_url, bridge_token, f"/plane5/graphify/query?project={p_enc}&q={q_enc}&limit=8")
                res["graphify"] = gr
            except urllib.error.HTTPError as http_exc:
                err_body = ""
                try:
                    err_body = http_exc.read().decode("utf-8", errors="replace")[:300]
                except OSError as read_exc:
                    err_body = f"read_error:{read_exc}"
                if http_exc.code == 404 and "PROJECT_NOT_FOUND" in err_body:
                    res["graphify"] = {"ok": False, "code": "P5_PROJECT_NOT_INDEXED", "project": project_tok}
                else:
                    res["graphify"] = {"ok": False, "code": "P5_GRAPHIFY_HTTP_ERROR", "status": http_exc.code, "error": err_body}
                    if telemetry:
                        telemetry.emit("handoff:p5", "GRAPHIFY_READ_FAILED", f"HTTP {http_exc.code}: {err_body}", ticket_id=ticket_id, worker_id=worker_id)
            except Exception as exc:
                res["graphify"] = {"ok": False, "code": "P5_GRAPHIFY_ERROR", "error": str(exc)}
                if telemetry:
                    telemetry.emit("handoff:p5", "GRAPHIFY_READ_FAILED", str(exc), ticket_id=ticket_id, worker_id=worker_id)
        return res

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
        f_fab = ex.submit(_run_b1_fabric)
        f_mem = ex.submit(_run_b1_mem)
        f_b2 = ex.submit(_run_b2_au)
        f_b3 = ex.submit(_run_b3_threads)
        f_b4 = ex.submit(_run_b4_semantica)
        f_p5 = ex.submit(_run_p5_struct)
        b1_fab = f_fab.result()
        b1_mem = f_mem.result()
        b2_au = f_b2.result()
        b3_th = f_b3.result()
        b4_sem = f_b4.result()
        p5_str = f_p5.result()

    cap_turns = ((b1_fab.get("ticket_capsule") or {}).get("turns") if isinstance(b1_fab, dict) else None) or []
    sticky_pins = extract_sticky_pins(cap_turns, raw_ticket)

    manifest = {
        "schema": "kraken-handoff-manifest-v2",
        "generated_at": now_iso(),
        "ticket_id": ticket_id,
        "channel_id": channel_id,
        "worker_id": worker_id,
        "arm_index": arm_index,
        "model_ctx": model_ctx,
        "git_plan": git_plan,
        "sticky_pins": sticky_pins,
        "planes": {
            "brain1_fabric": b1_fab,
            "brain1_memory": b1_mem,
            "brain2_ars_umbris": b2_au,
            "brain3_threads": b3_th,
            "brain4_semantica": b4_sem,
            "plane5_structure": p5_str,
        },
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_tid = _TICKET_SUFFIX_RE.sub("-", ticket_id).strip("-")
    manifest_path = out_dir / f"{safe_tid}.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    # Proportional inline budget (no legacy hard 2K/6.5K starvation caps!)
    # ~10% of model_ctx chars (capped sensibly at 60K light / 180K medium for prompt framing).
    inline_char_budget = min(180000 if model_ctx >= 500000 else 60000, max(16000, model_ctx // 10))
    fab_md = str(b1_fab.get("rendered_packet_md") or "") if isinstance(b1_fab, dict) else ""
    digest_parts = [
        f"HANDOFF MANIFEST v2 (lossless full JSON): `{manifest_path}`",
        f"GIT PLAN: repo=`{git_plan.get('repo_key')}` branch=`{git_plan.get('branch')}` (never push `main`)",
    ]
    if sticky_pins.get("repos_mentioned"):
        digest_parts.append("STICKY REPOS: " + ", ".join(sticky_pins["repos_mentioned"]))
    if sticky_pins.get("urls_mentioned"):
        digest_parts.append("STICKY URLS: " + ", ".join(sticky_pins["urls_mentioned"][:6]))
    if fab_md:
        digest_parts.append("=== BRAIN-1 FABRIC ===\n" + fab_md[: inline_char_budget // 2])
    if b1_mem.get("own_memory"):
        digest_parts.append("=== BRAIN-1 TENTACLE MEMORY ===\n" + str(b1_mem["own_memory"])[:8000])
    if b1_mem.get("shared_cns"):
        digest_parts.append("=== BRAIN-1 SWARM CNS ===\n" + str(b1_mem["shared_cns"])[:8000])
    if b2_au.get("ok"):
        au_hits = ((b2_au.get("brains") or {}).get("brain2_ars_umbris") or {}).get("results") or []
        if au_hits:
            digest_parts.append("=== BRAIN-2 ARS UMBRIS ===\n" + "\n".join(f"- {h.get('graph')}/{h.get('card')}: {str(h.get('snippet',''))[:240]}" for h in au_hits[:4]))
    if b3_th.get("build_log"):
        digest_parts.append("=== BRAIN-3 THREADS ===\n" + "\n".join(f"- [{m.get('slug')}] {str(m.get('title',''))[:100]}" for m in b3_th["build_log"][:4]))
    if b4_sem.get("ok"):
        sem_lines = [f"- SEALED FIC: {str(d.get('scenario') or d.get('title') or d.get('decision_id',''))[:120]}" for d in (b4_sem.get("fic_sealed") or [])[:4]]
        sem_lines += [f"- {b4_sem.get('project')}: {str(d.get('scenario') or d.get('title') or d.get('decision_id',''))[:120]}" for d in (b4_sem.get("project_decisions") or [])[:4]]
        if sem_lines:
            digest_parts.append("=== BRAIN-4 SEMANTICA ===\n" + "\n".join(sem_lines))
    if p5_str.get("git", {}).get("ok"):
        gs = p5_str["git"]
        digest_parts.append(f"=== PLANE-5 GIT ===\nbranch={gs.get('branch')} head={gs.get('head')} dirty={gs.get('dirty_count')}")

    return {
        "ok": True,
        "manifest_path": str(manifest_path),
        "manifest": manifest,
        "digest_md": "\n\n".join(digest_parts)[:inline_char_budget],
    }
