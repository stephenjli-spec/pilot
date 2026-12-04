"""Thin database & export-directory connector for local_workspace scripts.

When porting to the real bank online Python environment, replace `get_connection()`
with your Spark/Hive/Snowflake/warehouse read-only session (~10 lines) while
keeping the view/table names (`prod_deposit_balance`, `prod_fund_flow`, `prod_td_contract`).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import duckdb


def get_runtime_context(
    use_dev_sample: bool = False,
    sample_pct: int = 20,
    sample_seed: int = 42,
) -> tuple[duckdb.DuckDBPyConnection, Path, Path, dict[str, str]]:
    """Return (duckdb_con, export_staging_dir, online_only_dir, table_map)."""
    if os.environ.get("BANK_ONLINE_ENV") != "1":
        raise RuntimeError(
            "This script must run via bank_online/runner.py (BANK_ONLINE_ENV=1). "
            "It cannot access production tables directly from the local workspace."
        )

    export_dir = Path(os.environ["BANK_EXPORT_STAGING_DIR"]).resolve()
    online_only_dir = Path(os.environ["BANK_ONLINE_ONLY_DIR"]).resolve()
    export_dir.mkdir(parents=True, exist_ok=True)
    online_only_dir.mkdir(parents=True, exist_ok=True)

    # --- Swap this block when porting to your bank warehouse ---
    from bank_online.bank_db import BankOnlineDB, create_dev_sample_views

    con = BankOnlineDB().connect()
    if use_dev_sample:
        create_dev_sample_views(con, sample_pct=sample_pct, seed=sample_seed)
        prefix = "dev_"
    else:
        prefix = "prod_"
    # -----------------------------------------------------------

    tables = {
        "deposit_balance": f"{prefix}deposit_balance",
        "fund_flow": f"{prefix}fund_flow",
        "td_contract": f"{prefix}td_contract",
    }
    return con, export_dir, online_only_dir, tables


def write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def write_png_meta(png_path: Path, chart_name: str, min_group_n: int, description: str) -> None:
    meta = {
        "chart": chart_name,
        "min_group_n": int(min_group_n),
        "contains_client_ids": False,
        "description": description,
    }
    write_json(png_path.with_suffix(".meta.json"), meta)
