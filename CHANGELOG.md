# Changelog

## 0.3.0 — Measurement bench redesign

- Replaced the dashboard with a lab worksheet and a circuit-inspired comparison diagram.
- Clearer visual hierarchy for file inputs, the physical-axis mapping, and the evidence report.
- The same local-only workflow and audit rules; no new account, cloud service, or runtime dependency.

## 0.2.0 — Local dashboard

- File pickers, physical-axis mapping, four ready-to-run demos and JSON reports.
- Ephemeral localhost session; no cloud uploads, browser data persistence or changes to original files.
- Terminal interface remains available for batch checks, larger files and advanced contracts.

## 0.1.0 — Prototype

- Independently read completed QCoDeS SQLite observations and compare
  them with an existing local NetCDF classic or NetCDF4 export.
- Match declared numeric coordinates independently of record order.
- Report missing and unexpected coordinates, changed readings, declared
  unit disagreements, and unmatchable repeats. Validate run identifiers
  when present on both sides.
- Provide a portable CLI, JSON contract, synthetic example files,
  and real-format reader and end-to-end tests.

The instrument, private lab data, large public archives, and other
operating systems are outside the verified scope of this prototype.
