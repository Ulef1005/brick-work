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
