# Ring-1 Local Git Hook Tripwires

Install locally (defense-in-depth only; GitHub Rulesets and server-side Actions are authoritative):

```bash
git config core.hooksPath hooks
```

- `pre-commit` — Rejects forbidden secret/state paths (`.env*`, `.key`, `.pem`, `.token`, `.sqlite`, `.db`), deterministic credential formats, YAML frontmatter in pure-JSON machine files (`.gek/`, `*.jesl.json`, `ANCHOR_MANIFEST.json`, `rulesets/`), and duplicate/non-finite JSON.
- `reference-transaction` — Aborts direct local updates to `refs/heads/main` during the `prepared` phase.
