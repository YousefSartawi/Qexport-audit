# QExport Audit v0.3.0: real-data validation

QExport Audit matched all 50,041 observations across two completed runs from a published quantum-lab dataset. In separate copies of the exports, swapping two readings caused the tool to flag exactly those two readings in each run.

## Source and scope

Maksim Borovkov, [Low-Noise Quantum Dots in Ultra-Shallow Ge/SiGe Heterostructures for Prototyping Hybrid Semiconducting-Superconducting Devices](https://research-explorer.ista.ac.at/record/22242), ISTA (2026), DOI 10.15479/AT-ISTA-22242, CC BY 4.0. The original QCoDeS SQLite database is the `max_TIAnoise_Heliox.db` member of the authors’ archive. These are real measurements from the study deposit, not the software’s synthetic demo. We generated new NetCDF files with QCoDeS’s own exporter from a disposable database copy. We did not compare with an author-supplied NetCDF file or validate the paper’s analysis.

## Results

| Run | Series and units | Unchanged export | Deliberately altered copy |
| --- | --- | --- | --- |
| 1 | Current (A) vs. bias voltage (mV), 41 readings | 41 matched, exit 0 | 39 matched, 2 changed, exit 1 |
| 20 | Voltage (V) vs. time (s), 50,000 readings | 50,000 matched, exit 0 | 49,998 matched, 2 changed, exit 1 |

The run identifier and both declared units matched for both runs. The test required exact values and coordinates (no tolerance). The changed copies kept the original coordinates and swapped just two distinct values. SHA-256 verified that QExport Audit did not change any of its inputs.

## How the test was run

- On Linux with Python 3.12, QCoDeS 0.63.0 produced one new NetCDF export per completed run, using a disposable copy of the database from the cited deposit.
- The [QExport Audit v0.3.0 wheel](https://github.com/YousefSartawi/Qexport-audit/releases/tag/v0.3.0) compared the original SQLite file against each export. The mappings were `current` by `voltage_bias` (run 1) and `dmm_timetrace` by `dmm_time_axis` (run 20).
- A negative control swapped two distinct values in a copy of each NetCDF file, leaving its coordinate and unit metadata in place. Each altered copy was checked with the same mapping.

This verifies two mapped series from one database. It does not certify all export formats or runs, instrument accuracy, the study conclusions, or use by independent labs. The dataset and individual readings are not redistributed here.
