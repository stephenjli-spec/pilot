"""Round 0: Privacy-safe schema, calendar, code-value, and join profiler."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
LOCAL_WORKSPACE = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from db_connector import get_runtime_context, write_json

DEFAULT_CONFIG = LOCAL_WORKSPACE / "config" / "st01_pilot_config.json"

NUMERIC_COLS: dict[str, list[str]] = {
    "deposit_balance": ["casa_balance", "td_balance"],
    "fund_flow": [
        "inflow_amt",
        "outflow_amt",
        "net_flow_amt",
        "external_inflow_amt",
        "external_outflow_amt",
        "internal_inflow_amt",
        "td_maturity_inflow_amt",
        "fund_redumption_inflow_amt",
        "structure_deposit_maturity_inflow_amt",
        "banca_payout_inflow_amt",
        "max_single_inflow",
    ],
    "td_contract": ["principal_ccy", "original_tenor_days"],
}

CATEGORICAL_COLS: dict[str, list[str]] = {
    "fund_flow": ["c_currency"],
    "td_contract": ["c_currency", "status", "rollover"],
}


def _suppress_count(val: int, min_cell_size: int) -> tuple[int, bool]:
    if 0 < val < min_cell_size:
        return 0, True
    return int(val), False


def run_profile(config_path: Path, use_dev_sample: bool = False) -> None:
    cfg = json.loads(config_path.read_text(encoding="utf-8"))
    min_cell = int(cfg.get("min_cell_size", 50))
    con, export_dir, _, tables = get_runtime_context(
        use_dev_sample=use_dev_sample,
        sample_pct=int(cfg.get("dev_sample_pct", 20)),
        sample_seed=int(cfg.get("dev_sample_seed", 42)),
    )

    try:
        summary: dict[str, Any] = {
            "config_version": cfg.get("config_version"),
            "use_dev_sample": use_dev_sample,
            "min_cell_size": min_cell,
            "tables": {},
        }

        # 1. Per-table date bounds, client count, and history depth quantiles (no min/max keys!)
        for key, tbl in tables.items():
            row = con.execute(
                f"""
                WITH per_c AS (
                    SELECT client_key, COUNT(DISTINCT dt) AS n_days
                    FROM {tbl}
                    GROUP BY client_key
                )
                SELECT
                    (SELECT COUNT(*) FROM {tbl}) AS n_rows,
                    COUNT(*) AS n_clients,
                    (SELECT CAST(MIN(dt) AS VARCHAR) FROM {tbl}) AS earliest_dt,
                    (SELECT CAST(MAX(dt) AS VARCHAR) FROM {tbl}) AS latest_dt,
                    (SELECT COUNT(DISTINCT dt) FROM {tbl}) AS n_distinct_dates,
                    QUANTILE_CONT(n_days, 0.05) AS p5_days,
                    QUANTILE_CONT(n_days, 0.25) AS p25_days,
                    QUANTILE_CONT(n_days, 0.50) AS p50_days,
                    QUANTILE_CONT(n_days, 0.75) AS p75_days,
                    QUANTILE_CONT(n_days, 0.95) AS p95_days
                FROM per_c
                """
            ).fetchone()
            n_rows, n_clients = int(row[0]), int(row[1])
            n_rows_s, _ = _suppress_count(n_rows, min_cell)
            n_clients_s, _ = _suppress_count(n_clients, min_cell)
            summary["tables"][key] = {
                "view_name": tbl,
                "n_rows": n_rows_s,
                "n_clients": n_clients_s,
                "earliest_dt": row[2],
                "latest_dt": row[3],
                "n_distinct_dates": int(row[4]),
                "client_days_quantiles": {
                    "p5": round(float(row[5]), 1),
                    "p25": round(float(row[6]), 1),
                    "p50": round(float(row[7]), 1),
                    "p75": round(float(row[8]), 1),
                    "p95": round(float(row[9]), 1),
                },
            }

        # 2. Calendar & weekday structure on deposit_balance
        bal_tbl = tables["deposit_balance"]
        cal_row = con.execute(
            f"""
            WITH dts AS (
                SELECT DISTINCT dt, EXTRACT('dow' FROM dt) AS dow
                FROM {bal_tbl}
            ),
            gaps AS (
                SELECT DATEDIFF('day', LAG(dt) OVER (ORDER BY dt), dt) AS gap_days
                FROM dts
            )
            SELECT
                COUNT(*) AS total_dates,
                SUM(CASE WHEN dow IN (0, 6) THEN 1 ELSE 0 END) AS weekend_dates,
                (SELECT QUANTILE_CONT(gap_days, 0.50) FROM gaps WHERE gap_days IS NOT NULL) AS gap_p50,
                (SELECT QUANTILE_CONT(gap_days, 0.95) FROM gaps WHERE gap_days IS NOT NULL) AS gap_p95,
                (SELECT AVG(CASE WHEN gap_days = 1 THEN 1.0 ELSE 0.0 END) FROM gaps WHERE gap_days IS NOT NULL) AS frac_1d_gap,
                (SELECT AVG(CASE WHEN gap_days = 3 THEN 1.0 ELSE 0.0 END) FROM gaps WHERE gap_days IS NOT NULL) AS frac_3d_gap
            FROM dts
            """
        ).fetchone()
        weekend_dates = int(cal_row[1])
        summary["calendar"] = {
            "total_dates": int(cal_row[0]),
            "weekend_dates": weekend_dates,
            "is_business_day_calendar": weekend_dates == 0,
            "consecutive_date_gap_p50_days": round(float(cal_row[2]), 2),
            "consecutive_date_gap_p95_days": round(float(cal_row[3]), 2),
            "frac_1d_gap": round(float(cal_row[4]), 4),
            "frac_3d_weekend_gap": round(float(cal_row[5]), 4),
        }

        # 3. Join cardinality checks
        flow_tbl = tables["fund_flow"]
        td_tbl = tables["td_contract"]
        join_row = con.execute(
            f"""
            WITH b AS (SELECT client_key, dt FROM {bal_tbl}),
                 f AS (SELECT client_key, dt FROM {flow_tbl})
            SELECT
                (SELECT COUNT(*) FROM b) AS bal_rows,
                (SELECT COUNT(*) FROM f) AS flow_rows,
                (SELECT COUNT(*) FROM b INNER JOIN f USING (client_key, dt)) AS matched_rows
            """
        ).fetchone()
        td_mult = con.execute(
            f"""
            WITH c AS (
                SELECT client_key, dt, COUNT(*) AS contracts_per_day
                FROM {td_tbl}
                WHERE LOWER(status) = 'active'
                GROUP BY client_key, dt
            )
            SELECT
                COUNT(*) AS active_client_days,
                QUANTILE_CONT(contracts_per_day, 0.50) AS p50,
                QUANTILE_CONT(contracts_per_day, 0.90) AS p90,
                QUANTILE_CONT(contracts_per_day, 0.95) AS p95
            FROM c
            """
        ).fetchone()
        summary["join_checks"] = {
            "balance_to_flow_match_rate": round(float(join_row[2]) / max(int(join_row[0]), 1), 6),
            "active_td_contracts_per_client_day": {
                "n_rows": _suppress_count(int(td_mult[0]), min_cell)[0],
                "p50": round(float(td_mult[1]), 2),
                "p90": round(float(td_mult[2]), 2),
                "p95": round(float(td_mult[3]), 2),
            },
        }

        # 4. Numeric quantiles CSV (p10..p95 only, never min/max)
        num_rows: list[dict[str, Any]] = []
        for key, cols in NUMERIC_COLS.items():
            tbl = tables[key]
            for col in cols:
                r = con.execute(
                    f"""
                    SELECT
                        COUNT(*) AS n_rows,
                        AVG(CASE WHEN {col} IS NULL THEN 1.0 ELSE 0.0 END) AS null_rate,
                        AVG(CASE WHEN {col} = 0 THEN 1.0 ELSE 0.0 END) AS zero_rate,
                        AVG(CASE WHEN {col} < 0 THEN 1.0 ELSE 0.0 END) AS neg_rate,
                        QUANTILE_CONT({col}, 0.10) AS p10,
                        QUANTILE_CONT({col}, 0.25) AS p25,
                        QUANTILE_CONT({col}, 0.50) AS p50,
                        QUANTILE_CONT({col}, 0.75) AS p75,
                        QUANTILE_CONT({col}, 0.90) AS p90,
                        QUANTILE_CONT({col}, 0.95) AS p95
                    FROM {tbl}
                    """
                ).fetchone()
                cnt_s, suppressed = _suppress_count(int(r[0]), min_cell)
                num_rows.append(
                    {
                        "table": key,
                        "column": col,
                        "n_rows": cnt_s,
                        "suppressed": suppressed,
                        "null_rate": round(float(r[1]), 6),
                        "zero_rate": round(float(r[2]), 6),
                        "neg_rate": round(float(r[3]), 6),
                        "p10": round(float(r[4]), 2) if r[4] is not None else "",
                        "p25": round(float(r[5]), 2) if r[5] is not None else "",
                        "p50": round(float(r[6]), 2) if r[6] is not None else "",
                        "p75": round(float(r[7]), 2) if r[7] is not None else "",
                        "p90": round(float(r[8]), 2) if r[8] is not None else "",
                        "p95": round(float(r[9]), 2) if r[9] is not None else "",
                    }
                )

        # 5. Categorical value distributions with small-cell suppression
        cat_rows: list[dict[str, Any]] = []
        for key, cols in CATEGORICAL_COLS.items():
            tbl = tables[key]
            for col in cols:
                rows = con.execute(
                    f"""
                    SELECT COALESCE(CAST({col} AS VARCHAR), '<NULL>') AS val, COUNT(*) AS cnt
                    FROM {tbl}
                    GROUP BY 1
                    ORDER BY cnt DESC, val ASC
                    """
                ).fetchall()
                suppressed_total = 0
                for val, cnt in rows:
                    cnt_i = int(cnt)
                    if cnt_i < min_cell:
                        suppressed_total += cnt_i
                    else:
                        cat_rows.append(
                            {
                                "table": key,
                                "column": col,
                                "value": val,
                                "n_rows": cnt_i,
                                "suppressed": False,
                            }
                        )
                if suppressed_total > 0:
                    s_cnt, is_sup = _suppress_count(suppressed_total, min_cell)
                    cat_rows.append(
                        {
                            "table": key,
                            "column": col,
                            "value": "<SUPPRESSED_LT_MIN_CELL>",
                            "n_rows": s_cnt,
                            "suppressed": is_sup,
                        }
                    )

        write_json(export_dir / "profile_summary.json", summary)
        with (export_dir / "profile_numeric_quantiles.csv").open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(num_rows[0].keys()))
            writer.writeheader()
            writer.writerows(num_rows)
        with (export_dir / "profile_categoricals.csv").open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(cat_rows[0].keys()))
            writer.writeheader()
            writer.writerows(cat_rows)

        print(f"Round 0 profile complete -> {export_dir}")
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Round 0 production table profiler.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--dev-sample", action="store_true")
    args = parser.parse_args(argv)
    run_profile(config_path=args.config, use_dev_sample=args.dev_sample)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
