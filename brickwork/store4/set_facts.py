"""Facts about sets, worked out when the catalogue is built (#2112): the table `set_fact`.

A set's own side is read narrowly (latest live list, no spares), "another set has it" widely (every live version, spares and the parts of
its figures), so in doubt a fact is missing and never false. All work is in SQL; the temp tables are named `tmp_*`."""
from .seeds import NO_COLOUR, UNKNOWN_COLOUR

STICKERS = 'Stickers'                 # the part category of sticker sheets
TABLES = (
    # one row per live inventory that holds something for a live set: a set's own, or a figure's over all sets that have the figure
    ('tmp_holder', 'inventory_id INTEGER PRIMARY KEY, low INTEGER, high INTEGER, year INTEGER, unknown INTEGER', ''),
    ('tmp_own', 'set_id INTEGER PRIMARY KEY, inventory_id INTEGER, year INTEGER', ''),                  # the latest live list of each set
    ('tmp_figure', 'item_id INTEGER PRIMARY KEY, low INTEGER, high INTEGER, year INTEGER, unknown INTEGER', ''),
    ('tmp_pair', 'item_id INTEGER, color_id INTEGER, low INTEGER, high INTEGER, year INTEGER, unknown INTEGER, '
                 'PRIMARY KEY(item_id, color_id)', ' WITHOUT ROWID'),
    ('tmp_part', 'item_id INTEGER PRIMARY KEY, year INTEGER, unknown INTEGER, low INTEGER, high INTEGER', ''),
    ('tmp_rank', 'item_id INTEGER PRIMARY KEY, rank INTEGER NOT NULL UNIQUE, sticker INTEGER', ''),      # the order of example parts
)
# One integer per (part, colour): the part's rank, then real colours (id>2) first, then the lowest colour id.
PACKED = f'r.rank*4000000000 + (p.color_id IN ({NO_COLOUR}, {UNKNOWN_COLOUR}))*2000000000 + p.color_id'


def write_set_facts(db):
    """Fill `set_fact` from the loaded tables. Runs in the caller's transaction."""
    for name, columns, options in TABLES:
        db.execute(f'CREATE TEMP TABLE {name}({columns}){options}')
    _holders(db)
    _parts(db)
    _only_part(db)
    _only_color(db)
    _only_figure(db)
    _new_part(db)
    _largest_in_theme(db)
    for name, _, _ in TABLES:
        db.execute(f'DROP TABLE temp.{name}')


def _holders(db):
    """Who holds something: the sets' live inventories, then those of the figures in them. A year <= 0 is unknown."""
    db.execute("""INSERT INTO temp.tmp_holder
                  SELECT v.id, i.id, i.id, CASE WHEN i.year>0 THEN i.year END, CASE WHEN i.year>0 THEN 0 ELSE 1 END
                  FROM item i JOIN inventory v ON v.item_id=i.id AND v.retired_at IS NULL
                  WHERE i.born_namespace='sets' AND i.retired_at IS NULL""")
    db.execute("""INSERT INTO temp.tmp_own
                  SELECT v.item_id, v.id, h.year FROM temp.tmp_holder h JOIN inventory v ON v.id=h.inventory_id WHERE v.is_latest=1""")
    db.execute("""INSERT INTO temp.tmp_figure
                  SELECT f.item_id, min(h.low), max(h.high), min(h.year), max(h.unknown)
                  FROM temp.tmp_holder h CROSS JOIN inventory_figure f ON f.inventory_id=h.inventory_id
                  GROUP BY f.item_id""")
    db.execute("""INSERT INTO temp.tmp_holder
                  SELECT v.id, g.low, g.high, g.year, g.unknown
                  FROM temp.tmp_figure g JOIN inventory v ON v.item_id=g.item_id AND v.retired_at IS NULL""")


def _parts(db):
    """Per (part, colour) and per part: the sets that hold it; and the example order of the parts."""
    # a covering scan of the index in group order, so nothing is sorted
    db.execute("""INSERT INTO temp.tmp_pair
                  SELECT p.item_id, p.color_id, min(h.low), max(h.high), min(h.year), max(h.unknown)
                  FROM inventory_part p INDEXED BY inventory_part_item CROSS JOIN temp.tmp_holder h ON h.inventory_id=p.inventory_id
                  GROUP BY p.item_id, p.color_id""")
    db.execute('INSERT INTO temp.tmp_part SELECT item_id, min(year), max(unknown), min(low), max(high) FROM temp.tmp_pair GROUP BY item_id')
    # unprinted before printed, numbers that start with a digit first, then by number
    db.execute("""INSERT INTO temp.tmp_rank
                  SELECT t.item_id, row_number() OVER (ORDER BY
                             EXISTS(SELECT 1 FROM part_relationship x WHERE x.child_item_id=t.item_id AND x.rel_type IN ('P','T')),
                             i.born_key NOT GLOB '[0-9]*', CAST(i.born_key AS INTEGER), i.born_key),
                         coalesce(c.name=?1, 0)
                  FROM temp.tmp_part t JOIN item i ON i.id=t.item_id LEFT JOIN part_category c ON c.id=i.category_id""", (STICKERS,))


def _only_figure(db):
    """Figures of the own side that no other set holds; the example is the lowest number."""
    db.execute("""INSERT INTO set_fact(item_id, fact, count, example_item_id)
                  SELECT a.set_id, 'only_figure', a.n, i.id
                  FROM (SELECT o.set_id, count(*) AS n, min(m.born_key) AS lowest
                        FROM temp.tmp_figure g CROSS JOIN temp.tmp_own o ON o.set_id=g.low
                        CROSS JOIN inventory_figure f ON f.inventory_id=o.inventory_id AND f.item_id=g.item_id
                        CROSS JOIN item m ON m.id=g.item_id
                        WHERE g.low=g.high
                        GROUP BY o.set_id) a
                  JOIN item i ON i.born_provider='rebrickable' AND i.born_namespace='minifigs' AND i.born_key=a.lowest""")


def _only_part(db):
    """Parts of the own side that no other set holds in any colour; no sticker sheets, and no own lines in "no colour"."""
    db.execute(f"""INSERT INTO set_fact(item_id, fact, count, example_item_id, example_color_id)
                   SELECT a.set_id, 'only_part', a.n, e.item_id, a.best % 2000000000
                   FROM (SELECT o.set_id, count(DISTINCT p.item_id) AS n, min({PACKED}) AS best
                         FROM temp.tmp_part t CROSS JOIN temp.tmp_own o ON o.set_id=t.low
                         CROSS JOIN inventory_part p ON p.inventory_id=o.inventory_id AND p.item_id=t.item_id AND p.is_spare=0
                         CROSS JOIN temp.tmp_rank r ON r.item_id=p.item_id
                         WHERE t.low=t.high AND p.color_id<>{NO_COLOUR} AND r.sticker=0
                         GROUP BY o.set_id) a
                   JOIN temp.tmp_rank e ON e.rank=a.best / 4000000000""")


def _only_color(db):
    """(Part, colour) pairs of the own side that no other set holds, of a part that another set holds in another real colour.

    Not without a colour, and no sticker sheets."""
    db.execute(f"""INSERT INTO set_fact(item_id, fact, count, example_item_id, example_color_id)
                   SELECT a.set_id, 'only_color', a.n, e.item_id, a.best % 2000000000
                   FROM (SELECT o.set_id, count(*) AS n, min({PACKED}) AS best
                         FROM temp.tmp_pair q CROSS JOIN temp.tmp_own o ON o.set_id=q.low
                         CROSS JOIN inventory_part p ON p.inventory_id=o.inventory_id AND p.item_id=q.item_id AND p.color_id=q.color_id
                                                        AND p.is_spare=0
                         CROSS JOIN temp.tmp_rank r ON r.item_id=p.item_id
                         WHERE q.low=q.high AND q.color_id NOT IN ({NO_COLOUR}, {UNKNOWN_COLOUR}) AND r.sticker=0
                               AND EXISTS(SELECT 1 FROM temp.tmp_pair x WHERE x.item_id=q.item_id
                                          AND x.color_id NOT IN ({NO_COLOUR}, {UNKNOWN_COLOUR}) AND (x.low<>q.low OR x.high<>q.low))
                         GROUP BY o.set_id) a
                   JOIN temp.tmp_rank e ON e.rank=a.best / 4000000000""")


def _new_part(db):
    """Parts of the own side whose first year over all holders is the set's year, and that no holder of unknown year has.

    No sticker sheets, and no own lines in "no colour"; the holders count in every colour. The example is a part that another set
    holds too, when there is one."""
    db.execute(f"""INSERT INTO set_fact(item_id, fact, count, example_item_id, example_color_id)
                   SELECT a.set_id, 'new_part', a.n, e.item_id, a.best % 2000000000
                   FROM (SELECT o.set_id, count(DISTINCT p.item_id) AS n, min((t.low=t.high)*1000000000000000000 + {PACKED}) AS best
                         FROM temp.tmp_own o CROSS JOIN inventory_part p ON p.inventory_id=o.inventory_id AND p.is_spare=0
                         CROSS JOIN temp.tmp_part t ON t.item_id=p.item_id
                         CROSS JOIN temp.tmp_rank r ON r.item_id=p.item_id
                         WHERE t.unknown=0 AND t.year=o.year AND p.color_id<>{NO_COLOUR} AND r.sticker=0
                         GROUP BY o.set_id) a
                   JOIN temp.tmp_rank e ON e.rank=a.best % 1000000000000000000 / 4000000000""")


def _largest_in_theme(db):
    """The one set with the most parts of its theme and year, among at least three."""
    db.execute("""INSERT INTO set_fact(item_id, fact, count)
                  WITH competitor AS (
                      SELECT i.id, i.theme_id, i.year, i.num_parts, coalesce(v.part_lines+v.figure_lines, 0)>0 AS listed
                      FROM item i LEFT JOIN inventory v ON v.item_id=i.id AND v.is_latest=1 AND v.retired_at IS NULL
                      WHERE i.born_namespace='sets' AND i.retired_at IS NULL AND i.num_parts>0 AND i.year>0 AND i.theme_id IS NOT NULL
                            AND coalesce(v.set_lines, 0)=0),
                  placed AS (
                      SELECT id, num_parts, listed, count(*) OVER (PARTITION BY theme_id, year) AS competitors,
                             rank() OVER (PARTITION BY theme_id, year ORDER BY num_parts DESC) AS place,
                             count(*) OVER (PARTITION BY theme_id, year, num_parts) AS level
                      FROM competitor)
                  SELECT id, 'largest_in_theme', num_parts FROM placed WHERE competitors>=3 AND place=1 AND level=1 AND listed""")
