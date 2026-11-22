# AI Agent Behavior & Hygiene Guidelines

This repository is a FastAPI + React web application, not a Skill package and
not a desktop shell. All autonomous agents working here must follow the
workspace rules below and the architecture notes in `CLAUDE.md`.

## 1. Zero-Pollution Policy (根目录零污染)

The project root must only contain the core folders:
`docs/`, `frontend/`, `migrations/`, `projects/`, `references/`, `scripts/`,
`server/`, `tests/` and primary repository files (`CLAUDE.md`, `AGENTS.md`,
`CHANGELOG.md`, `pyproject.toml`, `uv.lock`, `alembic.ini`, `Dockerfile`,
`docker-compose.yml`, `Caddyfile`, `.gitignore`).

### Prohibited actions

1. **No root backups**: never create `.bak-*` or `cp -r` snapshots in the
   root. Use git branches or `.tmp/backups/`, and clean them before finishing.
2. **No root logs/output dumps**: never redirect command output to the root
   (`pytest > test.out`, `npm run build > build.out`). Redirect into `.tmp/`.
3. **No `dir=ROOT` in tests**: use `tmp_path` or the system temp directory.
   `tests/conftest.py` redirects accidental `dir=ROOT` as a safety net.
4. **No Skill-era files**: do not recreate `skills/`, `SKILL.md`,
   `PORTING.md`, packaging scripts, `studio_server.py`, desktop restart hooks,
   or any file whose only purpose was Skill distribution. Historical copies
   live under `.tmp/legacy-archive/`.

## 2. Mandatory Self-Cleaning Step (任务收尾自洁)

Before finishing any task or subagent workflow, run:

```powershell
.\scripts\python.ps1 scripts\clean_workspace.py
```

Verify no untracked debris, test sandbox folders, or temporary `.out`/`.log`
files remain in the project root.
