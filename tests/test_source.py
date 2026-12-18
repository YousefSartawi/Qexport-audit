"""Focused checks against the QCoDeS writer, separate from export tests."""
from contextlib import closing
from pathlib import Path
import sqlite3

import numpy as np
import pytest

from qexport_audit.source import read_qcodes

qcodes = pytest.importorskip("qcodes")
from qcodes.dataset import Measurement, initialise_or_create_database_at, new_experiment


@pytest.fixture()
def native_array(tmp_path: Path):
    path = tmp_path / "native.db"
    initialise_or_create_database_at(path, journal_mode="DELETE")
    experiment = new_experiment("sample", "device")
    measurement = Measurement(exp=experiment)
    measurement.register_custom_parameter("repeat")
    measurement.register_custom_parameter("time", paramtype="array", unit="s")
    measurement.register_custom_parameter(
        "wave", paramtype="array", setpoints=("repeat", "time"), unit="V"
    )
    with measurement.run() as saver:
        saver.add_result(
            ("repeat", 4), ("time", np.array([0.0, 1.5, 3.0])),
            ("wave", np.array([1.0, np.nan, 3.0])),
        )
        saver.add_result(
            ("repeat", 5), ("time", np.array([0.0, 1.5, 3.0])),
            ("wave", np.array([1.5, 0.5, -3.0])),
        )
    return path, saver.run_id, saver.dataset.guid.lower()


def test_native_array_and_metadata_are_read_without_export(native_array, tmp_path):
    db, run_id, run_guid = native_array
    weird_path = tmp_path / "raw trace? 50%.db"
    native_bytes = db.read_bytes()
    weird_path.write_bytes(native_bytes)
    meta = {}
    points = read_qcodes(weird_path, run_id, "wave", ("time", "repeat"), metadata=meta)
    assert points == [
        ((0, 4), 1), ((1.5, 4), None), ((3, 4), 3),
        ((0, 5), 1.5), ((1.5, 5), 0.5), ((3, 5), -3),
    ]
    assert meta == {
        "units": {"wave": "V", "time": "s", "repeat": None},
        "run_guid": run_guid,
    }
    assert weird_path.read_bytes() == native_bytes
    assert not (tmp_path / (weird_path.name + "-wal")).exists()
    assert not (tmp_path / (weird_path.name + "-shm")).exists()


def test_native_array_cap_and_physical_axis(native_array):
    db, run_id, _ = native_array
    with pytest.raises(ValueError, match="maximum number of points"):
        read_qcodes(db, run_id, "wave", ("repeat", "time"), max_points=5)
    with pytest.raises(ValueError, match="physical dependencies"):
        read_qcodes(db, run_id, "wave", ("time",))


def test_incomplete_and_split_runs_are_rejected(native_array):
    db, run_id, _ = native_array
    with closing(sqlite3.connect(db)) as con:
        con.execute("UPDATE runs SET is_completed = 0 WHERE run_id = ?", (run_id,))
        con.commit()
        with pytest.raises(ValueError, match="not marked complete"):
            read_qcodes(db, run_id, "wave", ("repeat", "time"))
        con.execute("UPDATE runs SET is_completed = 1 WHERE run_id = ?", (run_id,))
        fields = {row[1] for row in con.execute("PRAGMA table_info(runs)")}
        if "raw_data_db_path" not in fields:
            con.execute("ALTER TABLE runs ADD COLUMN raw_data_db_path TEXT")
        con.execute(
            "UPDATE runs SET raw_data_db_path = ? WHERE run_id = ?", ("separate.db", run_id)
        )
        con.commit()
        with pytest.raises(ValueError, match="Split QCoDeS storage"):
            read_qcodes(db, run_id, "wave", ("repeat", "time"))


def test_live_wal_snapshot_is_rejected(native_array):
    db, run_id, _ = native_array
    with closing(sqlite3.connect(db)) as con:
        assert con.execute("PRAGMA journal_mode = WAL").fetchone() == ("wal",)
        con.execute("UPDATE runs SET name = 'live activity' WHERE run_id = ?", (run_id,))
        con.commit()
        assert db.with_name(db.name + "-wal").stat().st_size > 0
        with pytest.raises(ValueError, match="journal sidecars"):
            read_qcodes(db, run_id, "wave", ("repeat", "time"))

