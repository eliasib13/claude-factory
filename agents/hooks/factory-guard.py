#!/usr/bin/env python3
"""Software-factory guard, wired as a PreToolUse hook in each factory agent's frontmatter.

Usage: factory-guard.py [role]
The role is normally taken from the hook input's `agent_type` (set for `claude --agent X`
main sessions and for subagents). Calls from any non-factory agent or session pass through.

Exit 0 = allow, exit 2 = block (stderr goes back to the agent), or print JSON with
permissionDecision "ask" to force a user confirmation prompt.

This is a best-effort guard: it catches the common ways an agent might step out of its role
(Write/Edit outside its area, mutating git, push/deploy, obvious shell writes). It cannot catch
every possible shell trick (e.g. `python -c "open(...).write(...)"`).
"""
import fnmatch
import json
import os
import re
import shlex
import sys

FACTORY_ROLES = {"orchestrator", "architect", "oracle", "worker", "validator", "integrator"}
data = json.load(sys.stdin)
ROLE = sys.argv[1] if len(sys.argv) > 1 else data.get("agent_type", "")
if ROLE not in FACTORY_ROLES:
    sys.exit(0)  # not a factory agent: no restrictions
tool = data.get("tool_name", "")
inp = data.get("tool_input") or {}
cwd = data.get("cwd") or os.getcwd()
# SESSION_ROOT: where the session started. Nothing outside it is ever writable.
SESSION_ROOT = os.path.realpath(os.environ.get("CLAUDE_PROJECT_DIR") or cwd)


def inside(p, root):
    return p == root or p.startswith(root + "/")


def find_project_root(start):
    """The factory project a path belongs to: the nearest directory, at or below SESSION_ROOT,
    that holds (or, for a path inside `.factory/`, is about to hold) a `.factory/` dir. This
    lets the factory work on a new project in a child folder of where the session started
    (e.g. session in ~/Projects, project in ~/Projects/new-app). Falls back to SESSION_ROOT."""
    p = os.path.realpath(start)
    if not inside(p, SESSION_ROOT):
        return SESSION_ROOT
    parts = os.path.relpath(p, SESSION_ROOT).split(os.sep)
    if ".factory" in parts:  # path is in some .factory/: its parent is the project root
        i = len(parts) - 1 - parts[::-1].index(".factory")
        return os.path.realpath(os.path.join(SESSION_ROOT, *parts[:i]))
    d = p
    while inside(d, SESSION_ROOT):
        if os.path.isdir(os.path.join(d, ".factory")):
            return d
        if d == SESSION_ROOT:
            break
        d = os.path.dirname(d)
    return SESSION_ROOT


# ROOT: project the current call works in, from the shell cwd (refined per path for writes).
ROOT = find_project_root(cwd)

WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}

# Paths (relative to project root) each role may write with Write/Edit tools.
WRITE_RULES = {
    "orchestrator": [".factory/*"],
    "architect": [".factory/specs.md", ".factory/gate.json"],
    "oracle": [".factory/research/*.md"],
    "validator": [".factory/validation-*.md", ".factory/mutation-equivalent.txt"],
    "integrator": [],  # it has no write tools anyway
}
READ_ONLY_SHELL_ROLES = {"architect", "oracle", "validator"}


def deny(msg):
    print(f"[factory-guard:{ROLE}] BLOCKED: {msg}", file=sys.stderr)
    sys.exit(2)


def ask(msg):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "ask",
        "permissionDecisionReason": f"[factory-guard:{ROLE}] {msg}",
    }}))
    sys.exit(0)


def rel(path):
    """Project-relative path, or None if it lies outside the project."""
    p = path if os.path.isabs(path) else os.path.join(cwd, path)
    r = os.path.relpath(os.path.realpath(p), ROOT)
    return None if r == ".." or r.startswith("../") else r


def matches(r, patterns):
    return any(fnmatch.fnmatch(r, pat) for pat in patterns)


def active_files():
    try:
        with open(os.path.join(ROOT, ".factory", "active-files.txt")) as f:
            return [l.strip() for l in f if l.strip() and not l.strip().startswith("#")]
    except FileNotFoundError:
        return []


# ---------------------------------------------------------------- write tools
if tool in WRITE_TOOLS:
    path = inp.get("file_path") or inp.get("notebook_path") or ""
    abs_path = os.path.realpath(path if os.path.isabs(path) else os.path.join(cwd, path))
    if not inside(abs_path, SESSION_ROOT):
        deny(f"{path} is outside the session folder ({SESSION_ROOT}).")
    ROOT = find_project_root(os.path.dirname(abs_path))
    r = rel(path)
    if r is None:
        deny(f"{path} is outside the project ({ROOT}).")
    if ROLE == "worker":
        if r.startswith(".factory/"):
            deny("workers must not write factory files; report back to the orchestrator instead.")
        allowed = active_files()
        if not matches(r, allowed):
            deny(f"{r} is not in your assigned files (.factory/active-files.txt). "
                 "Report STATUS: BLOCKED and explain why you need it.")
    else:
        allowed = WRITE_RULES.get(ROLE, [])
        if not matches(r, allowed):
            deny(f"role '{ROLE}' may only write {allowed or 'nothing'}; tried {r}.")
    sys.exit(0)

if tool != "Bash":
    sys.exit(0)

# ---------------------------------------------------------------------- bash
cmd = inp.get("command", "")
# Same command with quoted strings blanked, so `grep "=>"` or `-m "fix deploy"` don't trip checks.
cmd_nq = re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", "''", cmd)

GIT = r"\bgit\s+(?:-[Cc]\s+\S+\s+)*"
GIT_PUSH = re.compile(GIT + r"push\b")
FORCE_PUSH = re.compile(GIT + r"push\b.*(\s--force\b|\s-f\b|\s--force-with-lease\b|\s\+\S)")
GIT_MUTATE = re.compile(GIT + r"(commit|merge|rebase|reset|checkout|switch|tag|stash|cherry-pick"
                        r"|revert|am|apply|clean|restore|rm|mv|add|branch\s+-[dDmMcC])\b")
OUTWARD = re.compile(
    r"\bgh\s+(pr\s+(create|merge)|release\s+create|workflow\s+run)\b"
    r"|\b(npm|pnpm|yarn|cargo|twine|gem|poetry)\s+publish\b"
    r"|\bdocker\s+push\b"
    r"|\bkubectl\s+(apply|create|delete|rollout|set|scale|patch)\b"
    r"|\bhelm\s+(install|upgrade|uninstall)\b"
    r"|\bterraform\s+(apply|destroy)\b"
    r"|\b(fly|flyctl|vercel|netlify|railway|heroku|wrangler|firebase|serverless|sls)\b.*\bdeploy\b"
    r"|\bvercel\b.*--prod\b"
    r"|\b(make|just|task)\s+\S*deploy"
    r"|\b(npm|pnpm|yarn)\s+(run\s+)?\S*deploy"
    r"|\S*deploy\S*\.sh\b"
)
GENERIC_DEPLOY = re.compile(r"\bdeploy\b")

if ROLE == "integrator":
    if FORCE_PUSH.search(cmd):
        deny("force-push is never allowed.")
    if GIT_PUSH.search(cmd) or OUTWARD.search(cmd) or GENERIC_DEPLOY.search(cmd_nq):
        ask("outward-facing action (push / PR / publish / deploy). Approve only if you agreed to it.")
    sys.exit(0)

if GIT_PUSH.search(cmd) or OUTWARD.search(cmd):
    deny("push / PR / publish / deploy is reserved for the integrator.")
if GIT_MUTATE.search(cmd):
    deny("mutating git commands are reserved for the integrator.")

if ROLE in READ_ONLY_SHELL_ROLES:
    # Walk the command segment by segment, tracking `cd`, so `cd /tmp/x && sed -i ... f` is
    # judged by where f really is. Reading from the project into /tmp (cp src /tmp/x) is fine.
    TMP_ROOTS = [os.path.realpath(d) for d in {"/tmp", os.environ.get("TMPDIR") or "/tmp"}]

    def safe(target, vcwd):
        if target in ("/dev/null", "/dev/stdout", "/dev/stderr") or target.startswith("&"):
            return True
        t = os.path.expandvars(os.path.expanduser(target))
        if "$" in t:  # unresolved variable: only accept the obvious temp spellings
            return bool(re.match(r"^\$\{?TMPDIR\}?(/|$)", target))
        p = os.path.realpath(t if os.path.isabs(t) else os.path.join(vcwd, t))
        if inside(p, ROOT) or inside(p, SESSION_ROOT):  # never safe inside the project, even under /tmp
            return False
        return any(p == r or p.startswith(r + "/") for r in TMP_ROOTS)

    vcwd = cwd
    for seg in re.split(r"&&|\|\||[;|\n]", cmd_nq):
        for m in re.finditer(r"(?<![<>&0-9])(?:&>|[0-9]?>>?)\s*(?!&)([^\s;|&()]+)", seg):
            if not safe(m.group(1), vcwd):
                deny(f"read-only role: shell redirection to {m.group(1)} is not allowed "
                     "(use /tmp for scratch, or the Write tool for your own output file).")
        try:
            words = shlex.split(re.sub(r"(?<![<>&0-9])(?:&>|[0-9]?>>?)\s*\S+", " ", seg))
        except ValueError:
            words = seg.split()
        while words and re.match(r"^\w+=", words[0]):  # skip VAR=value prefixes
            words.pop(0)
        if words and words[0] in ("sudo", "command", "env", "time", "nice"):
            words.pop(0)
        if not words:
            continue
        name = os.path.basename(words[0])
        args = [w for w in words[1:] if not w.startswith("-")]
        if name in ("cd", "pushd"):
            if args:
                t = os.path.expandvars(os.path.expanduser(args[0]))
                vcwd = os.path.realpath(t if os.path.isabs(t) else os.path.join(vcwd, t))
            continue
        if name in ("sed", "perl") and re.search(r"(^|\s)-[a-zA-Z]*i", seg):
            has_e = any(w in ("-e", "--expression") or w.startswith("-e") for w in words[1:])
            files = args if (has_e or name == "perl" and "-e" in seg) else args[1:]
            if not files or not all(safe(f, vcwd) for f in files):
                deny("read-only role: in-place edits (sed -i / perl -i) are only allowed under /tmp.")
        if name in ("cp", "ln", "install", "rsync"):
            t_opt = next((words[i + 1] for i, w in enumerate(words[:-1]) if w in ("-t", "--target-directory")), None)
            dest = t_opt or (args[-1] if len(args) >= 2 else None)
            if dest is None or not safe(dest, vcwd):
                deny(f"read-only role: '{name}' may only write under /tmp (destination: {dest}).")
        if name in ("rm", "mv", "touch", "mkdir", "rmdir", "truncate", "chmod", "chown", "tee", "dd"):
            targets = [a.split("=", 1)[1] if name == "dd" and a.startswith("of=") else a
                       for a in args if name != "dd" or a.startswith("of=")]
            if (targets or name != "dd") and not (targets and all(safe(t, vcwd) for t in targets)):
                deny(f"read-only role: '{name}' outside /tmp is not allowed.")

sys.exit(0)
