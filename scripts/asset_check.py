"""Check which placeholder assets actually exist on disk."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
manifest = ROOT / "assets/_shared/.placeholder-manifest.json"
data = json.loads(manifest.read_text(encoding="utf-8"))

print("== placeholder manifest files ==")
for rel in sorted(data["files"]):
    p = ROOT / "assets" / rel
    exists = p.exists()
    size = p.stat().st_size if exists else 0
    print(f"{'OK  ' if exists else 'MISS'} {rel} ({size} bytes)")

print("\n== per-channel asset dirs ==")
for channel in ("football", "invincible", "bluelock", "jjk"):
    base = ROOT / "assets" / channel
    files = [p for p in base.rglob("*") if p.is_file()]
    print(f"{channel}: {len(files)} files -> {[str(p.relative_to(base)) for p in files]}")