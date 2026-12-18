"""Integration tests that exercise a real QCoDeS database and the installed CLI."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from examples.make_example import EXAMPLE_FILENAMES, POINTS, REORDER, REPEATED_POINTS, make_example

ROOT = Path(__file__).resolve().parents[1]


def _snapshot(directory):
    return {
        str(path.relative_to(directory)): path.read_bytes()
        for path in directory.rglob("*")
        if path.is_file()
    }


@pytest.fixture(scope="module")
def example(tmp_path_factory):
    directory = tmp_path_factory.mktemp("qcodes-netcdf")
    scan_id = make_example(directory)
    ids = json.loads((directory / "run_ids.json").read_text(encoding="utf-8"))
    assert ids["scan"] == scan_id and ids["repeat"] != scan_id
    original = _snapshot(directory)
    assert set(original) == set(EXAMPLE_FILENAMES)
    return directory, ids, original


@pytest.mark.parametrize(
    ("export", "run", "code", "status", "kind", "count"),
    [
        ("correct_reordered.nc", "scan", 0, "pass", "matched", 5),
        ("missing_point.nc", "scan", 1, "discrepancy", "missing_observation", 1),
        ("wrong_association.nc", "scan", 1, "discrepancy", "changed_value", 4),
        ("wrong_units.nc", "scan", 1, "discrepancy", "unit_label_changed", 1),
        ("ambiguous_repeat.nc", "repeat", 2, "inconclusive", "ambiguous_repeated_coordinate", 1),
    ],
)
def test_cli_codes_and_input_integrity(example, export, run, code, status, kind, count):
    directory, ids, original = example
    result = _audit(directory, ids[run], directory / export, directory / "contract.json")
    assert result.returncode == code, (result.stdout, result.stderr)
    report = json.loads(result.stdout)
    assert report["status"] == status
    assert report["run_id"] == ids[run]
    assert report["series"][0]["counts"][kind] == count
    assert _snapshot(directory) == original


def test_cli_rejects_invalid_contract_without_writing(example, tmp_path):
    directory, ids, original = example
    invalid = tmp_path / "invalid.json"
    invalid.write_text("{not valid json", encoding="utf-8")
    before = _snapshot(tmp_path)
    result = _audit(directory, ids["scan"], directory / "correct_reordered.nc", invalid)
    assert result.returncode == 3, (result.stdout, result.stderr)
    assert _snapshot(tmp_path) == before
    assert _snapshot(directory) == original


def test_source_adapter_reads_named_coordinates_and_repeats(example):
    from qexport_audit.source import read_qcodes

    directory, ids, original = example
    for run, points in [("scan", POINTS), ("repeat", REPEATED_POINTS)]:
        assert read_qcodes(directory / "runs.db", ids[run], "signal", ("voltage",)) == [
            ((voltage,), value) for voltage, value in points
        ]
    with pytest.raises(ValueError):
        read_qcodes(directory / "runs.db", ids["scan"], "signal", ("elapsed",))
    with pytest.raises(ValueError):
        read_qcodes(directory / "runs.db", ids["scan"], "absent", ("voltage",))
    assert _snapshot(directory) == original


def test_export_adapter_keeps_correspondence_and_repeats(example):
    from qexport_audit.netcdf import read_netcdf

    directory, _, original = example
    assert read_netcdf(directory / "correct_reordered.nc", "signal", ("voltage",)) == [
        ((POINTS[i][0],), POINTS[i][1]) for i in REORDER
    ]
    assert read_netcdf(directory / "ambiguous_repeat.nc", "signal", ("voltage",)) == [
        ((voltage,), value) for voltage, value in reversed(REPEATED_POINTS)
    ]
    assert _snapshot(directory) == original



def test_real_qcodes_netcdf_export_has_same_guid_values_and_units(tmp_path):
    from qcodes.dataset import load_by_id
    from qcodes.dataset.sqlite.database import connect

    from qexport_audit.netcdf import read_netcdf

    run_id = make_example(tmp_path)
    connection = connect(tmp_path / "runs.db")
    try:
        native = load_by_id(run_id, conn=connection)
        guid = native.guid
        native.export(export_type="netcdf", path=tmp_path, prefix="native_")
    finally:
        connection.close()

    files = list(tmp_path.glob("native_*.nc"))
    assert len(files) == 1
    before = _snapshot(tmp_path)
    metadata = {}
    points = read_netcdf(files[0], "signal", ("voltage",), metadata=metadata)
    assert sorted(points) == [((voltage,), value) for voltage, value in POINTS]
    assert metadata["run_guid"] == guid
    assert metadata["units"] == {"signal": "nA", "voltage": "V"}

    result = _audit(tmp_path, run_id, files[0], tmp_path / "contract.json")
    assert result.returncode == 0, (result.stdout, result.stderr)
    report = json.loads(result.stdout)
    assert report["series"][0]["counts"] == {"matched": len(POINTS)}
    assert report["series"][0]["unit_labels_checked"] == 2
    assert _snapshot(tmp_path) == before

def _audit(directory, run_id, export, contract):
    # Run the actual module from outside the checkout and prevent Python from
    # creating bytecode files in the source tree during this read-only check.
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = str(ROOT)
    return subprocess.run(
        [
            sys.executable,
            "-m", "qexport_audit", "audit",
            "--db", str(directory / "runs.db"),
            "--run-id", str(run_id),
            "--export", str(export),
            "--contract", str(contract),
            "--format", "json",
        ],
        cwd=directory,
        env=env,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
