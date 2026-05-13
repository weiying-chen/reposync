#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

try:
    import tomllib  # py311+
except ModuleNotFoundError:  # pragma: no cover
    print("Python 3.11+ is required (missing tomllib).", file=sys.stderr)
    sys.exit(1)


@dataclass
class RepoStatus:
    path: Path
    branch: str
    upstream: str | None
    ahead: int
    behind: int
    staged: int
    modified: int
    untracked: int
    conflicts: int
    clean: bool
    error: str | None = None


@dataclass
class RemoteCommitInfo:
    message: str
    age: str


@dataclass
class RepoTarget:
    path: Path
    clone_url: str | None = None


COLOR_RESET = "\033[0m"
STATUS_COLORS = {
    "IN_SYNC": "\033[32m",
    "NEEDS_PULL": "\033[33m",
    "NEEDS_PUSH": "\033[34m",
    "DIVERGED": "\033[31m",
    "DIRTY": "\033[35m",
    "ERROR": "\033[31m",
}

SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


def status_label(status: str) -> str:
    labels = {
        "IN_SYNC": "In sync",
        "NEEDS_PULL": "Needs pull",
        "NEEDS_PUSH": "Needs push",
        "DIVERGED": "Diverged",
        "DIRTY": "Dirty",
        "ERROR": "Error",
    }
    return labels.get(status, status.replace("_", " ").title())


def colorize(text: str, color_code: str, enabled: bool) -> str:
    if not enabled:
        return text
    return f"{color_code}{text}{COLOR_RESET}"


def format_status_token(status: str, use_color: bool) -> str:
    label = status_label(status)
    color = STATUS_COLORS.get(status, "")
    if not color:
        return label
    return colorize(label, color, use_color)


def format_repo_summary_line(
    repo_name: str,
    repo_name_width: int,
    initial_status: str,
    final_status: str,
    use_color: bool,
) -> str:
    name_column = repo_name.ljust(repo_name_width)
    before = format_status_token(initial_status, use_color)
    after = format_status_token(final_status, use_color)
    return f"{name_column}  {before} → {after}"


def format_progress_line(frame: str, repo_name: str, phase: str = "Checking") -> str:
    return f"\r{frame} {phase} {repo_name}"


def run_with_spinner(enabled: bool, repo_name: str, phase: str, action, interval: float = 0.1):
    if not enabled:
        return action()

    stop = threading.Event()
    frames = SPINNER_FRAMES

    def animate() -> None:
        index = 0
        while not stop.is_set():
            frame = frames[index % len(frames)]
            sys.stdout.write(format_progress_line(frame, repo_name, phase))
            sys.stdout.flush()
            index += 1
            stop.wait(interval)

    spinner = threading.Thread(target=animate, daemon=True)
    spinner.start()
    try:
        return action()
    finally:
        stop.set()
        spinner.join()
        sys.stdout.write("\r\033[K")
        sys.stdout.flush()


def run_git_status(repo: Path) -> RepoStatus:
    cmd = ["git", "-C", str(repo), "status", "--porcelain=2", "--branch"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return RepoStatus(
            path=repo,
            branch="-",
            upstream=None,
            ahead=0,
            behind=0,
            staged=0,
            modified=0,
            untracked=0,
            conflicts=0,
            clean=False,
            error="git not found",
        )

    if proc.returncode != 0:
        msg = proc.stderr.strip() or proc.stdout.strip() or "unknown git error"
        return RepoStatus(
            path=repo,
            branch="-",
            upstream=None,
            ahead=0,
            behind=0,
            staged=0,
            modified=0,
            untracked=0,
            conflicts=0,
            clean=False,
            error=msg,
        )

    branch = "(detached)"
    upstream: str | None = None
    ahead = 0
    behind = 0
    staged = 0
    modified = 0
    untracked = 0
    conflicts = 0

    for line in proc.stdout.splitlines():
        if line.startswith("# branch.head "):
            branch = line.split(" ", 2)[2]
        elif line.startswith("# branch.upstream "):
            upstream = line.split(" ", 2)[2]
        elif line.startswith("# branch.ab "):
            # Format: # branch.ab +1 -2
            parts = line.split()
            for part in parts:
                if part.startswith("+"):
                    ahead = int(part[1:])
                elif part.startswith("-"):
                    behind = int(part[1:])
        elif line.startswith("1 ") or line.startswith("2 "):
            # XY status is first token after type token
            xy = line.split()[1]
            if xy[0] != ".":
                staged += 1
            if xy[1] != ".":
                modified += 1
        elif line.startswith("u "):
            conflicts += 1
        elif line.startswith("? "):
            untracked += 1

    clean = staged == 0 and modified == 0 and untracked == 0 and conflicts == 0
    return RepoStatus(
        path=repo,
        branch=branch,
        upstream=upstream,
        ahead=ahead,
        behind=behind,
        staged=staged,
        modified=modified,
        untracked=untracked,
        conflicts=conflicts,
        clean=clean,
    )


def load_repos(config_path: Path) -> list[RepoTarget]:
    raw = config_path.read_bytes()
    data = tomllib.loads(raw.decode("utf-8"))

    repos = data.get("repos")
    if not isinstance(repos, list):
        raise ValueError("Config must include a list named 'repos'.")

    out: list[RepoTarget] = []
    for item in repos:
        if isinstance(item, str):
            expanded = os.path.expandvars(os.path.expanduser(item))
            out.append(RepoTarget(path=Path(expanded).resolve()))
            continue

        if isinstance(item, dict):
            raw_path = item.get("path")
            raw_url = item.get("url")
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise ValueError("Table entries in 'repos' must include 'path' as a non-empty string.")
            if raw_url is not None and (not isinstance(raw_url, str) or not raw_url.strip()):
                raise ValueError("'url' must be a non-empty string when provided.")

            expanded = os.path.expandvars(os.path.expanduser(raw_path))
            clone_url = raw_url.strip() if isinstance(raw_url, str) else None
            out.append(RepoTarget(path=Path(expanded).resolve(), clone_url=clone_url))
            continue

        raise ValueError("Every entry in 'repos' must be a string path or table.")

    return out


def clone_repo(path: Path, clone_url: str) -> tuple[bool, str]:
    cmd = ["git", "clone", clone_url, str(path)]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode == 0:
        return True, proc.stdout.strip()
    msg = proc.stderr.strip() or proc.stdout.strip() or "git clone failed"
    return False, msg


def sync_status(status: RepoStatus) -> str:
    if status.error:
        return "ERROR"
    if not status.clean:
        return "DIRTY"
    if status.ahead > 0 and status.behind > 0:
        return "DIVERGED"
    if status.ahead > 0:
        return "NEEDS_PUSH"
    if status.behind > 0:
        return "NEEDS_PULL"
    return "IN_SYNC"


def format_time_ago(epoch_seconds: int) -> str:
    now = datetime.now(timezone.utc)
    then = datetime.fromtimestamp(epoch_seconds, tz=timezone.utc)
    delta_seconds = int((now - then).total_seconds())
    if delta_seconds < 0:
        delta_seconds = 0

    if delta_seconds < 60:
        return "just now"

    minutes = delta_seconds // 60
    if minutes < 60:
        return f"{minutes}m ago"

    hours = minutes // 60
    if hours < 24:
        return f"{hours}h ago"

    days = hours // 24
    if days < 7:
        return f"{days}d ago"

    weeks = days // 7
    if weeks < 5:
        return f"{weeks}w ago"

    months = days // 30
    if months < 12:
        return f"{months}mo ago"

    years = days // 365
    return f"{years}y ago"


def get_remote_commit_info(repo: Path, status: RepoStatus) -> RemoteCommitInfo:
    if status.error:
        return RemoteCommitInfo(message="-", age="-")

    if not status.upstream:
        return RemoteCommitInfo(message="(no upstream)", age="-")

    cmd = [
        "git",
        "-C",
        str(repo),
        "log",
        "-1",
        "--format=%s%n%ct",
        status.upstream,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        msg = proc.stderr.strip() or "unable to read upstream commit"
        return RemoteCommitInfo(message=f"({msg})", age="-")

    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    if len(lines) < 2:
        return RemoteCommitInfo(message="(no remote commit)", age="-")

    message = lines[0]
    try:
        age = format_time_ago(int(lines[1]))
    except ValueError:
        age = "-"

    return RemoteCommitInfo(message=message, age=age)


def run_git(repo: Path, *args: str) -> tuple[bool, str]:
    cmd = ["git", "-C", str(repo), *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode == 0:
        return True, proc.stdout.strip()
    msg = proc.stderr.strip() or proc.stdout.strip() or "git command failed"
    return False, msg


def sync_repo(repo: Path, status: RepoStatus, skip_fetch: bool = False) -> list[str]:
    actions: list[str] = []

    if status.error:
        actions.append(f"skip: {status.error}")
        return actions

    if not status.clean:
        actions.append("skip: repo is dirty")
        return actions

    if skip_fetch:
        refreshed = status
    else:
        ok, msg = run_git(repo, "fetch", "origin")
        if not ok:
            actions.append(f"fetch failed: {msg}")
            return actions
        actions.append("fetched origin")

        refreshed = run_git_status(repo)
        if refreshed.error:
            actions.append(f"status failed after fetch: {refreshed.error}")
            return actions

    if refreshed.behind > 0:
        ok, msg = run_git(repo, "pull", "--rebase")
        if not ok:
            actions.append(f"pull --rebase failed: {msg}")
            return actions
        actions.append("pulled --rebase")

        refreshed = run_git_status(repo)
        if refreshed.error:
            actions.append(f"status failed after pull: {refreshed.error}")
            return actions

    if refreshed.ahead > 0:
        ok, msg = run_git(repo, "push")
        if not ok:
            actions.append(f"push failed: {msg}")
            return actions
        actions.append("pushed")

    if len(actions) == 1:
        actions.append("already up to date")
    return actions


def sync_repo_with_spinner(
    repo: Path,
    status: RepoStatus,
    skip_fetch: bool,
    is_interactive: bool,
    repo_name: str,
) -> list[str]:
    actions: list[str] = []

    if status.error:
        actions.append(f"skip: {status.error}")
        return actions

    if not status.clean:
        actions.append("skip: repo is dirty")
        return actions

    if skip_fetch:
        refreshed = status
    else:
        ok, msg = run_with_spinner(
            is_interactive,
            repo_name,
            "Fetching",
            lambda: run_git(repo, "fetch", "origin"),
        )
        if not ok:
            actions.append(f"fetch failed: {msg}")
            return actions
        actions.append("fetched origin")

        refreshed = run_git_status(repo)
        if refreshed.error:
            actions.append(f"status failed after fetch: {refreshed.error}")
            return actions

    if refreshed.behind > 0:
        ok, msg = run_with_spinner(
            is_interactive,
            repo_name,
            "Pulling",
            lambda: run_git(repo, "pull", "--rebase"),
        )
        if not ok:
            actions.append(f"pull --rebase failed: {msg}")
            return actions
        actions.append("pulled --rebase")

        refreshed = run_git_status(repo)
        if refreshed.error:
            actions.append(f"status failed after pull: {refreshed.error}")
            return actions

    if refreshed.ahead > 0:
        ok, msg = run_with_spinner(
            is_interactive,
            repo_name,
            "Pushing",
            lambda: run_git(repo, "push"),
        )
        if not ok:
            actions.append(f"push failed: {msg}")
            return actions
        actions.append("pushed")

    if len(actions) == 1:
        actions.append("already up to date")
    return actions


def summarize_sync_status(repo: Path, fallback: RepoStatus) -> str:
    final = run_git_status(repo)
    if final.error:
        return sync_status(fallback)
    return sync_status(final)


def main() -> int:
    default_config = (Path(__file__).resolve().parent / "repos.toml").resolve()
    parser = argparse.ArgumentParser(description="Check git status across multiple repos.")
    parser.add_argument(
        "--config",
        default=str(default_config),
        help="Path to TOML config file (default: script_dir/repos.toml)",
    )
    parser.add_argument(
        "--sync",
        action="store_true",
        help="Sync clean repos (fetch; pull --rebase if behind; push if ahead).",
    )
    parser.add_argument(
        "--skip-in-sync",
        action="store_true",
        help="With --sync, skip sync actions for repos already IN_SYNC.",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI colors in output.",
    )
    parser.add_argument(
        "--no-fetch",
        action="store_true",
        help="Do not fetch before status checks.",
    )
    args = parser.parse_args()
    is_interactive = sys.stdout.isatty()
    use_color = not args.no_color and is_interactive

    config_path = Path(os.path.expanduser(args.config)).resolve()
    if not config_path.exists():
        print(f"Config not found: {config_path}", file=sys.stderr)
        return 2

    try:
        repos = load_repos(config_path)
    except Exception as exc:
        print(f"Failed to load config: {exc}", file=sys.stderr)
        return 2

    print(f"repo-sync ({len(repos)} repos)")
    print()
    name_width = max((len(repo.path.name) for repo in repos), default=0)

    for target in repos:
        repo = target.path
        if not repo.exists():
            status = RepoStatus(
                path=repo,
                branch="-",
                upstream=None,
                ahead=0,
                behind=0,
                staged=0,
                modified=0,
                untracked=0,
                conflicts=0,
                clean=False,
                error="path does not exist",
            )
        else:
            status = run_git_status(repo)

        did_prefetch = False
        if not args.no_fetch and repo.exists() and not status.error:
            ok, _msg = run_with_spinner(
                is_interactive,
                repo.name,
                "Fetching",
                lambda: run_git(repo, "fetch", "origin"),
            )
            if ok:
                refreshed = run_git_status(repo)
                if not refreshed.error:
                    status = refreshed
                    did_prefetch = True

        initial_status = sync_status(status)
        final_status = initial_status

        if args.sync:
            if not repo.exists() and target.clone_url:
                ok, msg = run_with_spinner(
                    is_interactive,
                    repo.name,
                    "Cloning",
                    lambda: clone_repo(repo, target.clone_url or ""),
                )
                if ok:
                    status = run_git_status(repo)
                else:
                    status = RepoStatus(
                        path=repo,
                        branch="-",
                        upstream=None,
                        ahead=0,
                        behind=0,
                        staged=0,
                        modified=0,
                        untracked=0,
                        conflicts=0,
                        clean=False,
                        error=f"clone failed: {msg}",
                    )

            if args.skip_in_sync and initial_status == "IN_SYNC":
                final_status = "IN_SYNC"
            else:
                sync_repo_with_spinner(
                    repo,
                    status,
                    did_prefetch,
                    is_interactive,
                    repo.name,
                )
                final_status = summarize_sync_status(repo, status)

        print(
            format_repo_summary_line(
                repo_name=repo.name,
                repo_name_width=name_width,
                initial_status=initial_status,
                final_status=final_status,
                use_color=use_color,
            )
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
