"""The facts about one set (#2113), read from the table `set_fact` that the catalogue build fills (`store4.set_facts`, ADR 0070)."""
from ..store4.connect import has_catalogue

KINDS = ('only_part', 'only_color', 'only_figure', 'new_part', 'largest_in_theme')      # the order of an answer: what is unique first
SHOWN = 4                                                                                # an answer holds at most this many
# One search of `set_fact` by its primary key; the year and theme are the set's own. A year of 0 or less is unknown.
SQL = """SELECT f.fact, f.count, f.example_item_id, f.example_color_id, CASE WHEN i.year>0 THEN i.year END AS year, t.name AS theme
         FROM catalogue.set_fact f CROSS JOIN catalogue.item i ON i.id=f.item_id LEFT JOIN catalogue.theme t ON t.id=i.theme_id
         WHERE f.item_id=? AND i.kind='set'"""


def facts_of(db, item_id):
    """`[{kind, count, example_item_id, example_color_id, year, theme, source}]` of an item: the first `SHOWN` of its facts in the order
    of `KINDS`; [] when nothing applies. None when there is no catalogue, or an older one without the table. Only `only_color` names a colour, and
    `largest_in_theme` names no item, whatever a catalogue from outside holds. Only a set has facts."""
    if not has_catalogue(db) or db.execute("SELECT 1 FROM catalogue.sqlite_master WHERE type='table' AND name='set_fact'").fetchone() is None:
        return None
    rows = sorted(db.execute(SQL, (item_id,)).fetchall(), key=lambda r: KINDS.index(r['fact']))[:SHOWN]
    return [{'kind': r['fact'], 'count': r['count'], 'example_item_id': None if r['fact'] == 'largest_in_theme' else r['example_item_id'],
             'example_color_id': r['example_color_id'] if r['fact'] == 'only_color' else None, 'year': r['year'], 'theme': r['theme'],
             'source': 'catalogue'} for r in rows]
