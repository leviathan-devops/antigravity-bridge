# `antigravity-bridge` — Public 3D Git Anchor & Bridge Guardian Buffer

Public middle-management buffer bridging ephemeral cloud worker agents and the workstation host, governed server-side by **`leviathan-devops/factory-firmware`** (GEK V4 macro intelligence + OpSec firewalls + `refs/notes/jesl-verdict` pure-JSON event bus).

## Authority Hierarchy
`Repository Owner / Workstation Senior > Bridge Guardian (Pinned Cloud Reviewer) > Cloud Worker Peers`

## Payload Structure
- `payloads/memory/<submission_id>/` — Staged durable facts & ontology proposals (inert JSON)
- `payloads/patch/<submission_id>/` — Cross-repo unified diffs & blast-radius manifests
- `payloads/artifact/<submission_id>/` — Container-test receipts, benchmarks, redacted logs
- `payloads/experiment/<submission_id>/` — Autoresearch metric/ASI experiment records
- `payloads/escalation/<submission_id>/` — Deduplicated 1-card escalations for owner/senior review

## Security & Enforcement Model
- **Two-Workflow Split:** Untrusted PR analysis executes in `.github/workflows/gek-v4-pr-gate.yml` (`on: pull_request`, `permissions: {}`, `0` secrets, pinned to `factory-firmware@71c5507e2c3167c6a772de1cc19ca8331affbb6c`). Trusted OIDC judging, Git Note writes, and Checks annotations execute strictly on `main` in `.github/workflows/gek-v4-verdict-bus.yml` with explicit fork quarantine.
- **Cloud-Native Macro Judge:** Ready PRs are judged via GitHub OIDC RS256 -> Edge `/gek/judge` (configured via repository variable `GEK_EDGE_URL`, never hardcoded) -> hosted Google Gemini Decisions API (`gemini-decision-2`).
- **Base-Only Policy & Zero Secrets:** `THREAT-MODEL.md`, `.gek/macro-policy.json`, and `.gek/sealed-invariants.json` load solely from `origin/main`. All credentials, private hostnames, session UUIDs, and runtime databases are excluded via `.gitignore`, Ring-1 hooks, Rulesets, and server-side `gek-opsec`.
- **Rulesets (Personal vs Org):** Apply `rulesets/sealed-main.json` + `rulesets/branch-namespace.json` + GitHub Secret Scanning / Push Protection on personal GitHub Free repos; use `rulesets/sealed-main-org.json` (`merge_queue`) and `rulesets/opsec-push-rules.json` (`target: "push"`) on Organization-owned repos.

## Local Client Setup (Ring-1 Tripwires)
```bash
git config core.hooksPath hooks
git config --add remote.origin.fetch '+refs/notes/*:refs/notes/*'
git config --add remote.origin.fetch '+refs/anchor/*:refs/anchor/*'
```
