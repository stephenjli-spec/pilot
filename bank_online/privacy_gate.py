"""Strict export privacy gate enforcing non-customer-specific downloads."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any

ALLOWED_EXTENSIONS = {".csv", ".json", ".md", ".png"}

CLIENT_ID_PATTERN = re.compile(r"\bK\d{6}\b")
FORBIDDEN_COL_PATTERN = re.compile(
    r"(^|_)(client_key|client_id|relationshipno|acct_?no|account_?no|deal_?no)($|_)",
    re.IGNORECASE,
)
FORBIDDEN_EXTREMA_COLS = {"min", "max", "val_min", "val_max", "min_val", "max_val"}
COUNT_COL_NAMES = {
    "n_clients",
    "n_episodes",
    "n_rows",
    "client_count",
    "episode_count",
    "count",
    "n_pre_td_flagged",
    "n_pre_td_eligible",
}


class PrivacyGateError(Exception):
    """Raised when one or more staging artifacts violate non-PII export rules."""

    def __init__(self, violations: list[str]) -> None:
        self.violations = violations
        summary = "\n".join(f"  - {v}" for v in violations)
        super().__init__(f"Privacy gate rejected export ({len(violations)} violations):\n{summary}")


def _check_text_for_leaks(text: str, rel_path: str, violations: list[str]) -> None:
    if CLIENT_ID_PATTERN.search(text):
        violations.append(f"{rel_path}: detected client key pattern matching K\\d{{6}}")
    for line_key in ("client_key", "client_id", "relationshipno"):
        if re.search(rf'["\']?{line_key}["\']?\s*:', text, re.IGNORECASE):
            violations.append(f"{rel_path}: forbidden client identifier key '{line_key}'")


def _validate_csv(path: Path, rel_path: str, min_cell_size: int, violations: list[str]) -> None:
    text = path.read_text(encoding="utf-8")
    _check_text_for_leaks(text, rel_path, violations)
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = reader.fieldnames or []
        for col in fieldnames:
            col_low = col.strip().lower()
            if FORBIDDEN_COL_PATTERN.search(col_low) or col_low in FORBIDDEN_EXTREMA_COLS:
                violations.append(f"{rel_path}: forbidden column '{col}'")
        for row_idx, row in enumerate(reader, start=2):
            for col in fieldnames:
                val = (row.get(col) or "").strip()
                if not val:
                    continue
                if CLIENT_ID_PATTERN.search(val):
                    violations.append(f"{rel_path}:{row_idx}: leaked client key in '{col}'")
                if col.strip().lower() in COUNT_COL_NAMES:
                    try:
                        num = float(val)
                    except ValueError:
                        continue
                    if 0 < num < min_cell_size:
                        violations.append(
                            f"{rel_path}:{row_idx}: count '{col}={val}' < min_cell_size ({min_cell_size})"
                        )


def _walk_json(obj: Any, rel_path: str, loc: str, min_cell_size: int, violations: list[str]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            k_low = str(k).strip().lower()
            if FORBIDDEN_COL_PATTERN.search(k_low) or k_low in FORBIDDEN_EXTREMA_COLS:
                violations.append(f"{rel_path} ({loc}): forbidden JSON key '{k}'")
            if k_low in COUNT_COL_NAMES and isinstance(v, (int, float)) and not isinstance(v, bool):
                if 0 < v < min_cell_size:
                    violations.append(
                        f"{rel_path} ({loc}.{k}): count {v} < min_cell_size ({min_cell_size})"
                    )
            _walk_json(v, rel_path, f"{loc}.{k}", min_cell_size, violations)
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _walk_json(item, rel_path, f"{loc}[{idx}]", min_cell_size, violations)
    elif isinstance(obj, str) and CLIENT_ID_PATTERN.search(obj):
        violations.append(f"{rel_path} ({loc}): leaked client key pattern")


def _validate_json(path: Path, rel_path: str, min_cell_size: int, violations: list[str]) -> None:
    text = path.read_text(encoding="utf-8")
    _check_text_for_leaks(text, rel_path, violations)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        violations.append(f"{rel_path}: invalid JSON ({exc})")
        return
    _walk_json(parsed, rel_path, "$", min_cell_size, violations)


def _validate_png_sidecar(path: Path, rel_path: str, min_cell_size: int, violations: list[str]) -> None:
    sidecar = path.with_suffix(".meta.json")
    if not sidecar.is_file():
        violations.append(f"{rel_path}: missing required sidecar '{sidecar.name}'")
        return
    try:
        meta = json.loads(sidecar.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        violations.append(f"{rel_path}: invalid sidecar JSON ({exc})")
        return
    if meta.get("contains_client_ids") is not False:
        violations.append(f"{rel_path}: sidecar must set contains_client_ids=false")
    min_group_n = meta.get("min_group_n")
    if not isinstance(min_group_n, int) or isinstance(min_group_n, bool) or min_group_n < min_cell_size:
        violations.append(
            f"{rel_path}: sidecar min_group_n={min_group_n!r} must be int >= {min_cell_size}"
        )


def validate_export_directory(staging_dir: Path, min_cell_size: int = 50) -> dict[str, Any]:
    """Validate all files in staging_dir; raise PrivacyGateError on any violation."""
    staging_path = Path(staging_dir).resolve()
    if not staging_path.is_dir():
        raise PrivacyGateError([f"Staging directory does not exist: {staging_path}"])

    files = sorted(p for p in staging_path.rglob("*") if p.is_file())
    if not files:
        raise PrivacyGateError(["Staging directory is empty; nothing to export."])

    violations: list[str] = []
    checked: list[str] = []

    for path in files:
        rel = str(path.relative_to(staging_path))
        ext = path.suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            violations.append(f"{rel}: disallowed file extension '{ext}'")
            continue
        checked.append(rel)
        if ext == ".csv":
            _validate_csv(path, rel, min_cell_size, violations)
        elif ext == ".json":
            _validate_json(path, rel, min_cell_size, violations)
        elif ext == ".md":
            _check_text_for_leaks(path.read_text(encoding="utf-8"), rel, violations)
        elif ext == ".png":
            _validate_png_sidecar(path, rel, min_cell_size, violations)

    if violations:
        raise PrivacyGateError(violations)

    return {
        "status": "APPROVED",
        "min_cell_size": int(min_cell_size),
        "files_checked": checked,
    }
