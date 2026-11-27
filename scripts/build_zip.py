"""Package quantedge (+ JSON copies of configs/*.yaml) into dist/quantedge.zip for spark-submit --py-files."""
from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def main() -> Path:
    out = ROOT / "dist" / "quantedge.zip"
    out.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in (ROOT / "quantedge").rglob("*.py"):
            z.write(p, p.relative_to(ROOT).as_posix())
        for p in (ROOT / "configs").glob("*.yaml"):
            data = yaml.safe_load(p.read_text(encoding="utf-8"))
            z.writestr(f"quantedge/_configs/{p.stem}.json", json.dumps(data, default=str))
    print(out, out.stat().st_size, "bytes")
    return out


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
