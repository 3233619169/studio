# AI Agent Behavior & Hygiene Guidelines (工作区行为守则)

This repository enforces strict workspace hygiene standards for all autonomous AI agents (Doubao, Trae, Antigravity, Cursor, Claude, etc.).

## 1. Zero-Pollution Policy (根目录零污染铁律)

The project root must ONLY contain the core folders:
`docs/`, `frontend/`, `projects/`, `references/`, `scripts/`, `server/`, `skills/`, `tests/`
and primary repository files (`CLAUDE.md`, `AGENTS.md`, `SKILL.md`, `CHANGELOG.md`, `PORTING.md`, `studio_config.json`, `.gitignore`).

### Prohibited Actions:
1. **NO Root Backups**:
   - NEVER execute `Copy-Item` / `cp -r` to create `.bak-*` (e.g. `.bak-w0`, `.bak-refactor`, `.bak-ep001`) in the root directory.
   - If temporary snapshots are needed during a task, use git branches or place them inside `.tmp/backups/`, and clean them up before concluding.
2. **NO Root Log / Output Dumps**:
   - NEVER redirect command outputs to the root directory (e.g., `pytest > test.out`, `npm run build > build.out`, `lint > lint.out`).
   - All redirection MUST go into `.tmp/` (e.g., `pytest > .tmp/test.out`).
3. **NO `dir=ROOT` in Unit Tests**:
   - NEVER write `tempfile.mkdtemp(..., dir=ROOT)` or `TemporaryDirectory(..., dir=ROOT)`.
   - Always use pytest fixtures (`tmp_path`) or the system temporary directory (`tempfile.gettempdir()`). Note: `tests/conftest.py` will actively intercept and redirect `dir=ROOT` as a safety net.

## 2. Mandatory Self-Cleaning Step (任务收尾自洁义务)

Before finishing any user task, subagent workflow, or refactoring run:
- You **MUST** run:
  ```bash
  python scripts/clean_workspace.py
  ```
- Verify that no untracked debris, test sandbox folders, or temporary `.out`/`.log` files remain in the project root.
