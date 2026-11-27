"""Minimal HBase REST (Stargate) client, standard library only (runs on cluster executors without extra packages).

Writes are idempotent puts of whole cells under deterministic row keys (no increments), so retries and replays
never double count. Values are UTF-8 strings (numbers as text, structured data as JSON).
"""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_URL = os.environ.get("QE_HBASE_REST_URL", "http://localhost:8070")


def _b64(s: str) -> str:
    return base64.b64encode(s.encode("utf-8")).decode("ascii")


def _unb64(s: str) -> str:
    return base64.b64decode(s).decode("utf-8")


class HBaseError(RuntimeError):
    pass


class HBaseRest:
    def __init__(self, base_url: str | None = None, timeout: float = 10.0):
        self.base = (base_url or DEFAULT_URL).rstrip("/")
        self.timeout = timeout

    def _req(self, method: str, path: str, body: dict | None = None, ok=(200, 201)):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Accept": "application/json", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                txt = r.read().decode("utf-8")
                return r.status, (json.loads(txt) if txt.strip().startswith(("{", "[")) else txt)
        except urllib.error.HTTPError as e:
            if e.code in ok:
                return e.code, None
            if e.code == 404:
                return 404, None
            raise HBaseError(f"{method} {path}: HTTP {e.code} {e.read()[:200]!r}") from None

    # ------------------------------------------------------------------ schema
    def table_exists(self, table: str) -> bool:
        return self._req("GET", f"/{table}/schema")[0] == 200

    def create_table(self, table: str, families: list[str], versions: int = 1) -> None:
        if self.table_exists(table):
            return
        body = {"name": table, "ColumnSchema": [{"name": f, "VERSIONS": str(versions)} for f in families]}
        self._req("PUT", f"/{table}/schema", body)

    def delete_table(self, table: str) -> None:
        self._req("DELETE", f"/{table}/schema", ok=(200, 404))

    # ------------------------------------------------------------------ data
    def put_rows(self, table: str, rows: dict[str, dict[str, str]], chunk: int = 500) -> int:
        """rows = {row_key: {"cf:qualifier": value}}; idempotent (overwrites the same cells)."""
        items = list(rows.items())
        for i in range(0, len(items), chunk):
            body = {"Row": [{"key": _b64(k), "Cell": [{"column": _b64(c), "$": _b64("" if v is None else str(v))}
                                                     for c, v in cells.items()]}
                            for k, cells in items[i:i + chunk]]}
            self._req("PUT", f"/{table}/fakerow", body)
        return len(items)

    def get_row(self, table: str, key: str) -> dict[str, str] | None:
        status, data = self._req("GET", f"/{table}/{urllib.parse.quote(key, safe='')}")
        if status == 404 or not data:
            return None
        return self._decode(data)[0][1] if data.get("Row") else None

    def scan_prefix(self, table: str, prefix: str, limit: int = 1000) -> list[tuple[str, dict]]:
        """Rows whose key starts with prefix (stateless REST scan: GET /table/prefix* )."""
        status, data = self._req("GET", f"/{table}/{urllib.parse.quote(prefix, safe='')}*?limit={limit}")
        if status == 404 or not data:
            return []
        return self._decode(data)[:limit]

    def delete_row(self, table: str, key: str) -> None:
        self._req("DELETE", f"/{table}/{urllib.parse.quote(key, safe='')}", ok=(200, 404))

    @staticmethod
    def _decode(data: dict) -> list[tuple[str, dict]]:
        out = []
        for row in data.get("Row", []):
            cells = {_unb64(c["column"]): _unb64(c["$"]) for c in row.get("Cell", [])}
            out.append((_unb64(row["key"]), cells))
        return out
