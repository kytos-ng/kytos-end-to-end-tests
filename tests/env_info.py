"""Collect information about the environment the e2e tests run in.

Used by conftest.py to print a summary in the pytest header and to record
the same data as testsuite properties in the JUnit XML report. Every probe
is best-effort: failures are reported as "unknown" and never abort the run.
"""
import importlib.metadata as md
import json
import os
import subprocess
import textwrap
from pathlib import Path
from urllib.parse import unquote, urlparse

GIT_TIMEOUT = 5
MASK = "***"

# Distributions that make up the controller under test
KYTOS_DIST_PREFIXES = ("kytos", "amlight", "python-openflow")
KYTOS_CORE = "kytos"

# (name, default, secret) grouped by topic. Defaults mirror the ones used
# in tests/*.py and scripts/*.py so the header shows the effective value.
ENV_GROUPS = {
    "general": [
        ("SWITCH_CLASS", None, False),
        ("VIRTUAL_ENV", None, False),
        ("NAPPS_PATH", None, False),
        ("KYTOSD_EXTRA_ARGS", "", False),
        ("CUSTOM_SLEEP_TIME", "10", False),
        ("MININET_DOCKER_NETWORK", None, False),
        ("TESTS", None, False),
        ("RERUNS", None, False),
    ],
    "mongo": [
        ("MONGO_HOST_SEEDS", None, False),
        ("MONGO_DBNAME", None, False),
        ("MONGO_USERNAME", None, False),
        ("MONGO_PASSWORD", None, True),
        ("MONGO_MAX_POOLSIZE", "20", False),
        ("MONGO_MIN_POOLSIZE", "10", False),
    ],
    "kafka": [
        ("KAFKA_HOST_ADDR", None, False),
        ("KAFKA_TOPIC", "event_logs", False),
    ],
    "noviswitch": [
        ("NOVIVERSION", None, False),
        ("NOVISWITCHES", None, False),
        ("NOVISETTINGS", None, False),
        ("NOVIUSER", None, False),
        ("NOVIPASS", None, True),
        ("NOVILOCALIP", None, False),
        ("NOVIMAXWAIT", "30", False),
        ("NOVIMAXIFACES", "16", False),
    ],
    "p4ofswitch": [
        ("P4OFSWITCH_ARCH", "tf1", False),
        ("P4OFSWITCH_IMAGE", "amlight/p4ofswitch:latest", False),
        ("MYLOCALIP", None, False),
    ],
}

# Groups only shown when the matching SWITCH_CLASS is in use (or with -v)
SWITCH_GROUPS = {"noviswitch": "NoviSwitch", "p4ofswitch": "P4OfSwitch"}


def _git(path, *args):
    """Run a git command in path, returning stripped stdout or None."""
    try:
        res = subprocess.run(
            ["git", "-C", str(path), *args],
            capture_output=True, text=True, timeout=GIT_TIMEOUT, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    return res.stdout.strip()


def git_info(path, require_toplevel=False):
    """Return branch/commit/local-changes of the git work tree at path.

    With require_toplevel, path must be the root of the work tree; this
    avoids reporting an unrelated outer repository (e.g. a venv living
    inside some other checkout).
    """
    path = Path(path)
    toplevel = _git(path, "rev-parse", "--show-toplevel")
    if not toplevel:
        return None
    if require_toplevel and Path(toplevel).resolve() != path.resolve():
        return None
    commit = _git(path, "rev-parse", "--short=10", "HEAD")
    if not commit:
        return None
    branch = _git(path, "rev-parse", "--abbrev-ref", "HEAD")
    if branch == "HEAD":
        branch = _git(path, "describe", "--tags", "--exact-match") or "detached"
    status = _git(path, "status", "--porcelain")
    modified = untracked = None
    if status is not None:
        lines = [line for line in status.splitlines() if line]
        untracked = sum(1 for line in lines if line.startswith("??"))
        modified = len(lines) - untracked
    return {
        "branch": branch,
        "commit": commit,
        "modified": modified,
        "untracked": untracked,
    }


def describe_git(info):
    """Format git_info() output as 'branch @ commit (state)'."""
    if not info:
        return "unknown"
    text = f"{info.get('branch') or '?'} @ {info.get('commit') or '?'}"
    return f"{text} ({describe_changes(info)})"


def describe_changes(info):
    """Return 'clean', 'N modified, M untracked' or 'status unknown'."""
    modified, untracked = info.get("modified"), info.get("untracked")
    if modified is None:
        return "status unknown"
    if not modified and not untracked:
        return "clean"
    parts = []
    if modified:
        parts.append(f"{modified} modified")
    if untracked:
        parts.append(f"{untracked} untracked")
    return ", ".join(parts)


def is_dirty(info):
    """True when the tree has modified tracked files."""
    return bool(info and info.get("modified"))


def repo_info(rootpath):
    """Git info of this e2e tests repository, falling back to CI vars."""
    info = git_info(rootpath)
    if info:
        info["source"] = "git"
        return info
    for sha_var, ref_var in (
        ("CI_COMMIT_SHA", "CI_COMMIT_REF_NAME"),
        ("GITHUB_SHA", "GITHUB_REF_NAME"),
    ):
        if os.environ.get(sha_var):
            return {
                "branch": os.environ.get(ref_var),
                "commit": os.environ[sha_var][:10],
                "modified": None,
                "untracked": None,
                "source": sha_var,
            }
    return None


def _normalize(name):
    return name.lower().replace("_", "-").replace(".", "-")


def _dist_source_dir(dist, direct_url):
    """Best guess of the source checkout a distribution was installed from."""
    url = (direct_url or {}).get("url", "")
    if url.startswith("file://"):
        return Path(unquote(urlparse(url).path))
    # legacy 'setup.py develop' / egg-link installs: the egg-info lives
    # in the source dir itself
    dist_path = getattr(dist, "_path", None)
    if dist_path and str(dist_path).endswith(".egg-info"):
        return Path(dist_path).parent
    return None


def dist_info(dist):
    """Version, commit and branch of an installed distribution."""
    name = dist.metadata["Name"]
    info = {"name": name, "version": dist.version, "commit": None,
            "branch": None, "modified": None, "untracked": None}
    direct_url = None
    try:
        raw = dist.read_text("direct_url.json")
        direct_url = json.loads(raw) if raw else None
    except (OSError, ValueError):
        direct_url = None
    vcs = (direct_url or {}).get("vcs_info") or {}
    if vcs.get("commit_id"):
        info["commit"] = vcs["commit_id"][:10]
        info["branch"] = vcs.get("requested_revision")
    source_dir = _dist_source_dir(dist, direct_url)
    if source_dir:
        local = git_info(source_dir, require_toplevel=True)
        if local:
            info.update(local)
    return info


def kytos_dists():
    """Info for kytos core, napps and related libs, sorted by name."""
    found = {}
    for dist in md.distributions():
        try:
            name = dist.metadata["Name"]
        except Exception:  # pylint: disable=broad-except
            continue
        if not name:
            continue
        norm = _normalize(name)
        if not norm.startswith(KYTOS_DIST_PREFIXES) or norm in found:
            continue
        try:
            found[norm] = dist_info(dist)
        except Exception:  # pylint: disable=broad-except
            found[norm] = {"name": name, "version": dist.version}
    return [found[k] for k in sorted(found)]


def _novisettings_summary(value):
    """Summarize NOVISETTINGS without leaking anything but names/IPs."""
    source, data = "json", None
    try:
        if os.path.isfile(value):
            source = f"file:{value}"
            with open(value, encoding="utf8") as fp:
                data = json.load(fp)
        else:
            data = json.loads(value)
    except (OSError, ValueError):
        return f"{source} (unparseable)"
    if not isinstance(data, dict):
        return f"{source} (unexpected format)"
    switches = " ".join(
        f"{name}={sw.get('ip', '?') if isinstance(sw, dict) else '?'}"
        for name, sw in data.items()
    )
    return f"{source} [{switches}]"


def env_value(name, default, secret):
    """Effective value of an env var, masked when secret."""
    value = os.environ.get(name)
    if value is None:
        if default is None:
            return "<unset>"
        return f"{default} (default)" if default else "'' (default)"
    if secret:
        return MASK if value else "''"
    if name == "NOVISETTINGS":
        return _novisettings_summary(value)
    return value


def env_groups(verbose=False):
    """Return {group: [(name, value)]} for the groups worth showing."""
    switch_class = os.environ.get("SWITCH_CLASS")
    result = {}
    for group, variables in ENV_GROUPS.items():
        wanted = SWITCH_GROUPS.get(group)
        if wanted and switch_class != wanted and not verbose:
            continue
        result[group] = [(n, env_value(n, d, s)) for n, d, s in variables]
    return result


def collect(rootpath, verbose=False):
    """Collect everything once; reused by the header and the JUnit report."""
    return {
        "repo": repo_info(rootpath),
        "dists": kytos_dists(),
        "env": env_groups(verbose),
    }


def _short_name(name):
    norm = _normalize(name)
    for prefix in ("kytos-", "amlight-"):
        if norm.startswith(prefix):
            return norm[len(prefix):]
    return norm


def _dist_label(dist, with_branch=False, with_marker=True):
    text = dist.get("version") or "?"
    if dist.get("commit"):
        text += f"@{dist['commit']}"
        if with_branch and dist.get("branch"):
            text += f" ({dist['branch']})"
    if with_marker and is_dirty(dist):
        text += f"*{dist['modified']}"
    return text


def header_lines(info, verbose=False, width=120):
    """Format the collected info as pytest header lines."""
    lines = []
    repo = info["repo"]
    source = f" [from {repo['source']}]" if repo and repo.get("source") != "git" else ""
    lines.append(f"e2e repo: {describe_git(repo)}{source}")

    dists = info["dists"]
    core = next((d for d in dists if _normalize(d["name"]) == KYTOS_CORE), None)
    if core:
        state = f", {describe_changes(core)}" if core.get("modified") is not None else ""
        lines.append(f"kytos: {_dist_label(core, with_branch=True, with_marker=False)}{state}")
    else:
        lines.append("kytos: not installed in this environment")
    others = [d for d in dists if d is not core]
    if others:
        if verbose:
            lines.append("kytos napps/libs:")
            for dist in others:
                state = f", {describe_changes(dist)}" if dist.get("modified") is not None else ""
                label = _dist_label(dist, with_branch=True, with_marker=False)
                lines.append(f"  {dist['name']}: {label}{state}")
        else:
            text = ", ".join(f"{_short_name(d['name'])}={_dist_label(d)}" for d in others)
            lines.extend(textwrap.wrap(
                text, width=width, initial_indent="kytos napps/libs: ",
                subsequent_indent="  ", break_on_hyphens=False,
            ))
        if not verbose and any(is_dirty(d) for d in others):
            lines.append("  (*N = N locally modified files)")

    for group, variables in info["env"].items():
        text = " ".join(f"{name}={value}" for name, value in variables)
        lines.extend(textwrap.wrap(
            text, width=width, initial_indent=f"env {group}: ",
            subsequent_indent="  ", break_on_hyphens=False,
        ))
    return lines


def junit_properties(info):
    """Flatten the collected info into (name, value) testsuite properties."""
    props = []
    repo = info["repo"] or {}
    props.append(("e2e_repo_branch", repo.get("branch") or "unknown"))
    props.append(("e2e_repo_commit", repo.get("commit") or "unknown"))
    props.append(("e2e_repo_changes", describe_changes(repo) if repo else "unknown"))
    for dist in info["dists"]:
        props.append((f"dist:{dist['name']}", _dist_label(dist, with_branch=True)))
    for variables in info["env"].values():
        for name, value in variables:
            props.append((f"env:{name}", value))
    return props
