"""Load Stats NZ trade extracts from ``data/raw`` into the Snowflake raw layer.

The Snowflake counterpart of ``load_duckdb.py``, with the same contract: reads
the manifest written by ``extract_stats_nz.py``, and is idempotent per year so a
Stats NZ revision can be reloaded without rebuilding anything else.

Two Snowflake-specific details drive the shape of this script:

**ZIP is not a loadable format.** ``COPY INTO`` supports GZIP, BZ2, BROTLI,
ZSTD and DEFLATE, but not ZIP archives — a ZIP is a container, not a compression
codec, and Snowflake will not open one. The extracts therefore have to be
unpacked before they reach the stage. They are not re-compressed by hand: ``PUT``
gzips on upload by default, so the CSV goes up as ``.csv.gz`` and the file format
below reads it back with ``compression = auto``.

**Credentials are read from the environment and never logged.** Key-pair
authentication is the default because Snowflake is retiring single-factor
password sign-in for programmatic access; password auth remains as a fallback
for accounts that still permit it.

    SNOWFLAKE_ACCOUNT, SNOWFLAKE_USER
    SNOWFLAKE_PRIVATE_KEY_PATH  (+ SNOWFLAKE_PRIVATE_KEY_PASSPHRASE if encrypted)
    SNOWFLAKE_PASSWORD          (fallback only)

Run after ``extract_stats_nz.py`` and after ``snowflake/setup/01``-``03``:

    python ingestion/load_snowflake.py
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

import snowflake.connector

# Column lists must match the CSV column order exactly, and the table
# definitions in snowflake/setup/03_raw_tables_and_stage.sql.
EXPORT_COLUMNS = [
    "month", "hs", "hs_desc", "uom", "country",
    "export_fob", "export_qty", "re_export_fob", "re_export_qty",
    "total_export_fob", "total_export_qty", "status",
]

IMPORT_COLUMNS = [
    "month", "hs", "hs_desc", "uom", "country",
    "vfd", "cif", "qty", "status",
]

TABLES = {
    "Exports": ("omt_exports_hs10_by_country", EXPORT_COLUMNS),
    "Imports": ("omt_imports_hs10_by_country", IMPORT_COLUMNS),
}


def private_key_bytes() -> bytes | None:
    """Load and DER-encode the private key, if key-pair auth is configured."""
    key_path = os.environ.get("SNOWFLAKE_PRIVATE_KEY_PATH")
    if not key_path:
        return None

    # Imported lazily so password-auth users are not forced to install it.
    from cryptography.hazmat.primitives import serialization

    passphrase = os.environ.get("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE")
    with open(key_path, "rb") as handle:
        key = serialization.load_pem_private_key(
            handle.read(),
            password=passphrase.encode() if passphrase else None,
        )
    return key.private_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )


def connect() -> snowflake.connector.SnowflakeConnection:
    required = ("SNOWFLAKE_ACCOUNT", "SNOWFLAKE_USER")
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise SystemExit(f"missing environment variables: {', '.join(missing)}")

    kwargs = {
        "account": os.environ["SNOWFLAKE_ACCOUNT"],
        "user": os.environ["SNOWFLAKE_USER"],
        "role": os.environ.get("SNOWFLAKE_LOAD_ROLE", "LOADER"),
        "warehouse": os.environ.get("SNOWFLAKE_LOAD_WAREHOUSE", "LOADING_WH"),
        "database": os.environ.get("SNOWFLAKE_DATABASE", "NZ_TRADE"),
        "schema": "RAW",
    }

    key = private_key_bytes()
    if key is not None:
        kwargs["private_key"] = key
    elif os.environ.get("SNOWFLAKE_PASSWORD"):
        # Snowflake is retiring single-factor password sign-in for programmatic
        # access; this path is a fallback, not the recommended configuration.
        print("warning: using password auth — prefer SNOWFLAKE_PRIVATE_KEY_PATH")
        kwargs["password"] = os.environ["SNOWFLAKE_PASSWORD"]
    else:
        raise SystemExit(
            "no credential found: set SNOWFLAKE_PRIVATE_KEY_PATH (preferred) "
            "or SNOWFLAKE_PASSWORD"
        )

    return snowflake.connector.connect(**kwargs)


def load_year(
    cursor,
    archive: Path,
    year: int,
    direction: str,
    workdir: Path,
) -> int:
    table, columns = TABLES[direction]

    with zipfile.ZipFile(archive) as bundle:
        members = [name for name in bundle.namelist() if name.lower().endswith(".csv")]
        if len(members) != 1:
            raise SystemExit(f"{archive.name}: expected 1 CSV, found {members}")
        csv_path = Path(bundle.extract(members[0], workdir))

    # AUTO_COMPRESS defaults to TRUE, so the CSV is gzipped in transit and lands
    # as <name>.csv.gz. OVERWRITE makes a re-run replace the staged file rather
    # than accumulating _1, _2 copies that the COPY pattern would then match.
    staged_uri = csv_path.as_posix()
    cursor.execute(f"PUT 'file://{staged_uri}' @omt_stage OVERWRITE = TRUE")

    select_list = ", ".join(f"${index}" for index in range(1, len(columns) + 1))
    column_list = ", ".join(columns)

    cursor.execute(
        f"DELETE FROM {table} WHERE _source_year = %s", (year,)
    )
    cursor.execute(
        f"""
        COPY INTO {table} ({column_list}, _source_year, _source_file, _loaded_at)
        FROM (
            SELECT {select_list}, %s, metadata$filename, current_timestamp()
            FROM @omt_stage
        )
        FILES = ('{csv_path.name}.gz')
        FILE_FORMAT = (FORMAT_NAME = omt_csv)
        ON_ERROR = ABORT_STATEMENT
        """,
        (year,),
    )

    csv_path.unlink()
    cursor.execute(f"SELECT count(*) FROM {table} WHERE _source_year = %s", (year,))
    return cursor.fetchone()[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    args = parser.parse_args(argv)

    manifest_path = args.raw_dir / "_manifest.json"
    if not manifest_path.exists():
        raise SystemExit(
            f"{manifest_path} not found — run ingestion/extract_stats_nz.py first"
        )
    manifest = json.loads(manifest_path.read_text())

    connection = connect()
    workdir = Path(tempfile.mkdtemp(prefix="nz_trade_sf_"))
    try:
        cursor = connection.cursor()
        for entry in manifest["files"]:
            year_text, direction, *_ = entry["file"].split("_")
            rows = load_year(
                cursor, args.raw_dir / entry["file"], int(year_text), direction, workdir
            )
            print(f"  {entry['file']:<44} {rows:>10,} rows")

        print()
        for table, _ in TABLES.values():
            cursor.execute(f"SELECT count(*) FROM {table}")
            print(f"  raw.{table:<40} {cursor.fetchone()[0]:>10,} rows")
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        connection.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
