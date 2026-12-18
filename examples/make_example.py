"""Create small, wholly synthetic QCoDeS and NetCDF inputs for QExport Audit."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

POINTS = (
    (-0.5, 0.125),
    (0.0, 0.5),
    (0.75, 1.75),
    (1.25, 3.125),
    (2.0, 8.5),
)
REPEATED_POINTS = ((0.0, 0.5), (0.0, 0.625), (0.75, 1.75))
REORDER = (4, 2, 0, 3, 1)
CONTRACT = {
    "schema": 1,
    "series": [{"source": "signal", "export": "signal", "coordinates": {"voltage": "voltage"}}],
}
EXAMPLE_FILENAMES = (
    "runs.db",
    "run_ids.json",
    "contract.json",
    "correct_reordered.nc",
    "missing_point.nc",
    "ambiguous_repeat.nc",
    "wrong_association.nc",
    "wrong_units.nc",
)


def make_example(directory: str | Path) -> int:
    """Write examples in a new or empty directory; return the main QCoDeS run ID."""
    import qcodes
    import xarray as xr
    from qcodes.dataset import Measurement, initialise_or_create_database_at, load_or_create_experiment

    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    if any((directory / name).exists() or (directory / name).is_symlink() for name in EXAMPLE_FILENAMES):
        raise FileExistsError("Example output already exists; choose a new directory")

    def save_run(name, points):
        measurement = Measurement(exp=experiment, name=name)
        measurement.register_custom_parameter("voltage", unit="V", paramtype="numeric")
        measurement.register_custom_parameter(
            "signal", unit="nA", setpoints=("voltage",), paramtype="numeric"
        )
        measurement.register_custom_parameter("elapsed", unit="s", paramtype="numeric")
        with measurement.run(write_in_background=False) as saver:
            for step, (voltage, signal) in enumerate(points):
                saver.add_result(("voltage", voltage), ("signal", signal), ("elapsed", float(step)))
        return saver.run_id

    previous_location = qcodes.config.core.db_location
    try:
        # Use one self-contained file; QCoDeS normally enables WAL.
        initialise_or_create_database_at(str(directory / "runs.db"), journal_mode="DELETE")
        experiment = load_or_create_experiment("synthetic export audit", sample_name="no hardware")
        main_id = save_run("initial voltage scan", POINTS)
        repeat_id = save_run("scan with repeated setpoint", REPEATED_POINTS)
    finally:
        qcodes.config.core.db_location = previous_location

    def save_netcdf(name, points, dimension="point", voltage_unit="V"):
        voltage, values = zip(*points)
        output = xr.Dataset(
            data_vars={
                "signal": (dimension, list(values), {"units": "nA"}),
                "elapsed": (dimension, [float(i) for i in range(len(points))], {"units": "s"}),
            },
            coords={"voltage": (dimension, list(voltage), {"units": voltage_unit})},
            attrs={"description": "Synthetic QExport Audit example; no hardware data"},
        )
        output.to_netcdf(directory / name, engine="scipy")

    reordered = tuple(POINTS[i] for i in REORDER)
    save_netcdf("correct_reordered.nc", reordered)
    save_netcdf("missing_point.nc", reordered[:-1])
    save_netcdf("wrong_units.nc", reordered, voltage_unit="mV")
    save_netcdf("ambiguous_repeat.nc", tuple(reversed(REPEATED_POINTS)))
    # Preserving both sets of numbers is not enough: shuffling just the
    # voltage labels assigns the original signal readings to the wrong points.
    # The unrelated elapsed channel mirrors the export layout concern in
    # QCoDeS issue #5232; this is not a literal reproduction of that issue.
    misassociated = tuple((voltage, value) for (voltage, _), (_, value) in zip(reordered, POINTS))
    save_netcdf("wrong_association.nc", misassociated, dimension="index")

    (directory / "contract.json").write_text(json.dumps(CONTRACT, indent=2) + "\n", encoding="utf-8")
    run_ids = {"scan": main_id, "repeat": repeat_id}
    (directory / "run_ids.json").write_text(json.dumps(run_ids, indent=2) + "\n", encoding="utf-8")
    return main_id


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="New output directory for the synthetic files")
    args = parser.parse_args()
    try:
        run_id = make_example(args.directory)
    except FileExistsError as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Synthetic inputs created in {args.directory} (scan run ID {run_id}).")
    print("See run_ids.json for the repeat run ID.")


if __name__ == "__main__":
    main()
