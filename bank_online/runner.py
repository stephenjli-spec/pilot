"""Air-gap bridge CLI between local_workspace and the simulated bank online environment."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

SIM_ROOT = Path(__file__).resolve().parents[1]
if str(SIM_ROOT) not in sys.path:
    sys.path.insert(0, str(SIM_ROOT))

from bank_online.bank_db import PROD_TABLES, SYNTHETIC_EXAMPLE_ROWS, BankOnlineDB
from bank_online.privacy_gate import PrivacyGateError, validate_export_directory

LOCAL_WORKSPACE = SIM_ROOT / "local_workspace"
BANK_ONLINE_DIR = SIM_ROOT / "bank_online"


def export_table_heads(panel_dir: str | Path | None = None) -> Path:
    """Export production schemas + fake placeholder rows to local_workspace/table_heads/."""
    db = BankOnlineDB(panel_dir=panel_dir)
    schemas = db.describe_tables()
    heads_dir = LOCAL_WORKSPACE / "table_heads"
    heads_dir.mkdir(parents=True, exist_ok=True)

    md_lines = [
        "# Production Table Heads (Air-Gapped Schema Export)",
        "",
        "These schemas reflect the online bank views. Example rows use **synthetic placeholders**",
        "(`EXAMPLE_CLIENT_001`)—no real production rows are exported across the air-gap.",
        "",
    ]

    for table_name in PROD_TABLES:
        cols = schemas[table_name]
        payload = {
            "table": table_name,
            "columns": cols,
            "synthetic_example_rows": SYNTHETIC_EXAMPLE_ROWS[table_name],
            "note": "Placeholder example rows only; real client data stays inside bank_online.",
        }
        (heads_dir / f"{table_name}.json").write_text(
            json.dumps(payload, indent=2) + "\n", encoding="utf-8"
        )
        md_lines.append(f"## `{table_name}`")
        md_lines.append("")
        md_lines.append("| Column | Type | Nullable |")
        md_lines.append("|---|---|---|")
        for c in cols:
            md_lines.append(f"| `{c['column']}` | `{c['type']}` | {c['null']} |")
        md_lines.append("")

    summary_path = heads_dir / "SCHEMA_SUMMARY.md"
    summary_path.write_text("\n".join(md_lines), encoding="utf-8")
    print(f"Exported table heads for {len(schemas)} tables -> {heads_dir}")
    return heads_dir


def run_online_script(
    script_path: Path,
    script_args: list[str],
    min_cell_size: int = 50,
    panel_dir: str | Path | None = None,
) -> int:
    """Run script inside bank_online, gate staging outputs, and publish approved downloads."""
    resolved_script = script_path.resolve()
    if not resolved_script.is_file():
        print(f"ERROR: script not found: {resolved_script}", file=sys.stderr)
        return 2

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"_{resolved_script.stem}"
    staging_dir = BANK_ONLINE_DIR / "_staging" / run_id
    online_only_dir = BANK_ONLINE_DIR / "online_only_review" / run_id
    staging_dir.mkdir(parents=True, exist_ok=True)
    online_only_dir.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{SIM_ROOT}:{existing_pp}" if existing_pp else str(SIM_ROOT)
    env["BANK_ONLINE_ENV"] = "1"
    env["BANK_EXPORT_STAGING_DIR"] = str(staging_dir)
    env["BANK_ONLINE_ONLY_DIR"] = str(online_only_dir)
    env.setdefault("MPLCONFIGDIR", "/tmp/matplotlib_cache")
    if panel_dir is not None:
        env["BANK_PANEL_DIR"] = str(Path(panel_dir).resolve())

    cmd = [sys.executable, str(resolved_script), *script_args]
    print(f"[bank_online] Running: {' '.join(cmd)}")
    proc = subprocess.run(cmd, env=env, cwd=str(LOCAL_WORKSPACE))
    if proc.returncode != 0:
        shutil.rmtree(staging_dir, ignore_errors=True)
        print(f"[bank_online] Script failed with exit code {proc.returncode}", file=sys.stderr)
        return proc.returncode

    try:
        audit = validate_export_directory(staging_dir, min_cell_size=min_cell_size)
    except PrivacyGateError as exc:
        quarantine_dir = BANK_ONLINE_DIR / "_rejected" / run_id
        quarantine_dir.parent.mkdir(parents=True, exist_ok=True)
        if quarantine_dir.exists():
            shutil.rmtree(quarantine_dir)
        shutil.move(str(staging_dir), str(quarantine_dir))
        print(f"[privacy_gate] BLOCKED — nothing downloaded to local_workspace/downloads/.\n{exc}", file=sys.stderr)
        return 3

    dest_dir = LOCAL_WORKSPACE / "downloads" / resolved_script.stem
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    for src in sorted(staging_dir.rglob("*")):
        if src.is_file():
            rel = src.relative_to(staging_dir)
            target = dest_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)

    audit["run_id"] = run_id
    audit["script"] = resolved_script.name
    audit["approved_at_utc"] = datetime.now(timezone.utc).isoformat()
    (dest_dir / "privacy_audit.json").write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    shutil.rmtree(staging_dir, ignore_errors=True)

    online_files = sorted(p.name for p in online_only_dir.iterdir() if p.is_file())
    print(f"[privacy_gate] APPROVED ({len(audit['files_checked'])} files) -> {dest_dir}")
    print(f"[bank_online] Online-only artifacts (NOT downloaded): {online_files} -> {online_only_dir}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Air-gap bridge for the ST01 pilot simulation.")
    parser.add_argument("--export-heads", action="store_true", help="Export table schemas + synthetic example rows.")
    parser.add_argument("--run", type=Path, help="Path to script to execute inside simulated bank_online.")
    parser.add_argument("--min-cell-size", type=int, default=50, help="Minimum group count for privacy gate.")
    parser.add_argument("--panel-dir", type=Path, default=None, help="Optional override for Parquet panel directory.")
    parser.add_argument("script_args", nargs=argparse.REMAINDER, help="Arguments passed to --run script after '--'.")
    args = parser.parse_args(argv)

    if not args.export_heads and not args.run:
        parser.error("Specify --export-heads and/or --run <script>.")

    if args.export_heads:
        export_table_heads(panel_dir=args.panel_dir)

    if args.run:
        extra = list(args.script_args)
        if extra and extra[0] == "--":
            extra = extra[1:]
        return run_online_script(
            script_path=args.run,
            script_args=extra,
            min_cell_size=args.min_cell_size,
            panel_dir=args.panel_dir,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
