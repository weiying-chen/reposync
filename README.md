# repo-sync

Check git status for multiple repositories listed in a TOML config.

## Requirements
- Python 3.11+
- `git` in PATH

## Setup
1. Copy config template:
   ```bash
   cp repos.toml.example repos.toml
   ```
2. Edit `repos.toml` and add your repo paths.

## Run
```bash
python3 repo_sync.py --config repos.toml
```

## Config format
```toml
repos = [
  "~/text/ev4",
  "~/python/word",
  { path = "~/python/tasks", url = "git@github.com:your-org/tasks.git" },
]
```

String entries are existing local paths.  
Table entries let `repo-sync --sync` clone a missing repo first, then continue normal fetch/pull/push flow.
