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
