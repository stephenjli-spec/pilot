"""Standalone privacy and completeness checker for Pilot Run 2 exports.

Verifies that an export staging folder contains all 16 expected Pilot Run 2
files, contains zero online-only spot-check files or client IDs, and satisfies
the minimum cell-size suppression threshold before crossing the air-gap.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

EXPECTED_EXPORTS = (
    "arm_summary.csv",
    "lookalike_overlap.csv",
    "daily_incidence.csv",
    "monthly_incidence.csv",
    "severity_threshold_curve.csv",
    "severity_threshold_curve.png",
    "severity_threshold_curve.meta.json",
    "source_of_funds.csv",
    "source_of_funds.png",
    "source_of_funds.meta.json",
    "aligned_trajectory.csv",
    "aligned_trajectory.png",
    "aligned_trajectory.meta.json",
    "daily_incidence.png",
    "daily_incidence.meta.json",
    "pilot_run_manifest.json",
)

FORBIDDEN_CLIENT_COLS = {"client_key", "client_id"}
FORBIDDEN_EXTREMA_COLS = {"min", "max"}
COUNT_COLS = ("n_episodes", "n_clients", "n_pre_td_flagged")


def verify_export_dir(export_dir: Path, min_cell_size: int = 50) -> list[str]:
    """Return a list of human-readable privacy or completeness failures."""
    errors: list[str] = []

    if not export_dir.is_dir():
        return [f"Export directory does not exist: {export_dir}"]

    # 1. Check required files exist and are non-empty
    for fname in EXPECTED_EXPORTS:
        fpath = export_dir / fname
        if not fpath.is_file():
            errors.append(f"Missing expected export file: {fname}")
        elif fpath.stat().st_size == 0:
            errors.append(f"Empty export file: {fname}")

    # 2. Check no forbidden online-only files leaked into export_dir
    for p in sorted(export_dir.iterdir()):
        if "spot_check" in p.name.lower():
            errors.append(f"Forbidden online-only file in export dir: {p.name}")

    # 3. Check every PNG has a valid .meta.json sidecar
    for png in sorted(export_dir.glob("*.png")):
        meta_path = png.with_suffix(".meta.json")
        if not meta_path.is_file():
            errors.append(f"Missing .meta.json sidecar for PNG: {png.name}")
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append(f"Invalid JSON in {meta_path.name}: {exc}")
            continue
        if meta.get("contains_client_ids") is not False:
            errors.append(f"{meta_path.name}: contains_client_ids must be False")
        min_n = meta.get("min_group_n")
        if not isinstance(min_n, int) or min_n < min_cell_size:
            errors.append(
                f"{meta_path.name}: min_group_n={min_n!r} must be >= {min_cell_size}"
            )

    # 4. Check every CSV for client IDs, min/max columns, and small-cell counts
    for csv_path in sorted(export_dir.glob("*.csv")):
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            headers = reader.fieldnames or []
            lower_headers = {h.strip().lower() for h in headers}

            bad_id_cols = sorted(lower_headers & FORBIDDEN_CLIENT_COLS)
            if bad_id_cols:
                errors.append(f"{csv_path.name}: forbidden client ID column(s): {bad_id_cols}")

            bad_ext_cols = sorted(lower_headers & FORBIDDEN_EXTREMA_COLS)
            if bad_ext_cols:
                errors.append(f"{csv_path.name}: forbidden min/max column(s): {bad_ext_cols}")

            for row_idx, row in enumerate(reader, start=2):
                suppressed_raw = str(row.get("suppressed", "")).strip().lower()
                for col in COUNT_COLS:
                    if col not in row:
                        continue
                    raw_val = str(row[col]).strip()
                    if raw_val == "":
                        continue
                    try:
                        val = int(float(raw_val))
                    except ValueError:
                        errors.append(f"{csv_path.name}:{row_idx}: non-numeric {col}={raw_val!r}")
                        continue
                    if 0 < val < min_cell_size:
                        errors.append(
                            f"{csv_path.name}:{row_idx}: unsuppressed small cell "
                            f"{col}={val} (< {min_cell_size}, suppressed={suppressed_raw or 'n/a'})"
                        )

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify Pilot Run 2 exports before air-gap transfer.")
    parser.add_argument("--export-dir", type=Path, required=True, help="Path to export staging directory.")
    parser.add_argument("--min-cell-size", type=int, default=50, help="Minimum allowed cell count (default: 50).")
    args = parser.parse_args(argv)

    errors = verify_export_dir(args.export_dir.resolve(), min_cell_size=args.min_cell_size)
    if errors:
        print(f"FAIL ({len(errors)} issue(s)) in {args.export_dir}:")
        for err in errors:
            print(f"  - {err}")
        return 1

    print(f"PASS: All 16 expected exports verified cleanly in {args.export_dir} (min_cell_size={args.min_cell_size}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
