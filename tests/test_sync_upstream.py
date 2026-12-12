"""scripts/sync_upstream.py against throwaway upstream and fork repositories."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "sync_upstream.py"
spec = importlib.util.spec_from_file_location("sync_upstream", SCRIPT)
sync_upstream = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = sync_upstream  # dataclasses look the module up by name
spec.loader.exec_module(sync_upstream)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def commit(repo: Path, path: str, text: str, message: str) -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    git(repo, "add", path)
    git(repo, "commit", "-q", "-m", message)


def configure(repo: Path) -> None:
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.com")
    git(repo, "config", "commit.gpgsign", "false")


def merge_pr(repo: Path, number: int, branch: str, title: str, path: str, text: str) -> None:
    """Mimic a GitHub PR merge on upstream main."""
    git(repo, "checkout", "-q", "-b", branch)
    commit(repo, path, text, title)
    git(repo, "checkout", "-q", "main")
    git(
        repo,
        "merge",
        "-q",
        "--no-ff",
        branch,
        "-m",
        f"Merge pull request #{number} from someone/{branch}",
        "-m",
        title,
    )


@pytest.fixture
def repos(tmp_path):
    """An upstream repo and a fork cloned from it with one commit of its own."""
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    git(upstream, "init", "-q", "-b", "main")
    configure(upstream)
    commit(upstream, "clubs.py", "loft = 34\nsmash = 1.34\n", "initial")
    fork = tmp_path / "fork"
    subprocess.run(["git", "clone", "-q", str(upstream), str(fork)], check=True)
    configure(fork)
    commit(fork, "club_tab.tsx", "export const tab = 'club';\n", "feat: club tab")
    return upstream, fork


def run_sync(fork: Path, upstream: Path, **kwargs):
    return sync_upstream.sync(fork, upstream_url=str(upstream), base_ref="main", **kwargs)


def test_up_to_date_changes_nothing(repos):
    upstream, fork = repos
    before = git(fork, "rev-parse", "main")

    result = run_sync(fork, upstream)

    assert result.status == "up_to_date"
    assert result.upstream_commits == []
    assert git(fork, "rev-parse", "main") == before
    assert git(fork, "branch", "--list", "sync/upstream") == ""


def test_clean_upstream_change_lands_on_the_sync_branch_only(repos):
    upstream, fork = repos
    merge_pr(upstream, 347, "fix-carry", "fix: unify carry references", "carry.py", "ref = 1.34\n")
    main_before = git(fork, "rev-parse", "main")

    result = run_sync(fork, upstream)

    assert result.status == "clean"
    assert result.upstream_prs == ["#347 fix: unify carry references"]
    assert len(result.upstream_commits) == 2  # the PR commit and its merge
    assert git(fork, "rev-parse", "main") == main_before
    assert git(fork, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    files = git(fork, "ls-tree", "-r", "--name-only", "sync/upstream").splitlines()
    assert {"club_tab.tsx", "carry.py", "clubs.py"} <= set(files)
    assert git(fork, "merge-base", "--is-ancestor", result.upstream_head, "sync/upstream") == ""


def test_conflict_is_reported_and_aborted(repos):
    upstream, fork = repos
    commit(fork, "clubs.py", "loft = 34\nsmash = 1.34\nputter = 1.45\n", "feat: putter row")
    commit(upstream, "clubs.py", "loft = 34\n", "fix: drop smash reference")
    main_before = git(fork, "rev-parse", "main")

    result = run_sync(fork, upstream)

    assert result.status == "conflict"
    assert result.conflicts == ["clubs.py"]
    assert git(fork, "status", "--porcelain") == ""
    assert not (fork / ".git" / "MERGE_HEAD").exists()
    assert git(fork, "rev-parse", "main") == main_before
    assert git(fork, "rev-parse", "sync/upstream") == main_before  # never a half merge
    assert git(fork, "rev-parse", "--abbrev-ref", "HEAD") == "main"


def test_rerun_rebuilds_the_sync_branch_from_the_base(repos):
    upstream, fork = repos
    commit(upstream, "a.py", "a = 1\n", "upstream a")
    first = run_sync(fork, upstream)
    commit(upstream, "b.py", "b = 1\n", "upstream b")

    second = run_sync(fork, upstream)

    assert first.status == second.status == "clean"
    parents = git(fork, "log", "-1", "--format=%P", "sync/upstream").split()
    assert parents[0] == git(fork, "rev-parse", "main")
    assert parents[1] == second.upstream_head


def test_flags_upstream_workflow_changes(repos):
    upstream, fork = repos
    commit(upstream, ".github/workflows/ci.yml", "on: push\n", "ci: bump actions")

    result = run_sync(fork, upstream)

    assert result.status == "clean"
    assert result.touches_workflows is True
    summary = sync_upstream.summary_markdown(result, upstream_url="u", base_ref="main")
    assert "UPSTREAM_SYNC_TOKEN" in summary


def test_refuses_a_dirty_checkout(repos):
    upstream, fork = repos
    (fork / "club_tab.tsx").write_text("edited\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="uncommitted changes"):
        run_sync(fork, upstream)


def test_summaries_name_the_prs_and_the_conflicts(repos):
    upstream, fork = repos
    commit(fork, "clubs.py", "loft = 34\nsmash = 1.34\nputter = 1.45\n", "feat: putter row")
    merge_pr(upstream, 347, "fix-carry", "fix: unify carry references", "clubs.py", "loft = 34\n")

    result = run_sync(fork, upstream)
    summary = sync_upstream.summary_markdown(result, upstream_url="u", base_ref="main")

    assert result.status == "conflict"
    assert "- `clubs.py`" in summary
    assert "- #347 fix: unify carry references" in summary
    assert "merging them conflicts" in summary


def test_main_writes_github_outputs_and_summary(repos, tmp_path, monkeypatch):
    upstream, fork = repos
    commit(upstream, "a.py", "a = 1\n", "upstream a")
    output = tmp_path / "github_output"
    summary = tmp_path / "sync.md"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))

    code = sync_upstream.main(
        [
            "--repo",
            str(fork),
            "--upstream-url",
            str(upstream),
            "--base",
            "main",
            "--summary",
            str(summary),
        ]
    )

    assert code == 0
    assert output.read_text().splitlines() == [
        "status=clean",
        "commit_count=1",
        "touches_workflows=false",
    ]
    assert "merge cleanly" in summary.read_text()
