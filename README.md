# QExport Audit

**Did the file you shared keep the measurements you actually recorded?**

This prototype compares a local QCoDeS measurement run with its existing NetCDF export. It reads the native records independently of the converter being checked and matches observations by declared physical coordinates, not row order. It reports missing readings, changed values, unexpected coordinates, mismatched declared units, and cases it cannot verify. It never starts an instrument, writes to either input, or uploads data.

## Install

Python 3.11+ is required. This build was tested on Linux with Python 3.12; Windows and macOS haven't been verified.

From the extracted source folder:

~~~sh
python -m venv .venv
python -m pip install .
~~~

Activate or select the virtual environment before installing and running. If you haven't activated it yet, skip the second command above and use the appropriate environment Python below. On Windows PowerShell, or if activation is unavailable, use its Python directly:

~~~pwsh
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe -m qexport_audit --help
~~~

On macOS/Linux, use `.venv/bin/python`. The release wheel can be installed instead of the source; that install may fetch the documented reader dependencies from PyPI. **Auditing uses no provider account or network service.**

## Open the dashboard

After installation, run:

~~~sh
python -m qexport_audit dashboard --open
~~~

If your browser doesn't open automatically, follow the private link printed in the terminal. To get a fresh link after reloading or closing the page, stop the command with Ctrl+C and start it again.

1. Start with a **Demo**: a correctly reordered export, mislabeled readings, a missing point, or repeated coordinates with no repeat ID.
2. To check your own files, select a **closed, standalone QCoDeS SQLite snapshot** and its NetCDF export, enter the run ID and match the measurement and physical axes. The manual form supports one series. Use **Use a JSON mapping contract** for multiple series, tolerances or subsets, within the dashboard's 32 KiB request-settings limit. The terminal also supports these contracts and larger settings.
3. Run the audit and download the JSON result if needed. Coordinate examples are optional when you supply your own data.

The dashboard listens on this computer only. It copies selected files temporarily to the local checker and removes those copies when the request finishes (normal Ctrl+C waits for the active request to clean up). A forced process kill may leave temporary copies. It does not upload to a cloud service or change the originals. It cannot verify whether your selected source omitted a live SQLite journal; you must supply a finalized snapshot. Each file is limited to 64 MiB in the dashboard; use the terminal for larger local snapshots. No account or external web assets are used.

## Audit one run from the terminal

Choose a completed QCoDeS run in a closed, standalone local SQLite snapshot, its stable NetCDF export and a small JSON contract. The checker declines a database with WAL, SHM or rollback journal sidecars; make a proper finalized SQLite snapshot according to your lab's backup procedure, rather than discarding journal files. This example maps a source current measurement to a differently named export variable; the voltage coordinate is also renamed:

~~~json
{
  "schema": 1,
  "series": [
    {
      "source": "measured_current",
      "export": "current",
      "coordinates": {"bias_voltage": "voltage"},
      "atol": 0,
      "rtol": 0
    }
  ]
}
~~~

~~~sh
qexport-audit audit --db runs.db --run-id 1 --export report.nc --contract contract.json
~~~

Use `python -m qexport_audit` if the console command is not on PATH. Add `--format json` for machine-readable output. `--show-details` includes at most 12 example coordinate keys per series (no reading values); leave it off if coordinate values are private.

### What counts as a match

- Coordinates compare exactly. Order and axis/variable *names* may differ if the names are explicitly mapped. The contract must list the real physical coordinates; row numbers are not a substitute.
- Numeric measurement values compare exactly by default. Explicit `atol` and `rtol` are optional, symmetric value tolerances only, not tolerances for axes.
- An optional `"select":{"bias_voltage":[0.1,0.2]}` declares an exact source subset. Unlisted source records are intentionally excluded; an unexpected exported measurement still counts as a discrepancy. The contract filters actual native observations; it does not assert that every combination in a Cartesian grid was meant to be acquired.
- Duplicate coordinate keys are not paired by guessing. When a repeat index is actually retained as a native and exported coordinate, include it in the contract. Otherwise a repeated key is inconclusive. Native missing values are inconclusive; NaN padding introduced outside the selected observations isn't counted as a measurement.
- Units are compared as declared text, not converted. A missing label on one side is inconclusive; when both are missing, no unit check is claimed. An exported run GUID is checked only when both inputs provide it.
- The audit covers the series you list, not the entire run, the instrument, or the scientific analysis. It uses the explicitly mapped numeric axis fields; it is not a general validator of all CF metadata or plot-generation code. It does not assume that a figure’s normalization, averaging or other transformation is reversible.

| Exit | Meaning |
| --- | --- |
| 0 | The audited observations matched within the declared scope. |
| 1 | A discrepancy was found. Other series or observations can still be inconclusive. |
| 2 | Not enough comparable evidence to call a match. |
| 3 | Unusable input or contract. CLI usage errors are handled by argparse. |

## Try it without lab equipment

The downloadable source bundle includes a ready-to-use `demo-data/` folder. Once installed, run a passing case and a bad export:

~~~sh
qexport-audit audit --db demo-data/runs.db --run-id 1 --export demo-data/correct_reordered.nc --contract demo-data/contract.json
qexport-audit audit --db demo-data/runs.db --run-id 1 --export demo-data/wrong_association.nc --contract demo-data/contract.json --show-details
~~~

A second run (ID 2, `ambiguous_repeat.nc`) demonstrates an inconclusive match when repeats have no separate identifier. For a fresh checkout, or to regenerate the synthetic fixtures and run tests, install the development extra:

~~~sh
python -m pip install ".[dev]"
python examples/make_example.py ./demo-data
python -m qexport_audit audit --db demo-data/runs.db --run-id 1 --export demo-data/correct_reordered.nc --contract demo-data/contract.json
python -m qexport_audit audit --db demo-data/runs.db --run-id 1 --export demo-data/wrong_association.nc --contract demo-data/contract.json --show-details
python -m pytest -q
~~~

The first audit should pass; the second should report a discrepancy. Use the run ID printed by the generator if it differs. Demo data are simulated, not evidence of an actual lab error.

## Supported scope and why it matters

First target: complete QCoDeS runs with directly identifiable real numeric observations in the provided SQLite database, compared against numeric point or grid data in one local NetCDF file. Unsupported representations are reported rather than inferred. No remote files, split raw-storage databases, implicit unit conversion, opaque external links, nonidentity CF packing, CF validity-range attributes, multidimensional native array cells, general inferred-variable lineages, or automatic repair.

A [reported QCoDeS bug](https://github.com/microsoft/Qcodes/issues/5232) changed a measurement’s physical coordinate to row numbers in conversion. A [different issue](https://github.com/microsoft/Qcodes/issues/7522) reports missing inferred values in an export. The public [quantum-device dataset](https://zenodo.org/records/24090394) documents an actual QCoDeS-to-NetCDF workflow. It is an intended validation target, not evidence that the published data are wrong. Current tests are on deliberately constructed, genuine-format fixtures; the large public archive has not been audited.

For confidential research, run locally with your usual data-handling controls. Exported reports can identify variables and optional coordinate keys. Do not post them publicly unless you have reviewed those fields.

MIT-licensed prototype; not affiliated with QCoDeS or any quantum hardware provider.
