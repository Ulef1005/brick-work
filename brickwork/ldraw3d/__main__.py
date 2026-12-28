"""Command line: python -m brickwork.ldraw3d <model> <library> <out_dir> <name> [options]."""

from __future__ import annotations

import argparse
import dataclasses
import json
from pathlib import Path
import sys
from typing import NoReturn, Optional

from .write import convert

PASSING_ERROR = 75  # a failure that may pass, such as a full disk or no memory


class _Parser(argparse.ArgumentParser):
    """ArgumentParser that exits with status 1 (not 2) on a usage error."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(1, f"{self.prog}: error: {message}\n")


def _credit(text: Optional[str]) -> Optional[dict]:
    """Parse --credit-json: a JSON object, or @path of a file holding one."""
    if text is None:
        return None
    if text.startswith("@"):
        text = Path(text[1:]).read_text(encoding="utf-8")
    credit = json.loads(text)
    if not isinstance(credit, dict):
        raise ValueError("--credit-json must be a JSON object")
    return credit


def main(argv: Optional[list[str]] = None) -> int:
    """Run one conversion; print Stats as JSON on stdout; return 0, PASSING_ERROR on a problem that may pass, or 1 on failure."""
    parser = _Parser(prog="python -m brickwork.ldraw3d", description="Convert an LDraw model to an instanced GLB.")
    parser.add_argument("model", help="the .ldr or .mpd model file")
    parser.add_argument("library", help="the LDraw parts library folder (holding LDConfig.ldr)")
    parser.add_argument("out_dir", help="existing folder for <name>.glb, <name>.glb.gz and <name>.bw.json")
    parser.add_argument("name", help="base name of the three files")
    parser.add_argument("--library-release", default=None, help="parts library release, copied into the credit")
    parser.add_argument("--credit-json", default=None, help="credit as a JSON object, or @file")
    args = parser.parse_args(argv)
    try:
        stats = convert(
            args.model,
            args.library,
            args.out_dir,
            args.name,
            library_release=args.library_release,
            credit=_credit(args.credit_json),
        )
    except Exception as exc:  # noqa: BLE001 - every failure is reported the same way
        print(f"python -m brickwork.ldraw3d: {type(exc).__name__}: {exc}", file=sys.stderr)
        if isinstance(exc, (MemoryError, OSError)) and not isinstance(exc, (FileNotFoundError, NotADirectoryError, IsADirectoryError)):
            return PASSING_ERROR
        return 1
    print(json.dumps(dataclasses.asdict(stats), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
