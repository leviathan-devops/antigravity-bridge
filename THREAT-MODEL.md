# Threat model: antigravity-bridge (Public 3D Git Anchor)
<!-- threat-model-format: 1 -->

## System
`leviathan-devops/antigravity-bridge` is a public 3D Git Anchor buffer operated by `@leviathan-devops` on GitHub.com. It stores inert typed payloads (`payloads/`), append-only ledgers (`ledger/`), local Ring-1 tripwire hooks (`hooks/`), ruleset manifests (`rulesets/`), agent environment metadata (`.agents/`), and SHA-pinned GitHub Actions caller workflows (`.github/workflows/`) delegating enforcement to `leviathan-devops/factory-firmware`. It executes no untrusted application server and stores no credentials, private hostnames, session UUIDs, or runtime databases.

## Principals
- P1 External Anonymous Actor / Fork Contributor: Reads all public contents and may open fork PRs. Controls fork branch names, commits, PR text, diffs, symlinks, and payloads. Trusted for: nothing.
- P2 Same-Repo Cloud/Local Worker Agent: Submits non-`main` branches matching `branch-namespace` and typed payloads under `payloads/`. Trusted for: proposing inert payloads; not trusted to alter governance or access secrets.
- P3 Bridge Guardian (Pinned Reviewer): Reviews firmware-green same-repo Ready PRs under `BRIDGE_GUARDIAN_CHARTER.md` `DATA_RULE` and `SECRET_RULE`. Trusted for: approving non-governance payload PRs only.
- P4 Repository Owner (`@leviathan-devops`): Owns `CODEOWNERS`, Rulesets, workflow SHA pins, `.gek/` policies, and `THREAT-MODEL.md`.

## Assets
- A1 Public Secret & Infrastructure Hygiene: Zero credentials, API keys, account IDs, private worker URLs, internal hostnames, or session UUIDs in commits, logs, artifacts, PR comments, or Git Notes.
- A2 Governance Integrity: `.github/**`, `.gek/**`, `THREAT-MODEL.md`, `BRIDGE_GUARDIAN_CHARTER.md`, `ANCHOR_MANIFEST.json`, `hooks/**`, and `rulesets/**` require `@leviathan-devops` approval.
- A3 Trusted Verdict & OIDC Boundary: OIDC RS256 judging, `refs/notes/jesl-verdict` writes, and Checks API conclusions run strictly on `main` and never on fork PRs or PR-head code.
- A4 Downstream Host Filesystem Safety: Inert `main` sync consumers must never traverse escaping symlinks or execute payload bytes.

## Wanted
- W1 Secret, credential, session ID, or private infrastructure identifier leaked in diffs, artifacts, or comments. Where: S1, S2, S3. Why: public repos are scraped immediately.
- W2 Workflow injection, unpinned action ref, unsafe `pull_request_target` head checkout, self-hosted runner, or missing fork quarantine. Where: S2. Why: grants privileged token or OIDC abuse.
- W3 Tampering with base-pinned policy, `THREAT-MODEL.md`, `CODEOWNERS`, or `.gek/` invariants from an untrusted PR. Where: S1, S2. Why: lets a change disable its own gate.
- W4 Escaping `mode 120000` symlink or forbidden credential/database file path entering git trees. Where: S1, S3. Why: risks host path escape or credential exposure.
- W5 Prompt-injection directives in payloads or PR text steering `Bridge Guardian`. Where: S1. Why: subverts review authority.
- W6 Advisory or fail-open gate regressions (`continue-on-error: true`, swallowed exits, or duplicate-key JSON acceptance). Where: S2. Why: silently turns errors green.

## Not wanted
- N1 Bypass of client-side `hooks/pre-commit` or `hooks/reference-transaction` using `--no-verify`, `sudo`, or `LD_PRELOAD`.
  Reason: handled elsewhere; client hooks are Ring-1 tripwires only while GitHub Rulesets and server-side Actions are authoritative. Source: `README.md`.
- N2 Public fork PR spam failing immediately with zero OIDC/secret exposure.
  Reason: accepted risk on public GitHub repos; fork quarantine blocks privileged execution. Source: `BRIDGE_GUARDIAN_CHARTER.md`.

## Validation
- V1 Name the untrusted principal (`P1`/`P2`), exact repo-relative `file:line`, bypassed control, crossed boundary, and smallest effective fix.
- V2 Verify workflow and OpSec posture via `factory-firmware` `scripts/gek_opsec.py --self-audit-workflows .github/workflows` and `scripts/pre_public_checklist.py --repo .`.

## Surfaces
### S1 Payload, Ledger & Environment Data
- paths: `payloads/**`, `ledger/**`, `.agents/**`, `ANCHOR_MANIFEST.json`, `README.md`
- reached by: P1, P2, P3, P4
- input: JSON/JSONL records, markdown descriptions, logs, diffs, symlinks, and agent environment config.
- invariants:
  - I1 Forbidden paths (`.env*`, `.pem`, `.key`, `.token`, `.p12`, `.sqlite`, `.db`) are blocked prior to merge. Enforced: `hooks/pre-commit`, `rulesets/opsec-push-rules.json`, `gek_opsec.py`.
  - I2 Tracked `mode 120000` symlinks escaping the repository root are refused. Enforced: `.github/workflows/gek-v4-pr-gate.yml` (`gek_opsec.py`).
  - I3 Payloads match `ANCHOR_MANIFEST.json` `allowed_payload_types` and are handled as inert data. Enforced: `BRIDGE_GUARDIAN_CHARTER.md`.
- sinks: public GitHub history, `Bridge Guardian` context, downstream inert `main` sync consumer.

### S2 GitHub Workflows & Governance Policies
- paths: `.github/**`, `.gek/**`, `rulesets/**`, `THREAT-MODEL.md`, `BRIDGE_GUARDIAN_CHARTER.md`
- reached by: P1, P2, P4
- input: YAML workflows, JSON policy files, Ruleset definitions, PR metadata.
- invariants:
  - I4 Top-level `permissions: {}` denies all scopes by default; every external action/workflow is pinned to a 40-hex commit SHA; zero `self-hosted` runners or raw `${{ github.event.* }}` in `run:`. Enforced: `.github/workflows/gek-v4-pr-gate.yml`, `.github/workflows/gek-v4-verdict-bus.yml`.
  - I5 Trusted `workflow_run` verdict bus executes solely on `refs/heads/main`, enforces `head_repository.full_name == github.repository`, recomputes `gek_mechanical` from git objects, and never checks out PR head. Enforced: `.github/workflows/gek-v4-verdict-bus.yml`.
  - I6 Governance paths require `@leviathan-devops` `CODEOWNERS` approval and load from `origin/main` base. Enforced: `.github/CODEOWNERS`, `rulesets/sealed-main.json`.
- sinks: GitHub OIDC endpoint, Edge `/gek/judge`, `refs/notes/jesl-verdict`, Checks API.

### S3 Local Ring-1 Hook Tripwires
- paths: `hooks/**`
- reached by: P2, P4
- input: staged git index paths/blobs and ref transaction tuples on stdin.
- invariants:
  - I7 `hooks/pre-commit` rejects forbidden paths, deterministic credential formats, YAML in pure-JSON machine files, and duplicate JSON keys. Enforced: `hooks/pre-commit`.
  - I8 `hooks/reference-transaction` aborts direct local updates to `refs/heads/main` during `prepared`. Enforced: `hooks/reference-transaction`.
- sinks: local git object store (tripwire only; server `main` is authoritative).

## Global invariants
- G1 Zero secrets, private hostnames, internal IPs, account IDs, or session UUIDs in any tracked file, artifact, or Git Note. Enforced: `hooks/pre-commit`, `BRIDGE_GUARDIAN_CHARTER.md`, `gek_opsec.py`.
- G2 Zero fail-open or advisory overrides (`continue-on-error: true` or swallowed errors). Enforced: `.github/workflows/gek-v4-pr-gate.yml`, `.github/workflows/gek-v4-verdict-bus.yml`.
- G3 Direct pushes to `main` are blocked server-side by `rulesets/sealed-main.json`. Enforced: `rulesets/sealed-main.json`, `hooks/reference-transaction`.
