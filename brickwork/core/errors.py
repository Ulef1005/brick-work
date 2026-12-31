"""Stable domain failures and their transport status, independent of Flask."""
from types import MappingProxyType

HTTP_STATUS = MappingProxyType({
    'bad_request': 400, 'unknown_filter': 400, 'unauthorized': 401,
    'forbidden': 403, 'read_only_instance': 403, 'not_found': 404,
    'method_not_allowed': 405, 'api_retired': 410, 'moved': 307,
    'archived': 409, 'ambiguous': 409, 'merged': 409, 'conflict': 409, 'stale_match': 409, 'undo_blocked': 409,
    'not_undoable': 409, 'idempotency_conflict': 409, 'precondition_failed': 412,
    'payload_too_large': 413, 'unsupported_media_type': 415,
    'validation_failed': 422, 'unsupported_setting': 422, 'unidentified': 422,
    'parts_library_missing': 422,
    'site_build_locked': 422, 'site_build_too_large': 422, 'site_build_unreadable': 422, 'site_build_gone': 422,
    'site_build_same_file': 409, 'site_build_no_answer': 502,
    'source_not_configured': 424, 'source_disabled': 424, 'catalogue_not_loaded': 424,
    'idempotency_key_required': 428, 'budget_exhausted': 429, 'source_throttled': 429, 'too_many_attempts': 429,
    'source_error': 502, 'not_set_up': 503, 'api_disabled': 503,
    'labels_unavailable': 503, 'db_unavailable': 503, 'internal_error': 500, 'not_implemented': 501,
})


# Said by the 410 guard of API v1 (M.8a, issue #110, decision 1; names v2 since M.11a, issue #113; the 0.5 and MCP notes dropped
# after the cutover, #125).
API_V1_RETIRED = ('API v1 is retired on the 4.0 line: v1 cannot represent local or unidentified items. Use API v2 at /api/v2 '
                  '(contract: docs/brickwork/api-v2.md and openapi-v2.yaml), which the MCP server uses too.')


# The single place for the busy answer of a locked database: use it, do not write a copy.
BUSY = 'Brick Work is busy with something else, such as a sync or a job. Try again in a moment.'


def is_busy(exc):
    # The single place that tells a locked or busy database: use it, do not write a copy.
    return 'locked' in str(exc) or 'busy' in str(exc)


class BrickWorkError(ValueError):
    """A public failure with a stable code; detail must never contain credentials."""
    code = 'validation_failed'

    def __init__(self, detail=None, **context):
        super().__init__(detail or self.code.replace('_', ' ').capitalize())
        self.context = context

    @property
    def status(self):
        return HTTP_STATUS[self.code]


# One typed exception per public code, all sharing the single status table.
for _code in HTTP_STATUS:
    _name = 'NotImplementedYet' if _code == 'not_implemented' else ''.join(word.capitalize() for word in _code.split('_'))
    globals()[_name] = type(_name, (BrickWorkError,), {'code': _code, '__module__': __name__})
del _code, _name
