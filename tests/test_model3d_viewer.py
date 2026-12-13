import json
import re
import struct
from pathlib import Path

from flask import Flask

ROOT = Path(__file__).resolve().parents[1]


def test_bw_model3d_served_and_not_in_sw_assets():
    client = Flask(__name__, static_folder=str(ROOT / "static")).test_client()
    resp = client.get("/static/web/toni/bw-model3d.js")
    assert resp.status_code == 200
    assert "DEFAULT_CAMERA" in resp.get_data(as_text=True)

    sw_text = (ROOT / "static" / "web" / "toni" / "sw.js").read_text(encoding="utf-8")
    match = re.search(r"const ASSETS = (\[.*?\]);", sw_text, re.S)
    assert match is not None
    assets = json.loads(match.group(1))
    assert "/static/web/toni/bw-model3d.js" not in assets
    assert "bw-model3d.js" not in sw_text


def test_fixture_glb_batches_and_instancing():
    data = (ROOT / "tests" / "fixtures" / "model3d" / "fixture.glb").read_bytes()
    magic, version, _ = struct.unpack_from("<4sII", data, 0)
    assert magic == b"glTF"
    assert version == 2
    chunk_len, chunk_type = struct.unpack_from("<I4s", data, 12)
    assert chunk_type == b"JSON"
    gltf = json.loads(data[20 : 20 + chunk_len].decode("utf-8"))

    batches = gltf["scenes"][0]["extras"]["bw"]["batches"]
    nodes = gltf["nodes"]
    accessors = gltf["accessors"]
    assert batches
    assert sum(str(n.get("name")).startswith("batch-") for n in nodes) == len(batches)
    for b, batch in enumerate(batches):
        matching = [n for n in nodes if n.get("name") == f"batch-{b}"]
        assert len(matching) == 1
        attrs = matching[0]["extensions"]["EXT_mesh_gpu_instancing"]["attributes"]
        assert attrs
        for acc_idx in attrs.values():
            assert accessors[acc_idx]["count"] == len(batch["inst"])


def test_three_addon_imports_vendored():
    js_text = (ROOT / "static" / "web" / "toni" / "bw-model3d.js").read_text(encoding="utf-8")
    imports = re.findall(r"""['"](three/addons/[^'"]+)['"]""", js_text)
    assert imports
    jsm_root = ROOT / "static" / "brickwork" / "vendor" / "three-0.181.2" / "examples" / "jsm"
    for spec in imports:
        rel = spec.removeprefix("three/addons/")
        assert (jsm_root / rel).is_file(), f"missing vendored addon: {spec}"


def test_viewer_media_contract_text():
    js_text = (ROOT / "static" / "web" / "toni" / "bw-model3d.js").read_text(encoding="utf-8")
    assert "bm-media-request" in js_text
    assert "bm-model-failed" in js_text
    assert "'bm-media'" in js_text
    # The viewer does not own the set picture any more; the row script does.
    assert "picture.hidden" not in js_text
    assert "picture.style" not in js_text
    # The model file is loaded once, however often the viewer is suspended and resumed.
    assert js_text.count("loader.load(") == 1


def test_hero_media_script_media_contract_text():
    js_text = (ROOT / "static" / "web" / "toni" / "bw-hero-media.js").read_text(encoding="utf-8")
    assert "bm-media-request" in js_text
    assert "bm-model-failed" in js_text
