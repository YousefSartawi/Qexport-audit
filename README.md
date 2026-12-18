# QExport Audit

**Check a NetCDF export against the original QCoDeS measurements before you share it.**

An export can open and look right even when a reading is missing or tied to the wrong voltage. QExport Audit compares the exported file with the original QCoDeS SQLite run. It matches readings by physical coordinates instead of row order, and reports missing readings, changed values, or mismatched units. It leaves both files untouched and doesn't upload them.

[Download v0.3.0](https://github.com/YousefSartawi/Qexport-audit/releases/tag/v0.3.0) · [Try the demo](#try-the-demo) · [Check your own files](#check-your-own-files)

![QExport Audit dashboard with a synthetic audit example](docs/screenshots/dashboard-desktop.png)

## Windows quick start: no Python installation

1. Download the [Windows x64 portable ZIP](https://github.com/YousefSartawi/Qexport-audit/releases/tag/v0.3.0-windows.1) on a 64-bit Intel or AMD Windows PC.
2. In File Explorer, right-click the ZIP and choose **Extract All**.
3. In the extracted folder, double-click **Open QExport Audit.cmd**. Keep the launcher window open while using the dashboard.
4. Select **Mislabeled export** and click **Run example**. The demo should flag four readings assigned to the wrong voltage.

The ZIP bundles Python and the reader dependencies. The launcher and demo were tested on one Windows PC; this does not cover all Windows versions or real lab datasets. Mac users should use the Terminal steps below.

## Try the demo

You don't need lab files, an account, or an API key. You do need **Python 3.11 or newer**.

1. From the [release page](https://github.com/YousefSartawi/Qexport-audit/releases/tag/v0.3.0), download `qexport_audit-0.3.0-py3-none-any.whl`.
2. Open a terminal in the folder where you downloaded it. Install it and start the dashboard:

   **Windows (PowerShell)**

   ~~~powershell
   py -m pip install .\qexport_audit-0.3.0-py3-none-any.whl
   py -m qexport_audit dashboard --open
   ~~~

   **Linux and macOS**

   ~~~sh
   python3 -m venv .venv
   .venv/bin/python -m pip install ./qexport_audit-0.3.0-py3-none-any.whl
   .venv/bin/python -m qexport_audit dashboard --open
   ~~~

3. In the dashboard, select **Mislabeled export** and click **Run example**. It should flag four readings assigned to the wrong voltage. Try the correctly reordered example to see why a row-by-row comparison would give the wrong answer.

If the browser doesn't open automatically, open the private link printed in the terminal. Keep the terminal running while you use the dashboard. Press **Ctrl+C** when you're done. Installation may download Python dependencies; audits do not need a network connection.

**Tested on Linux with Python 3.12.** Windows and macOS instructions are provided but haven't been verified on those platforms.

## Check your own files

1. Select a closed, standalone QCoDeS SQLite snapshot and its NetCDF export. Don't drop SQLite journal files to make a snapshot; use your lab's backup procedure.
2. Enter the run ID. Map the reading and physical coordinates, such as `measured_current` to `current` and `bias_voltage` to `voltage`.
3. Run the audit. It reports **match**, **discrepancy**, or **inconclusive** when it can't compare safely. You can download the report as JSON.

The dashboard accepts files up to 64 MiB each and can map one series through the form. Use a JSON mapping contract for multiple series, tolerances, or intentional subsets, or the terminal for larger files. The dashboard uses temporary copies on your computer and removes them when the request finishes normally. The checker does not repair exports or verify the instrument itself.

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

## Run the sample data from the terminal

The downloadable source bundle includes a ready-to-use `demo-data/` folder. Once installed, run a passing case and a bad export:

~~~sh
qexport-audit audit --db demo-data/runs.db --run-id 1 --export demo-data/correct_reordered.nc --contract demo-data/contract.json
qexport-audit audit --db demo-data/runs.db --run-id 1 --export demo-data/wrong_association.nc --contract demo-data/contract.json --show-details
~~~

A second run (ID 2, `ambiguous_repeat.nc`) demonstrates an inconclusive match when repeats have no separate identifier. To generate a separate set of synthetic fixtures and run the tests from a source checkout, install the development extra:

~~~sh
python -m pip install ".[dev]"
python examples/make_example.py ./generated-demo-data
python -m qexport_audit audit --db generated-demo-data/runs.db --run-id 1 --export generated-demo-data/correct_reordered.nc --contract generated-demo-data/contract.json
python -m qexport_audit audit --db generated-demo-data/runs.db --run-id 1 --export generated-demo-data/wrong_association.nc --contract generated-demo-data/contract.json --show-details
python -m pytest -q
~~~

The first audit should pass; the second should report a discrepancy. Use the run ID printed by the generator if it differs. Demo data are simulated, not evidence of an actual lab error.

## Supported scope and why it matters

First target: complete QCoDeS runs with directly identifiable real numeric observations in the provided SQLite database, compared against numeric point or grid data in one local NetCDF file. Unsupported representations are reported rather than inferred. No remote files, split raw-storage databases, implicit unit conversion, opaque external links, nonidentity CF packing, CF validity-range attributes, multidimensional native array cells, general inferred-variable lineages, or automatic repair.

A [reported QCoDeS bug](https://github.com/microsoft/Qcodes/issues/5232) changed a measurement’s physical coordinate to row numbers in conversion. A [different issue](https://github.com/microsoft/Qcodes/issues/7522) reports missing inferred values in an export. The public [quantum-device dataset](https://zenodo.org/records/24090394) documents an actual QCoDeS-to-NetCDF workflow. It is an intended validation target, not evidence that the published data are wrong. Current tests are on deliberately constructed, genuine-format fixtures; the large public archive has not been audited.

For confidential research, run locally with your usual data-handling controls. Exported reports can identify variables and optional coordinate keys. Do not post them publicly unless you have reviewed those fields.

MIT-licensed prototype; not affiliated with QCoDeS or any quantum hardware provider.
