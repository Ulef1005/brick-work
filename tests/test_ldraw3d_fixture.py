"""Tests validating the synthetic 3D LDraw fixture model."""

from pathlib import Path

import pytest

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "model3d"
LDRAW_ROOT = FIXTURE_ROOT / "ldraw"
TEXT_SUFFIXES = {".dat", ".ldr", ".mpd", ".json", ".md"}  # the converted .glb and .glb.gz of slice 5 are binary


def _resolve_ldraw_ref(name: str, embedded: set[str]) -> bool:
    """Return True if an LDraw type 1 file reference resolves."""
    normalized = name.replace("\\", "/")
    if normalized in embedded:
        return True
    if normalized.startswith("s/"):
        return (LDRAW_ROOT / "parts" / "s" / normalized[2:]).is_file()
    return (
        (LDRAW_ROOT / "parts" / normalized).is_file()
        or (LDRAW_ROOT / "p" / normalized).is_file()
    )


def test_type1_references_resolve() -> None:
    """Every type 1 reference in fixture.mpd and .dat files resolves."""
    mpd_path = FIXTURE_ROOT / "fixture.mpd"
    mpd_lines = mpd_path.read_text(encoding="utf-8").splitlines()
    embedded: set[str] = set()
    for line in mpd_lines:
        parts = line.strip().split(None, 2)
        if len(parts) == 3 and parts[0] == "0" and parts[1] == "FILE":
            embedded.add(parts[2].strip())

    sources = [mpd_path, *sorted(LDRAW_ROOT.rglob("*.dat"))]
    checked = 0
    for src in sources:
        src_embedded = embedded if src == mpd_path else set()
        for lineno, line in enumerate(
            src.read_text(encoding="utf-8").splitlines(), start=1
        ):
            parts = line.strip().split(None, 14)
            if parts and parts[0] == "1":
                assert len(parts) == 15, f"{src}:{lineno}: malformed type 1 line"
                ref = parts[14]
                checked += 1
                assert _resolve_ldraw_ref(ref, src_embedded), (
                    f"{src}:{lineno}: unresolved reference {ref!r}"
                )
    assert checked == 12, f"expected 12 type 1 lines (10 in fixture.mpd, 2 in bwt-combo.dat), saw {checked}"


def test_ldraw_org_matches_folder() -> None:
    """Every .dat starts with a 0 !LDRAW_ORG line matching its folder."""
    dat_files = sorted(LDRAW_ROOT.rglob("*.dat"))
    assert dat_files
    for dat_path in dat_files:
        rel_parts = dat_path.relative_to(LDRAW_ROOT).parts
        if rel_parts[:2] == ("parts", "s") and len(rel_parts) == 3:
            expected = "Subpart"
        elif rel_parts[0] == "parts" and len(rel_parts) == 2:
            expected = "Part"
        elif rel_parts[0] == "p" and len(rel_parts) == 2:
            expected = "Primitive"
        else:
            pytest.fail(f"Unexpected .dat location: {dat_path}")

        lines = dat_path.read_text(encoding="utf-8").splitlines()
        assert lines, f"{dat_path}: empty file"
        first = lines[0].strip()
        assert first.startswith("0 !LDRAW_ORG "), (
            f"{dat_path}: line 1 must start with '0 !LDRAW_ORG '"
        )
        org_type = first.split()[2]
        assert org_type == expected, (
            f"{dat_path}: expected !LDRAW_ORG {expected}, got {org_type}"
        )


def test_no_author_or_license_lines() -> None:
    """No fixture file carries a 0 Author: or 0 !LICENSE line."""
    files = [p for p in sorted(FIXTURE_ROOT.rglob("*")) if p.is_file() and p.suffix in TEXT_SUFFIXES]
    assert files
    for path in files:
        for lineno, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            stripped = line.lstrip()
            assert not stripped.startswith("0 Author:"), (
                f"{path}:{lineno}: forbidden '0 Author:' line"
            )
            assert not stripped.startswith("0 !LICENSE"), (
                f"{path}:{lineno}: forbidden '0 !LICENSE' line"
            )
