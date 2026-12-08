"""LDraw model to instanced GLB converter; no Brick Work imports, so it can be released alone."""

from .write import CONVERTER_VERSION, Stats, convert

# Measured on arm64 with the Titanic (10294-1, 4.7 million triangles): 21 s of CPU, 1.0 GB of address space, 570 MB resident (#1168).
MEMORY_LIMIT = 3 * 1024 * 1024 * 1024  # address space of the converter child
CPU_LIMIT = 180  # CPU seconds of the converter child

__all__ = ["CONVERTER_VERSION", "CPU_LIMIT", "MEMORY_LIMIT", "Stats", "convert"]
