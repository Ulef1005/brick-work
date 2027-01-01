# 0070. Facts about sets are worked out when the catalogue is built

- **Status:** accepted
- **Date:** 2027-01-01
- **Decided by:** brick-work session, in [#2110](https://github.com/Ulef1005/brick-work/issues/2110)

## Context

Brick Work is to say what is special about a set: a part, a colour of a part, or a figure that only this set has, a part that was new, or being the largest of its theme and year. Each answer compares the set with the part lists of all other sets.

## Options considered

1. **Work it out on each page view** - too slow on a Raspberry Pi, because it reads all part lists.
2. **A derived file beside the database,** like the part search ([ADR 0060](0060-the-part-search-index-is-a-derived-file.md)) - one more file to build, stamp and keep.
3. **A table in `catalogue.db` filled at the build** - the facts depend only on the catalogue, and are swapped in with it.

## Decision

Option 3: the table `set_fact` in `catalogue.db`, filled at the build.

The set's own side is read narrowly and "another set has it" widely, so in doubt a fact is missing and never false.

- **A set** is an item with `born_namespace='sets'` that is not retired, whatever its kind and however large its id.
- **Own side:** only the latest live list, without spares, and its figures. Parts that are only inside the figures give no fact, and lines of a set inside a set never count. A set with no lines, or only set lines, has no facts of any kind.
- **Holders** (who has a part in a colour): every set through every live version, spares included, and the parts of every live version of its figures. Retired sets and versions do not count, nor does a figure that no live set holds. Each full set number is its own set.
- **Unknown year:** no year, or 0 or less.
- **`only_figure`:** figures of the own side that no other set holds. The count is of distinct figures; the example is the figure with the lowest number. The lowest number is by text, not by value (the numbers are padded with zeros).
- **`only_part`:** parts of the own side that no other set holds in any colour. Not for lines in "no colour", and not for the category `Stickers`. Lines in the unknown colour still count. The count is of distinct parts. A print or a mould variant is its own part.
- **`only_color`:** pairs of part and colour of the own side that no other set holds, of a part that another set holds in another real colour. So a part is never told twice. A part that other sets list only in "no colour" or "unknown" is in neither fact. The set's own other versions and figures do not matter. Not for "no colour" or "unknown", and not for the category `Stickers`. The count is of distinct pairs.
- **`new_part`:** parts of the own side whose earliest year over all holders, in any colour, is the set's year, and that no holder of unknown year has. The set's year must be known. Not for lines in "no colour", and not for the category `Stickers`. Lines in the unknown colour still count. The count is of distinct parts. Two sets of the same year may both have it. The example is a part that another set holds too, when there is one.
- **`largest_in_theme`:** strictly the most pieces among the sets of exactly the same theme and year. A competitor has pieces, a known year, a theme, and no set lines in its latest live list, if it has one. There are at least three, the set included, and a tie at the top gives it to none. The set that gets it has a latest live list with part or figure lines. The count is its pieces; there is no example.
- **Example part:** always the same one. Sticker sheets are never an example. Unprinted parts come before printed ones, numbers that start with a digit first, then by number. For the same part, real colours come first, then the lowest colour id.
- **Order of an answer:** `only_part`, `only_color`, `only_figure`, `new_part`, `largest_in_theme`. The table stores all that apply, and an answer holds the first four of them. Decided: the maintainer wants what is unique told first.

## Consequences

- The facts are worked out again at every build and never carried over.
- Loading a BrickLink list copies the file and keeps them.
- An older catalogue has no such table, so there are no facts until the next Re-download or Rebuild. Readers must allow for the missing table.
- The check of a catalogue from outside accepts the missing table but not an altered one.
- An unreleased catalogue built with the older list of four kinds is read normally and lacks `only_part` until the next Re-download or Rebuild. The check of a catalogue from outside refuses it, because its table is defined differently.
- The catalogue version is unchanged.
- A wrong or changed Rebrickable list can change a fact at the next build.
- Release 1.4.0 and older need no care: they refuse a collection of schema 4.18 anyway. An unreleased build of schema 4.18 from before this table refuses a catalogue, or a move file, that has it.
- A catalogue from outside can hold false rows in `set_fact`. Readers treat them as data: they look up the item and the colour, and a missing one is no error.

## Links

- Issues: [#2110](https://github.com/Ulef1005/brick-work/issues/2110), [#2112](https://github.com/Ulef1005/brick-work/issues/2112)
- Code: `brickwork/store4/set_facts.py`
