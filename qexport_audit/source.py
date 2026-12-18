"""Read the native QCoDeS SQLite result table without using its exporter."""

from __future__ import annotations

import ast
import io
import json
import math
import re
import sqlite3
import stat
from contextlib import closing
from pathlib import Path

Number = int | float
Point = tuple[tuple[Number, ...], Number | None]
_MAX_METADATA = 4 * 1024 * 1024
_MAX_SQLITE_ROW = 64 * 1024 * 1024
_MAX_NAME = 512
_MAX_AXES = 16


def _identifier(value: str) -> str:
    """Quote an already-validated table/column name for SQLite."""
    if (
        not isinstance(value, str)
        or not value
        or len(value) > _MAX_NAME
        or any(ord(c) < 32 or ord(c) == 127 for c in value)
    ):
        raise ValueError("Invalid identifier in the QCoDeS source.")
    return '"' + value.replace('"', '""') + '"'


def _columns(db: sqlite3.Connection, table: str) -> set[str]:
    quoted = _identifier(table)
    sql = db.execute(
        "SELECT sql FROM main.sqlite_schema WHERE name = ? AND type = 'table'",
        (table,),
    ).fetchone()
    if (
        sql is None
        or not isinstance(sql[0], str)
        or not sql[0].upper().startswith("CREATE TABLE ")
    ):
        raise ValueError("The QCoDeS source is missing a required ordinary SQLite table.")
    return {
        name
        for _, name, _, _, _, _, hidden in db.execute(f"PRAGMA main.table_xinfo({quoted})")
        if hidden == 0
    }


def _object_without_duplicates(pairs: list[tuple[str, object]]) -> dict:
    obj: dict = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate fields in the QCoDeS run metadata.")
        obj[key] = value
    return obj


def _params(description: str, variable: str, coordinates: tuple[str, ...]) -> dict:
    if not isinstance(description, str) or len(description) > _MAX_METADATA:
        raise ValueError("QCoDeS run metadata is missing or exceeds the supported size.")
    try:
        desc = json.loads(description, object_pairs_hook=_object_without_duplicates)
    except (json.JSONDecodeError, RecursionError):
        raise ValueError("Could not decode the QCoDeS run metadata.") from None
    if not isinstance(desc, dict):
        raise ValueError("Unsupported QCoDeS run metadata.")
    version = desc.get("version")
    if type(version) is not int or version not in {0, 1, 2, 3}:
        raise ValueError("Unsupported QCoDeS run metadata version; expected version 0–3.")
    metadata = desc.get("interdependencies_" if version >= 2 else "interdependencies")
    if not isinstance(metadata, dict):
        raise ValueError("QCoDeS run metadata is missing the physical coordinate declarations.")
    if version == 0:
        entries = metadata.get("paramspecs")
        if not isinstance(entries, list):
            raise ValueError("Invalid legacy QCoDeS parameter metadata.")
        params: dict = {}
        for entry in entries:
            if (
                not isinstance(entry, dict)
                or not isinstance(entry.get("name"), str)
                or entry["name"] in params
            ):
                raise ValueError("Invalid legacy QCoDeS parameter metadata.")
            params[entry["name"]] = entry
        dependencies = {
            name: entry.get("depends_on", []) for name, entry in params.items()
        }
    else:
        params = metadata.get("parameters")
        dependencies = metadata.get("dependencies")
        if not isinstance(params, dict) or not isinstance(dependencies, dict):
            raise ValueError("Invalid QCoDeS parameter metadata.")
    selected = {}
    for name in (variable, *coordinates):
        spec = params.get(name)
        if not isinstance(spec, dict) or spec.get("name") != name:
            raise ValueError("A requested measurement or coordinate is not declared in the QCoDeS run.")
        if spec.get("paramtype") not in ("numeric", "array"):
            raise ValueError("Only real numeric QCoDeS parameters are supported.")
        unit = spec.get("unit")
        if unit is not None and not isinstance(unit, str):
            raise ValueError("QCoDeS run metadata contains an invalid physical unit.")
        selected[name] = spec
    raw_axes = dependencies.get(variable, [])
    if (
        not isinstance(raw_axes, list)
        or any(not isinstance(axis, str) for axis in raw_axes)
        or len(raw_axes) != len(set(raw_axes))
    ):
        raise ValueError("QCoDeS run metadata contains invalid coordinate dependencies.")
    if set(raw_axes) != set(coordinates):
        raise ValueError("Requested source coordinates do not match the measurement's physical dependencies.")
    return selected


def _number(value: object, *, coordinate: bool) -> Number | None:
    if isinstance(value, str) and value.lower() == "nan":
        value = None
    if type(value) is float and math.isnan(value):
        value = None
    if value is None and not coordinate:
        return None
    if type(value) is int or (type(value) is float and math.isfinite(value)):
        return value
    if coordinate:
        raise ValueError("The QCoDeS source has a missing, non-numeric, or non-finite physical coordinate.")
    raise ValueError("The QCoDeS source has an invalid or infinite measurement value.")


def _array(blob: object, remaining: int):
    if not isinstance(blob, bytes):
        raise ValueError("A QCoDeS array column does not contain a NumPy array.")
    try:
        import numpy as np
    except ImportError:
        raise ValueError("NumPy is required to read QCoDeS array parameters.") from None

    stream = io.BytesIO(blob)
    try:
        version = np.lib.format.read_magic(stream)
        if version == (1, 0):
            length_bytes, encoding = 2, "latin-1"
        elif version in {(2, 0), (3, 0)}:
            length_bytes, encoding = 4, "utf-8" if version == (3, 0) else "latin-1"
        else:
            raise ValueError
        size_field = stream.read(length_bytes)
        header_size = int.from_bytes(size_field, "little")
        if len(size_field) != length_bytes or not 0 < header_size <= 10_000:
            raise ValueError
        header_bytes = stream.read(header_size)
        if len(header_bytes) != header_size or not header_bytes.endswith(b"\n"):
            raise ValueError
        header = ast.literal_eval(header_bytes.decode(encoding).strip())
        if (
            not isinstance(header, dict)
            or set(header) != {"descr", "fortran_order", "shape"}
            or not isinstance(header["descr"], str)
            or type(header["fortran_order"]) is not bool
            or not isinstance(header["shape"], tuple)
            or any(type(d) is not int for d in header["shape"])
        ):
            raise ValueError
    except (ValueError, EOFError, TypeError, OverflowError, SyntaxError, RecursionError):
        raise ValueError("Unsupported or invalid NumPy array header in the QCoDeS source.") from None
    shape = header["shape"]
    if len(shape) != 1 or not re.fullmatch(r"[|<>=][iuf][1248]", header["descr"]):
        raise ValueError("Only one-dimensional, real numeric QCoDeS arrays are supported.")
    try:
        dtype = np.dtype(header["descr"])
    except TypeError:
        raise ValueError("Only one-dimensional, real numeric QCoDeS arrays are supported.") from None
    size = shape[0]
    if size < 0 or size * dtype.itemsize != len(blob) - stream.tell():
        raise ValueError("The QCoDeS array payload does not match its header.")
    if size == 0:
        raise ValueError("An empty QCoDeS array cannot establish measurement coverage.")
    if size > remaining:
        raise ValueError("The QCoDeS measurement exceeds the maximum number of points.")
    return np.frombuffer(blob, dtype=dtype, count=size, offset=stream.tell())


def _read(
    db: sqlite3.Connection,
    run_id: int,
    variable: str,
    coordinates: tuple[str, ...],
    max_points: int,
) -> tuple[list[Point], dict[str, str | None], str | None]:
    columns = _columns(db, "runs")
    required = {"run_id", "result_table_name", "run_description", "is_completed"}
    if not required <= columns:
        raise ValueError("Not a supported QCoDeS SQLite database: run metadata columns are missing.")
    has_split_path = "raw_data_db_path" in columns
    split_column = ', "raw_data_db_path"' if has_split_path else ", NULL"
    guid_column = ', "guid"' if "guid" in columns else ", NULL"
    rows = db.execute(
        "SELECT result_table_name, run_description, is_completed"
        f"{split_column}{guid_column} FROM main.runs WHERE run_id = ? LIMIT 2",
        (run_id,),
    ).fetchall()
    if len(rows) != 1:
        raise ValueError("The QCoDeS run ID does not identify exactly one run.")
    table, description, completed, split_path, guid = rows[0]
    if not isinstance(guid, str) or not re.fullmatch(
        r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", guid
    ):
        guid = None
    else:
        guid = guid.lower()
    if completed != 1:
        raise ValueError("The QCoDeS run is not marked complete; audit a closed run.")
    if split_path not in (None, ""):
        raise ValueError("Split QCoDeS storage is not supported; provide a native database with measurements inlined.")
    selected = _params(description, variable, coordinates)
    units = {name: spec.get("unit") or None for name, spec in selected.items()}

    if not {"id", *selected} <= _columns(db, table):
        raise ValueError("The QCoDeS result table is missing the measurement or a required coordinate column.")
    types = [selected[axis]["paramtype"] for axis in coordinates]
    signal_type = selected[variable]["paramtype"]
    if signal_type != "array" and "array" in types:
        raise ValueError("A scalar QCoDeS measurement has an ambiguous array-valued coordinate.")

    wanted = ", ".join(_identifier(name) for name in (*coordinates, variable))
    # Native QCoDeS uses SQL NULL for rows that don't include this measurement.
    # An explicitly measured NaN is persisted as the text 'nan', or in an array.
    query = (
        f"SELECT {wanted} FROM main.{_identifier(table)} "
        f"WHERE {_identifier(variable)} IS NOT NULL ORDER BY id LIMIT ?"
    )
    points: list[Point] = []
    for *axes, signal in db.execute(query, (max_points + 1,)):
        remaining = max_points - len(points)
        if remaining <= 0:
            raise ValueError("The QCoDeS measurement exceeds the maximum number of points.")
        if signal_type == "numeric":
            key = tuple(_number(value, coordinate=True) for value in axes)
            points.append((key, _number(signal, coordinate=False)))
            continue
        measured = _array(signal, remaining)
        arrays = [
            _array(value, remaining) if axis_type == "array" else None
            for value, axis_type in zip(axes, types, strict=True)
        ]
        if any(array is not None and len(array) != len(measured) for array in arrays):
            raise ValueError("QCoDeS array coordinates do not match the measured sample length.")
        constants = [
            _number(value, coordinate=True) if array is None else None
            for value, array in zip(axes, arrays, strict=True)
        ]
        for i, value in enumerate(measured):
            key = tuple(
                constant if array is None else _number(array[i].item(), coordinate=True)
                for constant, array in zip(constants, arrays, strict=True)
            )
            points.append((key, _number(value.item(), coordinate=False)))
    if not points:
        raise ValueError("The QCoDeS run has no stored samples for that measurement.")
    return points, units, guid


def _source_snapshot(path: Path) -> tuple[int, int, int, int, int]:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("The QCoDeS source must be a regular local file.")
    if any(path.with_name(path.name + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError("The QCoDeS database has journal sidecars; audit a closed native SQLite snapshot.")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def read_qcodes(
    path: Path,
    run_id: int,
    variable: str,
    coordinates: tuple[str, ...],
    max_points: int = 1_000_000,
    *,
    metadata: dict | None = None,
) -> list[Point]:
    """Return one (coordinate tuple, measurement) per selected native sample.

    Only completed, closed QCoDeS snapshots with the measurement table in the
    same database are supported. Real scalar numerics and 1-D numeric array
    measurements with same-length array axes or scalar axes are accepted.
    Repeated coordinates are preserved; no source-side rounding is applied.
    """
    if type(run_id) is not int or not 0 < run_id < 2**63:
        raise ValueError("The QCoDeS run ID must be a positive SQLite integer.")
    if type(max_points) is not int or not 0 < max_points < 2**63 - 1:
        raise ValueError("The maximum number of points must be a positive SQLite integer.")
    if not isinstance(coordinates, tuple) or len(coordinates) > _MAX_AXES:
        raise ValueError("At most 16 source coordinates may be supplied.")
    for name in (variable, *coordinates):
        _identifier(name)
    if variable in coordinates or len(set(coordinates)) != len(coordinates):
        raise ValueError("Source coordinates must be distinct from one another and the measurement.")
    try:
        path = Path(path).resolve(strict=True)
        before = _source_snapshot(path)
        # For a closed snapshot immutable mode prevents creation of SQLite
        # sidecar files even when the database header still has WAL mode set.
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            db.execute("PRAGMA trusted_schema = OFF")
            db.execute("PRAGMA query_only = ON")
            if hasattr(db, "setlimit"):
                db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, _MAX_SQLITE_ROW)
            points, units, guid = _read(db, run_id, variable, coordinates, max_points)
        if _source_snapshot(path) != before:
            raise ValueError("The QCoDeS database changed during the audit; supply a closed snapshot.")
    except (OSError, sqlite3.Error, UnicodeError):
        raise ValueError("Could not read the QCoDeS database as a supported, closed SQLite snapshot.") from None
    if metadata is not None:
        metadata["units"] = units
        metadata["run_guid"] = guid
    return points

