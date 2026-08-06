# Azure Data Factory ingestion

## Status: authored, not deployed

These resource definitions have **not been deployed to a live Data Factory**, so
they have not executed and there is no run history behind them. They are written
in the layout ADF's Git integration uses (`linkedService/`, `dataset/`,
`pipeline/`), so publishing them is an import rather than a rewrite — but until
that import happens, treat this directory as design, not evidence.

The Python extractor in `../extract_stats_nz.py` is the one that has actually
run, and it is what produced the data behind every number in the root README.

## What the pipeline does

| Resource | Role |
|---|---|
| `LS_StatsNZ_Http` | Anonymous HTTP source. Public data, no credential. |
| `LS_AzureDataLakeStorage` | ADLS Gen2 landing zone, credential via Key Vault. |
| `LS_AzureKeyVault` | Holds the storage key so no secret is inlined. |
| `DS_StatsNZ_TradeZip` | One annual extract, parameterised by year and direction. |
| `DS_Landing_TradeZip` | Landing target, partitioned `year=YYYY/`. |
| `PL_Ingest_StatsNZ_OMT` | Flat `ForEach` over the work list, one `Copy` each. |

The copy is **Binary**, not DelimitedText. Parsing belongs in one place, and
that place is already the loader plus the dbt staging layer; teaching the
ingestion tool the schema as well would mean two definitions of it to keep in
step.

## Two things worth reading the JSON for

**The User-Agent header is load-bearing.** `www3.stats.govt.nz` sits behind a WAF
that returns `403 Forbidden` to non-browser user agents — including a polite
custom one naming the project. This was found the direct way, by the Python
extractor failing on its first run against a URL that worked in a browser. The
Copy activity sets the same header for the same reason.

**No nested ForEach.** Data Factory does not allow one `ForEach` inside another,
so a year loop wrapping a direction loop is not an option — and writing it that
way anyway would also break the parameters, since the inner `@item()` shadows
the outer one and both datasets would receive the direction. The pipeline
iterates a single explicit list of `{year, direction}` pairs instead. The usual
workarounds are a child pipeline per year or building the cross product in an
expression; both add a moving part to avoid typing ten short lines.

## Deploying

1. Create the factory and connect it to this GitHub repository, with
   `ingestion/adf` as the root folder and `main` as the collaboration branch.
2. Create the Key Vault and the `adls-account-key` secret; grant the factory's
   managed identity `get` on secrets.
3. Update `LS_AzureDataLakeStorage` and `LS_AzureKeyVault` with the real
   account and vault names.
4. Publish, then trigger `PL_Ingest_StatsNZ_OMT` with the default parameters.

Set the Azure budget alert **before** step 1, not after. Copy activity on this
volume is single-digit dollars, but an alert that exists only after something
goes wrong is not an alert.
