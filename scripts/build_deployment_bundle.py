"""Create reviewable release data from ignored local metadata, without ZIPs or secrets."""
import json
import shutil
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from catalogue_manager.services.catalogue_cache import thumbnail_path
from catalogue_manager.services.deployment_bundle import load_bundle

root = Path(__file__).resolve().parents[1]
source = root / ".local"
target = root / "data"
cache = json.loads((source / "products.json").read_text(encoding="utf-8"))
products = cache["products"]
packaged = [row for row in products if not row["planned"]]
if len(packaged) != 59 or len(cache.get("processed_listings", {})) != 58 or cache.get("processing_errors"):
    raise SystemExit("Complete local catalogue metadata is required.")
target.mkdir(exist_ok=True)
thumbs = target / "thumbnails"
thumbs.mkdir(exist_ok=True)
for row in packaged:
    if not row["images"]:
        continue
    origin = thumbnail_path(source, row["key"])
    if not origin.is_file():
        raise SystemExit("Required thumbnail is missing.")
    shutil.copyfile(origin, thumbnail_path(target, row["key"]))
release = {"schema_version": 1, "source_commit": cache["commit"],
           "products": products, "processed_listings": cache["processed_listings"]}
(target / "catalogue.json").write_text(json.dumps(release, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
commit, validated, processed = load_bundle(target)
print(f"Deployment bundle: {len(validated)} records, {len(processed)} processed listings, commit {commit}, {len(list(thumbs.glob('*.png')))} thumbnails")
