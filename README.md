# git-check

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
python3 check_repos.py --config repos.toml
```

## Config format
```toml
repos = [
  "~/text/ev4",
  "~/python/word",
]
```
