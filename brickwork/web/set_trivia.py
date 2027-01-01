"""The Trivia lines of a set's page (#2114): the facts of `core.set_facts` with the names the page shows, then the researched ones of
`core.trivia_file` (#2115)."""
import json

from ..core import collection, set_facts, trivia_file

LIMIT = 4
RESEARCHED_LIMIT = 3
# One statement for all names: the collection's own row comes first, then the catalogue's.
NAMES = """SELECT 0 AS layer, id, name FROM main.item WHERE id IN (SELECT value FROM json_each(?))
           UNION ALL SELECT 1, id, name FROM catalogue.item WHERE id IN (SELECT value FROM json_each(?))
           ORDER BY layer"""


def _has_sentence(fact):
    """Whether the page has words for this fact: the year and theme that its sentence names must be known."""
    if fact['kind'] in ('only_part', 'only_color', 'only_figure'):
        return True
    if fact['kind'] == 'new_part':
        return bool(fact['year'])
    return fact['kind'] == 'largest_in_theme' and bool(fact['year']) and bool(fact['theme'])


def _names(db, ids):
    """`{id: name}` of the items that have one."""
    names = {}
    if ids:
        asked = json.dumps(ids)
        for row in db.execute(NAMES, (asked, asked)):
            if row['name']:
                names.setdefault(row['id'], row['name'])
    return names


def lines(db, item_id):
    """The lines for the page: first `[{kind, count, year, theme, item, colour}]` in the order of `facts_of`, at most `LIMIT`; `item` and
    `colour` are names, None when there is no example or it is not found. Then `[{kind: 'researched', text, source, host}]` in the order of
    the user's file, at most `RESEARCHED_LIMIT`: they stand also when the catalogue has nothing to say."""
    researched = (trivia_file.facts_for(db, item_id) or [])[:RESEARCHED_LIMIT]
    return _catalogue_lines(db, item_id) + [{'kind': 'researched', 'text': f['text'], 'source': f['source'],
                                             'host': trivia_file.host_of(f['source'])} for f in researched]


def _catalogue_lines(db, item_id):
    """The catalogue's facts that the page has words for, with their names."""
    facts = [f for f in set_facts.facts_of(db, item_id) or [] if _has_sentence(f)][:LIMIT]
    if not facts:
        return []
    names = _names(db, sorted({f['example_item_id'] for f in facts if f['example_item_id'] is not None}))
    asked = sorted({f['example_color_id'] for f in facts if f['example_color_id'] is not None})
    colours = collection.colour_words(db, asked) if asked else {}
    return [{'kind': f['kind'], 'count': f['count'], 'year': f['year'], 'theme': f['theme'], 'item': names.get(f['example_item_id']),
             'colour': colours[f['example_color_id']][0] if f['example_color_id'] in colours else None} for f in facts]
