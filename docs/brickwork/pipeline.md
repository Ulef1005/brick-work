---
audience: developer
verified: 1.2
---

# Brick Work import pipeline (4.0)

*The import pipeline sections, up to [How set models are made in 3D](#how-set-models-are-made-in-3d), were checked in full against the 1.2 code on 2026-11-24 (#677). Every step, setting, default, table row, error code, claim rule, route and figure in those sections was read in the code. The corrections of that pass are in the text.*

One **job** per confirmed Add row, six **steps**, run in the background beside the fetch jobs. Everything lives in the collection file's
`job`, `job_step` and `job_owner` tables, so a job survives a restart. The data model is in the
[4.0 design](../data-model-4.0/data-model-design.md) (§ 4.3, § 5.2, § 6.5); the Add screen is described in the
[user journey](../data-model-4.0/user-journey.md).

## What a job is

`job(source='import', kind='item', item_id, state, via, actor, attempts, retry_at, error, error_code)` with one `job_step(job_id, name,
position, sources, source_index, source, state, error, error_code, retry_at, count, total)` per step. `job.state` and `job_step.state` are
`queued`, `running`, `waiting_for_budget`, `failed` or `done`. Add queues the job in the same transaction as the copies, stock, or wish
it confirms (`Pipeline.queue_steps`), so a row and its job commit or roll back together.

The two fetch kinds (`bricklink_subsets`, `rebrickable_set`) live in the same table and are run by `store4.jobs`. Each runner ignores the
other's kinds. `core.drainer` runs both, fetch jobs first. It then runs the instruction downloads and thumbnails and the sync runs (`sync_run`, [Sync](sync.md)), and reconciles the catalogue. When no job can run now, it also prepares one 3D shape of a common part in the background (`core.part_prepare`). It stops when none of those kinds has anything queued, running, waiting, or due for a retry and nothing is left to prepare.

## The six steps

Names and order come from the setting `import_order:<kind>` (kind words: `set`, `part`, `minifigure`, `instructions`, `box`, `gear`,
`book`, `catalog`), default `identity`, `inventory`, `matching`, `pictures`, `metadata`, `market_price`. `sources` is
the step's list for the item's kind: `['catalogue']` for the first three, otherwise the setting `source_priority` (step → kind or `*` →
source ids) with the defaults for metadata `brickset` (sets),
market_price `bricklink`. Changing the settings affects new jobs only. Pictures: parts `rebrickable_dump`, `bricklink`, `rebrickable_api` and everything else `bricklink`, `rebrickable_dump` (design 6.8).

| Step | What it does now | Ends `done` with |
| --- | --- | --- |
| `identity` | checks that the item has a number from some provider | `unidentified` when it has none |
| `inventory` | checks that a set or figure has a part list (catalogue or fetched) | `unidentified` (no number), `not_found` (identified, no list) |
| `matching` | checks for a confirmed BrickLink number; when none and the item has a provider number, records `item_provider_status(bricklink, unmatched, no_match)` | `unidentified` when there is no BrickLink number |
| `pictures` | one handler per source, in the order of `source_priority.pictures` (parts: `rebrickable_dump`, `bricklink`, `rebrickable_api`; everything else: `bricklink`, `rebrickable_dump`): serves the colours the item still has no picture for, the next source gets the rest | `unidentified` when the item has no number; fails with the most telling error when no source could serve a colour |
| `metadata` | Brickset: `item_property` and the retail price of the retail country, for a set | `unidentified` (no number), `not_found` (Brickset does not know the set; `item_provider_status` records it); no key: `done` with `source_not_configured` (see Handlers) |
| `market_price` | BrickLink's price guide through `items.bricklink_key`, new and used, for each colour a part is held in; `price_observation` with its `provider_key`, `price_current`, `price_watch` | `unidentified` when there is no BrickLink number (nothing is called), and also when some colours have no BrickLink colour number, after the other colours are priced; no key: `done` with `source_not_configured` (see Handlers) |

Without a registered handler (a process that runs no worker) these three steps end `done`. Each gets the `error` text `skipped: no source handler is registered for this step`, with count 0, total 0, and no source. A step whose kind has no source at all in the setting (`metadata` for a part) also ends `done`. Its `error` text is `skipped: no source is set for this step and kind`, with count 0, total 0, and no source. The embedded drainer and `brickwork worker` register the handlers at start (`core.source_ops.register_handlers`).

A step that finds nothing to work with ends `done` with the finding, never `failed`: the job finishes. A **user-asked** BrickLink
fetch that finds no number for the set stays `failed` (`store4.jobs`, error code `unidentified`). Only a step a handler failed is
`failed`; `Pipeline.queue_retry(job, step=None)` puts failed steps back to `queued` and leaves done (and skipped) steps alone.

The copies an Add confirms are materialised in the Add transaction from the catalogue's list (or BrickLink's, as decision F describes), so no
step builds part lines. BrickLink's list for a copy is a separate `bricklink_subsets` job. When that job settles, `store4.pending` settles the
copy that is waiting for it. The outcome is `switched` when nothing on the copy is checked or marked. It is `offered` when the copy has marks, and the copy stays pending. It is `released` when the job failed for good, and the copy stays on its Rebrickable list.

## Handlers

`pipeline.register(step, source, handler)` runs `handler(db, job, step)` when a step tries `source`. It returns normally (step done),
or raises `StepDone(code, message)` (done with a finding such as `unidentified`). It can also raise `StepWait(retry_at, why)` (the step and job
`waiting_for_budget`, retried when due), `StepNeedsKey(message)`, or `StepFailed(code, message)` (the next source is tried; the step fails after the last). `StepNeedsKey` means the source has no key. The step ends `done` with `source_not_configured` and the message. Storing the key puts it back in the queue through `requeue_for_key`, which `core.drainer.requeue_configured_keys` also calls at a start.

## Claims and restarts

A run claims the job in `job_owner` (pid, time and the owner's identity) inside a write transaction. The identity is the kernel boot id
(`/proc/sys/kernel/random/boot_id`) and the owner's process start time. The start time is in clock ticks since boot (`/proc/<pid>/stat`, field 22).
They are recorded as `boot_id` and `start_ticks` (schema 4.2, #167). A job whose owner is another live process is left alone. A claim by a
dead pid, or by this pid when this process does not hold it, is taken over.

The owner is alive only when the pid exists **and** the stored boot id equals the current one **and** the stored start ticks equal the
pid's current ones, compared exactly (`store4.jobs.pid_alive`). After a container restart the old owner's pid can name a different
live process, which fails the comparison: its job runs again. A claim with no identity (made before 4.2, so before the restart that
ran the upgrade) is dead wherever `/proc` answers. Where `/proc` cannot answer (macOS) the pid alone decides. No wall clock is
involved. The fetch and reconcile jobs claim the same way, and the API's `interrupted` and the Jobs page read it. A catalogue job
(`catalogue-job.json`) records the same `boot_id` and `start_ticks` beside its pid and is read as interrupted by the same test. For
a pipeline job, an interrupt leaves the job `queued` and unclaimed; a fetch job keeps `running` with its claim dropped. A process killed outright leaves any job
`running`, and the next start takes it over and runs the steps that are not done again. The embedded drainer starts at app start-up when a job is active, and `BW_EMBEDDED_WORKER=0` leaves draining to
`brickwork worker`.

## Progress

`GET /manage/add/jobs/<id>` returns the steps as events for the progress widget (`import-progress.js`): `started`, `progress`, `waiting`,
`failed` or `done` per step and a final event for the job. Nothing else leaves the server: no payloads, no keys. The Add page polls it; the
Retry button posts to `/manage/add/jobs/<id>/retry` with the page's CSRF token. For a Fetch from Rebrickable job the last event says what became of the Add row: `Fetched · 2 copies added`, `Fetched · added to the wishlist` or `Fetch failed · nothing was added`. Undo does not reverse a job: stored pictures, prices, and
spent budget stay.

## Fetch from Rebrickable: the copies

An Add row that chose **Fetch from Rebrickable** queues a `rebrickable_set` job (store4's runner) and keeps what the row asked for (`ask`: quantity, condition, completeness, note, destination) in its `add:receipt` event. When the job is `done`, the drainer's next step (`add.settle_fetches`) makes the copies from the fetched list with the same preselection as any Add (or the wish). It also queues the set's own pipeline job and writes one `add:fetched` event, which Undo of the batch reverses like the receipt's rows. Rows that cannot be made are recorded once as `add:fetch_failed` and not tried again. A failed job creates nothing; Retry queues it again and a later pass settles it.

## Instruction preview jobs

`instruction_thumbnail` jobs render page one after attachment. Jobs retries and the API drain use the same bounded renderer as the worker.
Preview status is browser presentation data; instruction file API bodies retain their existing fields.

An `instruction_scan` job reads the names, sizes and times of the PDFs in the mounted folder and links those that name exactly one owned or wished set. It never starts by itself. When the folder is empty although files were known, the job fails and changes nothing.

## How set models are made in 3D

The `omr` and `convert` steps are not among the six: each is a job of its own. See [The pipeline for 3D models](3d-pipeline.md).
