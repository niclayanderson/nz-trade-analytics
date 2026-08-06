"""Load Stats NZ trade extracts from ``data/raw`` into the DuckDB raw layer.

Two raw tables, one per trade direction, kept 1:1 with the source CSV columns —
no renaming, no casting beyond what correctness demands, no business logic. All
of that belongs in dbt's staging layer.

The one thing that is *not* left to dbt is column typing. ``hs`` and ``month``
must land as VARCHAR: HS10 codes carry significant leading zeros ("0101290010")
that any type-inferring reader silently destroys by parsing them as integers.

Re-running is safe: each year is deleted before it is re-inserted, so a partial
or corrected year can be reloaded without rebuilding the whole database.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

import duckdb

# Source column -> DuckDB type. Order is irrelevant (read_csv is given a struct),
# but every source column must appear: an unlisted column is a silent data loss.
EXPORT_COLUMNS = {
    "month": "VARCHAR",
    "hs": "VARCHAR",
    "hs_desc": "VARCHAR",
    "uom": "VARCHAR",
    "country": "VARCHAR",
    "Export_FOB": "BIGINT",
    "Export_Qty": "DOUBLE",
    "Re_export_FOB": "BIGINT",
    "Re_export_Qty": "DOUBLE",
    "total_export_FOB": "BIGINT",
    "total_export_qty": "DOUBLE",
    "status": "VARCHAR",
}

IMPORT_COLUMNS = {
    "month": "VARCHAR",
    "hs": "VARCHAR",
    "hs_desc": "VARCHAR",
    "uom": "VARCHAR",
    "country": "VARCHAR",
    "vfd": "BIGINT",
    "cif": "BIGINT",
    "qty": "DOUBLE",
    "status": "VARCHAR",
}

TABLES = {
    "Exports": ("omt_exports_hs10_by_country", EXPORT_COLUMNS),
    "Imports": ("omt_imports_hs10_by_country", IMPORT_COLUMNS),
}


def columns_sql(columns: dict[str, str]) -> str:
    return ", ".join(f"'{name}': '{dtype}'" for name, dtype in columns.items())


def create_table(con: duckdb.DuckDBPyConnection, table: str, columns: dict[str, str]) -> None:
    declared = ", ".join(f'"{name}" {dtype}' for name, dtype in columns.items())
    con.execute(
        f"""
        CREATE TABLE IF NOT EXISTS raw.{table} (
            {declared},
            _source_year INTEGER NOT NULL,
            _source_file VARCHAR NOT NULL,
            _loaded_at TIMESTAMP NOT NULL
        )
        """
    )


def load_year(
    con: duckdb.DuckDBPyConnection,
    archive: Path,
    year: int,
    table: str,
    columns: dict[str, str],
    workdir: Path,
) -> int:
    with zipfile.ZipFile(archive) as bundle:
        members = [n for n in bundle.namelist() if n.lower().endswith(".csv")]
        if len(members) != 1:
            raise SystemExit(f"{archive.name}: expected 1 CSV, found {members}")
        csv_path = Path(bundle.extract(members[0], workdir))

    select_list = ", ".join(f'"{name}"' for name in columns)
    # Delete-then-insert rather than append: makes the load idempotent, which is
    # what lets a single year be corrected in place after a Stats NZ revision.
    con.execute(f"DELETE FROM raw.{table} WHERE _source_year = ?", [year])
    con.execute(
        f"""
        INSERT INTO raw.{table}
        SELECT {select_list}, ? AS _source_year, ? AS _source_file, now() AS _loaded_at
        FROM read_csv(
            ?,
            columns = {{{columns_sql(columns)}}},
            header = true,
            nullstr = ''
        )
        """,
        [year, archive.name, str(csv_path)],
    )
    csv_path.unlink()
    return con.execute(
        f"SELECT count(*) FROM raw.{table} WHERE _source_year = ?", [year]
    ).fetchone()[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    parser.add_argument("--db", type=Path, default=Path("data/nz_trade.duckdb"))
    args = parser.parse_args(argv)

    manifest_path = args.raw_dir / "_manifest.json"
    if not manifest_path.exists():
        raise SystemExit(
            f"{manifest_path} not found — run ingestion/extract_stats_nz.py first"
        )
    manifest = json.loads(manifest_path.read_text())

    args.db.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(args.db))
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    for table, columns in TABLES.values():
        create_table(con, table, columns)

    workdir = Path(tempfile.mkdtemp(prefix="nz_trade_"))
    try:
        for entry in manifest["files"]:
            year_text, direction, *_ = entry["file"].split("_")
            table, columns = TABLES[direction]
            rows = load_year(
                con, args.raw_dir / entry["file"], int(year_text), table, columns, workdir
            )
            print(f"  {entry['file']:<44} {rows:>10,} rows")
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    print()
    for table, _ in TABLES.values():
        total = con.execute(f"SELECT count(*) FROM raw.{table}").fetchone()[0]
        print(f"  raw.{table:<40} {total:>10,} rows")
    con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
