"""Fail-closed matching of independently read measurement points."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
import json
import math
from pathlib import Path
import re
from uuid import UUID

Number = int | float
Coordinate = tuple[Number, ...]
Point = tuple[Coordinate, Number | None]
_CODES = {"pass": 0, "discrepancy": 1, "inconclusive": 2}
_MAX_CONTRACT_BYTES = 65_536
_MAX_SERIES = 32
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,127}\Z", re.ASCII)


@dataclass(frozen=True)
class Series:
    source: str
    export: str
    coordinates: tuple[tuple[str, str], ...]
    select: tuple[tuple[str, tuple[Number, ...]], ...]
    atol: Number
    rtol: Number


def _num(value: object) -> bool:
    return type(value) is int and value.bit_length() <= 128 or type(value) is float and math.isfinite(value)


def _name(value: object) -> bool:
    return isinstance(value, str) and _NAME.fullmatch(value) is not None


def _unique_object(entries):
    obj = {}
    for key, value in entries:
        if key in obj:
            raise ValueError("The contract contains a repeated JSON key.")
        obj[key] = value
    return obj


def read_contract(path: Path) -> list[Series]:
    try:
        with path.open("rb") as file:
            payload = file.read(_MAX_CONTRACT_BYTES + 1)
    except OSError as exc:
        raise ValueError("Couldn't read the contract file.") from exc
    if len(payload) > _MAX_CONTRACT_BYTES:
        raise ValueError("Contract files must be at most 64 KiB.")
    try:
        obj = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_object)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise ValueError("The contract must be valid UTF-8 JSON without repeated keys.") from exc
    if (
        not isinstance(obj, dict) or set(obj) != {"schema", "series"}
        or type(obj["schema"]) is not int or obj["schema"] != 1
        or not isinstance(obj["series"], list) or not 1 <= len(obj["series"]) <= _MAX_SERIES
    ):
        raise ValueError("Use schema 1 with a nonempty series array of at most 32 specifications.")
    specs, source_names, dest_names = [], set(), set()
    for index, spec in enumerate(obj["series"], 1):
        entry = f"Contract series {index}"
        if not isinstance(spec, dict) or not {"source", "export", "coordinates"} <= set(spec) or set(spec) - {
            "source", "export", "coordinates", "select", "atol", "rtol",
        }:
            raise ValueError(f"{entry}: provide source, export and coordinates; select, atol and rtol are optional.")
        source, export, coordinates = spec["source"], spec["export"], spec["coordinates"]
        if not _name(source) or not _name(export):
            raise ValueError(f"{entry}: use simple nonempty variable names.")
        if not isinstance(coordinates, dict) or not 1 <= len(coordinates) <= 8 or any(
            not _name(a) or not _name(b) for a, b in coordinates.items()
        ) or len(set(coordinates.values())) != len(coordinates) or source in coordinates or export in coordinates.values():
            raise ValueError(f"{entry}: map 1–8 distinct physical coordinates; don't reuse the measured variable as its own axis.")
        if source in source_names or export in dest_names:
            raise ValueError(f"{entry}: source and export variable names must each be used once.")
        source_names.add(source)
        dest_names.add(export)
        select = spec.get("select", {})
        if not isinstance(select, dict) or not set(select) <= set(coordinates) or any(
            not isinstance(values, list) or not 1 <= len(values) <= 10_000
            or any(not _num(value) for value in values) or len(set(values)) != len(values)
            for values in select.values()
        ):
            raise ValueError(f"{entry}: select must map declared source axes to unique finite numeric values.")
        atol, rtol = spec.get("atol", 0), spec.get("rtol", 0)
        if not _num(atol) or not _num(rtol) or atol < 0 or not 0 <= rtol < 1:
            raise ValueError(f"{entry}: use nonnegative value tolerances, with rtol below 1.")
        specs.append(Series(source, export, tuple(coordinates.items()),
                            tuple((key, tuple(vals)) for key, vals in select.items()), atol, rtol))
    return specs


def _matches(left: Number, right: Number, atol: Number, rtol: Number) -> bool:
    if left == right:
        return True
    if not (atol or rtol):
        return False
    # str() preserves large integer values and represents stored floats
    # without coercing an integer into an imprecise floating-point number.
    a, b = Decimal(str(left)), Decimal(str(right))
    return abs(a-b) <= max(Decimal(str(atol)), Decimal(str(rtol)) * max(abs(a), abs(b)))


def _group(points: list[Point]) -> dict[Coordinate, list[Number | None]]:
    groups = defaultdict(list)
    for key, value in points:
        groups[key].append(value)
    return groups


def _flag(counts: Counter, examples: list, kind: str, key=None):
    counts[kind] += 1
    if key is not None and len(examples) < 12:
        examples.append({"kind": kind, "coordinates_in_contract_order": list(key)})


def compare_points(source: list[Point], exported: list[Point], spec: Series,
                   source_meta: dict | None = None, export_meta: dict | None = None,
                   show_details: bool = False) -> dict:
    """Compare one declared series only. Ambiguous repetitions never pass."""
    counts: Counter = Counter()
    details: list[dict] = []
    restrictions = {next(i for i, (axis, _) in enumerate(spec.coordinates) if axis == key): set(values)
                    for key, values in spec.select}
    initial = len(source)
    source = [(key, value) for key, value in source if all(key[i] in values for i, values in restrictions.items())]
    old, new = _group(source), _group(exported)
    if not old:
        _flag(counts, details, "empty_source_selection")
    if restrictions and old:
        for i, requested in restrictions.items():
            if not requested.issubset({key[i] for key in old}):
                _flag(counts, details, "selection_includes_unobserved_coordinates")

    units_old = (source_meta or {}).get("units", {})
    units_new = (export_meta or {}).get("units", {})
    unit_fields = [(spec.source, spec.export), *spec.coordinates]
    for a, b in unit_fields:
        u, v = units_old.get(a), units_new.get(b)
        if not u and not v:
            continue
        if not u or not v:
            _flag(counts, details, "unit_unverified")
        elif u.strip() != v.strip():
            _flag(counts, details, "unit_label_changed")
    # Ignore additional empty cells in rectangular exports of sparse sweeps:
    # they are padding, not observed measurements. Never ignore a missing
    # value where a finite native observation is expected.
    for key, group in old.items():
        output = new.get(key, [])
        if len(group) != 1 or len(output) > 1:
            _flag(counts, details, "ambiguous_repeated_coordinate", key)
            continue
        value = group[0]
        if value is None:
            _flag(counts, details, "source_value_unverified", key)
        elif not output or output[0] is None:
            _flag(counts, details, "missing_observation", key)
        elif _matches(value, output[0], spec.atol, spec.rtol):
            _flag(counts, details, "matched")
        else:
            _flag(counts, details, "changed_value", key)
    if old:
        for key, group in new.items():
            if key not in old and any(value is not None for value in group):
                _flag(counts, details, "unexpected_coordinate", key)
    discrepancies = {"missing_observation", "changed_value", "unexpected_coordinate", "unit_label_changed"}
    unverified = {"empty_source_selection", "selection_includes_unobserved_coordinates",
                  "source_value_unverified", "ambiguous_repeated_coordinate", "unit_unverified"}
    status = "discrepancy" if discrepancies & counts.keys() else "inconclusive" if unverified & counts.keys() else "pass"
    report = {"source": spec.source, "export": spec.export, "coordinates": dict(spec.coordinates),
              "status": status, "source_points": len(source), "excluded_source_points": initial-len(source),
              "export_nonempty_points": sum(value is not None for _, value in exported),
              "counts": dict(counts),
              "unit_labels_checked": sum(bool(units_old.get(a) and units_new.get(b)) for a, b in unit_fields)}
    if show_details:
        report["examples"] = details
    return report


def _run_identifier(metadata):
    try:
        return UUID(str(metadata.get("run_guid", "")))
    except (AttributeError, ValueError):
        return None


def _fingerprint(path):
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def audit(db: Path, run_id: int, export_path: Path, specs: list[Series],
          max_points: int = 1_000_000, show_details: bool = False) -> dict:
    from . import __version__
    from .source import read_qcodes
    from .netcdf import MissingNetCDFField, read_netcdf

    if not specs:
        raise ValueError("At least one series is required.")
    start = (_fingerprint(db), _fingerprint(export_path))
    results = []
    for s in specs:
        axes_a, axes_b = tuple(a for a,b in s.coordinates), tuple(b for a,b in s.coordinates)
        source_meta: dict = {}
        export_meta: dict = {}
        try:
            source = read_qcodes(db, run_id, s.source, axes_a, max_points, metadata=source_meta)
            dest = read_netcdf(export_path, s.export, axes_b, max_points, metadata=export_meta)
            result = compare_points(source, dest, s, source_meta, export_meta, show_details)
            source_id, destination_id = _run_identifier(source_meta), _run_identifier(export_meta)
            result["run_identifier"] = "not_checked"
            if source_id and destination_id:
                result["run_identifier"] = "matched" if source_id == destination_id else "mismatch"
                if source_id != destination_id:
                    result["status"] = "discrepancy"
                    result["counts"]["run_identifier_changed"] = 1
        except ValueError as exc:
            status = "discrepancy" if isinstance(exc, MissingNetCDFField) else "inconclusive"
            result = {"source": s.source, "export": s.export, "coordinates": dict(s.coordinates),
                      "status": status, "counts": {}, "reason": str(exc)}
        results.append(result)
    if start != (_fingerprint(db), _fingerprint(export_path)):
        raise ValueError("An input changed during the audit. Retry with closed, stable snapshots.")
    statuses = {r["status"] for r in results}
    status = "discrepancy" if "discrepancy" in statuses else "inconclusive" if "inconclusive" in statuses else "pass"
    return {"schema": 1, "version": __version__, "status": status, "run_id": run_id,
            "series": results, "scope": "Only the series, coordinate labels and expected subset declared in the contract.",
            "limits": ["A successful match does not confirm what the instrument measured.",
                       "Missing unit labels on both sides are not checked.",
                       "No output here certifies variables outside the declared scope."]}


def exit_code(report: dict) -> int:
    return _CODES[report["status"]]
