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
`factory-crap`, `factory-dry`, `factory-browser-check`).

## How judgment and checks are split

- **`factory-gate`** runs the project's deterministic checks from `.factory/gate.json` (build,
  types, lint, format, import boundaries, the test suite) and compares each with its baseline by
  exit code. The orchestrator runs it before every validation round, and failing static checks go
  straight back to workers without spending a validator round. `gate.json` persists across tasks.
- **C-items:** when a task relies on a rule a tool could enforce (an import boundary, a banned
  legacy API, an invariant), the architect plans a check for it instead of a prose convention. A
  worker adds it and shows it fails on a deliberate violation, and at the end of the task it
  becomes a regular gate check.
- **`factory-crap`** (a gate check) fails when the task adds a complex, under-tested function, or
  makes one worse: CRAP = CC² × (1 − coverage)³ + CC above 30. It compares with the base commit
  per function, so existing debt never blocks a task, but code that loses its tests does.
  `factory-crap --all` audits the whole project instead (every function counts as new).
- **`factory-dry`** lists structurally similar functions where one side is new code, compared
  with the whole project. It's advisory: the validator decides which are real duplication.
  `factory-dry --all` lists every candidate pair in the project.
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

## Uncle Bob's tools (crapper, dryer, mutator)

`factory-crap`, `factory-dry`, and `factory-mutate` for Go, Java, Clojure and Swift run Robert
C. Martin's [crapper](https://github.com/unclebob/crapper),
[dryer](https://github.com/unclebob/dryer) and [mutator](https://github.com/unclebob/mutator)
(0BSD). They have no releases, so the factory follows their main branch:

- `./install.py` clones them into `~/.cache/factory-vendor/`, each with its own venv. A tool
  that needs one also clones it on first use.
- At most once a day, a tool that uses them fetches upstream and moves to the newest commit
  (`FACTORY_VENDOR_UPDATE=always|daily|never`). Each new commit is smoke-tested. If it fails
  with the newest dependencies, it's rebuilt with the bounds in
  `agents/tools/factory-vendor-constraints.txt`. If it still fails, it goes back to the last
  commit that worked and skips the broken one until upstream moves again.
- `~/.claude/agents/tools/factory-vendor status | update | pin NAME COMMIT | unpin NAME`.

They run on temporary copies of the project and never write into it: no `.metrics/` or
`target/`, and the coverage tools crapper installs land in an overlay venv or a copied
`node_modules`, not the project's. For Vitest, `factory-crap` installs the coverage provider
into the copy itself, keeping `package-lock.json`, so the tests run against the project's locked
dependencies rather than whatever npm resolves that day. When a coverage run has failing tests,
the report names them and points to the full log in `~/.cache/factory-crap/`. The mutation backends stay mutmut, Stryker and
cargo-mutants where they exist, since their mutation sets are richer. mutator covers the
languages that had none. Unlike its own score, uncovered sites count as surviving.

## Not included

Credentials, session history, memory and other settings. Per-project decisions live in each
project's `.factory/`. Stryker is installed per project by the factory.

## Uninstall

Delete the files listed under `agents/` from `~/.claude/agents`, the `factory-guard.py` entry
from `hooks.PreToolUse` in `~/.claude/settings.json`, and the caches `~/.cache/factory-vendor`,
`~/.cache/factory-crap` and `~/.cache/factory-mutate`.
