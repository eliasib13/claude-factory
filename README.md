# Claude Code software factory

Six agents (orchestrator, architect, oracle, worker, validator, integrator), the guard hook that
keeps each one in its role, and the tools they use (`factory-mutate`, `factory-browser-check`).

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
