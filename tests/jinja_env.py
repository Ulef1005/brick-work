"""The one Jinja environment for tests that render a template without the app: it has the app's translation functions (ADR 0069)."""
import jinja2

from brickwork.web.ui import translations


def environment(*folders, stubs=None, autoescape=True):
    """A plain environment over `folders`, searched in order; `stubs` (name to source) come first. No loader without both."""
    loaders = ([jinja2.DictLoader(stubs)] if stubs else []) + [jinja2.FileSystemLoader(folder) for folder in folders]
    return translations(jinja2.Environment(loader=jinja2.ChoiceLoader(loaders) if loaders else None, autoescape=autoescape))
