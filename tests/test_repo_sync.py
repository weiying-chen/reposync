from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import reposync as repo_sync


def make_status(
    *,
    path: Path | None = None,
    branch: str = "main",
    upstream: str | None = "origin/main",
    ahead: int = 0,
    behind: int = 0,
    staged: int = 0,
    modified: int = 0,
    untracked: int = 0,
    conflicts: int = 0,
    clean: bool = True,
    error: str | None = None,
) -> repo_sync.RepoStatus:
    return repo_sync.RepoStatus(
        path=path or Path("/tmp/demo"),
        branch=branch,
        upstream=upstream,
        ahead=ahead,
        behind=behind,
        staged=staged,
        modified=modified,
        untracked=untracked,
        conflicts=conflicts,
        clean=clean,
        error=error,
    )


def test_colorize_enabled_and_disabled() -> None:
    assert repo_sync.colorize("x", "\033[31m", False) == "x"
    assert repo_sync.colorize("x", "\033[31m", True) == "\x1b[31mx\x1b[0m"


def test_format_status_token_colorized_and_plain() -> None:
    assert repo_sync.format_status_token("IN_SYNC", False) == "In sync"
    assert repo_sync.format_status_token("IN_SYNC", True) == "\x1b[32mIn sync\x1b[0m"
    assert repo_sync.format_status_token("UNKNOWN", True) == "Unknown"


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (make_status(error="bad"), "ERROR"),
        (make_status(clean=False), "DIRTY"),
        (make_status(ahead=1, behind=1), "DIVERGED"),
        (make_status(ahead=1), "NEEDS_PUSH"),
        (make_status(behind=1), "NEEDS_PULL"),
        (make_status(), "IN_SYNC"),
    ],
)
def test_sync_status(status: repo_sync.RepoStatus, expected: str) -> None:
    assert repo_sync.sync_status(status) == expected


def test_format_time_ago_uses_expected_buckets(monkeypatch: pytest.MonkeyPatch) -> None:
    fixed_now = datetime(2026, 3, 25, 0, 0, 0, tzinfo=timezone.utc)

    class FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now

        @classmethod
        def fromtimestamp(cls, ts, tz=None):
            return datetime.fromtimestamp(ts, tz=tz)

    monkeypatch.setattr(repo_sync, "datetime", FakeDatetime)

    assert repo_sync.format_time_ago(int(fixed_now.timestamp())) == "just now"
    assert repo_sync.format_time_ago(int(fixed_now.timestamp()) - 180) == "3m ago"
    assert repo_sync.format_time_ago(int(fixed_now.timestamp()) - 7200) == "2h ago"
    assert repo_sync.format_time_ago(int(fixed_now.timestamp()) - 172800) == "2d ago"
    assert repo_sync.format_time_ago(int(fixed_now.timestamp()) - 1209600) == "2w ago"
    assert repo_sync.format_time_ago(int(fixed_now.timestamp()) - 7776000) == "3mo ago"
    assert repo_sync.format_time_ago(int(fixed_now.timestamp()) - 63072000) == "2y ago"


def test_load_repos_parses_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPO_SYNC_TMP", str(tmp_path / "via_env"))
    cfg = tmp_path / "repos.toml"
    cfg.write_text('repos = ["$REPO_SYNC_TMP", "~/tmp"]\n', encoding="utf-8")

    repos = repo_sync.load_repos(cfg)

    assert repos[0].path == (tmp_path / "via_env").resolve()
    assert repos[1].path == Path.home().joinpath("tmp").resolve()
    assert repos[0].clone_url is None


def test_load_repos_accepts_object_entries_with_clone_url(tmp_path: Path) -> None:
    cfg = tmp_path / "repos.toml"
    cfg.write_text(
        'repos = [{ path = "~/python/tasks", url = "git@github.com:weiying-chen/tasks.git" }]\n',
        encoding="utf-8",
    )

    repos = repo_sync.load_repos(cfg)
    assert len(repos) == 1
    assert repos[0].path == Path.home().joinpath("python/tasks").resolve()
    assert repos[0].clone_url == "git@github.com:weiying-chen/tasks.git"


def test_personal_repos_config_includes_bin_backing_repos() -> None:
    repos = repo_sync.load_repos(Path(__file__).resolve().parents[1] / "repos.toml")
    paths = {repo.path for repo in repos}
    expected = {
        Path.home().joinpath("node/sub").resolve(),
        Path.home().joinpath("python/news-tools").resolve(),
        Path.home().joinpath("python/posts-tools").resolve(),
        Path.home().joinpath("python/subs-tools").resolve(),
        Path.home().joinpath("python/reposync").resolve(),
        Path.home().joinpath("python/tasks").resolve(),
    }

    assert expected <= paths
    excluded = {
        Path.home().joinpath(relative).resolve()
        for relative in ("python/watchpick", "shell/dotsync", "python/notify")
    }
    assert paths.isdisjoint(excluded)
    assert [repo.path.name for repo in repos[-4:]] == [
        "subs-tools", "news-tools", "posts-tools", "sources-tools",
    ]


def test_load_repos_validates_schema(tmp_path: Path) -> None:
    bad = tmp_path / "bad.toml"
    bad.write_text('repos = "not-a-list"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="list named 'repos'"):
        repo_sync.load_repos(bad)

    bad2 = tmp_path / "bad2.toml"
    bad2.write_text("repos = [1]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="must be a string path or table"):
        repo_sync.load_repos(bad2)

    bad3 = tmp_path / "bad3.toml"
    bad3.write_text('repos = [{ url = "git@github.com:x/y.git" }]\n', encoding="utf-8")
    with pytest.raises(ValueError, match="must include 'path'"):
        repo_sync.load_repos(bad3)


def test_run_git_status_parses_porcelain(monkeypatch: pytest.MonkeyPatch) -> None:
    output = "\n".join(
        [
            "# branch.head main",
            "# branch.upstream origin/main",
            "# branch.ab +2 -1",
            "1 M. N... 100644 100644 100644 a b file1",
            "1 .M N... 100644 100644 100644 a b file2",
            "u UU N... 100644 100644 100644 100644 a b c conflict.txt",
            "? new.txt",
        ]
    )

    def fake_run(*_args, **_kwargs):
        return SimpleNamespace(returncode=0, stdout=output, stderr="")

    monkeypatch.setattr(repo_sync.subprocess, "run", fake_run)
    st = repo_sync.run_git_status(Path("/tmp/repo"))

    assert st.branch == "main"
    assert st.upstream == "origin/main"
    assert st.ahead == 2
    assert st.behind == 1
    assert st.staged == 1
    assert st.modified == 1
    assert st.conflicts == 1
    assert st.untracked == 1
    assert st.clean is False
    assert st.error is None


def test_run_git_status_handles_git_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    def raise_not_found(*_args, **_kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(repo_sync.subprocess, "run", raise_not_found)
    st = repo_sync.run_git_status(Path("/tmp/repo"))
    assert st.error == "git not found"


def test_run_git_status_handles_command_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(*_args, **_kwargs):
        return SimpleNamespace(returncode=1, stdout="", stderr="bad repo")

    monkeypatch.setattr(repo_sync.subprocess, "run", fake_run)
    st = repo_sync.run_git_status(Path("/tmp/repo"))
    assert st.error == "bad repo"


def test_get_remote_commit_info_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    status_err = make_status(error="oops")
    assert repo_sync.get_remote_commit_info(Path("/tmp/repo"), status_err) == repo_sync.RemoteCommitInfo("-", "-")

    status_no_upstream = make_status(upstream=None)
    assert repo_sync.get_remote_commit_info(Path("/tmp/repo"), status_no_upstream) == repo_sync.RemoteCommitInfo(
        "(no upstream)", "-"
    )

    def fail_run(*_args, **_kwargs):
        return SimpleNamespace(returncode=1, stdout="", stderr="no such ref")

    monkeypatch.setattr(repo_sync.subprocess, "run", fail_run)
    info = repo_sync.get_remote_commit_info(Path("/tmp/repo"), make_status())
    assert "no such ref" in info.message
    assert info.age == "-"


def test_get_remote_commit_info_success(monkeypatch: pytest.MonkeyPatch) -> None:
    fixed_now = int(time.time())

    def ok_run(*_args, **_kwargs):
        return SimpleNamespace(returncode=0, stdout=f"A message\n{fixed_now - 3600}\n", stderr="")

    monkeypatch.setattr(repo_sync.subprocess, "run", ok_run)
    monkeypatch.setattr(repo_sync, "format_time_ago", lambda _ts: "1h ago")

    info = repo_sync.get_remote_commit_info(Path("/tmp/repo"), make_status())
    assert info == repo_sync.RemoteCommitInfo(message="A message", age="1h ago")


def test_get_remote_commit_info_handles_bad_output(monkeypatch: pytest.MonkeyPatch) -> None:
    def malformed(*_args, **_kwargs):
        return SimpleNamespace(returncode=0, stdout="just-message\\n", stderr="")

    monkeypatch.setattr(repo_sync.subprocess, "run", malformed)
    info = repo_sync.get_remote_commit_info(Path("/tmp/repo"), make_status())
    assert info == repo_sync.RemoteCommitInfo(message="(no remote commit)", age="-")


def test_format_repo_summary_line_alignment_and_status_case() -> None:
    line = repo_sync.format_repo_summary_line(
        repo_name="myrepo",
        repo_name_width=10,
        initial_status="NEEDS_PULL",
        final_status="IN_SYNC",
        use_color=False,
    )
    assert line == "myrepo      Needs pull → In sync"


def test_run_with_spinner_disabled_returns_action_result() -> None:
    seen: list[str] = []

    def action() -> str:
        seen.append("ran")
        return "ok"

    result = repo_sync.run_with_spinner(False, "r1", "Checking", action)
    assert result == "ok"
    assert seen == ["ran"]


def test_format_progress_line_uses_spinner_frame() -> None:
    assert repo_sync.format_progress_line("/", "r1") == "\r/ Checking r1"


def test_spinner_frames_use_braille_style() -> None:
    assert repo_sync.SPINNER_FRAMES == ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


def test_format_repo_summary_line_colorizes_only_status() -> None:
    line = repo_sync.format_repo_summary_line(
        repo_name="myrepo",
        repo_name_width=6,
        initial_status="NEEDS_PULL",
        final_status="IN_SYNC",
        use_color=True,
    )
    assert line == "myrepo  \x1b[33mNeeds pull\x1b[0m → \x1b[32mIn sync\x1b[0m"


def test_run_git_success_and_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        repo_sync.subprocess,
        "run",
        lambda *_a, **_k: SimpleNamespace(returncode=0, stdout="ok\n", stderr=""),
    )
    ok, msg = repo_sync.run_git(Path("/tmp/repo"), "status")
    assert (ok, msg) == (True, "ok")

    monkeypatch.setattr(
        repo_sync.subprocess,
        "run",
        lambda *_a, **_k: SimpleNamespace(returncode=1, stdout="", stderr="nope"),
    )
    ok, msg = repo_sync.run_git(Path("/tmp/repo"), "status")
    assert (ok, msg) == (False, "nope")


def test_sync_repo_skip_paths() -> None:
    assert repo_sync.sync_repo(Path("/tmp/x"), make_status(error="e")) == ["skip: e"]
    assert repo_sync.sync_repo(Path("/tmp/x"), make_status(clean=False)) == ["skip: repo is dirty"]


def test_sync_repo_with_spinner_full_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    phases: list[str] = []
    calls: list[tuple[str, ...]] = []

    def fake_run_with_spinner(enabled: bool, repo_name: str, phase: str, action, interval: float = 0.1):
        phases.append(phase)
        return action()

    def fake_run_git(_repo: Path, *args: str):
        calls.append(args)
        return True, ""

    states = iter(
        [
            make_status(behind=1, ahead=0, clean=True),
            make_status(behind=0, ahead=1, clean=True),
        ]
    )

    monkeypatch.setattr(repo_sync, "run_with_spinner", fake_run_with_spinner)
    monkeypatch.setattr(repo_sync, "run_git", fake_run_git)
    monkeypatch.setattr(repo_sync, "run_git_status", lambda _repo: next(states))

    actions = repo_sync.sync_repo_with_spinner(Path("/tmp/repo"), make_status(clean=True), False, True, "r1")

    assert actions == ["fetched origin", "pulled --rebase", "pushed"]
    assert calls == [("fetch", "origin"), ("pull", "--rebase"), ("push",)]
    assert phases == ["Fetching", "Pulling", "Pushing"]


def test_sync_repo_full_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []

    def fake_run_git(_repo: Path, *args: str):
        calls.append(args)
        return True, ""

    states = iter(
        [
            make_status(behind=1, ahead=0, clean=True),
            make_status(behind=0, ahead=1, clean=True),
        ]
    )

    monkeypatch.setattr(repo_sync, "run_git", fake_run_git)
    monkeypatch.setattr(repo_sync, "run_git_status", lambda _repo: next(states))

    actions = repo_sync.sync_repo(Path("/tmp/repo"), make_status(clean=True))

    assert actions == ["fetched origin", "pulled --rebase", "pushed"]
    assert calls == [("fetch", "origin"), ("pull", "--rebase"), ("push",)]


def test_sync_repo_fetch_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(repo_sync, "run_git", lambda *_a, **_k: (False, "no network"))
    actions = repo_sync.sync_repo(Path("/tmp/repo"), make_status(clean=True))
    assert actions == ["fetch failed: no network"]


def test_sync_repo_already_up_to_date(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(repo_sync, "run_git", lambda *_a, **_k: (True, ""))
    monkeypatch.setattr(repo_sync, "run_git_status", lambda _repo: make_status(clean=True))
    actions = repo_sync.sync_repo(Path("/tmp/repo"), make_status(clean=True))
    assert actions == ["fetched origin", "already up to date"]


def test_sync_repo_skip_fetch_uses_given_status(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []

    def fake_run_git(_repo: Path, *args: str):
        calls.append(args)
        return True, ""

    monkeypatch.setattr(repo_sync, "run_git", fake_run_git)
    monkeypatch.setattr(repo_sync, "run_git_status", lambda _repo: make_status(clean=True, ahead=0, behind=0))
    actions = repo_sync.sync_repo(
        Path("/tmp/repo"),
        make_status(clean=True, behind=1, ahead=0),
        skip_fetch=True,
    )

    assert actions == ["pulled --rebase", "already up to date"]
    assert calls == [("pull", "--rebase")]


def test_summarize_sync_status(monkeypatch: pytest.MonkeyPatch) -> None:
    fallback = make_status(clean=False)
    monkeypatch.setattr(repo_sync, "run_git_status", lambda _repo: make_status(error="oops"))
    assert repo_sync.summarize_sync_status(Path("/tmp/repo"), fallback) == "DIRTY"

    monkeypatch.setattr(repo_sync, "run_git_status", lambda _repo: make_status(clean=True, ahead=0, behind=0))
    assert repo_sync.summarize_sync_status(Path("/tmp/repo"), fallback) == "IN_SYNC"

    monkeypatch.setattr(repo_sync, "run_git_status", lambda _repo: make_status(clean=True, ahead=1, behind=0))
    assert repo_sync.summarize_sync_status(Path("/tmp/repo"), fallback) == "NEEDS_PUSH"


def test_main_missing_config(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(repo_sync.sys, "argv", ["reposync.py", "--config", "/tmp/does-not-exist.toml"])
    rc = repo_sync.main()
    out = capsys.readouterr()
    assert rc == 2
    assert "Config not found:" in out.err


def test_main_happy_path_no_color(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    cfg = Path("/tmp/fake.toml")
    repos = [repo_sync.RepoTarget(path=Path("/tmp/r1"), clone_url=None)]
    st = make_status(path=repos[0].path, clean=True)

    monkeypatch.setattr(repo_sync.sys, "argv", ["reposync.py", "--config", str(cfg), "--no-color"])
    monkeypatch.setattr(Path, "exists", lambda self: True if self in {cfg, repos[0].path} else False)
    monkeypatch.setattr(repo_sync, "load_repos", lambda _cfg: repos)
    monkeypatch.setattr(repo_sync, "run_git", lambda *_a, **_k: (True, ""))
    monkeypatch.setattr(repo_sync, "run_git_status", lambda _repo: st)

    rc = repo_sync.main()
    out = capsys.readouterr()

    assert rc == 0
    assert "reposync (1 repos)" in out.out
    assert "r1  In sync → In sync" in out.out


def test_main_with_sync_prints_actions(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    cfg = Path("/tmp/fake.toml")
    repos = [repo_sync.RepoTarget(path=Path("/tmp/r1"), clone_url=None)]
    st = make_status(path=repos[0].path, clean=True)

    monkeypatch.setattr(repo_sync.sys, "argv", ["reposync.py", "--config", str(cfg), "--sync", "--no-color"])
    monkeypatch.setattr(Path, "exists", lambda self: True if self in {cfg, repos[0].path} else False)
    monkeypatch.setattr(repo_sync, "load_repos", lambda _cfg: repos)
    monkeypatch.setattr(repo_sync, "run_git", lambda *_a, **_k: (True, ""))
    monkeypatch.setattr(repo_sync, "run_git_status", lambda _repo: st)
    monkeypatch.setattr(repo_sync, "get_remote_commit_info", lambda *_a, **_k: repo_sync.RemoteCommitInfo("msg", "1h ago"))
    monkeypatch.setattr(repo_sync, "sync_repo", lambda *_a, **_k: ["fetched origin", "already up to date"])
    monkeypatch.setattr(repo_sync, "summarize_sync_status", lambda *_a, **_k: "IN_SYNC")

    rc = repo_sync.main()
    out = capsys.readouterr()

    assert rc == 0
    assert "r1  In sync → In sync" in out.out


def test_main_with_skip_in_sync_skips_sync_actions(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = Path("/tmp/fake.toml")
    repos = [repo_sync.RepoTarget(path=Path("/tmp/r1"), clone_url=None)]
    st = make_status(path=repos[0].path, clean=True, ahead=0, behind=0)

    monkeypatch.setattr(
        repo_sync.sys,
        "argv",
        ["reposync.py", "--config", str(cfg), "--sync", "--skip-in-sync", "--no-color"],
    )
    monkeypatch.setattr(Path, "exists", lambda self: True if self in {cfg, repos[0].path} else False)
    monkeypatch.setattr(repo_sync, "load_repos", lambda _cfg: repos)
    monkeypatch.setattr(repo_sync, "run_git", lambda *_a, **_k: (True, ""))
    monkeypatch.setattr(repo_sync, "run_git_status", lambda _repo: st)
    monkeypatch.setattr(repo_sync, "get_remote_commit_info", lambda *_a, **_k: repo_sync.RemoteCommitInfo("msg", "1h ago"))
    called = {"sync_repo": False, "summarize": False}

    def fake_sync_repo(*_a, **_k):
        called["sync_repo"] = True
        return ["should not run"]

    def fake_summarize(*_a, **_k):
        called["summarize"] = True
        return "IN_SYNC"

    monkeypatch.setattr(repo_sync, "sync_repo", fake_sync_repo)
    monkeypatch.setattr(repo_sync, "summarize_sync_status", fake_summarize)

    rc = repo_sync.main()
    out = capsys.readouterr()

    assert rc == 0
    assert "r1  In sync → In sync" in out.out
    assert called["sync_repo"] is False
    assert called["summarize"] is False


def test_main_no_fetch_skips_prefetch(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    cfg = Path("/tmp/fake.toml")
    repos = [repo_sync.RepoTarget(path=Path("/tmp/r1"), clone_url=None)]
    st = make_status(path=repos[0].path, clean=True, behind=1)

    monkeypatch.setattr(repo_sync.sys, "argv", ["reposync.py", "--config", str(cfg), "--no-fetch", "--no-color"])
    monkeypatch.setattr(Path, "exists", lambda self: True if self in {cfg, repos[0].path} else False)
    monkeypatch.setattr(repo_sync, "load_repos", lambda _cfg: repos)
    monkeypatch.setattr(repo_sync, "run_git_status", lambda _repo: st)
    monkeypatch.setattr(repo_sync, "get_remote_commit_info", lambda *_a, **_k: repo_sync.RemoteCommitInfo("msg", "1h ago"))

    called = {"fetch": False}

    def fake_run_git(_repo: Path, *args: str):
        if args == ("fetch", "origin"):
            called["fetch"] = True
        return True, ""

    monkeypatch.setattr(repo_sync, "run_git", fake_run_git)

    rc = repo_sync.main()
    _out = capsys.readouterr()
    assert rc == 0
    assert called["fetch"] is False

def test_main_compact_output_has_only_header_spacer(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    cfg = Path("/tmp/fake.toml")
    repos = [
        repo_sync.RepoTarget(path=Path("/tmp/r1"), clone_url=None),
        repo_sync.RepoTarget(path=Path("/tmp/longer"), clone_url=None),
    ]

    monkeypatch.setattr(repo_sync.sys, "argv", ["reposync.py", "--config", str(cfg), "--no-color"])
    monkeypatch.setattr(
        Path,
        "exists",
        lambda self: True if self in {cfg, repos[0].path, repos[1].path} else False,
    )
    monkeypatch.setattr(repo_sync, "load_repos", lambda _cfg: repos)
    monkeypatch.setattr(repo_sync, "run_git", lambda *_a, **_k: (True, ""))
    monkeypatch.setattr(repo_sync, "run_git_status", lambda repo: make_status(path=repo, clean=True))

    rc = repo_sync.main()
    out = capsys.readouterr()

    assert rc == 0
    lines = out.out.splitlines()
    assert lines[0] == "reposync (2 repos)"
    assert lines[1] == ""
    assert lines[2].startswith("r1")
    assert lines[3].startswith("longer")


def test_main_sync_clones_missing_repo_with_url(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    cfg = Path("/tmp/fake.toml")
    repo_path = Path("/tmp/tasks")
    repos = [repo_sync.RepoTarget(path=repo_path, clone_url="git@github.com:org/tasks.git")]
    st = make_status(path=repo_path, clean=True, ahead=0, behind=0)

    monkeypatch.setattr(repo_sync.sys, "argv", ["reposync.py", "--config", str(cfg), "--sync", "--no-color"])
    state = {"exists": False}

    def fake_exists(self: Path) -> bool:
      if self == cfg:
        return True
      if self == repo_path:
        return state["exists"]
      return False

    monkeypatch.setattr(Path, "exists", fake_exists)
    monkeypatch.setattr(repo_sync, "load_repos", lambda _cfg: repos)
    monkeypatch.setattr(repo_sync, "run_git", lambda *_a, **_k: (True, ""))
    monkeypatch.setattr(repo_sync, "clone_repo", lambda *_a, **_k: (state.__setitem__("exists", True) or True, ""))
    monkeypatch.setattr(repo_sync, "run_git_status", lambda _repo: st)
    monkeypatch.setattr(repo_sync, "sync_repo_with_spinner", lambda *_a, **_k: ["fetched origin", "already up to date"])
    monkeypatch.setattr(repo_sync, "summarize_sync_status", lambda *_a, **_k: "IN_SYNC")

    rc = repo_sync.main()
    out = capsys.readouterr()

    assert rc == 0
    assert "tasks  Error → In sync" in out.out
