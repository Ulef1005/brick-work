# 0048. LDraw ids live in their own catalogue tables, resolved by one module

- **Status:** accepted
- **Date:** 2026-12-03
- **Decided by:** brick-work session, #1098

## Context

The 3D set models (ADR 0047) name every part by its LDraw file name and every colour by its LDraw code. Matching them to Brick Work parts and colours needs a mapping. Rebrickable publishes one in two files of its download, `part_mappings` and `color_mappings`, with 14,895 part rows and 217 colour codes. In the spike models it covers 86 to 95 % of the pieces; the rest are variants, prints, names a model file embeds and a few parts nobody maps.

`item_link` and `color_link` already carry provider keys, but about 30 files read them as BrickLink or Brickset keys, and their `provider` column allows only those providers. A new provider there would be read as a BrickLink number by every reader that does not filter.

## Decision

- **Own tables.** `ldraw_part` and `ldraw_color` in `catalogue.db`, one row per Rebrickable mapping row of system LD, filled by the catalogue builder. They are never mixed into `item_link` or `color_link`.
- **Optional files.** The two Rebrickable files are optional. The twelve required files, `HEADERS` and every manifest made before this change stay as they are. A download fetches the two files after the twelve and a failure there only costs the mapping. A malformed or unreadable optional file skips the layer, the build succeeds and `counts_json` says why under `ldraw.error`. A catalogue is never carried over from the one being replaced: a rebuild from a download without the files has no LDraw rows.
- **One colour per code.** A code that Rebrickable maps to several colours keeps every row and marks one `inverse_preferred`: the only import row, else of several import rows the colour whose id is the code, else the lowest id (`inferred`), none when no row is an import row.
- **One module resolves.** `brickwork/store4/ldraw.py`, a `Resolver` over a connection with the catalogue attached. Rebrickable's own row is `matched`. A fixed list of rules widens it and each is `inferred` and named: an embedded `<model> - <id>`, a Rebrickable part number, a variant letter, a print, and, with the inventory being matched, one alternate or mould. Nothing found is `unmatched` with a reason. It writes nothing.
- **No schema version change.** `CATALOGUE_VERSION` stays. The tables are additive and no old reader uses them. A catalogue built before this change has no tables and the resolver answers `available: false` until the next Re-download.
- **Where it shows.** `GET /catalogue/ldraw` and the MCP tool `resolve_ldraw`, an `ldraw` block in the catalogue status, and a line on the Catalogue and the Mappings pages with the source, the counts and the build date.

## Alternatives

- **Rows in `item_link` and `color_link`.** Rejected for the readers named above.
- **Bump `CATALOGUE_VERSION`.** Rejected: the attach check is an exact match, so every install would refuse its catalogue until a full re-download and rebuild, for tables no old reader needs.
- **Fail the build on a malformed optional file.** Rejected: a column Rebrickable changes in a file the core never needs must not block the catalogue.
- **An expression index on the lower-case part number.** Rejected: 1,786 of 65,054 Rebrickable numbers have a capital, and a scan on a miss, remembered per resolver, takes milliseconds.

## Consequences

- A download made earlier the same day is complete without the two files, so Re-download returns early and the mapping arrives with the next day's download or with `--force`.
- The next provider that numbers parts or colours (a LEGO element map, a BrickOwl id) follows this: its own tables, one resolver, rules that are named and `inferred`.
- A flattener of a model file (#1100) uses one `Resolver` per model and handles inheritance and sub-parts itself; the resolver answers `unmatched` with the reason `subpart`, `primitive`, `inherit` or `direct` for what is not a part or a colour.
- Tests: `tests/test_store4_ldraw.py`, `tests/test_api2_ldraw.py`, `tests/test_ldraw_screens.py`, the download cases of `tests/test_store4_cli.py`.
