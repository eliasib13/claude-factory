#!/usr/bin/env python3
"""Install the software factory into Claude Code's user config.

  ./install.py            install or update the files and the guard hook, check dependencies, and
                          fetch or update Uncle Bob's crapper, dryer and mutator (--no-vendor skips)
  ./install.py --dry-run  show what would change, change nothing
  ./install.py --check    compare the installed copy with this repo (exit 1 if they differ)
  ./install.py --import   copy edits made in the installed files back into this repo

The target is $CLAUDE_CONFIG_DIR, or ~/.claude. Replaced files are kept in
<target>/factory-backups/<timestamp>/. Other agents, hooks and settings are left alone.
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent
DEFAULT = Path.home() / ".claude"
TARGET = Path(os.environ.get("CLAUDE_CONFIG_DIR") or DEFAULT).expanduser().absolute()
MATCHER = "Write|Edit|MultiEdit|NotebookEdit|Bash"
GUARD = "hooks/factory-guard.py"
CUSTOM = TARGET != DEFAULT  # agent files name ~/.claude/agents; adapt that for other targets


def files():
    return sorted(p.relative_to(REPO / "agents") for p in (REPO / "agents").rglob("*")
                  if p.is_file() and "__pycache__" not in p.parts and ".bak" not in p.name)


def render(rel):
    data = (REPO / "agents" / rel).read_bytes()
    if CUSTOM and rel.suffix == ".md":
        data = data.replace(b"~/.claude/agents", str(TARGET / "agents").encode())
    return data


def unrender(rel, data):
    if CUSTOM and rel.suffix == ".md":
        data = data.replace(str(TARGET / "agents").encode(), b"~/.claude/agents")
    return data


def write(path, data, mode):
    """Atomic write that follows a symlink instead of replacing it."""
    path = Path(os.path.realpath(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def hook_command():
    guard = f"{TARGET}/agents/{GUARD}" if CUSTOM else f"$HOME/.claude/agents/{GUARD}"
    return f'python3 "{guard}"'


def merged_settings(text):
    """settings.json with exactly one factory-guard hook; everything else unchanged."""
    cfg = json.loads(text) if text.strip() else {}
    if not isinstance(cfg, dict):
        raise ValueError("the top level is not an object")
    hooks = cfg.setdefault("hooks", {})
    entries = hooks.setdefault("PreToolUse", [])
    want = {"matcher": MATCHER,
            "hooks": [{"type": "command", "command": hook_command(), "timeout": 10}]}
    others, found = [], []
    for e in entries:
        rest = [h for h in e.get("hooks", []) if "factory-guard.py" not in h.get("command", "")]
        if len(rest) == len(e.get("hooks", [])):
            others.append(e)
        else:
            found.append(e)
            if rest:
                others.append({**e, "hooks": rest})
    if found == [want]:
        return text.encode()
    hooks["PreToolUse"] = others + [want]
    return (json.dumps(cfg, indent=2, ensure_ascii=False) + "\n").encode()


def vendor():
    """Fetch or update crapper, dryer and mutator now, with the installed copy of factory_lib."""
    print("\nUncle Bob's tools (crapper, dryer, mutator; followed upstream, smoke-tested):")
    sys.path.insert(0, str(TARGET / "agents" / "tools"))
    try:
        import factory_lib
    except ImportError as e:
        print(f"  MISSING factory_lib ({e})")
        return
    for name in factory_lib.TOOLS:
        try:
            factory_lib.ensure(name, update="always")
            print(f"  ok      {name} at {factory_lib.head(factory_lib.HOME / name)[:10]}")
        except factory_lib.VendorError as e:
            first = str(e).splitlines()[0]
            print(f"  ERROR   {name}: {first}\n          factory-crap / factory-dry / mutation for "
                  "Go, Java, Clojure and Swift report ERROR until this works; retry with "
                  "~/.claude/agents/tools/factory-vendor update")


def dependencies():
    print("\nDependencies:")
    pw = Path.home() / ".cache/factory-browser/node_modules/playwright-core"
    browser = any(map(shutil.which, ("chromium", "google-chrome-stable", "google-chrome", "brave")))
    for ok, name, why, fix in (
        (shutil.which("python3"), "python3", "guard hook and factory-mutate", "install Python 3"),
        (shutil.which("git"), "git", "finding changed code", "install git"),
        (shutil.which("node"), "node", "JS/TS mutation testing, browser check", "install Node.js"),
        (browser, "Chromium/Chrome/Brave", "browser check", "install one of them"),
        (pw.is_dir(), "playwright-core", "browser check",
         "npm install --prefix ~/.cache/factory-browser playwright-core --ignore-scripts"),
        (shutil.which("uv") or shutil.which("uvx"), "uv", "Python mutation testing",
         "https://docs.astral.sh/uv/"),
        (shutil.which("cargo-mutants"), "cargo-mutants", "Rust mutation testing",
         "cargo install cargo-mutants --locked"),
        (sys.version_info >= (3, 11) or shutil.which("uv"), "python3 >= 3.11 (or uv)",
         "crapper, dryer and mutator", "install Python 3.11+ or uv"),
        (shutil.which("cargo-llvm-cov") or shutil.which("cargo-tarpaulin") or not shutil.which("cargo"),
         "cargo-llvm-cov", "CRAP scores for Rust", "cargo install cargo-llvm-cov --locked"),
    ):
        print(f"  {'ok     ' if ok else 'MISSING'} {name} ({why})" + ("" if ok else f" -> {fix}"))


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--check", action="store_true")
    g.add_argument("--import", dest="import_", action="store_true")
    ap.add_argument("--no-vendor", action="store_true",
                    help="don't fetch or update crapper, dryer and mutator now (they're fetched on "
                         "first use anyway)")
    args = ap.parse_args()
    print(f"Target: {TARGET}")

    if args.import_:
        for rel in files():
            src, dst = TARGET / "agents" / rel, REPO / "agents" / rel
            if not src.is_file():
                print(f"  not installed: {rel}")
                continue
            data = unrender(rel, src.read_bytes())
            if data != dst.read_bytes():
                write(dst, data, dst.stat().st_mode & 0o777)
                print(f"  imported {rel}")
        print("Done. Review with `git diff`.")
        return 0

    # Work everything out first, so an unreadable settings.json stops us before any write.
    plan = []
    for rel in files():
        dst = TARGET / "agents" / rel
        mode = 0o755 if os.access(REPO / "agents" / rel, os.X_OK) else 0o644
        data = render(rel)
        same = dst.is_file() and dst.read_bytes() == data and (
            mode == 0o644 or os.access(dst, os.X_OK))
        if not same:
            plan.append((dst, data, mode))
    settings = TARGET / "settings.json"
    try:
        text = settings.read_text() if settings.exists() else ""
        new = merged_settings(text)
    except (OSError, ValueError, AttributeError, TypeError) as e:
        print(f"ERROR: can't merge the hook into {settings}: {e}\nNothing was changed.")
        return 2
    if new != text.encode():
        plan.append((settings, new, settings.stat().st_mode & 0o777 if settings.exists() else 0o600))

    backup = TARGET / "factory-backups" / time.strftime("%Y%m%d-%H%M%S")
    writing = not (args.dry_run or args.check)
    for dst, data, mode in plan:
        rel = dst.relative_to(TARGET)
        exists = dst.exists()
        if writing:
            if exists:
                (backup / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst, backup / rel)
            write(dst, data, mode)
        verb = ("differs" if exists else "missing") if args.check else \
               ("update" if exists else "create")
        print(f"  {verb} {rel}")
    if not plan:
        print("  up to date")
    if writing and backup.exists():
        print(f"Replaced files are in {backup}")
    if args.check:
        return 1 if plan else 0
    dependencies()
    if writing and not args.no_vendor:
        vendor()
    if writing and plan:
        print("\nRestart Claude Code, then run `claude --agent orchestrator` in a project.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
