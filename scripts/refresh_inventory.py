"""Explicit local or remote inventory refresh, without binary downloads."""
import argparse
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from catalogue_manager.config import load_config
from catalogue_manager.repositories.source import SourceError
from catalogue_manager.services.refresh import refresh

parser = argparse.ArgumentParser()
parser.add_argument("--local-path", type=Path)
parser.add_argument("--remote", action="store_true")
args = parser.parse_args()
env = dict(__import__("os").environ)
env.setdefault("APP_ENV", "local")
if args.local_path:
    env["SOURCE_REPOSITORY_PATH"] = str(args.local_path)
try:
    snapshot = refresh(load_config(env), Path(__file__).resolve().parents[1] / ".local", args.remote)
except SourceError as exc:
    print(f"Inventory refresh failed: {exc}", file=sys.stderr)
    raise SystemExit(1) from None
print(f"Snapshot {snapshot.snapshot_id}; commit {snapshot.commit}; complete={snapshot.complete}; files={snapshot.metrics['repository_files']}")
for key, value in snapshot.metrics.items():
    print(f"{key}: {value if value is not None else 'Unavailable'}")
if snapshot.errors:
    print("Limitations: " + "; ".join(snapshot.errors))
