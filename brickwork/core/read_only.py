"""The read-only flag, for the web app, the APIs, the CLI and the drainer."""
import os


def read_only():
    """The one reader of the read-only flag: the app's config (inside an app context) or `BW_READ_ONLY` from the environment. Outside an app context, as in the CLI, only the environment answers (#1092)."""
    from flask import current_app, has_app_context
    in_env = os.environ.get('BW_READ_ONLY', '').lower() in ('1', 'true', 'yes', 'on')
    return (current_app.config.get('BW_READ_ONLY', False) if has_app_context() else False) or in_env
