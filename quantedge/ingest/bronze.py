"""DataProvider interface + Bronze writer.

Bronze is immutable: a file is copied once under a content-addressed name; a manifest records source, request,
sha256, size, row count and ingest time. Re-importing the same file is a no-op (same sha256).

Providers:
- CsvFileProvider: the existing IB CSVs (TraingReviewAgent data/history/{ROOT}_ib_5m.csv).
- IbkrProvider: per-contract history from IB Gateway (ib_async), see quantedge/ingest/ibkr.py; requires a
  running, logged-in IB Gateway and is never called by the pipeline automatically.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path


class DataProvider(ABC):
    source: str

    @abstractmethod
    def fetch(self, root: str, dest_dir: Path) -> list[Path]:
        """Write raw files for `root` into dest_dir and return their paths (no transformation)."""


class CsvFileProvider(DataProvider):
    def __init__(self, folder: str, pattern: str = "{root}_ib_5m.csv", source: str = "ibkr_csv_stitched_5m"):
        self.folder, self.pattern, self.source = Path(folder), pattern, source

    def fetch(self, root: str, dest_dir: Path) -> list[Path]:
        src = self.folder / self.pattern.format(root=root)
        if not src.exists():
            raise FileNotFoundError(src)
        return [src]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ingest(provider: DataProvider, root: str, bronze_root: str) -> dict:
    """Copy provider files into bronze/source=../root=../ and append to the manifest. Returns the manifest entry."""
    base = Path(bronze_root) / f"source={provider.source}" / f"root={root}"
    base.mkdir(parents=True, exist_ok=True)
    manifest_path = base / "manifest.jsonl"
    known = set()
    if manifest_path.exists():
        known = {json.loads(l)["sha256"] for l in manifest_path.read_text(encoding="utf-8").splitlines() if l}
    entries = []
    for src in provider.fetch(root, base):
        digest = sha256(src)
        dest = base / f"{digest[:16]}_{src.name}"
        entry = {"source": provider.source, "root": root, "original_path": str(src), "bronze_file": dest.name,
                 "sha256": digest, "bytes": src.stat().st_size,
                 "rows": sum(1 for _ in open(src, encoding="utf-8")) - 1,
                 "ingested_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 "timezone_of_file": "America/Chicago (naive)", "bar_time_convention": "bar start",
                 "notes": "stitched front contract, unadjusted; roll = expiry - roll_days (TraingReviewAgent ib_history.py)"}
        if digest in known:
            entry["status"] = "already_present"
        else:
            shutil.copy2(src, dest)
            with open(manifest_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
            entry["status"] = "ingested"
        entries.append(entry)
    return {"root": root, "files": entries}
