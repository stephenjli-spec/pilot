"""Read-only DuckDB connection exposing synthetic production-named bank tables."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import duckdb

DEFAULT_PANEL_DIR = (
    Path(__file__).resolve().parents[3]
    / "03_data"
    / "derived"
    / "st01_benchmark_v1"
    / "panel"
)

PROD_TABLES: dict[str, str] = {
    "prod_deposit_balance": "deposit_balance.parquet",
    "prod_fund_flow": "fund_flow.parquet",
    "prod_td_contract": "td_contract.parquet",
}

SYNTHETIC_EXAMPLE_ROWS: dict[str, list[dict[str, Any]]] = {
    "prod_deposit_balance": [
        {
            "client_key": "EXAMPLE_CLIENT_001",
            "casa_balance": 125000.00,
            "td_balance": 300000.00,
            "dt": "2024-06-15",
        },
        {
            "client_key": "EXAMPLE_CLIENT_002",
            "casa_balance": 48200.50,
            "td_balance": 0.00,
            "dt": "2024-06-15",
        },
    ],
    "prod_fund_flow": [
        {
            "client_key": "EXAMPLE_CLIENT_001",
            "c_currency": "CNY",
            "inflow_amt": 50000.0,
            "outflow_amt": 0.0,
            "net_flow_amt": 50000.0,
            "external_inflow_amt": 50000.0,
            "external_outflow_amt": 0.0,
            "internal_inflow_amt": 0.0,
            "internal_outflow_amt": 0.0,
            "td_maturity_inflow_amt": 0.0,
            "fund_redumption_inflow_amt": 0.0,
            "structure_deposit_maturity_inflow_amt": 0.0,
            "banca_payout_inflow_amt": 0.0,
            "max_single_inflow": 50000.0,
            "dt": "2024-06-15",
        },
        {
            "client_key": "EXAMPLE_CLIENT_002",
            "c_currency": "CNY",
            "inflow_amt": 12000.0,
            "outflow_amt": 2000.0,
            "net_flow_amt": 10000.0,
            "external_inflow_amt": 0.0,
            "external_outflow_amt": 2000.0,
            "internal_inflow_amt": 12000.0,
            "internal_outflow_amt": 0.0,
            "td_maturity_inflow_amt": 12000.0,
            "fund_redumption_inflow_amt": 0.0,
            "structure_deposit_maturity_inflow_amt": 0.0,
            "banca_payout_inflow_amt": 0.0,
            "max_single_inflow": 12000.0,
            "dt": "2024-06-15",
        },
    ],
    "prod_td_contract": [
        {
            "client_key": "EXAMPLE_CLIENT_001",
            "c_currency": "CNY",
            "principal_ccy": 300000.0,
            "placement_date": 20240115,
            "maturity_date": 20240715,
            "original_tenor_days": 182,
            "status": "active",
            "rollover": "N",
            "dt": "2024-06-15",
        },
        {
            "client_key": "EXAMPLE_CLIENT_002",
            "c_currency": "USD",
            "principal_ccy": 50000.0,
            "placement_date": 20240301,
            "maturity_date": 20240901,
            "original_tenor_days": 184,
            "status": "active",
            "rollover": "Y",
            "dt": "2024-06-15",
        },
    ],
}


def resolve_panel_dir(panel_dir: str | Path | None = None) -> Path:
    """Resolve the Parquet panel directory from argument, env var, or repo default."""
    raw = panel_dir or os.environ.get("BANK_PANEL_DIR") or DEFAULT_PANEL_DIR
    path = Path(raw).resolve()
    if not path.is_dir():
        raise FileNotFoundError(f"Panel directory not found: {path}")
    return path


def _sql_quote(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


class BankOnlineDB:
    """Simulated bank online database backed by read-only Parquet views."""

    def __init__(self, panel_dir: str | Path | None = None) -> None:
        self.panel_dir = resolve_panel_dir(panel_dir)

    def connect(self) -> duckdb.DuckDBPyConnection:
        """Open an in-memory DuckDB connection with production-named views."""
        con = duckdb.connect()
        for view_name, filename in PROD_TABLES.items():
            parquet_path = self.panel_dir / filename
            if not parquet_path.is_file():
                raise FileNotFoundError(f"Missing Parquet source for {view_name}: {parquet_path}")
            con.execute(
                f"CREATE OR REPLACE VIEW {view_name} AS "
                f"SELECT * FROM read_parquet({_sql_quote(parquet_path)})"
            )
        return con

    def describe_tables(self) -> dict[str, list[dict[str, str]]]:
        """Return schema metadata for each production view without reading data rows."""
        con = self.connect()
        try:
            schemas: dict[str, list[dict[str, str]]] = {}
            for view_name in PROD_TABLES:
                rows = con.execute(f"DESCRIBE SELECT * FROM {view_name}").fetchall()
                schemas[view_name] = [
                    {"column": r[0], "type": r[1], "null": r[2]} for r in rows
                ]
            return schemas
        finally:
            con.close()


def create_dev_sample_views(
    con: duckdb.DuckDBPyConnection,
    sample_pct: int = 20,
    seed: int = 42,
) -> None:
    """Create deterministic hash-sampled dev_* views for fast online iteration."""
    if not 1 <= int(sample_pct) <= 100:
        raise ValueError(f"sample_pct must be in 1..100, got {sample_pct}")
    for prod_name in PROD_TABLES:
        dev_name = prod_name.replace("prod_", "dev_", 1)
        con.execute(
            f"CREATE OR REPLACE VIEW {dev_name} AS "
            f"SELECT * FROM {prod_name} "
            f"WHERE abs(hash(CAST(client_key AS VARCHAR) || ':{int(seed)}')) % 100 < {int(sample_pct)}"
        )
