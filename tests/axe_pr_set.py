"""Throwaway (#1776): axe-core over every approved state, light and dark, at one width, in four parts; never merged."""
import time
import warnings

from scripts import axe_states

PARTS, WIDTH = 4, 390


def part(number):
    """Whole worlds together where possible: the states sorted by world, cut into four runs of the same length."""
    states = sorted((e for e in axe_states.chosen([]) if e['approved']), key=lambda e: e['world'])
    size = -(-len(states) // PARTS)
    return [{**e, 'sizes': [WIDTH]} for e in states[(number - 1) * size:number * size]]


def run(number):
    states, started = part(number), time.monotonic()
    findings, captures = axe_states.measure(states, axe_states.pinned_chrome())
    impacts = axe_states.aggregate(findings)['impacts']
    warnings.warn(f'MEASURED axe part {number}: {len(states)} states, {captures} captures, {time.monotonic() - started:.0f} s, '
                  + ', '.join(f'{k} {v["distinct"]}' for k, v in impacts.items()))
    assert captures == 2 * len(states)
