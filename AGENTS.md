# AI Agent Behavior & Hygiene Guidelines

This repository is a FastAPI + React web application, not a Skill package and
not a desktop shell. All autonomous agents working here must follow the
workspace rules below and the architecture notes in `CLAUDE.md`.

## 1. Zero-Pollution Policy (根目录零污染)

The project root must only contain the core folders:
`docs/`, `docker/`, `frontend/`, `migrations/`, `projects/`, `references/`, `scripts/`,
`server/`, `studio_core/`, `tests/` and primary repository files (`README.md`, `CLAUDE.md`, `AGENTS.md`,
`CHANGELOG.md`, `pyproject.toml`, `uv.lock`, `alembic.ini`, `Dockerfile`,
`docker-compose.yml`, `Caddyfile`, `litestream.yml`, `.dockerignore`, `.env`,
`.env.example`, `.python-version`, `.gitignore`).

### Prohibited actions

1. **No root backups**: never create `.bak-*` or `cp -r` snapshots in the
   root. Use git branches or `.tmp/backups/`, and clean them before finishing.
2. **No root logs/output dumps**: never redirect command output to the root
   (`pytest > test.out`, `npm run build > build.out`). Redirect into `.tmp/`.
3. **No `dir=ROOT` in tests**: use `tmp_path` or the system temp directory.
   `tests/conftest.py` redirects accidental `dir=ROOT` as a safety net.
4. **No Skill-era files**: do not recreate `skills/`, `PORTING.md`,
   `package_skill.py`, `release.py`, `check_consistency.py`, `studio_server.py`,
   desktop restart hooks, or any file whose only purpose was Skill distribution.
   Historical copies live under `.tmp/legacy-archive/`. The production rulebook
   is `docs/production-rules.md`; the CLI checker is `scripts/verify_all.py`.

## 2. Mandatory Self-Cleaning Step (任务收尾自洁)

Before finishing any task or subagent workflow, run:

```powershell
.\scripts\python.ps1 scripts\clean_workspace.py
```

Verify no untracked debris, test sandbox folders, or temporary `.out`/`.log`
files remain in the project root.
## 3. Solution Discipline (根治优先 · 指出形态问题 · 对标行业 · 结论带源)

Applies every time an agent diagnoses a problem, proposes a fix, or writes a
plan/design document.

1. **Root cause first, no band-aids.** Diagnose the root cause before writing
   any fix; the solution must eliminate the cause, not mask the symptom. No
   `if`-branch workarounds, no special-case allowances, no suppressing checks
   to make an error disappear. Sweep for the same defect class across the
   codebase and fix all instances in one pass. If a genuine emergency forces
   a stop-gap, label it 临时止血 in the deliverable and pair it with a
   follow-up item for the root-cause fix.
2. **Flag broken feature shapes.** When the requested feature shape itself is
   wrong (counter-intuitive interaction, redundant UI, a contract that fights
   the architecture), do not silently implement it. Point out the problem and
   propose a better shape first; proceed with the original request only after
   the user confirms.
3. **Benchmark against industry practice.** Before committing to a design,
   check how the same capability is solved in leading products and mature
   open-source projects, and state why the chosen approach wins or loses.
   Local docs (`references/`, `docs/`) are context, not authority — they
   never substitute for external evidence.
4. **Every claim carries a source.** Solutions and documents must cite where
   each load-bearing statement comes from: official documentation URLs, a
   repo path at a named version/commit, or a reproducible command/test
   output. Mark anything unverifiable as 待核实 instead of presenting it as
   a conclusion.
## 4. Project Purpose & Domain Map (项目用途与业务概念)

This repo is a single-user short-drama production web studio: it turns a
novel into a finished short-drama deliverable through a fixed pipeline.
Read this before touching business logic.

Core pipeline (each stage's on-disk artifacts are the single source of
truth; vocabulary is domain language, use these exact terms):

```
novel 原著 → episode plan 分集 → script draft 正式剧本 → storyboard 分镜(逐镜稿)
          → assets 资产(角色/场景/道具) → prompts 视频提示词(H3/Seedance 编译) → video 出片
```

- `projects/<剧名>/` holds per-project data; `.studio/` holds runtime state
  (SQLite `studio.db`, script drafts, locks, archives).
- `studio_core/` is the packaged deterministic domain/compile/validation/export engine
  and shared Pydantic v2 contracts (`studio_core/contracts.py`); `scripts/` holds only
  6 ops/gate runners (`verify_all.py`, `check_import_layers.py`, `clean_workspace.py`,
  `export_openapi.py`, `set_auth_password.py`, `studio_rules_lint.py`) and PowerShell
  wrappers; `server/` is the FastAPI app + worker consuming `studio_core` directly
  without `sys.path` hacks or `scripts/` compatibility shims; `frontend/` is the React workbench.
- Quality gates are hard boundaries. Never weaken or bypass a gate to make a
  task pass — fix the artifact instead. When a bug sits in one pipeline stage
  (e.g. script drafting), fix that stage's output, do not touch downstream
  stages (e.g. storyboard) to paper over it.

## 5. Conventions (代码与交流约定)

- Communicate with the user in 简体中文; code identifiers, commit messages
  and file names stay in English.
- Frontend: TypeScript + React, managed with pnpm; camelCase identifiers;
  event callbacks follow the `onXxxChange` pattern; Tailwind utility classes
  combined via `cn` + tailwind-merge; shadcn/ui components.
- Backend: Python + FastAPI router layering with Pydantic contracts; tests
  are pytest-style `test_*` functions with plain `assert` in `tests/`.
- LLM orchestration goes through PydanticAI (`pydantic-ai-slim`); do not
  hand-roll new LLM call paths.
- Always run Python via `.\scripts\python.ps1`, never the venv interpreter
  directly (reason in `CLAUDE.md` 本地运行).
- Backend and worker are long-running processes: after changing `server/`, `studio_core/`
  or `scripts/` code, restart them (topbar restart button or `start_web.ps1`)
  before judging behavior.

## 6. Paid & Destructive Operations (付费与危险操作红线)

- Model calls cost money: never re-run paid generation without an explicit
  user request for that exact artifact (no "顺手重跑").
- Never delete or overwrite user data (`projects/`, `.studio/`) without an
  explicit instruction; temporary copies belong in `.tmp/`, never in place.
