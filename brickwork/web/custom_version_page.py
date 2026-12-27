"""#1877: the text of the "New version" screen of a custom set. Pure functions, no database and no Flask."""


def _kept_sentence(kept, many, label):
    subject = f'Your {many:,} copies keep their' if many > 1 else f'{label} keeps its'
    lines = '1 line that stays the same.' if kept == 1 else f'{kept:,} lines that stay the same.'
    return f'{subject} check marks on the {lines}'


def _check_sentence(to_check, many, label, *, first, named):
    subject = f'each of your {many:,} copies' if many > 1 else label
    of = f' of {label}' if named else ''
    if first:
        if to_check == 1:
            return f'The 1 line of {subject} needs a check.'
        return f'The {to_check:,} lines of {subject} need a check.'
    if to_check == 1:
        return f'The 1 new or different line{of} needs a check again.'
    return f'The {to_check:,} new and different lines{of} need a check again.'


def _loose_sentence(never_checked, many, label, *, named):
    if named:
        head = f'Parts {label} no longer needs'
    else:
        head = 'Parts they no longer need' if many > 1 else 'Parts it no longer needs'
    if never_checked == 0:
        tail = '.'
    elif never_checked == 1:
        tail = '; 1 of them was never checked.'
    else:
        tail = f'; {never_checked:,} of them were never checked.'
    return f'{head} move to your loose stock{tail}'


def _moves(entry):
    return entry['usable'] > 0 or entry['damaged'] > 0 or entry['figures'] > 0


def _paragraph(entries, *, first, named=False):
    """One text for these copies; `named` says it is one of several, so it has to say which copy it is about."""
    many, label = len(entries), entries[0]['label']
    kept, to_check = entries[0]['lines_kept'], entries[0]['lines_to_check']
    moved = any(_moves(entry) for entry in entries)
    never_checked = sum(entry['never_checked'] for entry in entries)
    sentences = []
    if kept:
        sentences.append(_kept_sentence(kept, many, label))
    if to_check:
        sentences.append(_check_sentence(to_check, many, label, first=first, named=named and not sentences))
    if moved:
        sentences.append(_loose_sentence(never_checked, many, label, named=named and not sentences))
    return ' '.join(sentences)


def copies_text(copies, first=False):
    """Paragraphs explaining what importing a parts list does to the set's copies."""
    if not copies:
        return [] if first else ['You have no copy of this set. Only the parts list changes.']
    if len(copies) > 1 and len({(entry['lines_kept'], entry['lines_to_check'], _moves(entry)) for entry in copies}) == 1:
        text = _paragraph(copies, first=first)
        return [text] if text else []
    return [text for entry in copies if (text := _paragraph([entry], first=first, named=len(copies) > 1))]


def older_text(labels):
    """Sentence naming the live copies that still hold an older parts list, or None."""
    if not labels:
        return None
    if len(labels) == 1:
        return f'{labels[0]} still has an older parts list. Import the parts list again to bring it up to date.'
    names = f'{", ".join(labels[:-1])} and {labels[-1]}'
    return f'{names} still have an older parts list. Import the parts list again to bring them up to date.'
