"""Bounded child entry point for converting one LDraw model to GLB."""
import sys

from brickwork.core.instruction_thumbnails import limit_child
from brickwork.ldraw3d import CPU_LIMIT, MEMORY_LIMIT
from brickwork.ldraw3d.__main__ import main


if __name__ == '__main__':
    limit_child(memory=MEMORY_LIMIT, cpu=CPU_LIMIT)
    sys.exit(main(sys.argv[1:]))
