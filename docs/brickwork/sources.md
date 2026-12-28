---
audience: developer
verified: 0.9
---

# Brick Work source layer (4.0)

The source clients write the 4.0 collection file (`brickwork.db`). A source is one provider's client: `BrickLink`, `Rebrickable`,
`Brickset`, `Brick Owl` (`core/sources/brickowl.py`, used by the collection sync, [sync](sync.md)) (and `Brickognize` for photos, with the Identify screen). The pipeline's `pictures`, `metadata` and `market_price` steps call
them through handlers ([pipeline](pipeline.md)); the part lists are `store4.jobs`' (`bricklink_subsets`, `rebrickable_set`). The
design is in the [4.0 design](../data-model-4.0/data-model-design.md) (§ 3.2, § 3.8, § 5.2, § 6.8).

## Credentials and limits

Keys come from the environment first (all of a source's variables), then from the encrypted `source_key` table (Fernet, secret
`BW_SECRET_KEY`; `core.keys`, installed at start as the provider `store4.keys` reads):

- BrickLink: `BW_BRICKLINK_CONSUMER_KEY`, `BW_BRICKLINK_CONSUMER_SECRET`, `BW_BRICKLINK_TOKEN_VALUE`, `BW_BRICKLINK_TOKEN_SECRET`
- Rebrickable: `BW_REBRICKABLE_API_KEY`; Brickset: `BW_BRICKSET_API_KEY`; Brick Owl: `BW_BRICKOWL_API_KEY`

Daily budgets: BrickLink `BW_BRICKLINK_DAILY_BUDGET` (default 4,400, a margin under the account's 5,000). Rebrickable
`BW_REBRICKABLE_DAILY_BUDGET` (1,000, Brick Work's own cap: Rebrickable has no daily limit, only about one request a second). Brickset `BW_BRICKSET_DAILY_BUDGET` (100, Brickset's limit per key, higher on request). Every Brickset call is charged, `checkKey`, `getKeyUsageStats` and `login` included, as Brickset counts them all. Brick Owl `BW_BRICKOWL_DAILY_BUDGET` is 2,000 (its daily read quota per resource; reads only, lot writes are not charged). It can only be lowered. BrickLink and
Rebrickable calls are at least one second apart, Brick Owl calls 0.2 seconds. The counters are the rows of `source_budget` (source, UTC day, `used`, `blocked_until`,
`last_attempt_at`), shared with `store4.jobs`, which counts its own calls on the same rows. The Rebrickable catalogue pictures are plain
downloads and count against nothing. The Brickset `metadata` step batches. One `getSets` call (counted once) asks for up to 500 sets: the job in hand and the other queued or waiting jobs whose next step is Brickset `metadata`. It ends each of those jobs' step with its own result.

No key is written to a template, a log or an error text: replies are stored redacted, transport failures have fixed texts.
Redirects are refused.

## One call

`Source.request` (core/sources/base.py) runs these steps:

1. Refuse a source that is turned off (`source.enabled`) or a missing key before anything is built or counted.
2. Count the call (`reserve`: the daily budget, a provider's pause, the spacing) or raise `WaitingForBudget(retry_at)`.
3. Make the HTTP request outside any write transaction. The count is committed before the request is sent, so a budget is never overspent.
   A process killed mid-request has spent that call, and the restarted step sends it again. So one call per such killed request is counted
   twice, on the provider's side too. Restart between jobs, or once the day's budget is used up, to lose none.
4. Keep the reply in `source_record` under the pipeline job (unique over source, kind, key, and digest, so the same reply twice is one
   record). A BrickLink price reply is stored without `data.price_detail`, the list of single sales, which nothing reads.
5. Normalise in one savepoint.

A new successful price reply also replaces the older successful ones of the same price query (kind and key). This starts once the old
replies are trimmed (`brickwork trim-prices`, `store4/price_trim.py`); until then they stay. All other replies are kept as they came, redacted
([ADR 0052](https://github.com/Ulef1005/brick-work/blob/main/docs/adr/0052-price-replies-are-trimmed.md)).

A savepoint that fails rolls its writes back and keeps the reply with
`status='failed'`. A provider's own rate pause (HTTP 429 or "throttled"; Brickset's "API limit exceeded") is written as
`blocked_until` and honoured by every client and job of the source. A 401 or 403 carrying the provider's own JSON error is `KeyRejected`;
an HTML or empty answer says nothing about the key.

## What each source writes

| Source / operation | Local data |
| --- | --- |
| BrickLink price guide | `price_observation` (decimal strings, words for the condition, slot `bricklink_new`/`bricklink_used`, the region and currency settings, `provider_key` like `P:3023/1` or `S:6081-1`) and `price_current`; an empty sold guide is stored and followed by the stock guide. An `inferred` BrickLink link the reply proves right becomes `matched` (`method='bricklink_api'`, `origin='api'`). |
| BrickLink orders | the full reply in `source_record`; the order ledger is the orders piece's |
| Brick Owl `bulk/batch` | a set's Brick Owl id from a send plan's lookup, kept as an `item_link` (`provider='brickowl'`, kind `S`, `method='id_lookup'`). A later send does not ask again. A single `catalog/id_lookup` stores nothing; collection and wishlist lots are the sync's ([sync](sync.md) § Brick Owl) |
| Brickset `getSets` | `item_property(source='brickset')` (setID, theme, subtheme, year, pieces, minifigs, name, category, availability, the first and last date at LEGO) and the retail `price_observation` (`guide='retail'`, slot `retail`, the `retail_country` setting (`DE/EUR`, `US/USD`, `UK/GBP`, `CA/CAD`)). A set Brickset does not know gets `item_provider_status(brickset, unmatched, no_match)`. |
| Brickset `getSets` with `query` (a barcode pasted in Add) | only the raw reply in `source_record`. The set is taken only when its EAN or UPC equals the code. A match is kept for good, no match or several is asked again after 28 days. A stored answer needs no key. A UPC with a leading 0 and without share one answer. At most 20 new lookups per review. That the `query` search also reads barcodes is not documented by Brickset. |
| Rebrickable part record | the BrickLink evidence in `external_ids`: exactly one id is a `matched/external_ids` link, none or several `item_provider_status(bricklink, unmatched, no_match)`; a `manual` link is never replaced and a confirmed one never downgraded. |
| Pictures | `picture` rows and files under `data/images/<source>/<kind>/<sha256>.<ext>`; see below. |

Brickset `valuation` observations (`new`/`used`) exist only in collections migrated from 3.3, which read them from Brickset's website. The v3 API's `getSets` has no value field (its only price is `LEGOCom.<region>.retailPrice`), so nothing in 4.x writes or refreshes them; they are kept as history and shown as legacy (#173).

BrickLink prices are for the item's resolved BrickLink key and colour (`items.bricklink_key`, design 3.2). An item without one is
unidentified: the step ends `done` with the code `unidentified` and nothing is called (design 3.8). Brickset is asked by a confirmed
`brickset` link, else the Rebrickable number of a Rebrickable-born set (`6081-1`), else the BrickLink number of a BrickLink-born set
(`6081` is read as `6081-1`). Up to 500 numbers go in one call.

## LDraw numbers

Rebrickable's download also holds two files that map its parts and colours to LDraw: `part_mappings` and `color_mappings` (the rows of system `LD`). Brick Work fetches them after the twelve required files. They are optional. A download or a manifest made without them is complete. A failure to fetch them never fails the download.

The catalogue builder stores them in `ldraw_part` and `ldraw_color`, apart from the BrickLink and Brickset links (see [ADR 0048](https://github.com/Ulef1005/brick-work/blob/main/docs/adr/0048-ldraw-mapping-own-tables.md)). It builds without them when they are missing, unreadable or changed in shape, and records why under `ldraw` in the build's counts.

`store4/ldraw.py` reads the tables. An id that Rebrickable maps is **matched**. A fixed list of rules **infers** what it does not map, and each answer names its rule:

- a name that a model file embeds as `<model> - <id>`
- a Rebrickable part number
- a variant letter
- a print, which gives the plain part (the print itself is not identified)
- an alternate or a mould, only with the inventory being matched

What no rule finds is **unmatched**, with a reason. The mapping shows on **Maintenance → Catalogue**, on **Mappings**, in `GET /catalogue/status` and through `GET /catalogue/ldraw` and the MCP tool `resolve_ldraw`.

A download made earlier the same day is complete without the two files, so Re-download returns early. The mapping then comes with the next day's download, or with `catalogue download --force`.

## Pictures

Three sources (`rebrickable_dump`, `bricklink`, `rebrickable_api`), in the order of `source_priority.pictures` per kind (design 6.8; the
defaults are in [the pipeline](pipeline.md)). `core.pictures` has the handler of each source, `picture_known(db, item_id, color_id)` (the
Add review's warning: a stored picture, a catalogue `picture_url`, a resolvable BrickLink number, or a Rebrickable key and number) and the
bulk refresh (`state`, `selection`, `queue`). A download is a plain GET of an https URL on a host of the source, no redirects, at most 20 MB,
verified as an image before anything is written. The file is written first, then the row (a `picture:stored` event). Thumbnails are
`core.thumbnails`, generated on first request and cached under `data/thumbs`. A PNG that is already small keeps its size and is only encoded
again, when that makes the file smaller. The stored picture never changes.

## Stored keys and the embedded worker

Keys can be entered in Manage > Catalogues & keys (`core.keys.save`, `archive`; each is an event with Undo, and an export copy loses
every key, `keys.strip`). `drainer.start` (the embedded worker) and `brickwork worker` register the source handlers and run the queue
until nothing is pending; `BW_EMBEDDED_WORKER=0` leaves draining to `brickwork worker`.
Jobs keep their progress and budget waits in SQLite. For a headless worker, set `BW_EMBEDDED_WORKER=0` and run `docker compose exec brickwork brickwork worker` periodically.

