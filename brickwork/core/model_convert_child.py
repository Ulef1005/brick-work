"""Bounded child entry point for converting one LDraw model to GLB."""
import signal
import sys

from brickwork.core.instruction_thumbnails import limit_child
from brickwork.ldraw3d import CPU_LIMIT, MEMORY_LIMIT
from brickwork.ldraw3d.__main__ import main

WALL_LIMIT = 270  # slightly above model_convert.TIMEOUT (240 s), so a hung orphan releases the conversion lock


if __name__ == '__main__':
    signal.alarm(WALL_LIMIT)
    limit_child(memory=MEMORY_LIMIT, cpu=CPU_LIMIT)
    sys.exit(main(sys.argv[1:]))
