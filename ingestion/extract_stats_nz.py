"""Download Stats NZ Overseas Merchandise Trade annual extracts.

Source: https://www.stats.govt.nz/large-datasets/csv-files-for-download/overseas-merchandise-trade-datasets/

One zipped CSV per year per trade direction, at HS10 x partner-country x month
grain. The Stats NZ open data API closed in August 2024, so bulk download is the
only supported programmatic route.

Writes ``data/raw/<year>_<Direction>_HS10_by_Country.zip`` plus a manifest
recording URL, size, SHA-256 and fetch time for each file — the manifest is what
``load_duckdb.py`` reads and what dbt source freshness is derived from.

In Phase 3 this script is replaced by the Azure Data Factory Copy pipeline in
``ingestion/adf/``; the manifest contract is what keeps the two interchangeable.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

DIRECTIONS = ("Exports", "Imports")

# Stats NZ is inconsistent about the case of this path segment between years,
# so both spellings are attempted before a year is reported as unavailable.
URL_TEMPLATES = (
    "https://www3.stats.govt.nz/HS10_by_Country/{year}_{direction}_HS10_by_Country.zip",
    "https://www3.stats.govt.nz/HS10_by_country/{year}_{direction}_HS10_by_Country.zip",
)

CHUNK_BYTES = 1 << 20

# stats.govt.nz sits behind a WAF that 403s both the default requests user agent
# and custom tool identifiers, so a conventional browser string is required.
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "application/zip,application/octet-stream,*/*",
}


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(year: int, direction: str, dest_dir: Path, force: bool) -> dict:
    """Fetch one year/direction extract. Returns its manifest entry."""
    dest = dest_dir / f"{year}_{direction}_HS10_by_Country.zip"

    if dest.exists() and not force:
        print(f"  skip   {dest.name} (already present)")
        return manifest_entry(dest, url=None)

    last_error: Exception | None = None
    for template in URL_TEMPLATES:
        url = template.format(year=year, direction=direction)
        try:
            with requests.get(
                url, stream=True, timeout=120, headers=HEADERS
            ) as response:
                response.raise_for_status()
                # Download to a partial file so an interrupted run cannot leave a
                # truncated zip that looks complete on the next invocation.
                partial = dest.with_suffix(".zip.partial")
                with partial.open("wb") as handle:
                    for chunk in response.iter_content(CHUNK_BYTES):
                        handle.write(chunk)
                partial.replace(dest)
            print(f"  ok     {dest.name} ({dest.stat().st_size / 1e6:.1f} MB)")
            return manifest_entry(dest, url=url)
        except requests.HTTPError as error:
            last_error = error
            continue

    raise SystemExit(f"could not download {year} {direction}: {last_error}")


def manifest_entry(path: Path, url: str | None) -> dict:
    return {
        "file": path.name,
        "url": url,
        "bytes": path.stat().st_size,
        "sha256": sha256_of(path),
        "fetched_at": datetime.fromtimestamp(
            path.stat().st_mtime, tz=timezone.utc
        ).isoformat(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-year", type=int, default=2020)
    parser.add_argument("--end-year", type=int, default=2024)
    parser.add_argument("--dest", type=Path, default=Path("data/raw"))
    parser.add_argument(
        "--force", action="store_true", help="re-download files already on disk"
    )
    args = parser.parse_args(argv)

    args.dest.mkdir(parents=True, exist_ok=True)

    downloaded = {}
    for year in range(args.start_year, args.end_year + 1):
        print(f"{year}:")
        for direction in DIRECTIONS:
            entry = download(year, direction, args.dest, args.force)
            downloaded[entry["file"]] = entry

    # The manifest describes everything in the directory, not just this run's
    # year range. Otherwise extending the range in a second invocation would
    # silently drop the years fetched by the first one from the manifest, and
    # the loaders — which read the manifest, not the directory — would quietly
    # stop loading them.
    entries = []
    for archive in sorted(args.dest.glob("*_HS10_by_Country.zip")):
        entries.append(downloaded.get(archive.name) or manifest_entry(archive, url=None))

    manifest = args.dest / "_manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "source": "Stats NZ Overseas Merchandise Trade, HS10 by country",
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "files": entries,
            },
            indent=2,
        )
    )
    total_mb = sum(entry["bytes"] for entry in entries) / 1e6
    print(f"\n{len(entries)} files, {total_mb:.0f} MB -> {manifest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
