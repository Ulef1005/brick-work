"""Match minifigure groups and loose figure pieces against figure inventories (#1100 slice 3)."""
from brickwork.store4 import ldraw


def _family_for_key(born_key, families):
    """Return `(index, family)` when a Rebrickable `born_key` matches a family's list prefix."""
    if not born_key:
        return None
    key = born_key.lower()
    for idx, fam in enumerate(families):
        prefix = fam['list'].lower()
        if key.startswith(prefix) and not key[len(prefix):len(prefix) + 1].isdigit():
            return idx, fam
    return None


def _member_match(norm_id, fam):
    """Return the matched family member key for a normalised LDraw id (itself, an alias, or with a print suffix)."""
    match = ldraw.PRINT_SUFFIX.fullmatch(norm_id)
    for candidate in (norm_id, match.group(1) if match else None):
        member = fam.get('aliases', {}).get(candidate, candidate)
        if member in fam['members']:
            return member
    return None


def matches_active_family(norm_id, active_families):
    """Return True when `norm_id` belongs to any family active on the set's figure lists."""
    return any(_member_match(norm_id, fam) is not None for fam in active_families)


def _item_families(db, figure_parts, families):
    """Map figure-list `item_id`s that are assemblies to their index in `families`."""
    if not families or not figure_parts:
        return {}
    item_ids = sorted({item_id for lines in figure_parts.values() for item_id, _ in lines})
    if not item_ids:
        return {}
    placeholders = ', '.join('?' for _ in item_ids)
    rows = db.execute(f'SELECT id, born_key FROM catalogue.item WHERE id IN ({placeholders})', item_ids).fetchall()
    mapping = {}
    for item_id, born_key in rows:
        hit = _family_for_key(born_key, families)
        if hit is not None:
            mapping[item_id] = hit[0]
    return mapping


def _placement_parents(places, subs):
    """Return the parent placement index (or `None`) for each entry of pre-order `places`."""
    parents = [None] * len(places)
    last_seen = {}
    for p, sub_idx in enumerate(places):
        path = subs[sub_idx]
        if ' > ' in path:
            parents[p] = last_seen.get(path.rsplit(' > ', 1)[0])
        last_seen[path] = p
    return parents


def _build_groups(norm_parts, inst, places, subs, families):
    """Return sorted instance-position lists for every figure-root placement (> 0 holding 1 torso)."""
    anchor_fams = [fam for fam in families if fam.get('anchor')]
    if not places or not subs or not anchor_fams:
        return []
    by_place = [[] for _ in range(len(places))]
    direct_torsos = [0] * len(places)
    for pos, entry in enumerate(inst):
        p = entry[4] if len(entry) > 4 else 0
        if 0 <= p < len(places):
            by_place[p].append(pos)
            part_id = norm_parts[entry[0]]
            if any(_member_match(part_id, fam) == fam['main'] for fam in anchor_fams):
                direct_torsos[p] += 1
    children = [[] for _ in range(len(places))]
    for p, parent in enumerate(_placement_parents(places, subs)):
        if parent is not None:
            children[parent].append(p)
    groups = []
    for root in range(1, len(places)):
        if direct_torsos[root] != 1:
            continue
        group_places = {root}
        stack = list(children[root])
        while stack:
            child = stack.pop()
            if direct_torsos[child] == 0:
                group_places.add(child)
                stack.extend(children[child])
        positions = sorted(pos for p in group_places for pos in by_place[p])
        if positions:
            groups.append(positions)
    return groups


def _figure_quotas(fig_lines, item_families, families):
    """Return `(fam_idxs, fam_quota, entry_quota)` for one instance of a figure."""
    fam_idxs = []
    fam_quota = {}
    entry_quota = {}
    for (item_id, color_id), qty in fig_lines.items():
        if item_id in item_families:
            fidx = item_families[item_id]
            if fidx not in fam_idxs:
                fam_idxs.append(fidx)
            for member, count in families[fidx]['members'].items():
                fam_quota[(fidx, member)] = fam_quota.get((fidx, member), 0) + qty * count
        else:
            entry_quota[(item_id, color_id)] = entry_quota.get((item_id, color_id), 0) + qty
    return fam_idxs, fam_quota, entry_quota


def _score_pair(db, resolver, parts, norm_parts, inst, group_positions, fig_lines, fig_items,
                item_families, families, tie_fn, print_cache):
    """Score `(covered_entries, main_colour_matches)` for `(figure, group)`, or `None` if no anchor torso."""
    anchor_fidxs = {
        item_families[item_id]
        for item_id, _ in fig_lines
        if item_id in item_families and families[item_families[item_id]].get('anchor')
    }
    if not anchor_fidxs:
        return None
    fig_fidxs = {item_families[item_id] for item_id, _ in fig_lines if item_id in item_families}
    has_anchor = False
    group_fams = set()
    main_colours = {}
    tied_entries = set()
    for pos in group_positions:
        entry = inst[pos]
        part_id = norm_parts[entry[0]]
        for fidx in fig_fidxs:
            matched = _member_match(part_id, families[fidx])
            if matched is not None:
                group_fams.add(fidx)
                if matched == families[fidx]['main']:
                    if fidx in anchor_fidxs:
                        has_anchor = True
                    colour_id = resolver.colour(entry[1]).color_id
                    if colour_id is not None:
                        main_colours.setdefault(fidx, set()).add(colour_id)
        tied, _ = tie_fn(db, resolver, parts[entry[0]], entry[1], fig_lines, fig_items, print_cache)
        if tied is not None:
            tied_entries.add(tied)
    if not has_anchor:
        return None
    covered = 0
    main_colour_hits = 0
    for item_id, color_id in fig_lines:
        if item_id in item_families:
            fidx = item_families[item_id]
            if fidx in group_fams:
                covered += 1
            if color_id in main_colours.get(fidx, ()):
                main_colour_hits += 1
        elif (item_id, color_id) in tied_entries:
            covered += 1
    return covered, main_colour_hits


def _take_position(db, resolver, parts, norm_parts, inst, pos, fig_lines, fig_items,
                   fam_idxs, fam_quota, entry_quota, families, tie_fn, print_cache):
    """Try to consume `pos` against `fam_quota` or `entry_quota`; return True if taken."""
    entry = inst[pos]
    part_id = norm_parts[entry[0]]
    for fidx in fam_idxs:
        matched = _member_match(part_id, families[fidx])
        if matched is not None and fam_quota.get((fidx, matched), 0) > 0:
            fam_quota[(fidx, matched)] -= 1
            return True
    tied, _ = tie_fn(db, resolver, parts[entry[0]], entry[1], fig_lines, fig_items, print_cache)
    if tied is not None and entry_quota.get(tied, 0) > 0:
        entry_quota[tied] -= 1
        return True
    return False


def match_figures(db, resolver, parts, norm_parts, inst, places, subs, inv, families, tie_fn, print_cache):
    """Match figure-root groups to figure lines and tie each group's covered instances."""
    figures = inv.get('figures', {})
    figure_parts = inv.get('figure_parts', {})
    if not figures or not figure_parts:
        return {}, set(), [], []
    item_families = _item_families(db, figure_parts, families)
    active_families = [families[fidx] for fidx in sorted(set(item_families.values()))]
    groups = _build_groups(norm_parts, inst, places, subs, families)
    if not groups:
        return {}, set(), [], active_families
    candidates = []
    fig_items_by_id = {
        fig_id: {item_id for item_id, _ in fig_lines}
        for fig_id, fig_lines in figure_parts.items()
    }
    for group_idx, group_positions in enumerate(groups):
        for fig_id, fig_lines in figure_parts.items():
            if figures.get(fig_id, 0) <= 0:
                continue
            score = _score_pair(
                db, resolver, parts, norm_parts, inst, group_positions, fig_lines,
                fig_items_by_id[fig_id], item_families, families, tie_fn, print_cache,
            )
            if score is not None:
                candidates.append((-score[0], -score[1], group_positions[0], fig_id, group_idx))
    candidates.sort()
    remaining_qty = dict(figures)
    next_num = {fig_id: 0 for fig_id in figures}
    taken_groups = set()
    taken_positions = set()
    taken_figures = []
    fig_placed = {}
    for _, _, _, fig_id, group_idx in candidates:
        if group_idx in taken_groups or remaining_qty.get(fig_id, 0) <= 0:
            continue
        taken_groups.add(group_idx)
        n = next_num[fig_id]
        next_num[fig_id] += 1
        remaining_qty[fig_id] -= 1
        group_positions = groups[group_idx]
        taken_positions.update(group_positions)
        fig_lines = figure_parts[fig_id]
        fig_items = fig_items_by_id[fig_id]
        fam_idxs, fam_quota, entry_quota = _figure_quotas(fig_lines, item_families, families)
        for pos in group_positions:
            if _take_position(
                db, resolver, parts, norm_parts, inst, pos, fig_lines, fig_items,
                fam_idxs, fam_quota, entry_quota, families, tie_fn, print_cache,
            ):
                fig_placed[pos] = (fig_id, None, n)
        taken_figures.append((fig_id, n, fam_idxs, fam_quota, entry_quota))
    return fig_placed, taken_positions, taken_figures, active_families


def fill_figures(db, resolver, parts, norm_parts, inst, inv, families, tie_fn, print_cache,
                 taken_positions, taken_figures, placed, untied_map):
    """Fill uncovered figure entries from untied instances outside every taken group."""
    if not taken_figures:
        return
    figure_parts = inv.get('figure_parts', {})
    for fig_id, n, fam_idxs, fam_quota, entry_quota in sorted(taken_figures, key=lambda item: (item[0], item[1])):
        if not any(v > 0 for v in fam_quota.values()) and not any(v > 0 for v in entry_quota.values()):
            continue
        fig_lines = figure_parts[fig_id]
        fig_items = {item_id for item_id, _ in fig_lines}
        for pos in range(len(inst)):
            if pos in taken_positions or placed[pos] is not None:
                continue
            if _take_position(
                db, resolver, parts, norm_parts, inst, pos, fig_lines, fig_items,
                fam_idxs, fam_quota, entry_quota, families, tie_fn, print_cache,
            ):
                placed[pos] = (fig_id, None, n)
                untied_map.pop(pos, None)
