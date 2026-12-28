"""Append one search review onto a kept Add review token (#1586 slice 3, #1981)."""
from itsdangerous import BadData

REFUSED = 'The set is not in this review yet. Add or discard the review first, then the set is put in.'
_MAX_AGE = 3600
_MAX_ROWS = 500


def _load_kept(token, mode, signer, owner):
    """Validate and decode a kept review token before any new lookup runs."""
    if mode != 'search' or not isinstance(token, str) or not token:
        raise ValueError(REFUSED)
    try:
        kept = signer.loads(token, max_age=_MAX_AGE)
    except (BadData, KeyError, TypeError, ValueError):
        raise ValueError(REFUSED) from None
    try:
        if not isinstance(kept, dict):
            raise ValueError(REFUSED)
        if not isinstance(owner, str) or not owner or kept['owner'] != owner:
            raise ValueError(REFUSED)
        kept_mode = kept['mode']
        if kept_mode == 'photo' or kept.get('photo') or kept.get('origin'):
            raise ValueError(REFUSED)
        kept_items = kept['items']
        kept_unresolved = kept['unresolved']
        batch = kept['batch']
        if (not isinstance(kept_items, list) or not isinstance(kept_unresolved, list)
                or not isinstance(batch, str) or not batch
                or not isinstance(kept_mode, str) or not kept_mode):
            raise ValueError(REFUSED)
    except (KeyError, TypeError):
        raise ValueError(REFUSED) from None
    if len(kept_items) > _MAX_ROWS:
        raise ValueError(REFUSED)
    return kept


def append_review(token, mode, resolve, *, signer, owner):
    """Check `token`, call `resolve()` only if it may take a set, and return the merged review reply."""
    kept = _load_kept(token, mode, signer, owner)
    proposal = resolve()
    new_items = proposal['items']
    new_unresolved = proposal['unresolved']
    if len(kept['items']) + len(new_items) > _MAX_ROWS:
        raise ValueError(REFUSED)
    # Keep the original rows first and unchanged: confirm matches sent rows by position.
    body = dict(
        items=kept['items'] + new_items,
        unresolved=kept['unresolved'] + new_unresolved,
        batch=kept['batch'],
        owner=owner,
        mode=kept['mode'],
        photo=None,
    )
    if 'origin' in kept:
        body['origin'] = kept['origin']
    return dict(
        items=new_items,
        unresolved=body['unresolved'],
        batch=body['batch'],
        token=signer.dumps(body),
        candidates=False,
        merged=True,
    )
