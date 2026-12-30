"""Process matched primary listing ZIPs sequentially into ignored local metadata."""
import os
import sys
from dataclasses import replace
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from catalogue_manager.config import load_config
from catalogue_manager.repositories.source import SourceError
from catalogue_manager.services.inventory import load_snapshot
from catalogue_manager.services.catalogue_cache import process_listings

root = Path(__file__).resolve().parents[1]
state_dir = Path(os.environ.get("CATALOGUE_STATE_DIR", root / ".local"))
local_env = dict(os.environ)
local_env.setdefault("APP_ENV", "local")
config = load_config(local_env)
if config.source_repository_path is None:
    sibling = root.parent / "aa-kuraye-shopify-light"
    if (sibling / ".git").exists():
        config = replace(config, source_repository_path=sibling)
try:
    snapshot = load_snapshot(state_dir)
    if snapshot is None or not snapshot.complete:
        raise SourceError("A complete inventory snapshot is required.")
    result = process_listings(snapshot, config, state_dir,
        progress=lambda done, total, key, error: print(f"{done}/{total} {key}" + (f" — {error}" if error else ""), flush=True))
except SourceError as exc:
    print(f"Catalogue processing failed: {exc}", file=sys.stderr)
    raise SystemExit(1) from None
print(f"Processed {len(result['processed'])}/{result['total']} listing ZIPs; errors: {len(result['errors'])}")
