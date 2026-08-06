"""Regenerate the committed CI fixtures from a full local warehouse.

CI has to build green from a clean clone (success criterion S2) without
downloading 78 MB from Stats NZ on every pull request, and without depending on
a government web server being up for a merge to go through. So a sampled slice
of the real data is committed instead.

The sample is deliberate rather than random. It keeps:

  * every reference month across every loaded year, so date logic and the
    incremental lookback are exercised;
  * the United Kingdom and Croatia, whose attribute changes are the entire
    reason dim_country is Type 2 — a fixture without them would let an SCD
    regression merge;
  * the rows where CIF is below VFD, so the tolerance test in CI evaluates its
    real warn path rather than a trivially empty one;
  * a stratified slice of everything else, so joins, hierarchies and totals are
    non-degenerate.

Fixtures are written as zipped CSVs with production filenames and a matching
manifest, so `ingestion/load_duckdb.py` loads them through exactly the same code
path as real data. A second loader for test data would be a second thing to keep
correct.

Run after changing the sample or extending the year range:

    python tests/make_fixtures.py
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import duckdb

# Partners whose presence the SCD2 tests depend on, plus a high-volume one so
# aggregates are not dominated by rounding.
REQUIRED_COUNTRIES = ("United Kingdom", "Croatia", "China, People's Republic of")

ROWS_PER_MONTH = 12

TABLES = {
    "Exports": "omt_exports_hs10_by_country",
    "Imports": "omt_imports_hs10_by_country",
}


def sample_sql(table: str, direction: str) -> str:
    # Doubled apostrophes: "China, People's Republic of" is a literal here.
    required = ", ".join(
        "'" + name.replace("'", "''") + "'" for name in REQUIRED_COUNTRIES
    )
    # The CIF/VFD anomaly only exists in the imports file.
    anomaly = (
        "union all select * from src where cif < vfd"
        if direction == "Imports"
        else ""
    )
    return f"""
        with src as (
            select * exclude (_source_year, _source_file, _loaded_at)
            from raw.{table}
        ),
        ranked as (
            select *, row_number() over (
                partition by month order by hs, country
            ) as rn
            from src
        ),
        stratified as (
            select * exclude (rn) from ranked where rn <= {ROWS_PER_MONTH}
        ),
        required as (
            select * from src where country in ({required})
            qualify row_number() over (partition by month, country order by hs) <= 3
        )
        select distinct * from (
            select * from stratified
            union all
            select * from required
            {anomaly}
        )
        order by month, hs, country
    """


def write_fixture(rows, columns, path: Path, csv_name: str) -> dict:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr(csv_name, buffer.getvalue())

    return {
        "file": path.name,
        "url": None,
        "bytes": path.stat().st_size,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/nz_trade.duckdb"))
    parser.add_argument("--dest", type=Path, default=Path("tests/fixtures"))
    args = parser.parse_args(argv)

    if not args.db.exists():
        raise SystemExit(
            f"{args.db} not found — fixtures are sampled from a full local load"
        )

    args.dest.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(args.db), read_only=True)

    years = [
        year
        for (year,) in con.execute(
            "select distinct _source_year from raw.omt_exports_hs10_by_country order by 1"
        ).fetchall()
    ]

    entries = []
    for direction, table in TABLES.items():
        relation = con.execute(sample_sql(table, direction))
        columns = [description[0] for description in relation.description]
        all_rows = relation.fetchall()

        for year in years:
            prefix = str(year)
            rows = [row for row in all_rows if str(row[0]).startswith(prefix)]
            name = f"{year}_{direction}_HS10_by_Country.zip"
            entry = write_fixture(
                rows,
                columns,
                args.dest / name,
                f"{year}_{direction}_HS10_by_Country.csv",
            )
            entries.append(entry)
            print(f"  {name:<44} {len(rows):>6,} rows  {entry['bytes'] / 1024:>6.0f} KB")

    (args.dest / "_manifest.json").write_text(
        json.dumps(
            {
                "source": "Sampled from Stats NZ OMT data by tests/make_fixtures.py",
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "files": entries,
            },
            indent=2,
        )
    )
    total_kb = sum(entry["bytes"] for entry in entries) / 1024
    print(f"\n{len(entries)} fixtures, {total_kb:.0f} KB total")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
