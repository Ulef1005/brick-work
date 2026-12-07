"""LDraw model to instanced GLB converter; no Brick Work imports, so it can be released alone."""

from .write import CONVERTER_VERSION, Stats, convert

MEMORY_LIMIT = 2 * 1024 * 1024 * 1024
CPU_LIMIT = 120

__all__ = ["CONVERTER_VERSION", "CPU_LIMIT", "MEMORY_LIMIT", "Stats", "convert"]
