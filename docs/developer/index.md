---
audience: developer
verified: 1.0
---

# Developers

For anyone who programs against Brick Work (its REST API, command line and MCP server) or works on it: builds it, contributes, releases it, or runs it from a checkout. Using Brick Work through its screens is in the User guide.

- **Tutorials:** the [Script your collection](../tutorials/script-your-collection.md) tutorial, from an API token to reading and changing the collection.
- **How-to guides:** for the maintainers, [Leave a builder out of the list of builds](leave-a-builder-out.md).
- **Concepts:** [the data model](../concepts/data-model.md) and its [4.0 design](../data-model-4.0/data-model-design.md), the [import pipeline](../brickwork/pipeline.md), the [source layer](../brickwork/sources.md), [collection sync](../brickwork/sync.md), and [wishlists and portable files](../brickwork/wishlists.md).
- **Reference:** the [API v2 contract](../brickwork/api-v2.md), the [API v2 reference](api-v2-reference.md) of every operation and its [shared schemas](api-v2-schemas.md). Then the [MCP server](../brickwork/mcp.md) and its [tools and resources](mcp-reference.md), the [command line](../reference/cli.md) and the [code reference](code-reference.md) of `brickwork.core`. The API, MCP and code references are generated from the contract, the server and the docstrings when the site is built.

## The project

These live at the root of the repository on GitHub:

- [Contributing](https://github.com/Ulef1005/brick-work/blob/main/CONTRIBUTING.md): set-up, tests, and how a change lands.
- [Releasing](https://github.com/Ulef1005/brick-work/blob/main/RELEASING.md): how a release is cut.
- [Security](https://github.com/Ulef1005/brick-work/blob/main/SECURITY.md): how to report a vulnerability.
- [Changelog](https://github.com/Ulef1005/brick-work/blob/main/CHANGELOG.md): what changed in each release.
- [Licence](https://github.com/Ulef1005/brick-work/blob/main/LICENSE): the MIT licence.

## Development checks

Run the gate before you push:

```sh
APP_VENV=.venv bash scripts/check.sh
```

On your machine the gate runs every check except the test suite. It runs the naming gate, the private patterns check, the design and contract checks, the docs checks, and the secret scan. The private patterns check takes its patterns file as the commit hook does: `BW_PRIVATE_PATTERNS_FILE`, else the maintainer's shared file; without either it applies the generic patterns only and says so. The secret scan needs [gitleaks](https://github.com/gitleaks/gitleaks#installing): the gate fails without it. The pull request's `check` on GitHub runs the tests: the full Python suite with the standalone smoke test (sockets blocked), the Chrome tests and the JavaScript runtime harnesses ([ADR 0043](https://github.com/Ulef1005/brick-work/blob/main/docs/adr/0043-tests-on-github-land-tier-on-the-mac.md)). To run the tests locally as well, set `BW_LOCAL_TESTS=1`, or run `.venv/bin/python -m pytest tests -q`. The upgrade from a 0.5.0-shaped collection through every schema step is tested in `tests/test_upgrade_path.py`, which the pull request's check runs.

Decisions that bind future work are recorded as ADRs in [`docs/adr/`](https://github.com/Ulef1005/brick-work/tree/main/docs/adr) in the repository.

## Schema 4.18

Schema 4.18 adds one nullable whole-number column, `copy.kept_copies` (#2052, a slice of #299). A value must be at least 2, and every copy older than 4.18 stays empty. A set is a duplicate when it has two or more live copies. Choosing to keep them all writes the number of live copies at that moment into every one of them, in one receipt with Undo. The choice holds only while every live copy carries the mark and the mark equals the current number. So it ends by itself after adding a copy, removing one, or removing one and adding another. There is no separate table: the mark moves with its copy when two sets are merged, and undoing the merge restores both choices. The own export writes the field on a copy only when it is set. The import takes a whole number of at least 2, and a file without the field reads as not kept. Undo receipts written before the step read the column as empty. The core module is `brickwork/core/duplicates.py`. The API v2 and the MCP tools can list duplicate sets and keep them (#2053). There is no screen for it yet. The upgrade is additive and runs in place at the first read/write start. An older version refuses the upgraded file, so the way back is the backup taken before.

## Schema 4.17

Schema 4.17 adds the table `saved_view` (#2016): saved searches and filters for the collection lists. Each row holds a trimmed `name` (1 to 60 characters), `query`, `filters` (a JSON object storing storage, place, lot, flag and tag by id), `sort`, `direction` (`asc` or `desc`), `created_at`, `updated_at` and `archived_at`. No count is stored. Live names are unique without regard to case, including non-ASCII letters. The core compares `casefold()` inside the write transaction, and a unique partial index on the exact `name` of live rows (`WHERE archived_at IS NULL`) is the backstop. The core and the API write the table; the screens and the command-line tool come in later steps of #2016. The upgrade is additive and runs in place at the first read/write start. An older version refuses the upgraded file, so the way back is the backup taken before. The reasons are in [ADR 0063](https://github.com/Ulef1005/brick-work/blob/main/docs/adr/0063-saved-views-keep-filters-by-id.md).

## Schema 4.16

Schema 4.16 adds the table `instruction_folder_file` (#1458): the PDFs found in the mounted instruction folder, by their relative `path` in it. `size` and `mtime_ns` hold what the last scan saw, and `file_id` names the `instruction_file` row of a linked PDF. `ignored_at` marks a file set aside by the user, and `missing_at` marks one not found by the last complete scan. A linked `instruction_file` row keeps a random key under `data/instructions/folder/`; no PDF is stored under that key, and the real file is found only through `instruction_folder_file`. The upgrade is additive and runs in place at the first read/write start. An older version refuses the upgraded file, so the way back is the backup taken before. The reasons are in [ADR 0061](https://github.com/Ulef1005/brick-work/blob/main/docs/adr/0061-instruction-pdfs-read-from-a-mounted-folder.md).

## Schema 4.15

Schema 4.15 adds custom sets (#13): sets that no catalogue knows. `custom_item` holds the number, designer, link, and licence the user gave a local set. The table `custom_item_version` holds the versions of its parts list. The table `custom_item_line` holds each line as it was read, with the part and colour the app found for it. The column `copy.custom_version_id` names the version a copy was built from. Every older copy has an empty value there. Triggers keep a version and its lines as they were read, and refuse a merge, another kind or a provider number for a custom set. Nothing writes these tables yet. The upgrade is additive and runs in place at the first read/write start. An older version refuses the upgraded file, so the way back is the backup taken before. The reasons are in [ADR 0056](https://github.com/Ulef1005/brick-work/blob/main/docs/adr/0056-custom-sets-are-local-items-with-versions.md).

## Schema 4.14

Schema 4.14 adds four columns to `set_model`, for 3D models from the user's own files (#1554). `origin` is `omr` for a model from the repository and `own` for one from an own file; every row older than 4.14 reads `omr`. `link`, `file_name` and `removed_at` are for own models only. The database refuses rows that mix the two. Nothing creates own rows yet, and every read leaves them out unless it asks for them. The upgrade is additive and runs in place at the first read/write start. An older version refuses the upgraded file, so the way back is the backup taken before. The reasons are in [ADR 0054](https://github.com/Ulef1005/brick-work/blob/main/docs/adr/0054-own-models-in-the-set-model-table.md).

## Schema 4.13

Schema 4.13 adds the build state of a copy and the table for lent parts (#1819). `copy.build_state` holds `built`, `in_progress`, `disassembled` or `parted_out`. Every copy older than 4.13 stays empty, so its state is not set. Sealed is not stored there; it comes from `copy.completeness`. `copy_lending` holds one row per part taken from a parted-out copy, and four triggers keep a lending and its copy in step. Nothing writes that table yet. The upgrade is additive and runs in place at the first read/write start. An older version refuses the upgraded file, so the way back is the backup taken before. The reasons are in [ADR 0053](https://github.com/Ulef1005/brick-work/blob/main/docs/adr/0053-build-state-and-lending.md).

## Schema 4.9

Schema 4.9 adds two nullable columns (#690): `copy.rating` (your stars, 1 to 5) and `wish.priority` (1 to 999, 1 highest). Every row older than 4.9 stays empty. The same step adds Brick Owl to the `source` table, so its calls count against a daily budget (#522).

## Schema 4.8

Schema 4.8 records where a row came from (#551). The lookup table `origin` names every way a copy, stock row or wish can arrive: by hand, a site, a file, an import or a channel such as the API. `copy`, `stock` and `wish` gain `added_via`, which a trigger keeps from ever changing. A row older than 4.8 has it empty ("Before this release"). The table `synced_from` keeps one row per site and list a row was matched to at a sync, with the list's name as last read (#531). Both upgrades are additive and run in place at the first read/write start.

## Schema 4.7

Schema 4.7 adds one nullable column, `copy.checked_by` (#489). Empty means Brick Work or nobody, and `rebrickable` means a Rebrickable pull set the copy's checked state. A check or a mark by hand clears it. The upgrade is additive and runs in place at the first read/write start of the 1.2 image; existing copies stay empty. It is one way: a 1.1.x image refuses the upgraded file, so the way back is the backup taken before.

## Instruction previews

Schema 4.6 adds nullable thumbnail path and state columns to `instruction_file` through an additive upgrade.
The file row owns the derived preview, so the existing file merge transfers it without another item keyed table.

Attachment queues an `instruction_thumbnail` job. The embedded drainer and worker run it through the existing pipeline ownership and recovery rules.
Each job invokes a child process with argument values, a 10 second deadline, and a 20 MB input limit.
Only the child opens the PDF. Exceptions, native crashes and deadlines mark the preview failed while preserving the original PDF.
Worker startup queues absent previews, including derived files excluded from Borg using `data/instructions/*.thumb.png`.

Preview columns are derived state. Receipt and merge comparisons preserve their current values so rendering never invalidates Undo.

Pending tiles poll the page for one minute. Updates replace preview tiles. The selected tab stays active. Rename forms stay open.
