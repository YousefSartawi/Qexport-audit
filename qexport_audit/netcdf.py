"""Read selected numeric NetCDF data without inferring axes or applying CF packing."""

from __future__ import annotations

from contextlib import contextmanager
from math import isfinite, isnan, prod
import os
from pathlib import Path
import stat
from uuid import UUID

_Number = int | float
_Row = tuple[tuple[_Number, ...], _Number | None]
_HDF5 = b"\x89HDF\r\n\x1a\n"
_CLASSIC = (b"CDF\x01", b"CDF\x02")


class _ReadError(ValueError):
    """An intentional, self-contained diagnostic for an unsupported export."""


class MissingNetCDFField(_ReadError):
    """An expected signal or coordinate does not exist in a readable export."""


@contextmanager
def _open_file(path: Path):
    # Avoid blocking on, or reading from, an accidentally supplied special file.
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise _ReadError("NetCDF input must be a regular local file.")
        yield stream


def _inspect_hdf5(stream, selected: tuple[str, ...], max_points: int) -> dict:
    """Refuse external data references and custom filters before any array reads."""
    import h5py

    storage_fills = {}
    with h5py.File(stream, "r") as handle:
        if len(handle) > max(4096, max_points):
            raise _ReadError("NetCDF file contains too many top-level objects.")
        for name in handle:
            # h5netcdf enumerates root variables eagerly to load their metadata.
            # Refuse references that could cause opening a different file.
            if not isinstance(handle.get(name, getlink=True), h5py.HardLink):
                raise _ReadError("NetCDF files with root HDF5 soft/external links are unsupported.")
            if name not in selected:
                continue
            obj = handle.get(name)
            if not isinstance(obj, h5py.Dataset):
                continue
            if obj.is_virtual or obj.external:
                raise _ReadError(f"NetCDF field {name!r} references data outside this file.")
            if prod(obj.shape) > max_points:
                raise _ReadError(f"NetCDF field {name!r} exceeds the {max_points} point limit.")
            properties = obj.id.get_create_plist()
            # Standard built-in filters plus the LZF filter shipped by h5py.
            for index in range(properties.get_nfilters()):
                if properties.get_filter(index)[0] not in {1, 2, 3, 4, 5, 6, 32000}:
                    raise _ReadError(f"NetCDF field {name!r} uses an unsupported HDF5 filter.")
            if obj.chunks and prod(obj.chunks) * obj.dtype.itemsize > 64 * 1024**2:
                raise _ReadError(f"NetCDF field {name!r} uses an HDF5 chunk larger than 64 MiB.")
            if obj.dtype.kind in "iuf" and properties.fill_value_defined() == h5py.h5d.FILL_VALUE_USER_DEFINED:
                storage_fills[name] = obj.fillvalue
    return storage_fills


def _number(value, name: str) -> _Number:
    # Convert integral NumPy dtypes directly to int (do not round via float).
    if value.dtype.kind in "iu":
        return int(value)
    if value.dtype.kind == "f" and value.dtype.itemsize <= 8:
        return float(value)
    raise _ReadError(f"NetCDF field {name!r} must contain real numeric values.")


def _check_field(field, name: str, max_points: int) -> None:
    if field.dtype.kind not in "iuf" or (field.dtype.kind == "f" and field.dtype.itemsize > 8):
        raise _ReadError(f"NetCDF field {name!r} must contain real numeric values.")
    if len(set(field.dims)) != len(field.dims):
        raise _ReadError(f"NetCDF field {name!r} uses the same dimension more than once.")
    if not 1 <= prod(field.shape) <= max_points:
        raise _ReadError(f"NetCDF field {name!r} must have 1 to {max_points} points.")
    # Packed values can be compared only after a specified decoding and rounding
    # policy. Reject instead of silently comparing raw codes (or widening ints).
    import numpy as np

    for key, identity in (("scale_factor", 1), ("add_offset", 0)):
        if key in field.attrs:
            attr = np.asarray(field.attrs[key])
            if attr.ndim != 0 or attr.dtype.kind not in "iuf" or attr.item() != identity:
                raise _ReadError(f"NetCDF field {name!r} uses unsupported CF scale_factor/add_offset packing.")
    if {"valid_range", "valid_min", "valid_max"} & field.attrs.keys():
        raise _ReadError(f"NetCDF field {name!r} uses unsupported CF valid range metadata.")
    unsigned = field.attrs.get("_Unsigned", "false")
    if isinstance(unsigned, bytes):
        unsigned = unsigned.decode("ascii", "replace")
    if not isinstance(unsigned, str) or unsigned.lower() != "false":
        raise _ReadError(f"NetCDF field {name!r} uses unsupported CF _Unsigned packing.")


def _missing_values(field, name: str, storage_fills: dict) -> set[_Number]:
    import numpy as np

    missing = set()
    for label in ("_FillValue", "missing_value"):
        if label in field.attrs:
            attr = np.asarray(field.attrs[label])
            if attr.ndim > 1 or not 1 <= attr.size <= 1024:
                raise _ReadError(f"NetCDF field {name!r} has unsupported {label} metadata.")
            missing.update(_number(item, name) for item in attr.reshape(-1))
    if name in storage_fills:
        missing.add(_number(np.asarray(storage_fills[name])[()], name))
    return missing


def _units(field, name: str) -> str | None:
    unit = field.attrs.get("units")
    if isinstance(unit, bytes):
        unit = unit.decode("utf-8", "replace")
    if unit is not None and not isinstance(unit, str):
        raise _ReadError(f"NetCDF field {name!r} has a non-text units attribute.")
    return unit


def _run_guid(dataset) -> str | None:
    valid: set[str] = set()
    for name in ("guid", "run_guid"):
        value = dataset.attrs.get(name)
        if isinstance(value, bytes):
            value = value.decode("ascii", "replace")
        if not isinstance(value, str):
            continue
        try:
            canonical = str(UUID(value))
        except ValueError:
            continue
        if canonical == value.lower():
            valid.add(canonical)
    if len(valid) > 1:
        raise _ReadError("NetCDF export declares conflicting run GUIDs.")
    return next(iter(valid), None)


def _extract(dataset, variable: str, coordinates: tuple[str, ...], limit: int, storage_fills: dict):
    from itertools import chain

    import numpy as np

    fields = {}
    for name in chain((variable,), coordinates):
        if name not in dataset.variables:
            raise MissingNetCDFField(f"Expected NetCDF field {name!r} does not exist.")
        fields[name] = dataset.variables[name]
        _check_field(fields[name], name, limit)
    value_field = fields[variable]
    positions = {dim: i for i, dim in enumerate(value_field.dims)}
    covered: set[str] = set()
    for name in coordinates:
        dims = fields[name].dims
        if not set(dims) <= positions.keys():
            raise _ReadError(f"Coordinate {name!r} has a dimension not used by {variable!r}.")
        covered.update(dims)
    if covered != positions.keys():
        raise _ReadError(f"Physical coordinates must account for every dimension of {variable!r}.")

    units = {name: _units(field, name) for name, field in fields.items()}
    missing = {name: _missing_values(field, name, storage_fills) for name, field in fields.items()}
    arrays = {name: field.values for name, field in fields.items()}
    coord_positions = [(name, tuple(positions[dim] for dim in fields[name].dims)) for name in coordinates]
    rows: list[_Row] = []
    for index in np.ndindex(value_field.shape):
        key = []
        for name, axes in coord_positions:
            pos = tuple(index[axis] for axis in axes)
            point = _number(arrays[name][pos], name)
            if (isinstance(point, float) and not isfinite(point)) or point in missing[name]:
                raise _ReadError(f"Physical coordinate {name!r} includes a missing or non-finite value.")
            key.append(point)
        value = _number(arrays[variable][index], variable)
        if value in missing[variable] or (isinstance(value, float) and isnan(value)):
            rows.append((tuple(key), None))
        elif isinstance(value, float) and not isfinite(value):
            raise _ReadError(f"NetCDF field {variable!r} includes an infinite value.")
        else:
            rows.append((tuple(key), value))
    return rows, units


def read_netcdf(
    path: Path,
    variable: str,
    coordinates: tuple[str, ...],
    max_points: int = 1_000_000,
    *,
    metadata: dict | None = None,
) -> list[_Row]:
    """Return signal samples keyed by explicitly named numeric physical coordinates.

    Supports local CDF-1/2 and root NetCDF4 HDF5, with exact native integers and
    no unit conversion. NaN, explicit fill/missing values, and HDF5 stored fill
    values become None only for signal data. Nonidentity CF packing and explicit
    validity ranges are rejected.
    """
    if not isinstance(max_points, int) or isinstance(max_points, bool) or max_points < 1:
        raise ValueError("The NetCDF point limit must be a positive integer.")
    if (
        not isinstance(variable, str)
        or not variable
        or isinstance(coordinates, str)
        or not coordinates
        or not all(isinstance(name, str) and name for name in coordinates)
        or len(set(coordinates)) != len(coordinates)
        or variable in coordinates
    ):
        raise ValueError("Name the signal and one or more distinct physical coordinate fields.")

    selected = (variable, *coordinates)
    try:
        import xarray as xr

        with _open_file(path) as stream:
            header = stream.read(8)
            stream.seek(0)
            storage_fills = {}
            source = stream
            if header == _HDF5:
                engine = "h5netcdf"
                options: dict = {}
                storage_fills = _inspect_hdf5(stream, selected, max_points)
                stream.seek(0)
            elif header[:4] in _CLASSIC:
                engine = "scipy"
                options = {"mmap": True}
                # xarray disables mmap on its file-object branch. A local
                # path is needed so SciPy does not eagerly read all arrays.
                source = Path(path).resolve()
                if not os.path.samestat(os.fstat(stream.fileno()), source.stat()):
                    raise _ReadError("NetCDF source changed while it was being opened.")
            else:
                raise _ReadError("Unsupported NetCDF file signature; use local NetCDF classic, 64-bit offset, or NetCDF4.")
            with xr.open_dataset(
                source,
                engine=engine,
                decode_cf=False,
                cache=False,
                create_default_indexes=False,
                backend_kwargs=options,
            ) as dataset:
                rows, units = _extract(dataset, variable, coordinates, max_points, storage_fills)
                run_guid = _run_guid(dataset)
    except _ReadError:
        raise
    except ImportError:
        raise ValueError("The NetCDF reader requires xarray, h5netcdf, h5py, and scipy.") from None
    except (OSError, ValueError, TypeError, IndexError, KeyError, RuntimeError, OverflowError):
        raise ValueError("Could not read the local NetCDF export with the supported reader.") from None
    if metadata is not None:
        metadata["units"] = units
        metadata["run_guid"] = run_guid
    return rows
