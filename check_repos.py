#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from dataclasses import dataclass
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
    ahead: int
    behind: int
    staged: int
    modified: int
    untracked: int
    conflicts: int
    clean: bool
    error: str | None = None


def run_git_status(repo: Path) -> RepoStatus:
    cmd = ["git", "-C", str(repo), "status", "--porcelain=2", "--branch"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return RepoStatus(
            path=repo,
            branch="-",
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
    ahead = 0
    behind = 0
    staged = 0
    modified = 0
    untracked = 0
    conflicts = 0

    for line in proc.stdout.splitlines():
        if line.startswith("# branch.head "):
            branch = line.split(" ", 2)[2]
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
        ahead=ahead,
        behind=behind,
        staged=staged,
        modified=modified,
        untracked=untracked,
        conflicts=conflicts,
        clean=clean,
    )


def load_repos(config_path: Path) -> list[Path]:
    raw = config_path.read_bytes()
    data = tomllib.loads(raw.decode("utf-8"))

    repos = data.get("repos")
    if not isinstance(repos, list):
        raise ValueError("Config must include a list named 'repos'.")

    out: list[Path] = []
    for item in repos:
        if not isinstance(item, str):
            raise ValueError("Every entry in 'repos' must be a string path.")
        expanded = os.path.expandvars(os.path.expanduser(item))
        out.append(Path(expanded).resolve())

    return out


def format_row(status: RepoStatus) -> str:
    name = status.path.name
    if status.error:
        return f"{name:<26} ERROR  {status.error}"

    state = "CLEAN" if status.clean else "DIRTY"
    ab = f"+{status.ahead}/-{status.behind}"
    return (
        f"{name:<26} {state:<5} "
        f"br:{status.branch:<18} "
        f"ab:{ab:<8} "
        f"stg:{status.staged:<3} mod:{status.modified:<3} "
        f"untrk:{status.untracked:<3} conf:{status.conflicts:<3}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Check git status across multiple repos.")
    parser.add_argument(
        "--config",
        default="repos.toml",
        help="Path to TOML config file (default: repos.toml)",
    )
    args = parser.parse_args()

    config_path = Path(os.path.expanduser(args.config)).resolve()
    if not config_path.exists():
        print(f"Config not found: {config_path}", file=sys.stderr)
        return 2

    try:
        repos = load_repos(config_path)
    except Exception as exc:
        print(f"Failed to load config: {exc}", file=sys.stderr)
        return 2

    print(f"Config: {config_path}")
    print(f"Repos:  {len(repos)}")
    print("-" * 110)

    for repo in repos:
        if not repo.exists():
            status = RepoStatus(
                path=repo,
                branch="-",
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
        print(format_row(status))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
