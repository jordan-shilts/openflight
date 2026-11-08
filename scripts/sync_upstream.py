#!/usr/bin/env python3
"""Merge upstream OpenFlight into a sync branch of this fork, without pushing.

Run from a clean checkout of the fork (the daily `upstream-sync` workflow does):

    python3 scripts/sync_upstream.py --summary /tmp/sync.md

Result, printed and (under GitHub Actions) written as step outputs:

    up_to_date  the base already has every upstream commit; nothing changes
    clean       the sync branch is the base plus a clean merge of upstream
    conflict    the merge conflicts; it is aborted, nothing is left half-merged

The sync branch is rebuilt from the base each run, so it never carries stale
merges. The original checkout is restored afterwards. A Markdown summary (the
upstream changes, or the conflicting files) goes to --summary for a PR or issue.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_UPSTREAM_URL = "https://github.com/open-flight/openflight.git"
UPSTREAM_REF_PREFIX = "refs/remotes/upstream-sync"
WORKFLOWS_DIR = ".github/workflows/"


@dataclass
class SyncResult:
    """What one sync attempt found."""

    status: str
    base: str
    upstream_head: str
    upstream_commits: list[str] = field(default_factory=list)
    upstream_prs: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    touches_workflows: bool = False


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=False
    )
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result


def _out(repo: Path, *args: str) -> str:
    return _git(repo, *args).stdout.strip()


def _merged_prs(repo: Path, base: str, upstream: str) -> list[str]:
    """Upstream PRs (from GitHub merge commits) that the base lacks, oldest first."""
    log = _out(
        repo,
        "log",
        "--first-parent",
        "--merges",
        "--reverse",
        "--format=%s%x1f%b%x1e",
        f"{base}..{upstream}",
    )
    prs = []
    for entry in filter(None, (item.strip() for item in log.split("\x1e"))):
        subject, _, body = entry.partition("\x1f")
        words = subject.split()
        if len(words) >= 4 and words[:3] == ["Merge", "pull", "request"]:
            title = body.strip().splitlines()[0] if body.strip() else ""
            prs.append(f"{words[3]} {title}".strip())
    return prs


def sync(
    repo: Path,
    *,
    upstream_url: str = DEFAULT_UPSTREAM_URL,
    upstream_branch: str = "main",
    base_ref: str = "origin/main",
    sync_branch: str = "sync/upstream",
) -> SyncResult:
    """Fetch upstream and rebuild ``sync_branch`` as ``base_ref`` + upstream."""
    repo = Path(repo)
    if _out(repo, "status", "--porcelain"):
        raise RuntimeError("the checkout has uncommitted changes; sync needs a clean tree")
    upstream_ref = f"{UPSTREAM_REF_PREFIX}/{upstream_branch}"
    _git(repo, "fetch", "--quiet", upstream_url, f"+refs/heads/{upstream_branch}:{upstream_ref}")
    base = _out(repo, "rev-parse", "--verify", f"{base_ref}^{{commit}}")
    upstream = _out(repo, "rev-parse", "--verify", f"{upstream_ref}^{{commit}}")

    commits = _out(repo, "log", "--reverse", "--format=%h %s", f"{base}..{upstream}").splitlines()
    if not commits:
        return SyncResult(status="up_to_date", base=base, upstream_head=upstream)

    changed = _out(repo, "diff", "--name-only", f"{base}...{upstream}").splitlines()
    result = SyncResult(
        status="clean",
        base=base,
        upstream_head=upstream,
        upstream_commits=commits,
        upstream_prs=_merged_prs(repo, base, upstream),
        touches_workflows=any(path.startswith(WORKFLOWS_DIR) for path in changed),
    )

    original = _out(repo, "rev-parse", "--abbrev-ref", "HEAD")
    if original == "HEAD":
        original = _out(repo, "rev-parse", "HEAD")
    try:
        _git(repo, "checkout", "--quiet", "-B", sync_branch, base)
        merge = _git(
            repo,
            "merge",
            "--no-ff",
            "--no-edit",
            "-m",
            f"Merge upstream OpenFlight {upstream_branch} ({upstream[:8]})",
            upstream,
            check=False,
        )
        if merge.returncode != 0:
            result.status = "conflict"
            result.conflicts = _out(repo, "diff", "--name-only", "--diff-filter=U").splitlines()
            _git(repo, "merge", "--abort", check=False)
            # Leave the sync branch at the base, never at a half merge.
            _git(repo, "reset", "--quiet", "--hard", base)
    finally:
        _git(repo, "checkout", "--quiet", original, check=False)
    return result


def summary_markdown(result: SyncResult, *, upstream_url: str, base_ref: str) -> str:
    """PR or issue body for a sync result."""
    lines = []
    count = len(result.upstream_commits)
    if result.status == "up_to_date":
        return f"`{base_ref}` already has every commit from upstream ({upstream_url}).\n"
    if result.status == "clean":
        lines.append(
            f"Upstream OpenFlight has {count} commit{'s' if count != 1 else ''} that "
            f"`{base_ref}` lacks, and they merge cleanly. Merging this PR brings them in; "
            "your own changes stay on top."
        )
    else:
        lines.append(
            f"Upstream OpenFlight has {count} commit{'s' if count != 1 else ''} that "
            f"`{base_ref}` lacks, but merging them conflicts with this fork's changes. "
            "Resolve the merge by hand (or ask Claude to) in a branch and open a PR."
        )
        lines += ["", "### Conflicting files", ""]
        lines += [f"- `{path}`" for path in result.conflicts]
    if result.upstream_prs:
        lines += ["", "### Upstream pull requests", ""]
        lines += [f"- {pr}" for pr in result.upstream_prs]
    lines += ["", "### Upstream commits", ""]
    lines += [f"- {commit}" for commit in result.upstream_commits]
    if result.touches_workflows:
        lines += [
            "",
            "Upstream changed files under `.github/workflows/`. The default Actions token "
            "may not push those; if the sync branch push fails, add an `UPSTREAM_SYNC_TOKEN` "
            "secret with the `workflow` scope, or merge by hand.",
        ]
    lines += ["", f"Upstream: {upstream_url} at `{result.upstream_head[:8]}`."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    """Run one sync from the command line; the result goes to stdout and GITHUB_OUTPUT."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Fork checkout (default: .)")
    parser.add_argument("--upstream-url", default=DEFAULT_UPSTREAM_URL)
    parser.add_argument("--upstream-branch", default="main")
    parser.add_argument("--base", default="origin/main", help="Branch the sync builds on")
    parser.add_argument("--branch", default="sync/upstream", help="Sync branch to rebuild")
    parser.add_argument("--summary", type=Path, help="Write a Markdown summary here")
    args = parser.parse_args(argv)

    result = sync(
        args.repo,
        upstream_url=args.upstream_url,
        upstream_branch=args.upstream_branch,
        base_ref=args.base,
        sync_branch=args.branch,
    )
    if args.summary:
        args.summary.write_text(
            summary_markdown(result, upstream_url=args.upstream_url, base_ref=args.base),
            encoding="utf-8",
        )
    print(
        f"{result.status}: {len(result.upstream_commits)} upstream commit(s)"
        + (f", conflicts in {', '.join(result.conflicts)}" if result.conflicts else "")
    )
    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as handle:
            handle.write(f"status={result.status}\n")
            handle.write(f"commit_count={len(result.upstream_commits)}\n")
            handle.write(f"touches_workflows={str(result.touches_workflows).lower()}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
