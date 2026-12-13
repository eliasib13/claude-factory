# Claude Code software factory

> **Factory or agent out of the box?** Read
> [Lauren's (@poteto) take on "software factories"](https://x.com/poteto/status/2130046873268334977)
> first. The argument: most of what makes agents reliable comes from the codebase governing itself
> (types, lint rules, boundary checks, good tests, mutation testing, fast CI), not from orchestration.
> Those checks are code you own, they cost no tokens, and they work with any agent. Agent judgment
> (rules, prompts, review) should be kept for what no tool can decide, and evaluated.
>
> So this factory only earns its cost if it beats a plain Claude Code session on the same tasks.
> Measure that on your own work before relying on it. Its answer to the critique is to push
> judgment into determinism where it can: `factory-gate` decides everything a tool can decide
> before the validator is asked, and the architect turns the rules a task relies on into new
> checks (C-items), so the project's checks grow with every task.

Six agents (orchestrator, architect, oracle, worker, validator, integrator), the guard hook that
keeps each one in its role, and the tools they use (`factory-gate`, `factory-mutate`,
`factory-browser-check`).

## How judgment and checks are split

- **`factory-gate`** runs the project's deterministic checks from `.factory/gate.json` (build,
  types, lint, format, import boundaries, the test suite) and compares each with its baseline by
  exit code. The orchestrator runs it before every validation round, and failing static checks go
  straight back to workers without spending a validator round. `gate.json` persists across tasks.
- **C-items:** when a task relies on a rule a tool could enforce (an import boundary, a banned
  legacy API, an invariant), the architect plans a check for it instead of a prose convention. A
  worker adds it and shows it fails on a deliberate violation, and at the end of the task it
  becomes a regular gate check.
- **The validator** judges only what's left: whether the tests mean something, whether the specs'
  intent is met, and whether the change fits the codebase. When it finds a problem a tool could
  have caught, it suggests a check for a later task.

## Install on a computer

    git clone <this repo> ~/Projects/claude-factory
    cd ~/Projects/claude-factory
    ./install.py --dry-run
    ./install.py

It copies the files to `~/.claude/agents` (or `$CLAUDE_CONFIG_DIR/agents`), adds the guard hook to
`settings.json` without touching other settings, and lists missing dependencies. Restart Claude
Code, then run `claude --agent orchestrator` in a project.

Both the agents and the hook are needed: without the hook nothing enforces the roles.

## Update

- **Get the latest version:** `git pull && ./install.py`
- **Publish edits made in `~/.claude/agents`:** `./install.py --import`, review `git diff`, commit, push.
- **See if this computer differs:** `./install.py --check`

Run `--import` before `git pull` when you have local edits: installing overwrites them. The old
files are kept in `~/.claude/factory-backups/<timestamp>/`.

New files must be added here by hand (`agents/...`); `--import` only updates known ones. Files
deleted from the repo aren't removed from computers that already have them.

## Not included

Credentials, session history, memory and other settings. Per-project decisions live in each
project's `.factory/`. Stryker is installed per project by the factory.

## Uninstall

Delete the files listed under `agents/` from `~/.claude/agents`, and the `factory-guard.py` entry
from `hooks.PreToolUse` in `~/.claude/settings.json`.
