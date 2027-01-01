-- Brick Work schema 4.0, revision 2: DDL for both files (design, not shipped code).
-- See v2/data-model-design.md. Requirements: SQLite >= 3.37 (STRICT), >= 3.31 (generated
-- columns), FTS5. Tested on SQLite 3.54.1 (python3 sqlite3); the test log is in the design's § 12.
--
-- Conventions: singular table names; stored words, not codes; timestamps ISO-8601 UTC text;
-- money is decimal text with a currency; user-owned rows are archived, never deleted;
-- catalogue rows are retired, never deleted; copy and figure lines are retired, never deleted.
--
-- Ids (design § 3.1): running numbers. Catalogue items and colours are numbered from 1 by the
-- catalogue builder, seeded by born key so a re-download keeps every id. Items and colours born
-- in the collection file ("local": BrickLink-born, fetched through the Rebrickable API,
-- unidentified) are numbered from LOCAL_BASE = 1000000000, so the two sources never collide.
-- Collection rows that people own (copy, stock, wish, ...) keep uuid text ids.
--
-- The two halves below are loaded into two separate databases. Nothing in one half has an
-- SQLite foreign key into the other; cross-file references are item ids, colour ids and the
-- natural key (item_id, version) of a catalogue inventory. `brickwork check` verifies them.

-- =====================================================================
-- FILE 1: catalogue.db
-- Reference data, rebuildable from the Rebrickable dump, the shipped mappings, an optional
-- local mapping under data/mappings/ and the optional BrickLink item lists. Written only by
-- the catalogue builder, which builds a new file beside the old one and swaps it in.
-- PRAGMA journal_mode=DELETE (one self-contained file for Borg, read-only attach needs no -shm);
-- PRAGMA foreign_keys=ON. The app opens it read-only.
-- =====================================================================

CREATE TABLE meta(key TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL) STRICT;
-- keys: schema_version='catalogue-4.0'; catalogue_id (uuid of the id space: kept by every
-- seeded build, minted new only by an unseeded first build); item_high_water and
-- color_high_water (the highest running number ever minted here: never reused); created_at.

CREATE TABLE build(                                   -- one row per build step; carried into every rebuilt file
 id INTEGER PRIMARY KEY,
 kind TEXT NOT NULL CHECK(kind IN ('rebrickable_dump','mapping','bricklink_list','bricklink_colors')),
 seeded_from TEXT CHECK(seeded_from IS NULL OR seeded_from IN ('catalogue','collection','none')),
 started_at TEXT NOT NULL, finished_at TEXT,
 app_version TEXT NOT NULL, mapping_version TEXT,
 files_json TEXT NOT NULL,                            -- [{name, bytes, sha256, rows}] of every input (decision 9)
 counts_json TEXT NOT NULL,
 job_id INTEGER,                                      -- the collection job that ran it (cross-file, no FK)
 note TEXT) STRICT;

-- Themes and part categories keep Rebrickable's own ids: nothing outside this file references
-- them (the collection projects their names), so they need no Brick Work id.
CREATE TABLE theme(
 id INTEGER PRIMARY KEY,                              -- themes.csv id
 name TEXT NOT NULL, parent_id INTEGER REFERENCES theme(id),
 item_kind TEXT CHECK(item_kind IS NULL OR item_kind IN ('set','instructions','gear','book','catalog')),
                                                      -- Q10: from mappings/theme_kinds.csv; applied to zero-part sets only
 build_id INTEGER NOT NULL REFERENCES build(id), retired_at TEXT) STRICT;

CREATE TABLE part_category(
 id INTEGER PRIMARY KEY,                              -- part_categories.csv id
 name TEXT NOT NULL,
 build_id INTEGER NOT NULL REFERENCES build(id), retired_at TEXT) STRICT;

CREATE TABLE color(
 id INTEGER PRIMARY KEY CHECK(id>0 AND id<1000000000),
 name TEXT NOT NULL, rgb TEXT CHECK(rgb IS NULL OR length(rgb)=6), is_trans INTEGER NOT NULL CHECK(is_trans IN (0,1)),
 born_provider TEXT NOT NULL CHECK(born_provider='rebrickable'), born_key TEXT NOT NULL,
 build_id INTEGER NOT NULL REFERENCES build(id), retired_at TEXT,
 -- Two fixed ids, known before any catalogue exists: 1 = "no colour" (Rebrickable 9999),
 -- 2 = "unknown" (Rebrickable -1).
 CHECK((born_key='9999') = (id=1)), CHECK((born_key='-1') = (id=2))) STRICT;
CREATE UNIQUE INDEX color_born ON color(born_provider, born_key);

CREATE TABLE item(
 id INTEGER PRIMARY KEY CHECK(id>0),
 kind TEXT NOT NULL CHECK(kind IN ('set','part','minifigure','instructions','box','gear','book','catalog')),
 kind_source TEXT NOT NULL CHECK(kind_source IN ('namespace','theme','bricklink')),
                                                      -- Q10: 'namespace' = the Rebrickable table says it (sets with parts,
                                                      -- parts, figures); 'theme' = a zero-part set classified by its theme
                                                      -- (a guess); 'bricklink' = a BrickLink type corrected it.
                                                      -- The kind is not part of the id: a correction is an UPDATE.
 name TEXT NOT NULL, name_key TEXT NOT NULL, size_key TEXT,
 year INTEGER, num_parts INTEGER,
 theme_id INTEGER REFERENCES theme(id), category_id INTEGER REFERENCES part_category(id),
 material TEXT, img_url TEXT,
 born_provider TEXT NOT NULL CHECK(born_provider='rebrickable'),
 born_namespace TEXT NOT NULL CHECK(born_namespace IN ('sets','parts','minifigs')),
 born_key TEXT NOT NULL,                              -- set_num / part_num / fig_num
 adopted INTEGER NOT NULL DEFAULT 0 CHECK(adopted IN (0,1)),
                                                      -- 1: the id was first minted in the collection file (a set fetched
                                                      -- through the Rebrickable API before the dump had it) and adopted here
 build_id INTEGER NOT NULL REFERENCES build(id),
 digest TEXT NOT NULL,                                -- sha256 of the provider row (decision 9)
 retired_at TEXT,
 CHECK(id<1000000000 OR adopted=1),
 CHECK(born_namespace='sets' OR kind_source='namespace'),      -- parts and figures never change kind
 CHECK(kind_source!='namespace' OR kind=CASE born_namespace WHEN 'sets' THEN 'set' WHEN 'parts' THEN 'part' ELSE 'minifigure' END)) STRICT;
CREATE UNIQUE INDEX item_born ON item(born_provider, born_namespace, born_key);
CREATE INDEX item_kind_name ON item(kind, name_key);
CREATE INDEX item_size ON item(kind, size_key);
CREATE INDEX item_theme ON item(theme_id);
CREATE INDEX item_category ON item(category_id);

-- A Rebrickable part list of one set or figure at one version. The id is internal to this file
-- and may change between builds: the collection names an inventory by (item_id, version).
CREATE TABLE inventory(
 id INTEGER PRIMARY KEY,
 item_id INTEGER NOT NULL REFERENCES item(id),        -- the set or minifigure
 version INTEGER NOT NULL CHECK(version>0),            -- Rebrickable's version (gaps exist: 11 parents)
 ordinal INTEGER NOT NULL CHECK(ordinal>0),            -- "version n of m"
 is_latest INTEGER NOT NULL CHECK(is_latest IN (0,1)),
 rb_inventory_id INTEGER,                             -- inventories.csv id, kept as evidence only
 build_id INTEGER NOT NULL REFERENCES build(id),
 digest TEXT NOT NULL,                                -- sha256 over the sorted lines in Brick Work ids
 bl_digest TEXT,                                      -- the same lines projected to BrickLink keys (migration, Q12)
 part_lines INTEGER NOT NULL, figure_lines INTEGER NOT NULL, set_lines INTEGER NOT NULL,
 retired_at TEXT,
 UNIQUE(item_id, version)) STRICT;
CREATE UNIQUE INDEX inventory_one_latest ON inventory(item_id) WHERE is_latest=1;

-- Line tables have no surrogate id (Rebrickable's dump has none, so one could never be stable):
-- the line key is the primary key, and WITHOUT ROWID stores the table as that index.
CREATE TABLE inventory_part(
 inventory_id INTEGER NOT NULL REFERENCES inventory(id),
 item_id INTEGER NOT NULL REFERENCES item(id),
 color_id INTEGER NOT NULL REFERENCES color(id),
 is_spare INTEGER NOT NULL CHECK(is_spare IN (0,1)),
 quantity INTEGER NOT NULL CHECK(quantity>0),
 PRIMARY KEY(inventory_id, item_id, color_id, is_spare)) STRICT, WITHOUT ROWID;
CREATE INDEX inventory_part_item ON inventory_part(item_id, color_id);   -- where-used, Matcher, Part Picker

CREATE TABLE inventory_figure(
 inventory_id INTEGER NOT NULL REFERENCES inventory(id),
 item_id INTEGER NOT NULL REFERENCES item(id),
 quantity INTEGER NOT NULL CHECK(quantity>0),
 PRIMARY KEY(inventory_id, item_id)) STRICT, WITHOUT ROWID;
CREATE INDEX inventory_figure_item ON inventory_figure(item_id);

CREATE TABLE inventory_set(                            -- bundles and series (#30); stored, unused by 4.0 screens
 inventory_id INTEGER NOT NULL REFERENCES inventory(id),
 item_id INTEGER NOT NULL REFERENCES item(id),
 quantity INTEGER NOT NULL CHECK(quantity>0),
 PRIMARY KEY(inventory_id, item_id)) STRICT, WITHOUT ROWID;
CREATE INDEX inventory_set_item ON inventory_set(item_id);

CREATE TABLE element(
 element_id TEXT PRIMARY KEY NOT NULL,
 item_id INTEGER NOT NULL REFERENCES item(id), color_id INTEGER NOT NULL REFERENCES color(id),
 design_id TEXT) STRICT, WITHOUT ROWID;
CREATE INDEX element_part ON element(item_id, color_id);

CREATE TABLE part_relationship(
 rel_type TEXT NOT NULL CHECK(rel_type IN ('A','B','M','P','R','T')),
 child_item_id INTEGER NOT NULL REFERENCES item(id),
 parent_item_id INTEGER NOT NULL REFERENCES item(id),
 PRIMARY KEY(rel_type, child_item_id, parent_item_id)) STRICT, WITHOUT ROWID;
CREATE INDEX part_relationship_parent ON part_relationship(parent_item_id);
CREATE INDEX part_relationship_child ON part_relationship(child_item_id);

CREATE TABLE picture_url(
 item_id INTEGER NOT NULL REFERENCES item(id), color_id INTEGER NOT NULL REFERENCES color(id),
 url TEXT NOT NULL,
 PRIMARY KEY(item_id, color_id)) STRICT, WITHOUT ROWID;

-- Links that the mappings and the BrickLink list establish. Only links with a provider key live
-- here; "no match known" is the absence of a row (the collection records it per item).
CREATE TABLE item_link(
 id INTEGER PRIMARY KEY,
 item_id INTEGER NOT NULL REFERENCES item(id),
 color_id INTEGER REFERENCES color(id),               -- NULL: every colour; set: this colour only (decision E, leg rule)
 color_key INTEGER GENERATED ALWAYS AS (coalesce(color_id,0)) VIRTUAL,
 provider TEXT NOT NULL CHECK(provider IN ('bricklink','brickset')),
 provider_kind TEXT NOT NULL,                         -- BrickLink S/P/M/G/B/C/I/O, raw
 provider_key TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('matched','inferred','to_check')),
 method TEXT NOT NULL CHECK(method IN ('external_ids','element','set_number','set_exception','leg_rule',
                                        'composition','composition_leg_rule','bricklink_list','same_number')),
 origin TEXT NOT NULL CHECK(origin IN ('shipped','local','rule','bricklink_list')),
                                                      -- shipped: repo CSV; local: data/mappings/ (e.g. the BrickStore test)
 preferred INTEGER NOT NULL DEFAULT 0 CHECK(preferred IN (0,1)),
 evidence_digest TEXT NOT NULL,
 build_id INTEGER NOT NULL REFERENCES build(id)) STRICT;
CREATE UNIQUE INDEX item_link_key ON item_link(provider, provider_kind, provider_key, item_id, color_key);
CREATE UNIQUE INDEX item_link_preferred ON item_link(item_id, provider, color_key) WHERE preferred=1;
CREATE INDEX item_link_item ON item_link(item_id);

CREATE TABLE color_link(
 id INTEGER PRIMARY KEY,
 color_id INTEGER NOT NULL REFERENCES color(id),
 provider TEXT NOT NULL CHECK(provider IN ('bricklink','lego')),
 provider_key TEXT NOT NULL, provider_name TEXT,      -- BrickLink colour name, from Rebrickable's colour external_ids
 status TEXT NOT NULL CHECK(status IN ('matched','inferred','to_check')),
 method TEXT NOT NULL, origin TEXT NOT NULL CHECK(origin IN ('shipped','bricklink_list','bricklink_api')),
 inverse_preferred INTEGER NOT NULL DEFAULT 0 CHECK(inverse_preferred IN (0,1)),
                                                      -- BrickLink 72 and 77 each come from two Rebrickable colours: this
                                                      -- marks the one a BrickLink colour id resolves to (the migration mint)
 build_id INTEGER NOT NULL REFERENCES build(id)) STRICT;
CREATE UNIQUE INDEX color_link_key ON color_link(provider, provider_key, color_id);
CREATE UNIQUE INDEX color_link_inverse ON color_link(provider, provider_key) WHERE inverse_preferred=1;
CREATE INDEX color_link_color ON color_link(color_id);

-- LDraw ids of parts and colours (#1098), from Rebrickable's optional part_mappings and color_mappings files. Kept apart from
-- item_link and color_link: every reader of those two reads a row as a BrickLink or Brickset key. One module resolves them
-- (brickwork/store4/ldraw.py); an older catalogue file has no such tables and answers "not available".
CREATE TABLE ldraw_part(                              -- one row per part_mappings row with ext_system='LD'
 ldraw_id TEXT NOT NULL CHECK(ldraw_id=lower(ldraw_id)),   -- the file name without .dat
 item_id INTEGER NOT NULL REFERENCES item(id),
 is_import INTEGER NOT NULL CHECK(is_import IN (0,1)),     -- Rebrickable's is_import_id: this row is the one an LDraw id reads as
 is_export INTEGER NOT NULL CHECK(is_export IN (0,1)),
 build_id INTEGER NOT NULL REFERENCES build(id),
 PRIMARY KEY(ldraw_id, item_id)) STRICT, WITHOUT ROWID;
CREATE INDEX ldraw_part_item ON ldraw_part(item_id);

CREATE TABLE ldraw_color(                             -- one row per color_mappings row with ext_system='LD'
 ldraw_code INTEGER NOT NULL,
 color_id INTEGER NOT NULL REFERENCES color(id),
 ldraw_name TEXT,                                     -- ext_descr as Rebrickable gives it (a JSON list)
 is_import INTEGER NOT NULL CHECK(is_import IN (0,1)), is_export INTEGER NOT NULL CHECK(is_export IN (0,1)),
 status TEXT NOT NULL CHECK(status IN ('matched','inferred')),
                                                      -- inferred: several import rows, Rebrickable did not choose one
 inverse_preferred INTEGER NOT NULL DEFAULT 0 CHECK(inverse_preferred IN (0,1)),
                                                      -- the colour an LDraw code reads as; one per code
 build_id INTEGER NOT NULL REFERENCES build(id),
 PRIMARY KEY(ldraw_code, color_id)) STRICT, WITHOUT ROWID;
CREATE UNIQUE INDEX ldraw_color_inverse ON ldraw_color(ldraw_code) WHERE inverse_preferred=1;
CREATE INDEX ldraw_color_color ON ldraw_color(color_id);

-- The optional BrickLink item lists (decision 3), provider-native, reached through item_link or
-- by number in Add. Loading them never creates an item: an item is created (locally) only when
-- the collection references a BrickLink-only number.
CREATE TABLE bricklink_item(
 item_type TEXT NOT NULL CHECK(item_type IN ('S','P','M','G','B','C','I','O')),
 item_no TEXT NOT NULL, name TEXT NOT NULL, name_key TEXT NOT NULL,
 category TEXT, year INTEGER, weight TEXT, dim_x TEXT, dim_y TEXT, dim_z TEXT, alt_item_ids TEXT, size_key TEXT,
 build_id INTEGER NOT NULL REFERENCES build(id),
 PRIMARY KEY(item_type, item_no)) STRICT, WITHOUT ROWID;
CREATE INDEX bricklink_item_name ON bricklink_item(item_type, name_key);

CREATE TABLE bricklink_color(
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, rgb TEXT, type TEXT,
 build_id INTEGER NOT NULL REFERENCES build(id)) STRICT;

CREATE TABLE set_fact(                                -- facts worked out at the build (ADR 0070): an older file has no such table
 item_id INTEGER NOT NULL REFERENCES item(id),
 fact TEXT NOT NULL CHECK(fact IN ('only_part','only_color','only_figure','new_part','largest_in_theme')),
 count INTEGER NOT NULL CHECK(count>0),               -- how many figures, colours or parts; for the largest set its piece count
 example_item_id INTEGER REFERENCES item(id),
 example_color_id INTEGER REFERENCES color(id),
 PRIMARY KEY(item_id, fact)) STRICT, WITHOUT ROWID;

CREATE VIRTUAL TABLE item_fts USING fts5(item_id UNINDEXED, kind UNINDEXED, name, keys, tokenize="unicode61");
-- keys = born_key plus every linked provider key. Manual links live in the collection file;
-- Add searches the collection's item_link by number as well (design § 6.3).

-- No indexes on build_id, inventory_part.color_id, element.color_id, picture_url.color_id:
-- their parents are never deleted, so the "every FK has an index" rule protects nothing here.

-- =====================================================================
-- FILE 2: brickwork.db
-- The collection, the user's identity decisions, acquired data (API-fetched and BrickLink part
-- lists, local items) and the operational state. PRAGMA journal_mode=WAL; foreign_keys=ON.
-- =====================================================================

CREATE TABLE meta(key TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL) STRICT;
-- keys: schema_version='4.18' (4.0 before #131, 4.1 before #167/#155, 4.2 before #31, 4.3 before #25, 4.5 before the instruction thumbnails, 4.6 before copy.checked_by (#489), 4.7 before added_via and synced_from (#551), 4.8 before copy.rating and wish.priority (#690), 4.9 before set_model (#1099), 4.10 before the stand-ins table (#1508), 4.11 before copy_part_substitute.source_stock_id (#1649), 4.12 before copy.build_state and copy_lending (#1819), 4.13 before set_model.origin, link, file_name and removed_at (#1554), 4.14 before the custom sets (#13), 4.15 before the instruction folder (#1458), 4.16 before saved views (#2016), 4.17 before copy.kept_copies (#2052); connect() upgrades an older file in place); install_id; catalogue_id (bound at the first build; connect()
-- refuses a catalogue whose catalogue_id differs); catalogue_item_high_water and
-- catalogue_color_high_water (copied at every activation: a rebuild from scratch mints above
-- them); migrated_from (3.3 file name, sha256, migration report digest) after the migration.

CREATE TABLE catalogue_build(                         -- builds this collection has activated (id = catalogue build.id)
 id INTEGER PRIMARY KEY, kind TEXT NOT NULL, mapping_version TEXT,
 activated_at TEXT NOT NULL, reconciled_at TEXT, counts_json TEXT NOT NULL) STRICT;

-- ---------- Identity ----------

CREATE TABLE item(
 id INTEGER PRIMARY KEY CHECK(id>0),
 origin TEXT NOT NULL CHECK(origin IN ('catalogue','local')),
 kind TEXT NOT NULL CHECK(kind IN ('set','part','minifigure','instructions','box','gear','book','catalog')),
 kind_source TEXT NOT NULL CHECK(kind_source IN ('namespace','theme','bricklink','manual')),
 name TEXT NOT NULL, year INTEGER, num_parts INTEGER,
 theme_name TEXT, category_name TEXT, size_key TEXT,  -- projected for the grid and largest-first order (review 14)
 born_provider TEXT CHECK(born_provider IS NULL OR born_provider IN ('rebrickable','bricklink')),
 born_namespace TEXT,                                 -- 'sets'/'parts'/'minifigs' (Rebrickable) or the BrickLink type
 born_key TEXT,                                       -- NULL only for an unidentified item
 catalogue_build_id INTEGER REFERENCES catalogue_build(id),
 digest TEXT,                                         -- the catalogue row digest when last projected
 catalogue_retired_at TEXT,                           -- mirrored by reconcile
 merged_into INTEGER REFERENCES item(id),
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 CHECK(origin='catalogue' OR id>=1000000000),         -- local ids never collide with catalogue running numbers
 CHECK(origin='local' OR (born_provider='rebrickable' AND born_key IS NOT NULL)),
 CHECK((born_provider IS NULL) = (born_key IS NULL) AND (born_key IS NULL) = (born_namespace IS NULL)),
 CHECK(merged_into IS NULL OR merged_into!=id)) STRICT;
CREATE UNIQUE INDEX item_born ON item(born_provider, born_namespace, born_key);   -- NULLs (unidentified) are distinct
CREATE INDEX item_kind ON item(kind);
CREATE INDEX item_merged ON item(merged_into);
CREATE INDEX item_catalogue_build ON item(catalogue_build_id);

CREATE TABLE color(                                   -- every catalogue colour is projected; local colours are BrickLink-only
 id INTEGER PRIMARY KEY CHECK(id>0),
 origin TEXT NOT NULL CHECK(origin IN ('catalogue','local')),
 name TEXT NOT NULL, rgb TEXT, is_trans INTEGER NOT NULL CHECK(is_trans IN (0,1)),
 born_provider TEXT NOT NULL CHECK(born_provider IN ('rebrickable','bricklink')), born_key TEXT NOT NULL,
 digest TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 CHECK(origin='catalogue' OR id>=1000000000),
 CHECK((born_provider='rebrickable' AND born_key='9999') = (id=1)),
 CHECK((born_provider='rebrickable' AND born_key='-1') = (id=2))) STRICT;
CREATE UNIQUE INDEX color_born ON color(born_provider, born_key);
INSERT INTO color(id,origin,name,rgb,is_trans,born_provider,born_key,created_at,updated_at) VALUES
 (1,'catalogue','[No Color/Any Color]','05131D',0,'rebrickable','9999',strftime('%Y-%m-%dT%H:%M:%fZ','now'),strftime('%Y-%m-%dT%H:%M:%fZ','now')),
 (2,'catalogue','[Unknown]','0033B2',0,'rebrickable','-1',strftime('%Y-%m-%dT%H:%M:%fZ','now'),strftime('%Y-%m-%dT%H:%M:%fZ','now'));

-- The collection's own links: seeded from the catalogue at projection, then owned here.
-- manual never changes automatically; matched is never downgraded automatically.
CREATE TABLE item_link(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 item_id INTEGER NOT NULL REFERENCES item(id),
 color_id INTEGER REFERENCES color(id),               -- NULL: every colour; set: this colour only
 color_key INTEGER GENERATED ALWAYS AS (coalesce(color_id,0)) VIRTUAL,
 provider TEXT NOT NULL REFERENCES source(id), provider_kind TEXT NOT NULL, provider_key TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('matched','inferred','manual','to_check')),
 method TEXT NOT NULL,
 origin TEXT NOT NULL CHECK(origin IN ('shipped','local','rule','bricklink_list','api','user','migration')),
 preferred INTEGER NOT NULL DEFAULT 0 CHECK(preferred IN (0,1)),   -- decision E: per item, provider and colour
 evidence_digest TEXT, evidence_json TEXT,
 catalogue_build_id INTEGER REFERENCES catalogue_build(id),
 decided_at TEXT NOT NULL, decided_by TEXT,
 CHECK(status!='manual' OR origin='user')) STRICT;
CREATE UNIQUE INDEX item_link_key ON item_link(provider, provider_kind, provider_key, item_id, color_key);
CREATE UNIQUE INDEX item_link_preferred ON item_link(item_id, provider, color_key) WHERE preferred=1;
CREATE INDEX item_link_item ON item_link(item_id);
CREATE INDEX item_link_number ON item_link(provider, provider_key);              -- Add search by a hand-linked number
CREATE INDEX item_link_to_check ON item_link(status) WHERE status='to_check';
CREATE INDEX item_link_color ON item_link(color_id);
CREATE INDEX item_link_catalogue_build ON item_link(catalogue_build_id);

-- What is known about an item at a provider when there is no key to link (review finding 5):
-- "looked, nothing found", "to check, no candidate", "catalogue and BrickLink disagree on the kind".
CREATE TABLE item_provider_status(
 item_id INTEGER NOT NULL REFERENCES item(id),
 provider TEXT NOT NULL REFERENCES source(id),
 status TEXT NOT NULL CHECK(status IN ('unmatched','to_check')),
 reason TEXT NOT NULL CHECK(reason IN ('no_match','no_candidate','kind_differs','migration')),
 evidence_json TEXT, checked_at TEXT NOT NULL,
 PRIMARY KEY(item_id, provider, reason)) STRICT;
CREATE INDEX item_provider_status_status ON item_provider_status(status);

CREATE TABLE color_link(
 id INTEGER PRIMARY KEY,
 color_id INTEGER NOT NULL REFERENCES color(id),
 provider TEXT NOT NULL REFERENCES source(id), provider_key TEXT NOT NULL, provider_name TEXT,
 status TEXT NOT NULL CHECK(status IN ('matched','inferred','manual','to_check')),
 method TEXT NOT NULL, inverse_preferred INTEGER NOT NULL DEFAULT 0 CHECK(inverse_preferred IN (0,1)),
 catalogue_build_id INTEGER REFERENCES catalogue_build(id), decided_at TEXT NOT NULL, decided_by TEXT) STRICT;
CREATE UNIQUE INDEX color_link_key ON color_link(provider, provider_key, color_id);
CREATE UNIQUE INDEX color_link_inverse ON color_link(provider, provider_key) WHERE inverse_preferred=1;
CREATE INDEX color_link_color ON color_link(color_id);
CREATE INDEX color_link_catalogue_build ON color_link(catalogue_build_id);

-- Audited merge (design § 3.4). Only a local item, or a catalogue item the catalogue has retired,
-- can be the merged one: no live catalogue row ever names a merged id (review finding 4).
CREATE TABLE item_merge(
 id INTEGER PRIMARY KEY,
 survivor_id INTEGER NOT NULL REFERENCES item(id), merged_id INTEGER NOT NULL REFERENCES item(id),
 at TEXT NOT NULL, via TEXT NOT NULL, actor TEXT,
 event_id INTEGER NOT NULL REFERENCES event(id),
 receipt_json TEXT NOT NULL, undone_at TEXT, undo_event_id INTEGER REFERENCES event(id),
 CHECK(survivor_id!=merged_id)) STRICT;
CREATE INDEX item_merge_survivor ON item_merge(survivor_id);
CREATE INDEX item_merge_merged ON item_merge(merged_id);
CREATE INDEX item_merge_event ON item_merge(event_id);
CREATE INDEX item_merge_undo_event ON item_merge(undo_event_id);
CREATE TABLE item_redirect(old_id INTEGER PRIMARY KEY NOT NULL REFERENCES item(id), new_id INTEGER NOT NULL REFERENCES item(id)) STRICT;
CREATE INDEX item_redirect_new ON item_redirect(new_id);

-- Per-set part-list preference (decision 6, Q13, Q23). Absent: the global setting
-- 'prefer_bricklink_inventory' decides, else the latest Rebrickable version.
CREATE TABLE set_preference(
 item_id INTEGER PRIMARY KEY NOT NULL REFERENCES item(id),
 inventory_source TEXT NOT NULL CHECK(inventory_source IN ('rebrickable','bricklink')),
 inventory_version INTEGER,                           -- a pinned Rebrickable version; NULL = the latest
 decided_at TEXT NOT NULL,
 CHECK(inventory_source='rebrickable' OR inventory_version IS NULL)) STRICT;
                                                      -- 'bricklink' needs no fetched list yet (review finding 7)

-- ---------- Acquired part lists (review finding 2: kept out of the rebuildable catalogue) ----------

-- A part list fetched for one set or figure: BrickLink subsets (decision 6) or the Rebrickable API
-- for an item newer than the catalogue (decision 2). Every fetch is a new row with the next seq;
-- older rows stay, because copies were built from them.
CREATE TABLE fetched_inventory(
 id INTEGER PRIMARY KEY,
 item_id INTEGER NOT NULL REFERENCES item(id),
 source TEXT NOT NULL CHECK(source IN ('bricklink','rebrickable_api')),
 seq INTEGER NOT NULL CHECK(seq>0),
 is_latest INTEGER NOT NULL CHECK(is_latest IN (0,1)),
 provider_version INTEGER,                            -- Rebrickable's version when the reply names it
 job_id INTEGER REFERENCES job(id), source_record_id INTEGER REFERENCES source_record(id),
 fetched_at TEXT NOT NULL,
 digest TEXT NOT NULL, part_lines INTEGER NOT NULL, figure_lines INTEGER NOT NULL,
 UNIQUE(item_id, source, seq), UNIQUE(item_id, id)) STRICT;
CREATE UNIQUE INDEX fetched_inventory_latest ON fetched_inventory(item_id, source) WHERE is_latest=1;
CREATE INDEX fetched_inventory_job ON fetched_inventory(job_id);
CREATE INDEX fetched_inventory_record ON fetched_inventory(source_record_id);

CREATE TABLE fetched_inventory_part(
 fetched_inventory_id INTEGER NOT NULL REFERENCES fetched_inventory(id),
 item_id INTEGER NOT NULL REFERENCES item(id),
 color_id INTEGER NOT NULL REFERENCES color(id),
 is_spare INTEGER NOT NULL CHECK(is_spare IN (0,1)),
 quantity INTEGER NOT NULL CHECK(quantity>0),         -- BrickLink: required = quantity - extra_quantity, spare = extra_quantity
 PRIMARY KEY(fetched_inventory_id, item_id, color_id, is_spare)) STRICT, WITHOUT ROWID;
CREATE INDEX fetched_inventory_part_item ON fetched_inventory_part(item_id, color_id);
CREATE INDEX fetched_inventory_part_color ON fetched_inventory_part(color_id);

CREATE TABLE fetched_inventory_figure(
 fetched_inventory_id INTEGER NOT NULL REFERENCES fetched_inventory(id),
 item_id INTEGER NOT NULL REFERENCES item(id),
 quantity INTEGER NOT NULL CHECK(quantity>0),
 PRIMARY KEY(fetched_inventory_id, item_id)) STRICT, WITHOUT ROWID;
CREATE INDEX fetched_inventory_figure_item ON fetched_inventory_figure(item_id);

-- ---------- Reference data per item ----------

CREATE TABLE item_property(                          -- fetched metadata (Brickset, BrickLink names)
 item_id INTEGER NOT NULL REFERENCES item(id), key TEXT NOT NULL, source TEXT NOT NULL REFERENCES source(id),
 value TEXT NOT NULL, unit TEXT, fetched_at TEXT,
 PRIMARY KEY(item_id, key, source)) STRICT;
CREATE INDEX item_property_source ON item_property(source);

CREATE TABLE picture(                                -- cached provider pictures: a cache
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 item_id INTEGER NOT NULL REFERENCES item(id), color_id INTEGER REFERENCES color(id),
 color_key INTEGER GENERATED ALWAYS AS (coalesce(color_id,0)) VIRTUAL,
 source TEXT NOT NULL REFERENCES source(id),
 kind TEXT NOT NULL CHECK(kind IN ('photo','render','box','booklet')),
 local_path TEXT NOT NULL CHECK(local_path LIKE 'data/images/%' AND instr(local_path,'..')=0),
 url TEXT, width INTEGER, height INTEGER, fetched_at TEXT NOT NULL) STRICT;
CREATE UNIQUE INDEX picture_key ON picture(item_id, color_key, source, kind);
CREATE INDEX picture_color ON picture(color_id);
CREATE INDEX picture_source ON picture(source);

CREATE TABLE photo(                                  -- the user's own photos: user data
 id TEXT PRIMARY KEY NOT NULL,
 item_id INTEGER NOT NULL REFERENCES item(id), color_id INTEGER REFERENCES color(id),
 copy_id TEXT REFERENCES copy(id), stock_id TEXT REFERENCES stock(id),
 local_path TEXT NOT NULL CHECK(local_path LIKE 'data/images/own/%' AND instr(local_path,'..')=0),
 width INTEGER, height INTEGER, caption TEXT, taken_at TEXT,
 created_at TEXT NOT NULL, archived_at TEXT,
 CHECK(copy_id IS NULL OR stock_id IS NULL)) STRICT;
CREATE INDEX photo_item ON photo(item_id);
CREATE INDEX photo_copy ON photo(copy_id);
CREATE INDEX photo_stock ON photo(stock_id);
CREATE INDEX photo_color ON photo(color_id);

CREATE TABLE instruction_file(
 id INTEGER PRIMARY KEY,
 item_id INTEGER NOT NULL REFERENCES item(id),
 path TEXT NOT NULL CHECK(path LIKE 'data/instructions/%' AND instr(path,'..')=0),
 label TEXT NOT NULL, added_at TEXT NOT NULL, archived_at TEXT) STRICT;
CREATE INDEX instruction_file_item ON instruction_file(item_id);

-- ---------- Collection ----------

CREATE TABLE storage(
 id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL,
 type TEXT CHECK(type IS NULL OR type IN ('Box','Shelf','Drawer','Bin','Bag','Case','Cabinet','Room','Other')),
 parent_id TEXT REFERENCES storage(id), note TEXT,
 created_at TEXT NOT NULL, archived_at TEXT) STRICT;
CREATE INDEX storage_parent ON storage(parent_id);

CREATE TABLE place(
 id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL,
 kind TEXT CHECK(kind IS NULL OR kind IN ('BrickLink store','Online shop','Shop','Market','Fair','Private','Other')),
 created_at TEXT NOT NULL, archived_at TEXT) STRICT;

CREATE TABLE lot(
 id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL, note TEXT,
 storage_id TEXT REFERENCES storage(id), place_id TEXT REFERENCES place(id),
 purchase_date TEXT, purchase_price TEXT, purchase_currency TEXT,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL, archived_at TEXT,
 CHECK((purchase_price IS NULL) = (purchase_currency IS NULL))) STRICT;
CREATE INDEX lot_storage ON lot(storage_id);
CREATE INDEX lot_place ON lot(place_id);

-- One physical set. Its part list comes from exactly one inventory (ADR 0011):
--   rebrickable      -> catalogue inventory (item_id, inventory_version)   [cross-file natural key]
--   bricklink        -> fetched_inventory (same item; composite FK)
--   rebrickable_api  -> fetched_inventory (same item; composite FK)
--   migrated         -> the lines the 3.3 copy had; no inventory until the user chooses one
--   none             -> no part list known (an unidentified set)
-- inventory_pending='bricklink': BrickLink's list is wanted and its fetch job is queued; the copy
-- has Rebrickable's list meanwhile and switches when the job succeeds (decision F).
CREATE TABLE copy(
 id TEXT PRIMARY KEY NOT NULL,
 item_id INTEGER NOT NULL REFERENCES item(id),
 inventory_source TEXT NOT NULL CHECK(inventory_source IN ('rebrickable','bricklink','rebrickable_api','migrated','none')),
 inventory_version INTEGER,
 fetched_inventory_id INTEGER,
 inventory_digest TEXT, materialised_at TEXT,
 inventory_pending TEXT CHECK(inventory_pending IS NULL OR inventory_pending='bricklink'),
 pending_job_id INTEGER REFERENCES job(id),
 condition TEXT CHECK(condition IS NULL OR condition IN ('new','used')),
 completeness TEXT CHECK(completeness IS NULL OR completeness IN ('sealed','complete','incomplete')),
 completeness_source TEXT CHECK(completeness_source IS NULL OR completeness_source IN ('manual','derived')),
 storage_id TEXT REFERENCES storage(id), place_id TEXT REFERENCES place(id),
 purchase_date TEXT, purchase_price TEXT, purchase_currency TEXT, note TEXT,
 current_value TEXT, current_value_currency TEXT,
 pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0,1)),
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL, archived_at TEXT,
 FOREIGN KEY(item_id, fetched_inventory_id) REFERENCES fetched_inventory(item_id, id),
 CHECK((inventory_source='rebrickable') = (inventory_version IS NOT NULL)),
 CHECK((inventory_source IN ('bricklink','rebrickable_api')) = (fetched_inventory_id IS NOT NULL)),
 CHECK(inventory_source='none' OR inventory_digest IS NOT NULL),
 CHECK(inventory_pending IS NULL OR inventory_source='rebrickable'),
 CHECK((inventory_pending IS NULL) = (pending_job_id IS NULL)),
 CHECK((purchase_price IS NULL) = (purchase_currency IS NULL)),
 CHECK((current_value IS NULL) = (current_value_currency IS NULL))) STRICT;
CREATE INDEX copy_item ON copy(item_id, archived_at);
CREATE INDEX copy_fetched ON copy(item_id, fetched_inventory_id);
CREATE INDEX copy_pending ON copy(pending_job_id);
CREATE INDEX copy_storage ON copy(storage_id);
CREATE INDEX copy_place ON copy(place_id);

-- One whole minifigure line of a copy. Its parts always come from the figure's own Rebrickable
-- list (Q15): the catalogue's (item_id, inventory_version), or a fetched Rebrickable list for a
-- figure newer than the catalogue. 'none': no Rebrickable list exists (a BrickLink-only figure).
CREATE TABLE copy_figure(
 id INTEGER PRIMARY KEY,
 copy_id TEXT NOT NULL REFERENCES copy(id),
 item_id INTEGER NOT NULL REFERENCES item(id),
 inventory_source TEXT NOT NULL CHECK(inventory_source IN ('rebrickable','rebrickable_api','migrated','none')),
 inventory_version INTEGER, fetched_inventory_id INTEGER, inventory_digest TEXT,
 quantity INTEGER NOT NULL CHECK(quantity>=0),
 missing INTEGER NOT NULL DEFAULT 0 CHECK(missing>=0 AND missing<=quantity),
 retired_at TEXT,                                     -- the line left the copy's list on a switch; kept for references
 updated_at TEXT NOT NULL,
 UNIQUE(copy_id, id),
 FOREIGN KEY(item_id, fetched_inventory_id) REFERENCES fetched_inventory(item_id, id),
 CHECK((inventory_source='rebrickable') = (inventory_version IS NOT NULL)),
 CHECK((inventory_source='rebrickable_api') = (fetched_inventory_id IS NOT NULL)),
 CHECK(inventory_source='none' OR inventory_digest IS NOT NULL)) STRICT;
CREATE UNIQUE INDEX copy_figure_key ON copy_figure(copy_id, item_id);
CREATE INDEX copy_figure_item ON copy_figure(item_id);
CREATE INDEX copy_figure_fetched ON copy_figure(item_id, fetched_inventory_id);

-- One materialised part line; it belongs to the copy. No reference to a catalogue line: the
-- provenance is the copy's (or figure's) inventory plus this row's line key (review finding 2).
-- A switch updates rows in place by line key, inserts new ones and retires vanished ones, so
-- stock_transfer, allocation and part_check references never dangle.
CREATE TABLE copy_part(
 id INTEGER PRIMARY KEY,
 copy_id TEXT NOT NULL REFERENCES copy(id),
 copy_figure_id INTEGER,                              -- NULL: a set line; set: a component of that figure of THIS copy
 figure_key INTEGER GENERATED ALWAYS AS (coalesce(copy_figure_id,0)) VIRTUAL,
 item_id INTEGER NOT NULL REFERENCES item(id),
 color_id INTEGER NOT NULL REFERENCES color(id),      -- 1 ("no colour") where the source has none
 is_spare INTEGER NOT NULL DEFAULT 0 CHECK(is_spare IN (0,1)),
 quantity INTEGER NOT NULL CHECK(quantity>=0),
 missing INTEGER NOT NULL DEFAULT 0 CHECK(missing>=0 AND missing<=quantity),
 damaged INTEGER NOT NULL DEFAULT 0 CHECK(damaged>=0 AND damaged<=quantity),
                                                      -- each bounded on its own, as checker.mark_row today (checker.py:454-468)
 checked INTEGER NOT NULL DEFAULT 0 CHECK(checked IN (0,1)),
 retired_at TEXT,
 FOREIGN KEY(copy_id, copy_figure_id) REFERENCES copy_figure(copy_id, id)) STRICT;
CREATE UNIQUE INDEX copy_part_key ON copy_part(copy_id, figure_key, item_id, color_id, is_spare);
CREATE INDEX copy_part_item ON copy_part(item_id, color_id, copy_id) WHERE retired_at IS NULL;   -- where-used, gaps
CREATE INDEX copy_part_figure ON copy_part(copy_figure_id);
CREATE INDEX copy_part_color ON copy_part(color_id);

-- Loose things. Identical non-figure lines merge (stock.add_loose, stock.py:87-115, compares with
-- IS); the merge key uses generated coalesce columns because a unique index treats NULLs as distinct.
CREATE TABLE stock(
 id TEXT PRIMARY KEY NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('part','minifigure','instructions','box','gear','book','catalog')),
 item_id INTEGER NOT NULL REFERENCES item(id),
 color_id INTEGER REFERENCES color(id),
 quantity INTEGER NOT NULL CHECK(quantity>=0),
 condition TEXT CHECK(condition IS NULL OR condition IN ('new','used','damaged')),
 storage_id TEXT REFERENCES storage(id), lot_id TEXT REFERENCES lot(id), place_id TEXT REFERENCES place(id),
 purchase_date TEXT, purchase_price TEXT, purchase_currency TEXT, note TEXT,
 missing INTEGER, damaged INTEGER, checked INTEGER,   -- figure state summary (NULL = never recorded)
 inventory_source TEXT CHECK(inventory_source IS NULL OR inventory_source IN ('rebrickable','rebrickable_api','migrated','none')),
 inventory_version INTEGER, fetched_inventory_id INTEGER, inventory_digest TEXT,   -- G6: a loose figure's part list
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL, archived_at TEXT,
 color_key INTEGER GENERATED ALWAYS AS (coalesce(color_id,0)) VIRTUAL,
 condition_key TEXT GENERATED ALWAYS AS (coalesce(condition,'')) VIRTUAL,
 lot_key TEXT GENERATED ALWAYS AS (coalesce(lot_id,'')) VIRTUAL,
 storage_key TEXT GENERATED ALWAYS AS (coalesce(storage_id,'')) VIRTUAL,
 FOREIGN KEY(item_id, fetched_inventory_id) REFERENCES fetched_inventory(item_id, id),
 CHECK((kind='part') = (color_id IS NOT NULL)),
 CHECK((kind='minifigure') = (inventory_source IS NOT NULL)),
 CHECK((inventory_source IS 'rebrickable') = (inventory_version IS NOT NULL)),
 CHECK((inventory_source IS 'rebrickable_api') = (fetched_inventory_id IS NOT NULL)),
 CHECK((purchase_price IS NULL) = (purchase_currency IS NULL))) STRICT;
CREATE UNIQUE INDEX stock_merge_key ON stock(item_id, color_key, condition_key, lot_key, storage_key)
 WHERE archived_at IS NULL AND kind!='minifigure';
CREATE INDEX stock_item ON stock(item_id, color_id, archived_at);
CREATE INDEX stock_fetched ON stock(item_id, fetched_inventory_id);
CREATE INDEX stock_color ON stock(color_id);
CREATE INDEX stock_storage ON stock(storage_id);
CREATE INDEX stock_lot ON stock(lot_id);
CREATE INDEX stock_place ON stock(place_id);

CREATE TABLE stock_part(                             -- the parts of one loose minifigure
 id INTEGER PRIMARY KEY,
 stock_id TEXT NOT NULL REFERENCES stock(id),
 item_id INTEGER NOT NULL REFERENCES item(id),
 color_id INTEGER NOT NULL REFERENCES color(id),
 is_spare INTEGER NOT NULL DEFAULT 0 CHECK(is_spare IN (0,1)),
 quantity INTEGER NOT NULL CHECK(quantity>=0),
 missing INTEGER NOT NULL DEFAULT 0 CHECK(missing>=0 AND missing<=quantity),
 damaged INTEGER NOT NULL DEFAULT 0 CHECK(damaged>=0 AND damaged<=quantity),
 checked INTEGER NOT NULL DEFAULT 0 CHECK(checked IN (0,1)),
 retired_at TEXT) STRICT;
CREATE UNIQUE INDEX stock_part_key ON stock_part(stock_id, item_id, color_id, is_spare);
CREATE INDEX stock_part_item ON stock_part(item_id, color_id);
CREATE INDEX stock_part_color ON stock_part(color_id);

CREATE TABLE flag(
 id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('status','tag','owner')),
 shown_on_grid INTEGER NOT NULL DEFAULT 1 CHECK(shown_on_grid IN (0,1)),
 system INTEGER NOT NULL DEFAULT 0 CHECK(system IN (0,1)),
 created_at TEXT NOT NULL, archived_at TEXT,
 CHECK(system=0 OR archived_at IS NULL)) STRICT;
CREATE TABLE copy_flag(copy_id TEXT NOT NULL REFERENCES copy(id), flag_id TEXT NOT NULL REFERENCES flag(id), PRIMARY KEY(copy_id, flag_id)) STRICT;
CREATE INDEX copy_flag_flag ON copy_flag(flag_id);
CREATE TABLE stock_flag(stock_id TEXT NOT NULL REFERENCES stock(id), flag_id TEXT NOT NULL REFERENCES flag(id), PRIMARY KEY(stock_id, flag_id)) STRICT;
CREATE INDEX stock_flag_flag ON stock_flag(flag_id);
CREATE TABLE wish_flag(wish_id TEXT NOT NULL REFERENCES wish(id), flag_id TEXT NOT NULL REFERENCES flag(id), PRIMARY KEY(wish_id, flag_id)) STRICT;
CREATE INDEX wish_flag_flag ON wish_flag(flag_id);

CREATE TABLE wishlist(
 id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL, note TEXT, sort INTEGER NOT NULL DEFAULT 0,
 bricklink_id TEXT, created_at TEXT NOT NULL, archived_at TEXT) STRICT;
INSERT INTO wishlist(id,name,created_at) VALUES('default','Wishlist',strftime('%Y-%m-%dT%H:%M:%fZ','now'));

CREATE TABLE wish(
 id TEXT PRIMARY KEY NOT NULL,                        -- uuid (Q6)
 wishlist_id TEXT NOT NULL DEFAULT 'default' REFERENCES wishlist(id),
 kind TEXT NOT NULL CHECK(kind IN ('set','part','minifigure','instructions','box','gear','book','catalog')),
 item_id INTEGER NOT NULL REFERENCES item(id),
 color_id INTEGER REFERENCES color(id),
 color_key INTEGER GENERATED ALWAYS AS (coalesce(color_id,0)) VIRTUAL,
 quantity INTEGER NOT NULL DEFAULT 1 CHECK(quantity>=1),
 condition TEXT CHECK(condition IS NULL OR condition IN ('new','used','any')),
 max_price TEXT, max_price_currency TEXT,
 qty_filled_manual INTEGER CHECK(qty_filled_manual IS NULL OR qty_filled_manual>=0),
 note TEXT, added_at TEXT NOT NULL, updated_at TEXT NOT NULL, archived_at TEXT,
 max_price_boxed TEXT, max_price_boxed_currency TEXT CHECK((max_price_boxed IS NULL) = (max_price_boxed_currency IS NULL)), -- 4.1 (#131): last, as the upgrade adds them
 CHECK((kind='part') = (color_id IS NOT NULL)),
 CHECK((max_price IS NULL) = (max_price_currency IS NULL))) STRICT;
CREATE UNIQUE INDEX wish_live_key ON wish(wishlist_id, item_id, color_key) WHERE archived_at IS NULL;
CREATE INDEX wish_item ON wish(item_id);
CREATE INDEX wish_color ON wish(color_id);

CREATE TABLE part_check(                             -- a Check Set Parts session (today settings 'checker:*')
 copy_id TEXT NOT NULL REFERENCES copy(id),
 copy_figure_id INTEGER,
 figure_key INTEGER GENERATED ALWAYS AS (coalesce(copy_figure_id,0)) VIRTUAL,
 session_id TEXT NOT NULL,
 order_mode TEXT NOT NULL CHECK(order_mode IN ('inventory','largest','colour')),
 spares TEXT CHECK(spares IS NULL OR spares IN ('yes','no')),
 session_json TEXT NOT NULL,                          -- order and answers by copy_part.id, which a switch keeps (in-place update)
 finished INTEGER NOT NULL DEFAULT 0 CHECK(finished IN (0,1)),
 started_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 FOREIGN KEY(copy_id, copy_figure_id) REFERENCES copy_figure(copy_id, id)) STRICT;
CREATE UNIQUE INDEX part_check_key ON part_check(copy_id, figure_key);
CREATE INDEX part_check_figure ON part_check(copy_figure_id);

CREATE TABLE stock_transfer(                         -- Take / Give history (today match_history)
 id INTEGER PRIMARY KEY, at TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('part','figure','stock-part','instructions','box')),
 stock_id TEXT NOT NULL REFERENCES stock(id),
 copy_id TEXT REFERENCES copy(id), copy_part_id INTEGER REFERENCES copy_part(id),
 copy_figure_id INTEGER REFERENCES copy_figure(id), stock_part_id INTEGER REFERENCES stock_part(id),
 item_id INTEGER NOT NULL REFERENCES item(id), color_id INTEGER REFERENCES color(id),
 quantity INTEGER NOT NULL CHECK(quantity>0), source_snapshot TEXT NOT NULL,
 event_id INTEGER NOT NULL REFERENCES event(id)) STRICT;
CREATE INDEX stock_transfer_stock ON stock_transfer(stock_id);
CREATE INDEX stock_transfer_copy ON stock_transfer(copy_id);
CREATE INDEX stock_transfer_copy_part ON stock_transfer(copy_part_id);
CREATE INDEX stock_transfer_copy_figure ON stock_transfer(copy_figure_id);
CREATE INDEX stock_transfer_stock_part ON stock_transfer(stock_part_id);
CREATE INDEX stock_transfer_item ON stock_transfer(item_id);
CREATE INDEX stock_transfer_color ON stock_transfer(color_id);
CREATE INDEX stock_transfer_event ON stock_transfer(event_id);

-- ---------- Orders (not migrated, decision B; the tables start empty) ----------

CREATE TABLE purchase_order(
 id INTEGER PRIMARY KEY, bricklink_order_id TEXT UNIQUE, store TEXT, seller TEXT, date_ordered TEXT,
 status TEXT, cost TEXT, currency TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 CHECK(cost IS NULL OR currency IS NOT NULL)) STRICT;       -- a currency may exist without a total (an e-mail has none); a cost needs its currency

CREATE TABLE order_document(
 id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES purchase_order(id),
 source TEXT NOT NULL CHECK(source IN ('email','xml','api')), digest TEXT NOT NULL, label TEXT,
 phase TEXT NOT NULL CHECK(phase IN ('draft','reviewed','saved','undone')),
 raw_record_id INTEGER REFERENCES source_record(id),
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(order_id, source, digest)) STRICT;
CREATE INDEX order_document_order ON order_document(order_id);
CREATE INDEX order_document_record ON order_document(raw_record_id);

CREATE TABLE order_line(
 id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES purchase_order(id),
 document_id INTEGER NOT NULL REFERENCES order_document(id), line_no INTEGER NOT NULL,
 -- The provider's own words, verbatim (an unplaceable BrickLink key stays here, not in item_link).
 raw_item_type TEXT, raw_item_no TEXT, raw_color_id INTEGER, raw_color_name TEXT, raw_name TEXT, raw_text TEXT, remark TEXT,
 item_id INTEGER REFERENCES item(id), color_id INTEGER REFERENCES color(id),
 sticker_set_item_id INTEGER REFERENCES item(id),
 condition TEXT CHECK(condition IS NULL OR condition IN ('new','used')),
 state TEXT NOT NULL CHECK(state IN ('matched','by_hand','confirmed','held')), confirmed_via TEXT,
 qty INTEGER NOT NULL CHECK(qty>0), unit_price TEXT, line_total TEXT,
 batch INTEGER, submitted TEXT, suggestions_json TEXT,
 paired_line_id INTEGER REFERENCES order_line(id), updated_at TEXT NOT NULL,
 unplaced_reason TEXT, -- 4.2 (#155): why a line without an item was not placed; NULL when placed. Last, as the upgrade adds it
 UNIQUE(document_id, line_no)) STRICT;
CREATE INDEX order_line_order ON order_line(order_id);
CREATE INDEX order_line_item ON order_line(item_id);
CREATE INDEX order_line_color ON order_line(color_id);
CREATE INDEX order_line_sticker ON order_line(sticker_set_item_id);
CREATE INDEX order_line_paired ON order_line(paired_line_id);

CREATE TABLE line_receipt(line_id INTEGER PRIMARY KEY NOT NULL REFERENCES order_line(id), received INTEGER NOT NULL CHECK(received>=0), updated_at TEXT NOT NULL) STRICT;
CREATE TABLE line_receipt_log(id INTEGER PRIMARY KEY, line_id INTEGER NOT NULL REFERENCES order_line(id), at TEXT NOT NULL, old INTEGER, new INTEGER NOT NULL) STRICT;
CREATE INDEX line_receipt_log_line ON line_receipt_log(line_id);

CREATE TABLE allocation(
 id INTEGER PRIMARY KEY, confirm_id TEXT NOT NULL,
 order_id INTEGER NOT NULL REFERENCES purchase_order(id), line_id INTEGER NOT NULL REFERENCES order_line(id),
 qty INTEGER NOT NULL CHECK(qty>0),
 state TEXT NOT NULL CHECK(state IN ('applied','pending','conflict','undoing','undone')),
 target_kind TEXT NOT NULL CHECK(target_kind IN ('copy','stock')),
 kind TEXT NOT NULL CHECK(kind IN ('missing_part','missing_figure','instructions','box','loose_part','loose_figure','loose_other')),
 copy_id TEXT REFERENCES copy(id), copy_part_id INTEGER REFERENCES copy_part(id), copy_figure_id INTEGER REFERENCES copy_figure(id),
 stock_id TEXT REFERENCES stock(id),
 item_id INTEGER NOT NULL REFERENCES item(id), color_id INTEGER REFERENCES color(id),
 intent_before INTEGER, intent_after INTEGER,
 created_at TEXT NOT NULL, applied_at TEXT, undone_at TEXT,
 CHECK((target_kind='copy') = (copy_id IS NOT NULL)), CHECK((target_kind='stock') = (stock_id IS NOT NULL))) STRICT;
CREATE INDEX allocation_order ON allocation(order_id);
CREATE INDEX allocation_line ON allocation(line_id, state);
CREATE INDEX allocation_copy ON allocation(copy_id);
CREATE INDEX allocation_copy_part ON allocation(copy_part_id);
CREATE INDEX allocation_copy_figure ON allocation(copy_figure_id);
CREATE INDEX allocation_stock ON allocation(stock_id);
CREATE INDEX allocation_item ON allocation(item_id, color_id);
CREATE INDEX allocation_color ON allocation(color_id);

-- ---------- Prices ----------

CREATE TABLE price_observation(
 id INTEGER PRIMARY KEY,
 item_id INTEGER NOT NULL REFERENCES item(id), color_id INTEGER REFERENCES color(id),
 condition TEXT CHECK(condition IS NULL OR condition IN ('new','used')),
 guide TEXT NOT NULL CHECK(guide IN ('sold','stock','retail','manual','valuation')),
 slot TEXT, region TEXT, currency TEXT, price TEXT, qty INTEGER, sold INTEGER, min TEXT, max TEXT,
 source TEXT NOT NULL REFERENCES source(id),
 provider_key TEXT,                                   -- the BrickLink key priced, e.g. 'P:970c00/11' (the 3.3 key on migrated rows)
 observed_at TEXT NOT NULL, error TEXT, voided_at TEXT,
 job_id INTEGER REFERENCES job(id)) STRICT;
-- 931 migrated rows have a price without a currency, so no money-pair CHECK on this table.
CREATE INDEX price_observation_item ON price_observation(item_id, color_id, condition, guide, observed_at);
CREATE INDEX price_observation_source ON price_observation(source);
CREATE INDEX price_observation_color ON price_observation(color_id);
CREATE INDEX price_observation_job ON price_observation(job_id);

CREATE TABLE price_current(
 item_id INTEGER NOT NULL REFERENCES item(id), color_id INTEGER REFERENCES color(id),
 condition TEXT, guide TEXT NOT NULL, slot TEXT, region TEXT, currency TEXT,
 observation_id INTEGER NOT NULL REFERENCES price_observation(id),
 color_key INTEGER GENERATED ALWAYS AS (coalesce(color_id,0)) VIRTUAL,
 condition_key TEXT GENERATED ALWAYS AS (coalesce(condition,'')) VIRTUAL,
 slot_key TEXT GENERATED ALWAYS AS (coalesce(slot,'')) VIRTUAL,
 region_key TEXT GENERATED ALWAYS AS (coalesce(region,'')) VIRTUAL,
 currency_key TEXT GENERATED ALWAYS AS (coalesce(currency,'')) VIRTUAL) STRICT;
CREATE UNIQUE INDEX price_current_key ON price_current(item_id, color_key, condition_key, guide, slot_key, region_key, currency_key);
CREATE INDEX price_current_observation ON price_current(observation_id);
CREATE INDEX price_current_color ON price_current(color_id);

CREATE TABLE price_watch(
 item_id INTEGER NOT NULL REFERENCES item(id), color_id INTEGER REFERENCES color(id), condition TEXT,
 color_key INTEGER GENERATED ALWAYS AS (coalesce(color_id,0)) VIRTUAL,
 condition_key TEXT GENERATED ALWAYS AS (coalesce(condition,'')) VIRTUAL,
 origin TEXT, first_seen TEXT, last_fetch_at TEXT, last_error TEXT, last_error_at TEXT, last_attempt_at TEXT) STRICT;
CREATE UNIQUE INDEX price_watch_key ON price_watch(item_id, color_key, condition_key);
CREATE INDEX price_watch_color ON price_watch(color_id);

CREATE TABLE exchange_rate(currency TEXT PRIMARY KEY NOT NULL CHECK(length(currency)=3), per_eur TEXT NOT NULL, as_of TEXT NOT NULL, source TEXT NOT NULL CHECK(source IN ('manual','ecb'))) STRICT;

-- ---------- Operational ----------

CREATE TABLE source(
 id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('api','file','manual')),
 enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1))) STRICT;
INSERT INTO source VALUES('rebrickable','Rebrickable','api',1),('bricklink','BrickLink','api',1),('brickset','Brickset','api',1),
 ('brickognize','Brickognize','api',1),('rebrickable_dump','Rebrickable dump','file',1),('rebrickable_api','Rebrickable API','api',1),('bricklink_list','BrickLink item lists','file',1),
 ('mapping','Mappings','file',1),('manual','Manual','manual',1),('own','Own photos','manual',1),('migration','Migration','manual',1),
 ('import','Import pipeline','manual',1),('lego','LEGO colour numbers','file',1);   -- 'import': the pipeline's job source (pipeline.py:106, review finding 8)

CREATE TABLE source_freshness(source TEXT NOT NULL REFERENCES source(id), kind TEXT NOT NULL, max_age_days INTEGER CHECK(max_age_days IS NULL OR max_age_days>=0), PRIMARY KEY(source, kind)) STRICT;

CREATE TABLE source_budget(                          -- API call counters (not the dump download: Q14, tell, don't block)
 source TEXT NOT NULL REFERENCES source(id), day TEXT NOT NULL,
 used INTEGER NOT NULL DEFAULT 0 CHECK(used>=0), blocked INTEGER NOT NULL DEFAULT 0 CHECK(blocked IN (0,1)),
 blocked_until TEXT, last_attempt_at TEXT,
 PRIMARY KEY(source, day)) STRICT;

CREATE TABLE source_key(source TEXT PRIMARY KEY NOT NULL, ciphertext TEXT NOT NULL, saved_at TEXT NOT NULL, archived_at TEXT) STRICT;
CREATE TABLE source_key_previous(source TEXT PRIMARY KEY NOT NULL, ciphertext TEXT NOT NULL, saved_at TEXT NOT NULL, archived_at TEXT) STRICT;
-- source ids here include the credential slots 'rebrickable_user' and 'brickset_user'; deliberately no FK.

CREATE TABLE api_token(
 id TEXT PRIMARY KEY NOT NULL, name TEXT UNIQUE NOT NULL, hash TEXT NOT NULL, scopes TEXT NOT NULL,
 created_at TEXT NOT NULL, expires_at TEXT, last_used_at TEXT, revoked_at TEXT) STRICT;

CREATE TABLE setting(key TEXT PRIMARY KEY NOT NULL, value TEXT) STRICT;
-- Preferences only (design § 5.2): bricklink_region, bricklink_currency, incomplete_discount_pct,
-- repair_shipping, repair_fees, repair_min_order, repair_use_loose_stock, retail_country,
-- display_currency, source_priority (incl. the picture source order, Q17), import_order:<kind>,
-- prefer_bricklink_inventory ('true'/'false', Q13). Also maintenance:database_check, the stored result of
-- the last database check (not a preference, not migrated).

CREATE TABLE job(
 id INTEGER PRIMARY KEY, source TEXT NOT NULL REFERENCES source(id), kind TEXT NOT NULL,
 item_id INTEGER REFERENCES item(id),
 state TEXT NOT NULL CHECK(state IN ('queued','running','waiting_for_budget','failed','done')),
 payload TEXT, attempts INTEGER NOT NULL DEFAULT 0, budget_day TEXT, budget_used INTEGER NOT NULL DEFAULT 0,
 retry_at TEXT, error TEXT,
 error_code TEXT CHECK(error_code IS NULL OR error_code IN ('source_not_configured','unidentified','source_error','budget','not_found','invalid_reply')),
                                                      -- 'unidentified' (G9, Q21): no provider id for this item, beside a missing key
 via TEXT NOT NULL CHECK(via IN ('app','cli','api','import','migration')), actor TEXT,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL) STRICT;
CREATE INDEX job_item ON job(item_id);
CREATE INDEX job_source ON job(source);
CREATE INDEX job_state_retry ON job(state, retry_at);

CREATE TABLE job_step(
 job_id INTEGER NOT NULL REFERENCES job(id), name TEXT NOT NULL, position INTEGER NOT NULL,
 sources TEXT NOT NULL, source_index INTEGER NOT NULL DEFAULT 0, source TEXT,
 state TEXT NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','running','waiting_for_budget','failed','done')),
 error TEXT,
 error_code TEXT CHECK(error_code IS NULL OR error_code IN ('source_not_configured','unidentified','source_error','budget','not_found','invalid_reply')),
 retry_at TEXT, count INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 1,
 updated_at TEXT NOT NULL, PRIMARY KEY(job_id, name)) STRICT;

CREATE TABLE job_call(
 job_id INTEGER NOT NULL, step TEXT NOT NULL, operation TEXT NOT NULL,
 request_job INTEGER REFERENCES job(id), result TEXT,
 PRIMARY KEY(job_id, step, operation), FOREIGN KEY(job_id, step) REFERENCES job_step(job_id, name)) STRICT;
CREATE INDEX job_call_request ON job_call(request_job);

CREATE TABLE job_owner(job_id INTEGER PRIMARY KEY NOT NULL REFERENCES job(id), pid INTEGER NOT NULL, claimed_at TEXT NOT NULL,
 boot_id TEXT, start_ticks INTEGER -- 4.2 (#167): the kernel boot id and the owner's process start ticks since boot; NULL on a claim made before 4.2
) STRICT;

-- Since 1.3.0, BrickLink price replies are the exception to decision 9 (ADR 0052): they are stored without data.price_detail, newest only.
CREATE TABLE source_record(                          -- raw API replies (decision 9: API responses stay raw)
 id INTEGER PRIMARY KEY,
 source TEXT NOT NULL REFERENCES source(id), kind TEXT NOT NULL, key TEXT NOT NULL,
 payload TEXT NOT NULL, digest TEXT NOT NULL, bytes INTEGER NOT NULL,
 job_id INTEGER REFERENCES job(id), fetched_at TEXT NOT NULL, status TEXT NOT NULL) STRICT;
CREATE UNIQUE INDEX source_record_key ON source_record(source, kind, key, digest);
CREATE INDEX source_record_job ON source_record(job_id);

CREATE TABLE plan(
 id TEXT PRIMARY KEY NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('import','sync_pull','sync_send')),
 source TEXT, created_at TEXT NOT NULL, applied_at TEXT, event_id INTEGER REFERENCES event(id), counts_json TEXT) STRICT;
CREATE INDEX plan_event ON plan(event_id);

CREATE TABLE sync_state(
 source TEXT PRIMARY KEY NOT NULL REFERENCES source(id),
 link_json TEXT,                                      -- migrated from settings 'sync:<source>:link' (decision D)
 baseline_json TEXT, last_pull_json TEXT, last_send_json TEXT, updated_at TEXT NOT NULL) STRICT;

CREATE TABLE identification(
 id TEXT PRIMARY KEY NOT NULL, created_at TEXT NOT NULL, has_thumb INTEGER NOT NULL CHECK(has_thumb IN (0,1)),
 candidates TEXT NOT NULL, missing_count INTEGER NOT NULL DEFAULT 0, archived_at TEXT) STRICT;
CREATE TABLE identification_action(
 id INTEGER PRIMARY KEY, identification_id TEXT NOT NULL REFERENCES identification(id),
 kind TEXT NOT NULL, at TEXT NOT NULL,
 item_id INTEGER NOT NULL REFERENCES item(id), color_id INTEGER REFERENCES color(id), quantity INTEGER,
 copy_id TEXT REFERENCES copy(id), stock_id TEXT REFERENCES stock(id), storage_id TEXT REFERENCES storage(id)) STRICT;
CREATE INDEX identification_action_identification ON identification_action(identification_id);
CREATE INDEX identification_action_item ON identification_action(item_id);
CREATE INDEX identification_action_color ON identification_action(color_id);
CREATE INDEX identification_action_copy ON identification_action(copy_id);
CREATE INDEX identification_action_stock ON identification_action(stock_id);
CREATE INDEX identification_action_storage ON identification_action(storage_id);

-- ---------- Audit ----------

CREATE TABLE event(                                  -- append-only; 4.0 starts a fresh log (pre-4.0 events stay in the 3.3 file)
 id INTEGER PRIMARY KEY,
 at TEXT NOT NULL, via TEXT NOT NULL CHECK(via IN ('app','cli','api','import','migration')), actor TEXT,
 entity_kind TEXT NOT NULL, entity_id TEXT,
 field TEXT NOT NULL, old_value TEXT, new_value TEXT,
 operation_key TEXT) STRICT;
CREATE INDEX event_entity ON event(entity_kind, entity_id, id);
CREATE INDEX event_actor_operation ON event(actor, operation_key) WHERE operation_key IS NOT NULL;
CREATE INDEX event_at ON event(at);
CREATE TRIGGER event_no_update BEFORE UPDATE ON event BEGIN SELECT RAISE(ABORT,'events are append-only'); END;
CREATE TRIGGER event_no_delete BEFORE DELETE ON event BEGIN SELECT RAISE(ABORT,'events are append-only'); END;
CREATE TRIGGER event_no_replace BEFORE INSERT ON event WHEN EXISTS(SELECT 1 FROM event WHERE id=new.id)
 BEGIN SELECT RAISE(ABORT,'events are append-only'); END;

CREATE TABLE event_undo(
 event_id INTEGER PRIMARY KEY NOT NULL REFERENCES event(id),
 undo_event_id INTEGER NOT NULL REFERENCES event(id)) STRICT;
CREATE INDEX event_undo_undo ON event_undo(undo_event_id);
CREATE TRIGGER event_undo_no_update BEFORE UPDATE ON event_undo BEGIN SELECT RAISE(ABORT,'undo records are append-only'); END;
CREATE TRIGGER event_undo_no_delete BEFORE DELETE ON event_undo BEGIN SELECT RAISE(ABORT,'undo records are append-only'); END;

-- ---------- Guards (invariants 1 and 3; review finding 8) ----------
-- Generated: one INSERT and one UPDATE trigger per column that references item(id). Each refuses
-- a merged item and, where the table needs one kind, an item of another kind. UPDATE triggers
-- also fire when a row's own kind column changes (stock, wish).
CREATE TRIGGER copy_item_guard_insert BEFORE INSERT ON copy WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'set')
 BEGIN SELECT RAISE(ABORT,'copy.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER copy_item_guard_update BEFORE UPDATE OF item_id ON copy WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'set')
 BEGIN SELECT RAISE(ABORT,'copy.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER copy_figure_item_guard_insert BEFORE INSERT ON copy_figure WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'minifigure')
 BEGIN SELECT RAISE(ABORT,'copy_figure.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER copy_figure_item_guard_update BEFORE UPDATE OF item_id ON copy_figure WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'minifigure')
 BEGIN SELECT RAISE(ABORT,'copy_figure.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER copy_part_item_guard_insert BEFORE INSERT ON copy_part WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'part')
 BEGIN SELECT RAISE(ABORT,'copy_part.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER copy_part_item_guard_update BEFORE UPDATE OF item_id ON copy_part WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'part')
 BEGIN SELECT RAISE(ABORT,'copy_part.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER stock_item_guard_insert BEFORE INSERT ON stock WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT new.kind)
 BEGIN SELECT RAISE(ABORT,'stock.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER stock_item_guard_update BEFORE UPDATE OF item_id, kind ON stock WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT new.kind)
 BEGIN SELECT RAISE(ABORT,'stock.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER stock_part_item_guard_insert BEFORE INSERT ON stock_part WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'part')
 BEGIN SELECT RAISE(ABORT,'stock_part.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER stock_part_item_guard_update BEFORE UPDATE OF item_id ON stock_part WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'part')
 BEGIN SELECT RAISE(ABORT,'stock_part.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER wish_item_guard_insert BEFORE INSERT ON wish WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT new.kind)
 BEGIN SELECT RAISE(ABORT,'wish.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER wish_item_guard_update BEFORE UPDATE OF item_id, kind ON wish WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT new.kind)
 BEGIN SELECT RAISE(ABORT,'wish.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER fetched_inventory_item_guard_insert BEFORE INSERT ON fetched_inventory WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) NOT IN ('set','minifigure'))
 BEGIN SELECT RAISE(ABORT,'fetched_inventory.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER fetched_inventory_item_guard_update BEFORE UPDATE OF item_id ON fetched_inventory WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) NOT IN ('set','minifigure'))
 BEGIN SELECT RAISE(ABORT,'fetched_inventory.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER fetched_inventory_part_item_guard_insert BEFORE INSERT ON fetched_inventory_part WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'part')
 BEGIN SELECT RAISE(ABORT,'fetched_inventory_part.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER fetched_inventory_part_item_guard_update BEFORE UPDATE OF item_id ON fetched_inventory_part WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'part')
 BEGIN SELECT RAISE(ABORT,'fetched_inventory_part.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER fetched_inventory_figure_item_guard_insert BEFORE INSERT ON fetched_inventory_figure WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'minifigure')
 BEGIN SELECT RAISE(ABORT,'fetched_inventory_figure.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER fetched_inventory_figure_item_guard_update BEFORE UPDATE OF item_id ON fetched_inventory_figure WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'minifigure')
 BEGIN SELECT RAISE(ABORT,'fetched_inventory_figure.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER instruction_file_item_guard_insert BEFORE INSERT ON instruction_file WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'set')
 BEGIN SELECT RAISE(ABORT,'instruction_file.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER instruction_file_item_guard_update BEFORE UPDATE OF item_id ON instruction_file WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'set')
 BEGIN SELECT RAISE(ABORT,'instruction_file.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER set_preference_item_guard_insert BEFORE INSERT ON set_preference WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'set')
 BEGIN SELECT RAISE(ABORT,'set_preference.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER set_preference_item_guard_update BEFORE UPDATE OF item_id ON set_preference WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'set')
 BEGIN SELECT RAISE(ABORT,'set_preference.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER order_line_item_guard_insert BEFORE INSERT ON order_line WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'order_line.item_id: unmerged item needed'); END;
CREATE TRIGGER order_line_item_guard_update BEFORE UPDATE OF item_id ON order_line WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'order_line.item_id: unmerged item needed'); END;
CREATE TRIGGER order_line_sticker_set_guard_insert BEFORE INSERT ON order_line WHEN new.sticker_set_item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.sticker_set_item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'order_line.sticker_set_item_id: unmerged item needed'); END;
CREATE TRIGGER order_line_sticker_set_guard_update BEFORE UPDATE OF sticker_set_item_id ON order_line WHEN new.sticker_set_item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.sticker_set_item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'order_line.sticker_set_item_id: unmerged item needed'); END;
CREATE TRIGGER allocation_item_guard_insert BEFORE INSERT ON allocation WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'allocation.item_id: unmerged item needed'); END;
CREATE TRIGGER allocation_item_guard_update BEFORE UPDATE OF item_id ON allocation WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'allocation.item_id: unmerged item needed'); END;
CREATE TRIGGER price_observation_item_guard_insert BEFORE INSERT ON price_observation WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'price_observation.item_id: unmerged item needed'); END;
CREATE TRIGGER price_observation_item_guard_update BEFORE UPDATE OF item_id ON price_observation WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'price_observation.item_id: unmerged item needed'); END;
CREATE TRIGGER price_current_item_guard_insert BEFORE INSERT ON price_current WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'price_current.item_id: unmerged item needed'); END;
CREATE TRIGGER price_current_item_guard_update BEFORE UPDATE OF item_id ON price_current WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'price_current.item_id: unmerged item needed'); END;
CREATE TRIGGER price_watch_item_guard_insert BEFORE INSERT ON price_watch WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'price_watch.item_id: unmerged item needed'); END;
CREATE TRIGGER price_watch_item_guard_update BEFORE UPDATE OF item_id ON price_watch WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'price_watch.item_id: unmerged item needed'); END;
CREATE TRIGGER item_property_item_guard_insert BEFORE INSERT ON item_property WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'item_property.item_id: unmerged item needed'); END;
CREATE TRIGGER item_property_item_guard_update BEFORE UPDATE OF item_id ON item_property WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'item_property.item_id: unmerged item needed'); END;
CREATE TRIGGER picture_item_guard_insert BEFORE INSERT ON picture WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'picture.item_id: unmerged item needed'); END;
CREATE TRIGGER picture_item_guard_update BEFORE UPDATE OF item_id ON picture WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'picture.item_id: unmerged item needed'); END;
CREATE TRIGGER photo_item_guard_insert BEFORE INSERT ON photo WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'photo.item_id: unmerged item needed'); END;
CREATE TRIGGER photo_item_guard_update BEFORE UPDATE OF item_id ON photo WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'photo.item_id: unmerged item needed'); END;
CREATE TRIGGER identification_action_item_guard_insert BEFORE INSERT ON identification_action WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'identification_action.item_id: unmerged item needed'); END;
CREATE TRIGGER identification_action_item_guard_update BEFORE UPDATE OF item_id ON identification_action WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'identification_action.item_id: unmerged item needed'); END;
CREATE TRIGGER stock_transfer_item_guard_insert BEFORE INSERT ON stock_transfer WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'stock_transfer.item_id: unmerged item needed'); END;
CREATE TRIGGER stock_transfer_item_guard_update BEFORE UPDATE OF item_id ON stock_transfer WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'stock_transfer.item_id: unmerged item needed'); END;
CREATE TRIGGER item_link_item_guard_insert BEFORE INSERT ON item_link WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'item_link.item_id: unmerged item needed'); END;
CREATE TRIGGER item_link_item_guard_update BEFORE UPDATE OF item_id ON item_link WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'item_link.item_id: unmerged item needed'); END;
CREATE TRIGGER item_provider_status_item_guard_insert BEFORE INSERT ON item_provider_status WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'item_provider_status.item_id: unmerged item needed'); END;
CREATE TRIGGER item_provider_status_item_guard_update BEFORE UPDATE OF item_id ON item_provider_status WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'item_provider_status.item_id: unmerged item needed'); END;
CREATE TRIGGER job_item_guard_insert BEFORE INSERT ON job WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'job.item_id: unmerged item needed'); END;
CREATE TRIGGER job_item_guard_update BEFORE UPDATE OF item_id ON job WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL)
 BEGIN SELECT RAISE(ABORT,'job.item_id: unmerged item needed'); END;
-- A merge marks the item merged only after every reference moved, only into an unmerged item of
-- the same kind, and only when the merged item is local or retired by the catalogue (finding 4).
CREATE TRIGGER item_merge_guard BEFORE UPDATE OF merged_into ON item WHEN new.merged_into IS NOT NULL AND (
 (old.origin='catalogue' AND old.catalogue_retired_at IS NULL)
 OR (SELECT merged_into FROM item WHERE id=new.merged_into) IS NOT NULL
 OR (SELECT kind FROM item WHERE id=new.merged_into) IS NOT old.kind
 OR EXISTS(SELECT 1 FROM copy WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM copy_figure WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM copy_part WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM copy_part_substitute WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM stock WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM stock_part WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM wish WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM fetched_inventory WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM fetched_inventory_part WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM fetched_inventory_figure WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM instruction_file WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM set_preference WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM set_model WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM order_line WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM order_line WHERE sticker_set_item_id=old.id)
 OR EXISTS(SELECT 1 FROM allocation WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM price_observation WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM price_current WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM price_watch WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM item_property WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM picture WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM photo WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM identification_action WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM stock_transfer WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM item_link WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM item_provider_status WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM job WHERE item_id=old.id))
 BEGIN SELECT RAISE(ABORT,'merge: only a local or retired item, of the same kind, after every reference moved'); END;
-- A kind change (Q10: a BrickLink type correcting a theme guess) keeps the id. It is refused while
-- a row that needs the old kind references the item; reconcile then records
-- item_provider_status(reason='kind_differs') instead of changing the kind.
CREATE TRIGGER item_kind_guard BEFORE UPDATE OF kind ON item WHEN new.kind IS NOT old.kind AND (
 EXISTS(SELECT 1 FROM copy AS t WHERE t.item_id=old.id AND new.kind != 'set')
 OR EXISTS(SELECT 1 FROM copy_figure AS t WHERE t.item_id=old.id AND new.kind != 'minifigure')
 OR EXISTS(SELECT 1 FROM copy_part AS t WHERE t.item_id=old.id AND new.kind != 'part')
 OR EXISTS(SELECT 1 FROM copy_part_substitute AS t WHERE t.item_id=old.id AND new.kind != 'part')
 OR EXISTS(SELECT 1 FROM stock AS t WHERE t.item_id=old.id AND new.kind != t.kind)
 OR EXISTS(SELECT 1 FROM stock_part AS t WHERE t.item_id=old.id AND new.kind != 'part')
 OR EXISTS(SELECT 1 FROM wish AS t WHERE t.item_id=old.id AND new.kind != t.kind)
 OR EXISTS(SELECT 1 FROM fetched_inventory AS t WHERE t.item_id=old.id AND new.kind NOT IN ('set','minifigure'))
 OR EXISTS(SELECT 1 FROM fetched_inventory_part AS t WHERE t.item_id=old.id AND new.kind != 'part')
 OR EXISTS(SELECT 1 FROM fetched_inventory_figure AS t WHERE t.item_id=old.id AND new.kind != 'minifigure')
 OR EXISTS(SELECT 1 FROM instruction_file AS t WHERE t.item_id=old.id AND new.kind != 'set')
 OR EXISTS(SELECT 1 FROM set_preference AS t WHERE t.item_id=old.id AND new.kind != 'set')
 OR EXISTS(SELECT 1 FROM set_model AS t WHERE t.item_id=old.id AND new.kind != 'set'))
 BEGIN SELECT RAISE(ABORT,'kind change refused: the item is referenced as its current kind'); END;
CREATE TRIGGER item_redirect_guard BEFORE INSERT ON item_redirect
 WHEN (SELECT merged_into FROM item WHERE id=new.old_id) IS NOT new.new_id
 BEGIN SELECT RAISE(ABORT,'a redirect needs the merge it records'); END;

-- Not in this file, on purpose: no FTS in the collection file (catalogue search uses
-- catalogue.item_fts, numbers the user linked by hand are found through item_link_number);
-- no cross-file foreign keys (brickwork check verifies them); no runtime DDL.

-- Storage label identities survive deletion and Undo; the counter is outside receipts.
ALTER TABLE storage ADD COLUMN short_id TEXT;
CREATE UNIQUE INDEX storage_short_id ON storage(short_id);
CREATE TABLE storage_label_sequence(singleton INTEGER PRIMARY KEY CHECK(singleton=1), value INTEGER NOT NULL) STRICT;
INSERT INTO storage_label_sequence VALUES(1, (SELECT count(*) FROM storage));
WITH ranked AS (SELECT id,row_number() OVER (ORDER BY created_at,id) AS n FROM storage)
UPDATE storage SET short_id=(SELECT printf('S-%04d',n) FROM ranked WHERE ranked.id=storage.id);
CREATE TRIGGER storage_label_identity AFTER INSERT ON storage WHEN NEW.short_id IS NULL BEGIN
 UPDATE storage_label_sequence SET value=value+1 WHERE singleton=1;
 UPDATE storage SET short_id=(SELECT printf('S-%04d',value) FROM storage_label_sequence WHERE singleton=1) WHERE id=NEW.id;
END;

-- Instruction discovery, schema 4.4
CREATE TABLE instruction_search(
 job_id INTEGER PRIMARY KEY REFERENCES job(id), item_id INTEGER NOT NULL REFERENCES item(id),
 sources_tried TEXT NOT NULL DEFAULT '[]', error TEXT, updated_at TEXT NOT NULL) STRICT;
CREATE TABLE instruction_candidate(
 id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER NOT NULL REFERENCES item(id),
 search_job INTEGER NOT NULL REFERENCES job(id), source TEXT NOT NULL REFERENCES source(id),
 title TEXT NOT NULL, booklet INTEGER NOT NULL CHECK(booklet>0), booklets INTEGER NOT NULL CHECK(booklets>=booklet),
 language TEXT, region TEXT, size INTEGER CHECK(size IS NULL OR size>=0), url TEXT NOT NULL,
 file_id INTEGER REFERENCES instruction_file(id), UNIQUE(item_id,source,url)) STRICT;
CREATE INDEX instruction_candidate_search ON instruction_candidate(search_job,booklet,id);
CREATE INDEX instruction_search_item ON instruction_search(item_id);
CREATE INDEX instruction_candidate_source ON instruction_candidate(source);
CREATE INDEX instruction_candidate_file ON instruction_candidate(file_id);
CREATE TRIGGER instruction_search_item_guard_insert BEFORE INSERT ON instruction_search WHEN ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'set')
 BEGIN SELECT RAISE(ABORT,'instruction_search.item_id: unmerged set needed'); END;
CREATE TRIGGER instruction_search_item_guard_update BEFORE UPDATE OF item_id ON instruction_search WHEN ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'set')
 BEGIN SELECT RAISE(ABORT,'instruction_search.item_id: unmerged set needed'); END;
CREATE TRIGGER instruction_candidate_item_guard_insert BEFORE INSERT ON instruction_candidate WHEN ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'set')
 BEGIN SELECT RAISE(ABORT,'instruction_candidate.item_id: unmerged set needed'); END;
CREATE TRIGGER instruction_candidate_item_guard_update BEFORE UPDATE OF item_id ON instruction_candidate WHEN ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'set')
 BEGIN SELECT RAISE(ABORT,'instruction_candidate.item_id: unmerged set needed'); END;

-- Instruction discovery references must remain unmerged sets, including direct SQL changes.
CREATE TRIGGER item_instruction_merge_guard BEFORE UPDATE OF merged_into ON item
 WHEN new.merged_into IS NOT NULL AND (
 EXISTS(SELECT 1 FROM instruction_search WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM instruction_candidate WHERE item_id=old.id))
 BEGIN SELECT RAISE(ABORT,'merge: instruction references must move first'); END;
CREATE TRIGGER item_instruction_kind_guard BEFORE UPDATE OF kind ON item
 WHEN new.kind IS NOT old.kind AND new.kind != 'set' AND (
 EXISTS(SELECT 1 FROM instruction_search WHERE item_id=old.id)
 OR EXISTS(SELECT 1 FROM instruction_candidate WHERE item_id=old.id))
 BEGIN SELECT RAISE(ABORT,'kind change refused: instruction references require a set'); END;

-- Instruction thumbnails, schema 4.6
ALTER TABLE instruction_file ADD COLUMN thumbnail_path TEXT CHECK(thumbnail_path IS NULL OR (thumbnail_path LIKE 'data/instructions/%.thumb.png' AND instr(thumbnail_path,'..')=0));
ALTER TABLE instruction_file ADD COLUMN thumbnail_state TEXT CHECK(thumbnail_state IS NULL OR thumbnail_state IN ('pending','ready','failed'));

-- Who checked a copy, schema 4.7 (#489): NULL when Brick Work did (or nobody has); 'rebrickable' when a Rebrickable pull set it. Cleared by a check or mark by hand.
ALTER TABLE copy ADD COLUMN checked_by TEXT CHECK(checked_by IS NULL OR checked_by IN ('rebrickable'));

-- Where a row came from, schema 4.8 (#551). `origin` names every way a copy, a loose-stock row or a wish can arrive; a later way is one
-- INSERT in a later step (a lookup table, so no CHECK has to be rebuilt). NULL added_via: the row is older than 4.8 ("Before this release").
CREATE TABLE origin(id TEXT PRIMARY KEY NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('hand','site','file','import','channel'))) STRICT;
INSERT INTO origin(id, kind) VALUES('hand','hand'),
 ('rebrickable','site'),('brickset','site'),('bricklink','site'),('brickowl','site'),
 ('bricklink_xml','file'),('rebrickable_csv','file'),('brickset_csv','file'),('brickowl_xml','file'),('brickwork_export','file'),
 ('bricktracker','import'),
 ('api','channel'),('cli','channel'),('mcp','channel');
ALTER TABLE copy ADD COLUMN added_via TEXT REFERENCES origin(id);
ALTER TABLE stock ADD COLUMN added_via TEXT REFERENCES origin(id);
ALTER TABLE wish ADD COLUMN added_via TEXT REFERENCES origin(id);
CREATE INDEX copy_added_via ON copy(added_via);
CREATE INDEX stock_added_via ON stock(added_via);
CREATE INDEX wish_added_via ON wish(added_via);
CREATE TRIGGER copy_added_via_fixed BEFORE UPDATE OF added_via ON copy WHEN old.added_via IS NOT new.added_via
 BEGIN SELECT RAISE(ABORT,'added_via never changes'); END;
CREATE TRIGGER stock_added_via_fixed BEFORE UPDATE OF added_via ON stock WHEN old.added_via IS NOT new.added_via
 BEGIN SELECT RAISE(ABORT,'added_via never changes'); END;
CREATE TRIGGER wish_added_via_fixed BEFORE UPDATE OF added_via ON wish WHEN old.added_via IS NOT new.added_via
 BEGIN SELECT RAISE(ABORT,'added_via never changes'); END;
-- Last synced from: one row per site and list a row was matched to at a sync (a set in two lists has two). list_key '' is the site's
-- collection as a whole (no list); list_name is the site's name for the list as last read (#531). A run's receipt keeps the rows it changed.
CREATE TABLE synced_from(
 id INTEGER PRIMARY KEY AUTOINCREMENT,                 -- never reused: an Undo puts a dropped row back under its id
 copy_id TEXT REFERENCES copy(id), stock_id TEXT REFERENCES stock(id), wish_id TEXT REFERENCES wish(id),
 site TEXT NOT NULL REFERENCES origin(id),
 list_key TEXT NOT NULL DEFAULT '', list_name TEXT,
 synced_at TEXT NOT NULL,
 CHECK((copy_id IS NOT NULL) + (stock_id IS NOT NULL) + (wish_id IS NOT NULL) = 1)) STRICT;
CREATE UNIQUE INDEX synced_from_key ON synced_from(coalesce(copy_id,''), coalesce(stock_id,''), coalesce(wish_id,''), site, list_key);
CREATE INDEX synced_from_copy ON synced_from(copy_id);
CREATE INDEX synced_from_stock ON synced_from(stock_id);
CREATE INDEX synced_from_wish ON synced_from(wish_id);
CREATE INDEX synced_from_site ON synced_from(site, list_key);

-- Your own rating and priority, schema 4.9 (#690): a copy's stars (1 to 5) and a wish's priority (1 to 999, 1 highest). NULL: not set; every row older than 4.9 stays NULL.
ALTER TABLE copy ADD COLUMN rating INTEGER;
ALTER TABLE wish ADD COLUMN priority INTEGER;
-- Brick Owl is a source like the other three sites, so its calls count against a daily budget (#522). Idempotent; a user's enabled=0 stays.
INSERT OR IGNORE INTO source(id,name,kind,enabled) VALUES('brickowl','Brick Owl','api',1);

-- 3D set models, schema 4.10 (#1099): LDraw OMR 3D models fetched and converted per set.
CREATE TABLE set_model(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 item_id INTEGER NOT NULL REFERENCES item(id),
 position INTEGER NOT NULL DEFAULT 0 CHECK(position>=0),
 omr_file TEXT,
 omr_url TEXT,
 title TEXT,
 flags TEXT DEFAULT '[]' CHECK(flags IS NULL OR (json_valid(flags) AND json_type(flags)='array')),
 author TEXT,
 licence TEXT,
 source_path TEXT CHECK(source_path IS NULL OR (source_path LIKE 'data/models/%' AND source_path NOT LIKE '%..%' AND rtrim(source_path, char(9,10,11,12,13,32)) NOT LIKE '%/')),
 glb_path TEXT CHECK(glb_path IS NULL OR (glb_path LIKE 'data/models/%' AND glb_path NOT LIKE '%..%' AND rtrim(glb_path, char(9,10,11,12,13,32)) NOT LIKE '%/')),
 state TEXT NOT NULL CHECK(state IN ('none','found','pending','ready','failed')),
 converter_version TEXT,
 library_version TEXT,
 triangles INTEGER CHECK(triangles IS NULL OR triangles>=0),
 fetched_at TEXT NOT NULL,
 converted_at TEXT,
 CHECK((state='none') = (omr_file IS NULL)),
 CHECK(state!='pending' OR source_path IS NOT NULL),
 CHECK(state!='ready' OR (source_path IS NOT NULL AND glb_path IS NOT NULL))) STRICT;
CREATE UNIQUE INDEX set_model_omr ON set_model(item_id, omr_file) WHERE omr_file IS NOT NULL;
CREATE UNIQUE INDEX set_model_none ON set_model(item_id) WHERE state='none';
CREATE INDEX set_model_item ON set_model(item_id, position, id);
CREATE TRIGGER set_model_item_guard_insert BEFORE INSERT ON set_model WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'set')
 BEGIN SELECT RAISE(ABORT,'set_model.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER set_model_item_guard_update BEFORE UPDATE OF item_id ON set_model WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'set')
 BEGIN SELECT RAISE(ABORT,'set_model.item_id: unmerged item of the right kind needed'); END;

-- Stand-ins on a copy's part line, schema 4.11 (#1508): loose stock of the same part in another colour covering missing pieces.
CREATE TABLE copy_part_substitute(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 copy_part_id INTEGER NOT NULL REFERENCES copy_part(id),
 item_id INTEGER NOT NULL REFERENCES item(id),
 color_id INTEGER NOT NULL REFERENCES color(id),
 quantity INTEGER NOT NULL CHECK(quantity>0),
 UNIQUE(copy_part_id, item_id, color_id)) STRICT;
CREATE INDEX copy_part_substitute_item ON copy_part_substitute(item_id, color_id);
CREATE INDEX copy_part_substitute_color ON copy_part_substitute(color_id);
-- The stand-in's source stock row, schema 4.12 (#1649): NULL for a row taken before this step. The same ALTER and index the 4.11 to 4.12 upgrade runs (brickwork/store4/connect.py UPGRADES).
ALTER TABLE copy_part_substitute ADD COLUMN source_stock_id TEXT REFERENCES stock(id);
CREATE INDEX copy_part_substitute_source ON copy_part_substitute(source_stock_id);
CREATE TRIGGER copy_part_substitute_item_guard_insert BEFORE INSERT ON copy_part_substitute WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'part')
 BEGIN SELECT RAISE(ABORT,'copy_part_substitute.item_id: unmerged item of the right kind needed'); END;
CREATE TRIGGER copy_part_substitute_item_guard_update BEFORE UPDATE OF item_id ON copy_part_substitute WHEN new.item_id IS NOT NULL AND ((SELECT merged_into FROM item WHERE id=new.item_id) IS NOT NULL OR (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'part')
 BEGIN SELECT RAISE(ABORT,'copy_part_substitute.item_id: unmerged item of the right kind needed'); END;

-- Build state and lending, schema 4.13 (#1819): what a copy is right now (NULL: not set; sealed comes from completeness and is never stored) and the parts a parted-out copy has lent. The same statements the 4.12 to 4.13 upgrade runs (brickwork/store4/connect.py UPGRADES).
ALTER TABLE copy ADD COLUMN build_state TEXT
  CHECK(build_state IS NULL OR build_state IN ('built','in_progress','disassembled','parted_out'));

CREATE TABLE copy_lending(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 copy_part_id INTEGER NOT NULL REFERENCES copy_part(id),    -- the donor's line
 quantity INTEGER NOT NULL CHECK(quantity>0),
 to_copy_part_id INTEGER REFERENCES copy_part(id),          -- the line it fills
 to_stock_id TEXT REFERENCES stock(id),                     -- or loose stock
 lent_at TEXT NOT NULL,
 ended_at TEXT,
 ended_as TEXT CHECK(ended_as IS NULL OR ended_as IN ('returned','not_coming_back')),
 CHECK((to_copy_part_id IS NULL) != (to_stock_id IS NULL)),
 CHECK((ended_at IS NULL) = (ended_as IS NULL))) STRICT;
CREATE INDEX copy_lending_open ON copy_lending(copy_part_id) WHERE ended_at IS NULL;
CREATE INDEX copy_lending_line ON copy_lending(copy_part_id);
CREATE INDEX copy_lending_to_part ON copy_lending(to_copy_part_id);
CREATE INDEX copy_lending_to_stock ON copy_lending(to_stock_id);

-- A lending is open only on a live line of a live, parted-out copy, never for more than the line has, and only to a live line of another copy or to loose stock.
CREATE TRIGGER copy_lending_open_insert BEFORE INSERT ON copy_lending WHEN new.ended_at IS NULL AND NOT EXISTS(
 SELECT 1 FROM copy_part p JOIN copy c ON c.id=p.copy_id
 WHERE p.id=new.copy_part_id AND p.retired_at IS NULL AND p.is_spare=0 AND p.copy_figure_id IS NULL
 AND c.archived_at IS NULL AND c.build_state='parted_out' AND c.completeness IS NOT 'sealed'
 AND (new.to_copy_part_id IS NULL OR EXISTS(SELECT 1 FROM copy_part t WHERE t.id=new.to_copy_part_id AND t.retired_at IS NULL AND t.copy_id!=p.copy_id))
 AND p.missing+new.quantity+(SELECT coalesce(sum(l.quantity),0) FROM copy_lending l
  WHERE l.copy_part_id=p.id AND l.ended_at IS NULL)<=p.quantity)
 BEGIN SELECT RAISE(ABORT,'The donor no longer has these parts'); END;
CREATE TRIGGER copy_lending_open_update BEFORE UPDATE ON copy_lending WHEN new.ended_at IS NULL AND NOT EXISTS(
 SELECT 1 FROM copy_part p JOIN copy c ON c.id=p.copy_id
 WHERE p.id=new.copy_part_id AND p.retired_at IS NULL AND p.is_spare=0 AND p.copy_figure_id IS NULL
 AND c.archived_at IS NULL AND c.build_state='parted_out' AND c.completeness IS NOT 'sealed'
 AND (new.to_copy_part_id IS NULL OR EXISTS(SELECT 1 FROM copy_part t WHERE t.id=new.to_copy_part_id AND t.retired_at IS NULL AND t.copy_id!=p.copy_id))
 AND p.missing+new.quantity+(SELECT coalesce(sum(l.quantity),0) FROM copy_lending l
  WHERE l.copy_part_id=p.id AND l.ended_at IS NULL AND l.id!=old.id)<=p.quantity)
 BEGIN SELECT RAISE(ABORT,'The donor no longer has these parts'); END;
-- The donor stays live, parted out and not sealed while parts are lent.
CREATE TRIGGER copy_lending_donor_guard BEFORE UPDATE OF archived_at, build_state, completeness ON copy
 WHEN (new.archived_at IS NOT NULL OR new.build_state IS NOT 'parted_out' OR new.completeness IS 'sealed')
 AND EXISTS(SELECT 1 FROM copy_part p JOIN copy_lending l ON l.copy_part_id=p.id AND l.ended_at IS NULL WHERE p.copy_id=old.id)
 BEGIN SELECT RAISE(ABORT,'Parts of this copy are lent · return them first'); END;
-- A lent line keeps its lent pieces; a line on either side of an open lending is not retired.
CREATE TRIGGER copy_lending_line_guard BEFORE UPDATE OF quantity, missing, retired_at ON copy_part
 WHEN (new.retired_at IS NOT NULL AND EXISTS(SELECT 1 FROM copy_lending WHERE to_copy_part_id=old.id AND ended_at IS NULL))
 OR (EXISTS(SELECT 1 FROM copy_lending WHERE copy_part_id=old.id AND ended_at IS NULL)
  AND (new.retired_at IS NOT NULL OR new.missing+(SELECT sum(quantity) FROM copy_lending
   WHERE copy_part_id=old.id AND ended_at IS NULL)>new.quantity))
 BEGIN SELECT RAISE(ABORT,'Parts of this line are lent · return them first'); END;

-- Own models, schema 4.14 (#1554): a model from the user's own file is a set_model row with origin 'own', keyed in omr_file by 'own/' and the sha256 of the uploaded bytes. The same statements the 4.13 to 4.14 upgrade runs (brickwork/store4/connect.py UPGRADES).
ALTER TABLE set_model ADD COLUMN origin TEXT NOT NULL DEFAULT 'omr' CHECK(CASE origin WHEN 'own' THEN omr_file IS NOT NULL AND length(omr_file)=68 AND length(CAST(omr_file AS BLOB))=68 AND substr(omr_file,1,4)='own/' AND substr(omr_file,5) NOT GLOB '*[^0-9a-f]*' AND omr_url IS NULL WHEN 'omr' THEN omr_file IS NULL OR substr(omr_file,1,4)!='own/' ELSE 0 END);
ALTER TABLE set_model ADD COLUMN link TEXT CHECK(link IS NULL OR origin='own');
ALTER TABLE set_model ADD COLUMN file_name TEXT CHECK(CASE origin WHEN 'own' THEN file_name IS NOT NULL AND trim(file_name, char(9,10,11,12,13,32))!='' ELSE file_name IS NULL END);
ALTER TABLE set_model ADD COLUMN removed_at TEXT CHECK(removed_at IS NULL OR origin='own');

-- Custom sets, schema 4.15 (#13): sets no catalogue knows, with the user's own number, versions of their parts list and the lines as read. The same statements the 4.14 to 4.15 upgrade runs (brickwork/store4/custom_items.sql).
-- Items that no catalogue knows. The number is the user's own.
-- That the item must be a set is said only in the two *_set_only triggers.
CREATE TABLE custom_item(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 item_id INTEGER NOT NULL UNIQUE REFERENCES item(id),
 number TEXT NOT NULL COLLATE NOCASE CHECK(number=trim(number, char(9,10,11,12,13,32,160)) AND length(number) BETWEEN 1 AND 40),
 is_own INTEGER NOT NULL DEFAULT 0 CHECK(is_own IN (0,1)),   -- 1: the user's own design (BW-)
 designer TEXT, link TEXT, licence TEXT,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL, archived_at TEXT) STRICT;
CREATE UNIQUE INDEX custom_item_number ON custom_item(number) WHERE archived_at IS NULL;

CREATE TABLE custom_item_version(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 item_id INTEGER NOT NULL REFERENCES custom_item(item_id),
 seq INTEGER NOT NULL CHECK(seq>0),
 is_latest INTEGER NOT NULL DEFAULT 1 CHECK(is_latest IN (0,1)),
 made_from TEXT NOT NULL CHECK(made_from IN ('file','edit')),
 format TEXT, file_name TEXT,          -- the code owns the list of formats
 digest TEXT NOT NULL,                 -- over the lines as read, before matching
 created_at TEXT NOT NULL,
 UNIQUE(item_id, seq)) STRICT;
CREATE UNIQUE INDEX custom_item_version_latest ON custom_item_version(item_id) WHERE is_latest=1;

-- One line of the file, as read, with what the app made of it.
-- matched: counts. inferred: found but not confirmed, does not count. unmatched: nothing found.
CREATE TABLE custom_item_line(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 version_id INTEGER NOT NULL REFERENCES custom_item_version(id),
 position INTEGER NOT NULL CHECK(position>=0),
 raw_provider TEXT NOT NULL,           -- bricklink, rebrickable, ldraw or hand, checked by the code
 raw_type TEXT, raw_no TEXT NOT NULL, raw_color TEXT NOT NULL DEFAULT '', raw_name TEXT,
 quantity INTEGER NOT NULL CHECK(quantity>0),
 is_spare INTEGER NOT NULL DEFAULT 0 CHECK(is_spare IN (0,1)),
 item_id INTEGER REFERENCES item(id),
 color_id INTEGER REFERENCES color(id),  -- 1 (no colour) for a minifigure
 state TEXT NOT NULL CHECK(state IN ('matched','inferred','unmatched')),
 CHECK((item_id IS NULL) = (color_id IS NULL)),
 CHECK((state='unmatched') = (item_id IS NULL)),
 UNIQUE(version_id, position)) STRICT;
CREATE INDEX custom_item_line_item ON custom_item_line(item_id, color_id);
CREATE INDEX custom_item_line_color ON custom_item_line(color_id);
CREATE INDEX custom_item_line_open ON custom_item_line(version_id) WHERE state!='matched';

-- NULL on a copy of a custom set: it has no parts list yet. inventory_source stays 'none'.
ALTER TABLE copy ADD COLUMN custom_version_id INTEGER REFERENCES custom_item_version(id);
CREATE INDEX copy_custom_version ON copy(custom_version_id);

CREATE TRIGGER custom_item_guard_insert BEFORE INSERT ON custom_item
 WHEN NOT EXISTS(SELECT 1 FROM item WHERE id=new.item_id AND origin='local' AND born_provider IS NULL AND merged_into IS NULL)
 BEGIN SELECT RAISE(ABORT,'custom_item.item_id: unmerged local item without a provider number needed'); END;
CREATE TRIGGER custom_item_guard_update BEFORE UPDATE OF item_id ON custom_item
 WHEN new.item_id IS NOT old.item_id
 BEGIN SELECT RAISE(ABORT,'custom_item.item_id: never changes'); END;
CREATE TRIGGER custom_item_set_only_insert BEFORE INSERT ON custom_item
 WHEN (SELECT kind FROM item WHERE id=new.item_id) IS NOT 'set'
 BEGIN SELECT RAISE(ABORT,'custom_item.item_id: set needed'); END;
CREATE TRIGGER custom_item_copies_insert BEFORE INSERT ON custom_item
 WHEN EXISTS(SELECT 1 FROM copy WHERE item_id=new.item_id AND inventory_source!='none')
 BEGIN SELECT RAISE(ABORT,'custom_item.item_id: a copy of this set has another parts list'); END;
CREATE TRIGGER item_custom_set_only BEFORE UPDATE OF kind ON item
 WHEN new.kind IS NOT old.kind AND new.kind!='set' AND EXISTS(SELECT 1 FROM custom_item WHERE item_id=old.id)
 BEGIN SELECT RAISE(ABORT,'kind change refused: a custom item is a set'); END;

-- Undo and unmerge write every column back, so these two compare values.
CREATE TRIGGER custom_item_version_fixed BEFORE UPDATE OF item_id, seq, made_from, format, file_name, digest, created_at ON custom_item_version
 WHEN new.item_id IS NOT old.item_id OR new.seq IS NOT old.seq OR new.made_from IS NOT old.made_from OR new.digest IS NOT old.digest
  OR new.format IS NOT old.format OR new.file_name IS NOT old.file_name OR new.created_at IS NOT old.created_at
 BEGIN SELECT RAISE(ABORT,'custom_item_version: only is_latest changes'); END;
CREATE TRIGGER custom_item_line_fixed
 BEFORE UPDATE OF version_id, position, raw_provider, raw_type, raw_no, raw_color, raw_name, quantity, is_spare ON custom_item_line
 WHEN new.version_id IS NOT old.version_id OR new.position IS NOT old.position OR new.raw_provider IS NOT old.raw_provider
  OR new.raw_type IS NOT old.raw_type OR new.raw_no IS NOT old.raw_no OR new.raw_color IS NOT old.raw_color
  OR new.raw_name IS NOT old.raw_name OR new.quantity IS NOT old.quantity OR new.is_spare IS NOT old.is_spare
 BEGIN SELECT RAISE(ABORT,'custom_item_line: only the match changes, a new quantity is a new version'); END;
CREATE TRIGGER custom_item_line_item_guard_insert BEFORE INSERT ON custom_item_line
 WHEN new.item_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM item WHERE id=new.item_id AND merged_into IS NULL AND kind IN ('part','minifigure'))
 BEGIN SELECT RAISE(ABORT,'custom_item_line.item_id: unmerged part or minifigure needed'); END;
CREATE TRIGGER custom_item_line_item_guard_update BEFORE UPDATE OF item_id ON custom_item_line
 WHEN new.item_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM item WHERE id=new.item_id AND merged_into IS NULL AND kind IN ('part','minifigure'))
 BEGIN SELECT RAISE(ABORT,'custom_item_line.item_id: unmerged part or minifigure needed'); END;

CREATE TRIGGER copy_custom_version_insert BEFORE INSERT ON copy
 WHEN (new.custom_version_id IS NOT NULL AND (new.inventory_source!='none'
   OR NOT EXISTS(SELECT 1 FROM custom_item_version WHERE id=new.custom_version_id AND item_id=new.item_id)))
  OR (new.inventory_source!='none' AND EXISTS(SELECT 1 FROM custom_item WHERE item_id=new.item_id))
 BEGIN SELECT RAISE(ABORT,'copy.custom_version_id: a version of this custom item and no other parts list needed'); END;
CREATE TRIGGER copy_custom_version_update BEFORE UPDATE OF custom_version_id, item_id, inventory_source ON copy
 WHEN (new.custom_version_id IS NOT NULL AND (new.inventory_source!='none'
   OR NOT EXISTS(SELECT 1 FROM custom_item_version WHERE id=new.custom_version_id AND item_id=new.item_id)))
  OR (new.inventory_source!='none' AND EXISTS(SELECT 1 FROM custom_item WHERE item_id=new.item_id))
 BEGIN SELECT RAISE(ABORT,'copy.custom_version_id: a version of this custom item and no other parts list needed'); END;

CREATE TRIGGER item_custom_merge_guard BEFORE UPDATE OF merged_into ON item
 WHEN new.merged_into IS NOT NULL AND (
  EXISTS(SELECT 1 FROM custom_item WHERE item_id IN (old.id, new.merged_into))
  OR EXISTS(SELECT 1 FROM custom_item_line WHERE item_id=old.id))
 BEGIN SELECT RAISE(ABORT,'merge: not with a custom item, and its lines must move first'); END;
CREATE TRIGGER item_custom_line_kind_guard BEFORE UPDATE OF kind ON item
 WHEN new.kind IS NOT old.kind AND EXISTS(SELECT 1 FROM custom_item_line WHERE item_id=old.id)
 BEGIN SELECT RAISE(ABORT,'kind change refused: a custom parts list uses the item'); END;
CREATE TRIGGER item_custom_born_guard BEFORE UPDATE OF born_provider ON item
 WHEN new.born_provider IS NOT NULL AND EXISTS(SELECT 1 FROM custom_item WHERE item_id=old.id)
 BEGIN SELECT RAISE(ABORT,'a custom item gets no provider number'); END;

-- Instruction folder, schema 4.16 (#1458): the PDFs found in the mounted instruction folder, by their path in it. The same statements the 4.15 to 4.16 upgrade runs.
-- A linked file names its instruction_file row in file_id; the real file is found only through this table. ignored_at: set aside by the user; missing_at: not found by the last complete scan.
CREATE TABLE instruction_folder_file(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 path TEXT NOT NULL UNIQUE CHECK('/'||path||'/' NOT LIKE '%//%' AND '/'||path||'/' NOT LIKE '%/./%' AND '/'||path||'/' NOT LIKE '%/../%'),  -- relative to the folder: no empty, `.` or `..` part
 size INTEGER NOT NULL CHECK(size>=0),
 mtime_ns INTEGER NOT NULL,
 file_id INTEGER UNIQUE REFERENCES instruction_file(id),
 ignored_at TEXT, missing_at TEXT) STRICT;

-- Saved views, schema 4.17 (#2016): saved searches and filters for the collection lists. The same statements the 4.16 to 4.17 upgrade runs.
-- Filters keep storage, place, lot, flag and tag by id. Live names are unique without regard to case (including non-ASCII): the core checks casefold() in the write transaction; the unique index on the exact name is the backstop. No count is stored.
CREATE TABLE saved_view(
 id TEXT PRIMARY KEY NOT NULL,
 name TEXT NOT NULL CHECK(name=trim(name, char(9,10,11,12,13,32,160)) AND length(name) BETWEEN 1 AND 60),
 query TEXT NOT NULL DEFAULT '',
 filters TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(filters) AND json_type(filters)='object'),
 sort TEXT NOT NULL,
 direction TEXT NOT NULL CHECK(direction IN ('asc','desc')),
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL, archived_at TEXT) STRICT;
CREATE UNIQUE INDEX saved_view_name ON saved_view(name) WHERE archived_at IS NULL;

-- Kept duplicates, schema 4.18 (#2052): the number of live copies of the set when the person chose to keep them all (NULL: no choice). It holds only while every live copy has it and it equals their number. The same statement the 4.17 to 4.18 upgrade runs (brickwork/store4/connect.py UPGRADES).
ALTER TABLE copy ADD COLUMN kept_copies INTEGER
  CHECK(kept_copies IS NULL OR kept_copies>=2);
