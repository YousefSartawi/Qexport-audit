"""Real on-disk fixtures for the bounded NetCDF reader."""

from uuid import uuid4

import h5py
import numpy as np
import pytest
import xarray as xr

from qexport_audit.netcdf import MissingNetCDFField, read_netcdf


@pytest.mark.parametrize(
    "engine, format",
    [("scipy", "NETCDF3_CLASSIC"), ("scipy", "NETCDF3_64BIT"), ("h5netcdf", "NETCDF4")],
)
def test_grid_names_not_filename_or_array_order(tmp_path, engine, format):
    path = tmp_path / "export.not_nc"
    guid = str(uuid4())
    dataset = xr.Dataset(
        {"signal": (("bias_index", "step"), [[1.0, 2.0], [3.0, np.nan]], {"units": "V"})},
        coords={"run_time": ("step", [3, 4]), "bias": ("bias_index", [1, 2], {"units": "A"})},
        attrs={"run_guid": guid.upper()},
    )
    dataset.to_netcdf(path, engine=engine, format=format)
    metadata = {}
    assert read_netcdf(path, "signal", ("run_time", "bias"), metadata=metadata) == [
        ((3, 1), 1.0),
        ((4, 1), 2.0),
        ((3, 2), 3.0),
        ((4, 2), None),
    ]
    assert metadata == {"units": {"signal": "V", "run_time": None, "bias": "A"}, "run_guid": guid}


def test_pointwise_keys_exact_uint64_and_storage_fill(tmp_path):
    path = tmp_path / "export.nc"
    n = 2**64
    xr.Dataset(
        {
            "signal": ("point", np.array([n - 3, n - 2, n - 1], dtype="uint64")),
            "timestamp": ("point", np.array([n - 6, n - 5, n - 4], dtype="uint64")),
            "bias": ("point", [3, 4, 3]),
        },
    ).to_netcdf(path, engine="h5netcdf", encoding={"signal": {"_FillValue": np.uint64(n - 1)}})
    # Real files may declare a physical storage fill without a NetCDF attribute.
    with h5py.File(path, "r+") as h5:
        del h5["signal"].attrs["_FillValue"]
    assert read_netcdf(path, "signal", ("timestamp", "bias")) == [
        ((n - 6, 3), n - 3),
        ((n - 5, 4), n - 2),
        ((n - 4, 3), None),
    ]


def test_missing_fields_extra_dimensions_and_point_limit(tmp_path):
    path = tmp_path / "export.nc"
    xr.Dataset(
        {"signal": (("point", "repeat"), [[1, 2], [3, 4], [5, 6]])},
        coords={"timestamp": ("point", [7, 8, 9]), "batch": ("other", [1, 2])},
    ).to_netcdf(path, engine="h5netcdf")
    with pytest.raises(MissingNetCDFField, match="Expected NetCDF field"):
        read_netcdf(path, "volts", ("timestamp",))
    with pytest.raises(MissingNetCDFField, match="Expected NetCDF field"):
        read_netcdf(path, "signal", ("time",))
    with pytest.raises(ValueError, match="account for every dimension"):
        read_netcdf(path, "signal", ("timestamp",))
    with pytest.raises(ValueError, match="not used"):
        read_netcdf(path, "signal", ("batch",))
    with pytest.raises(ValueError, match="point limit"):
        read_netcdf(path, "signal", ("timestamp",), max_points=2)


@pytest.mark.parametrize(
    "coord, attrs, diagnostic",
    [
        ([1, np.nan], {}, "missing or non-finite"),
        (["a", "b"], {}, "real numeric"),
        ([1, 2], {"scale_factor": 0.1}, "CF scale_factor/add_offset"),
        ([1, 2], {"valid_range": [0, 1]}, "CF valid range"),
    ],
)
def test_invalid_coordinates_and_packing_fail_closed(tmp_path, coord, attrs, diagnostic):
    path = tmp_path / "export.nc"
    xr.Dataset(
        {"signal": ("point", [1, 2], attrs)}, coords={"physical": ("point", coord)}
    ).to_netcdf(path, engine="h5netcdf")
    with pytest.raises(ValueError, match=diagnostic):
        read_netcdf(path, "signal", ("physical",))


def test_reject_unrelated_signature_and_external_hdf_link(tmp_path):
    path = tmp_path / "some.nc"
    path.write_bytes(b"not NetCDF")
    with pytest.raises(ValueError, match="Unsupported NetCDF file signature"):
        read_netcdf(path, "signal", ("physical",))
    xr.Dataset(
        {"signal": ("point", [1, 2])}, coords={"physical": ("point", [1, 2])}
    ).to_netcdf(path, engine="h5netcdf")
    with h5py.File(path, "r+") as h5:
        h5["excursion"] = h5py.ExternalLink("/does/not/exist", "outside")
    with pytest.raises(ValueError, match="external links"):
        read_netcdf(path, "signal", ("physical",))
