import json
from pathlib import Path
import subprocess

from tests import rendered

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "model3d" / "fixture.bw.json"


def expected_step_counts(inst, step_end, step, missing):
    shown = inst[: step_end[step]]
    ghost = [pos for pos in shown if pos in missing]
    solid = [pos for pos in shown if pos not in missing]
    return solid, ghost


def test_fixture_step_partition_invariant():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    max_step = data["maxStep"]
    inst_count = len(data["inst"])
    missing_sets = [
        set(),
        {i for i in range(inst_count) if i % 3 == 0},
        set(range(inst_count)),
    ]
    for missing in missing_sets:
        for batch in data["batches"]:
            for step in range(max_step + 1):
                solid, ghost = expected_step_counts(batch["inst"], batch["stepEnd"], step, missing)
                shown = batch["inst"][: batch["stepEnd"][step]]
                assert len(solid) + len(ghost) == batch["stepEnd"][step]
                assert ghost == [pos for pos in shown if pos in missing]
                assert solid == [pos for pos in shown if pos not in missing]


def test_model3d_steps_js_runtime():
    rendered.need_node()
    result = subprocess.run(
        ["node", "tests/toni_model3d_steps_runtime.mjs"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "model3d steps runtime ok" in result.stdout
