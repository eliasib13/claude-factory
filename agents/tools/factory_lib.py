"""Shared helpers for the factory tools that run Uncle Bob's analyzers.

crapper, dryer and mutator (github.com/unclebob/<name>, 0BSD) have no releases: their main
branch is the product. They are kept as git checkouts in ~/.cache/factory-vendor/<name>, each
with its own .venv, and followed automatically:

  * At most once a day (FACTORY_VENDOR_UPDATE=daily, the default; or "always" / "never") a tool
    that needs them fetches the upstream branch and moves to its newest commit.
  * When that commit, or its dependencies, change, a smoke test runs the tool on a tiny sample.
    If it fails with the newest dependencies, the venv is rebuilt with the known-good bounds in
    factory-vendor-constraints.txt. If it still fails, the checkout goes back to the last commit
    that passed, and that upstream commit is skipped until a newer one appears.
  * `factory-vendor pin <name> <commit>` freezes a tool at a commit; `unpin` follows upstream again.

Nothing here writes into the project being analyzed. Callers run the tools on temporary copies.
"""
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TOOLS = ("crapper", "dryer", "mutator")
NEEDS = {"mutator": ("crapper",)}  # mutator imports crapper from the sibling checkout
UPSTREAM = "https://github.com/unclebob/{}.git"
HOME = Path(os.environ.get("FACTORY_VENDOR_DIR") or
            Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "factory-vendor")
CONSTRAINTS = Path(__file__).resolve().parent / "factory-vendor-constraints.txt"
DAY = 24 * 3600
MIN_PY = (3, 11)


class VendorError(Exception):
    pass


def log(msg):
    print(f"[factory-vendor] {msg}", file=sys.stderr, flush=True)


def run(cmd, cwd=None, timeout=600, env=None):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)
        return p.returncode, p.stdout + p.stderr
    except FileNotFoundError as e:
        return 127, str(e)
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout}s: {' '.join(map(str, cmd))}"


def tail(text, n=20):
    lines = [l for l in text.splitlines() if l.strip()]
    return "\n".join(lines[-n:])


# ------------------------------------------------------------------ state
def _state_path():
    return HOME / "state.json"


def load_state():
    try:
        return json.loads(_state_path().read_text())
    except (OSError, ValueError):
        return {}


def save_state(state):
    HOME.mkdir(parents=True, exist_ok=True)
    tmp = _state_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n")
    os.replace(tmp, _state_path())


@contextlib.contextmanager
def locked():
    HOME.mkdir(parents=True, exist_ok=True)
    with open(HOME / ".lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


# ------------------------------------------------------------------ git
def git(repo, *args, timeout=120):
    return run(["git", "-C", str(repo), *args], timeout=timeout)


def head(repo):
    rc, out = git(repo, "rev-parse", "HEAD")
    return out.strip() if rc == 0 else None


def checkout(repo, sha):
    rc, out = git(repo, "-c", "advice.detachedHead=false", "checkout", "-q", "--detach", sha)
    if rc != 0:
        raise VendorError(f"can't check out {sha[:10]} in {repo}:\n{tail(out)}")


def upstream_head(repo):
    """Newest commit of the upstream default branch, or None when offline."""
    rc, out = git(repo, "fetch", "-q", "--prune", "origin", timeout=120)
    if rc != 0:
        log(f"{repo.name}: can't reach upstream ({tail(out, 2)}); keeping the current copy")
        return None
    git(repo, "remote", "set-head", "origin", "--auto")
    rc, out = git(repo, "rev-parse", "origin/HEAD")
    return out.strip() if rc == 0 else None


def short_log(repo, old, new):
    rc, out = git(repo, "log", "--oneline", "--no-decorate", f"{old}..{new}")
    return out.strip().splitlines() if rc == 0 else []


# ------------------------------------------------------------------ python env
def python_bin():
    """A python3 >= 3.11 to build the venvs with."""
    cands = [os.environ.get("FACTORY_VENDOR_PYTHON"), "python3", "python3.13", "python3.12",
             "python3.11"]
    for c in filter(None, cands):
        exe = shutil.which(c)
        if not exe:
            continue
        rc, out = run([exe, "-c", "import sys; print(*sys.version_info[:2])"], timeout=30)
        if rc == 0 and tuple(map(int, out.split())) >= MIN_PY:
            return exe
    if shutil.which("uv"):
        rc, out = run(["uv", "python", "find", ">=3.11"], timeout=120)
        if rc == 0 and out.strip():
            return out.strip().splitlines()[-1]
    raise VendorError("crapper, dryer and mutator need Python >= 3.11 (set FACTORY_VENDOR_PYTHON "
                      "to one, or install uv)")


def deps_key(repo, constrained):
    h = hashlib.sha256()
    for f in ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt"):
        if (repo / f).is_file():
            h.update(f.encode() + (repo / f).read_bytes())
    if constrained and CONSTRAINTS.is_file():
        h.update(CONSTRAINTS.read_bytes())
    h.update(str(constrained).encode())
    return h.hexdigest()[:16]


def build_venv(repo, constrained):
    venv = repo / ".venv"
    shutil.rmtree(venv, ignore_errors=True)
    rc, out = run([python_bin(), "-m", "venv", str(venv)], timeout=300)
    if rc != 0:
        raise VendorError(f"{repo.name}: can't create a venv:\n{tail(out)}")
    cmd = [str(venv / "bin/python"), "-m", "pip", "install", "-q", "--disable-pip-version-check"]
    if constrained and CONSTRAINTS.is_file():
        cmd += ["-c", str(CONSTRAINTS)]
    rc, out = run(cmd + ["-e", str(repo)], timeout=900)
    if rc != 0:
        raise VendorError(f"{repo.name}: pip install failed:\n{tail(out)}")


SAMPLE = '''def alpha(xs, limit):
    total = 0
    for x in xs:
        if x > limit and x % 2 == 0:
            total = total + x
    return total


def beta(items, cap):
    acc = 0
    for item in items:
        if item > cap and item % 2 == 0:
            acc = acc + item
    return acc
'''
SMOKE = {  # args after `python -m <tool>`, and text the output must contain
    "crapper": (["--no-coverage", "--root", "{d}"], "alpha"),
    "dryer": (["--root", "{d}", "--min-lines", "3", "--min-nodes", "5"], "DUPLICATE"),
    "mutator": (["--scan", "--root", "{d}", "{d}/sample.py"], "Scan:"),
}


def smoke(name):
    """Run the tool on a tiny sample; return None if it works, else the failure output."""
    with tempfile.TemporaryDirectory(prefix=f"factory-vendor-{name}-") as d:
        Path(d, "sample.py").write_text(SAMPLE)
        args, expect = SMOKE[name]
        rc, out = run([str(HOME / name / ".venv/bin/python"), "-m", name,
                       *[a.format(d=d) for a in args]], cwd=d, timeout=300)
        return None if rc == 0 and expect in out else f"exit {rc}\n{tail(out)}"


def _make_ready(name, st):
    """Venv up to date for the checked-out commit, and the tool working. Returns error text."""
    repo = HOME / name
    err = None
    newest = deps_key(repo, False)
    # The newest dependencies are retried weekly after they fail, not on every rebuild.
    skip_newest = (st.get("newest_failed", {}).get("key") == newest and
                   time.time() - st["newest_failed"].get("at", 0) < 7 * DAY)
    for constrained in ((True,) if skip_newest else (False, True)):
        key = deps_key(repo, constrained)
        if st.get("deps") != key or not (repo / ".venv/bin/python").exists():
            log(f"{name}: installing dependencies" + (" (with known-good bounds)" if constrained else ""))
            try:
                build_venv(repo, constrained)
            except VendorError as e:
                err = str(e)
                continue
            st["deps"] = key
        err = smoke(name)
        if err is None:
            if not constrained:
                st.pop("newest_failed", None)
            return None
        if not constrained:
            st["newest_failed"] = {"key": newest, "at": time.time()}
        log(f"{name}: smoke test failed" + ("" if constrained else
                                            "; retrying with known-good dependency bounds"))
    st.pop("newest_failed", None)  # both failed: the commit is broken, not the dependencies
    return err


# ------------------------------------------------------------------ main entry
def ensure(name, update=None, _done=None):
    """Make tool `name` ready (cloned, current per policy, smoke-tested) and return the command
    prefix that runs it: [python, "-m", name]. Raises VendorError when it can't be made to work."""
    _done = set() if _done is None else _done
    for dep in NEEDS.get(name, ()):
        if dep not in _done:
            ensure(dep, update, _done)
    _done.add(name)
    policy = update or os.environ.get("FACTORY_VENDOR_UPDATE", "daily")
    repo = HOME / name
    with locked():
        state = load_state()
        st = state.setdefault(name, {})
        if not (repo / ".git").is_dir():
            log(f"{name}: cloning {UPSTREAM.format(name)}")
            HOME.mkdir(parents=True, exist_ok=True)
            shutil.rmtree(repo, ignore_errors=True)
            rc, out = run(["git", "clone", "-q", UPSTREAM.format(name), str(repo)], timeout=300)
            if rc != 0:
                raise VendorError(f"{name}: clone failed:\n{tail(out)}")
            st.clear()
            st["last_check"] = time.time()
        before = head(repo)
        target = None
        if st.get("pinned"):
            target = st["pinned"]
            if git(repo, "cat-file", "-e", f"{target}^{{commit}}")[0] != 0:
                upstream_head(repo)
        elif policy == "always" or (policy == "daily" and
                                    time.time() - st.get("last_check", 0) > DAY):
            target = upstream_head(repo)
            st["last_check"] = time.time()
            if target and target == st.get("bad"):
                target = None  # known broken: wait for a newer commit
        if target and target != before:
            checkout(repo, target)
            changes = short_log(repo, before, target)
            log(f"{name}: updated {before[:7]} -> {target[:7]} ({len(changes)} commit(s))")
            for c in changes[:10]:
                log(f"    {c}")
        now = head(repo)
        # What this tool was last verified with: its commit, plus those of the tools it imports.
        ident = "+".join([now, *(head(HOME / d) or "" for d in NEEDS.get(name, ()))])
        if ident != st.get("verified") or not (repo / ".venv/bin/python").exists():
            err = _make_ready(name, st)
            if err is None:
                st["good"], st["verified"] = now, ident
                st.pop("bad", None)
            else:
                good = st.get("good")
                if not good or good == now or st.get("pinned"):
                    save_state(state)
                    raise VendorError(f"{name} at {now[:10]} doesn't work:\n{err}")
                log(f"{name}: upstream {now[:7]} is broken; staying on {good[:7]}.\n{err}")
                st["bad"] = now
                checkout(repo, good)
                err2 = _make_ready(name, st)
                if err2 is not None:
                    save_state(state)
                    raise VendorError(f"{name}: last good commit {good[:10]} fails too:\n{err2}")
                st["verified"] = "+".join([good, *(head(HOME / d) or "" for d in NEEDS.get(name, ()))])
        save_state(state)
    return [str(repo / ".venv/bin/python"), "-m", name]


def status():
    state = load_state()
    rows = []
    for name in TOOLS:
        repo, st = HOME / name, state.get(name, {})
        rows.append({"tool": name, "installed": (repo / ".git").is_dir(),
                     "commit": (head(repo) or "")[:10] if (repo / ".git").is_dir() else None,
                     "good": (st.get("good") or "")[:10] or None,
                     "pinned": st.get("pinned"), "skipping_broken": st.get("bad"),
                     "last_check": time.strftime("%Y-%m-%d %H:%M", time.localtime(st["last_check"]))
                     if st.get("last_check") else None})
    return rows


def pin(name, sha):
    with locked():
        state = load_state()
        st = state.setdefault(name, {})
        if sha:
            repo = HOME / name
            rc, out = git(repo, "rev-parse", "--verify", f"{sha}^{{commit}}")
            if rc != 0:
                upstream_head(repo)
                rc, out = git(repo, "rev-parse", "--verify", f"{sha}^{{commit}}")
            if rc != 0:
                raise VendorError(f"{name}: unknown commit {sha}")
            st["pinned"] = out.strip()
        else:
            st.pop("pinned", None)
            st["last_check"] = 0
        save_state(state)


# ------------------------------------------------------------------ EDN (the tools' snapshots)
_EDN_TOKEN = re.compile(r'''\s*(?:([\[\]{}()])|"((?:\\.|[^"\\])*)"|(#?[^\s,\[\]{}()"]+)|,)''', re.S)


def read_edn(text):
    """Minimal EDN reader for the snapshots crapper and dryer write: maps, vectors, lists,
    strings, keywords (returned without the colon), numbers, nil, true and false."""
    toks, pos = [], 0
    text = re.sub(r";[^\n]*", "", text)
    while pos < len(text):
        m = _EDN_TOKEN.match(text, pos)
        if not m or m.end() == pos:
            if text[pos:].strip():
                raise ValueError(f"bad EDN at {pos}: {text[pos:pos + 30]!r}")
            break
        pos = m.end()
        if m.group(1):
            toks.append(("p", m.group(1)))
        elif m.group(2) is not None:
            toks.append(("s", json.loads('"' + m.group(2) + '"')))
        elif m.group(3):
            toks.append(("a", m.group(3)))
    i = 0

    def atom(a):
        if a == "nil":
            return None
        if a in ("true", "false"):
            return a == "true"
        if a.startswith(":"):
            return a[1:]
        try:
            return int(a)
        except ValueError:
            pass
        try:
            return float(a.rstrip("MN"))
        except ValueError:
            return a

    def value():
        nonlocal i
        kind, t = toks[i]
        i += 1
        if kind == "s":
            return t
        if kind == "a":
            return atom(t)
        close = {"[": "]", "(": ")", "{": "}"}[t]
        items = []
        while toks[i] != ("p", close):
            items.append(value())
        i += 1
        return dict(zip(items[::2], items[1::2])) if t == "{" else items

    return value()


# ------------------------------------------------------------------ git diff and project copies
DEP_DIRS = ("node_modules", ".venv", "venv")
SKIP = {".git", ".factory", ".metrics", "target", "__pycache__", ".stryker-tmp", "mutants",
        "dist", "build", "coverage", ".pytest_cache", ".mypy_cache", ".tox"}


def git_root(start):
    rc, out = run(["git", "-C", str(start), "rev-parse", "--show-toplevel"], timeout=30)
    return Path(out.strip()).resolve() if rc == 0 else None


def resolve_commit(root, ref):
    rc, out = run(["git", "-C", str(root), "rev-parse", "--verify", "-q", f"{ref}^{{commit}}"],
                  timeout=30)
    return out.strip() if rc == 0 else None


def project_files(root):
    """Files of the working tree: tracked and untracked, minus what .gitignore excludes."""
    rc, out = run(["git", "-C", str(root), "ls-files", "-z", "-co", "--exclude-standard"], timeout=120)
    if rc == 0:
        files = [f for f in out.split("\0") if f]
    else:
        files = []
        for dp, dns, fns in os.walk(root):
            dns[:] = [d for d in dns if d not in SKIP and d not in DEP_DIRS and not d.startswith(".")]
            files += [os.path.relpath(os.path.join(dp, f), root) for f in fns]
    return [f for f in files if (root / f).is_file() and not set(Path(f).parts[:-1]) & SKIP]


def changed_lines(root, base):
    """{relative path: set of changed line numbers, or None for the whole file} for the working
    tree against `base`. Without a base commit every file counts as whole."""
    if not resolve_commit(root, base):
        return {f: None for f in project_files(root)}
    out = {}
    rc, untracked = run(["git", "-C", str(root), "ls-files", "-z", "-o", "--exclude-standard"])
    for f in untracked.split("\0"):
        if f and (root / f).is_file():
            out[f] = None
    rc, diff = run(["git", "-C", str(root), "diff", "--no-ext-diff", "--no-color", "-U0",
                    "--no-renames", "--no-prefix", base, "--"], timeout=120)
    cur = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            cur = line[4:].rstrip("\t")
            if cur.startswith('"'):  # quoted unusual name
                cur = json.loads(cur)
            if cur != "/dev/null" and (root / cur).is_file():
                out.setdefault(cur, set())
            else:
                cur = None
        elif line.startswith("@@") and cur is not None and out.get(cur) is not None:
            m = re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", line)
            a, n = int(m[1]), int(m[2] or 1)
            # A pure deletion marks the lines around it.
            out[cur].update(range(a, a + n) if n else (max(1, a), a + 1))
    return out


def overlay_venv(src_venv, dest):
    """A venv at dest that sees src_venv's packages but installs into itself, so a tool that adds
    coverage or pytest to "the project's interpreter" doesn't touch the real project."""
    py = src_venv / "bin/python"
    if not py.exists():
        return False
    rc, _ = run([str(py), "-m", "venv", str(dest)], timeout=300)
    if rc != 0:
        return False
    rc, out = run([str(py), "-c", "import site; print('\\n'.join(site.getsitepackages()))"])
    rc2, out2 = run([str(dest / "bin/python"), "-c", "import site; print(site.getsitepackages()[0])"])
    if rc or rc2:
        return False
    Path(out2.strip(), "_factory_project_venv.pth").write_text(out.strip() + "\n")
    return True


def materialize(root, dest, commit=None, full_node_modules=()):
    """A runnable copy of the project at dest: the working tree (or `commit`), with the project's
    dependency folders linked rather than copied (Python venvs get an overlay venv instead).
    Directories listed in full_node_modules get a real copy of node_modules, for tools that
    install into it."""
    dest.mkdir(parents=True)
    if commit:
        p1 = subprocess.Popen(["git", "-C", str(root), "archive", commit], stdout=subprocess.PIPE)
        p2 = subprocess.run(["tar", "-x", "-C", str(dest)], stdin=p1.stdout, capture_output=True)
        p1.wait()
        if p1.returncode or p2.returncode:
            raise VendorError(f"can't extract {commit[:10]}: {p2.stderr.decode()[-500:]}")
    else:
        for f in project_files(root):
            (dest / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / f, dest / f, follow_symlinks=False)
    for dp, dns, _ in os.walk(root):
        keep = []
        for d in dns:
            src, rel = Path(dp) / d, os.path.relpath(Path(dp) / d, root)
            if d in DEP_DIRS:
                target = dest / rel
                if target.exists() or not target.parent.is_dir():
                    continue
                if d == "node_modules" and Path(dp).resolve() in full_node_modules:
                    shutil.copytree(src, target, symlinks=True)
                elif d in (".venv", "venv") and overlay_venv(src, target):
                    pass
                else:
                    os.symlink(src, target)
            elif d not in SKIP and not d.startswith("."):
                keep.append(d)
        dns[:] = keep
    return dest
