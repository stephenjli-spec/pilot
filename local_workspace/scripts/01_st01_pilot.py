"""Rounds 1-3: Label-free ST01 validation pipeline & non-PII diagnostic pack.

Computes EDF P04 ST01 variants, an external-inflow-attributed ST01 variant, and
a simple CASA-rise comparator strictly on business-day matrices with FIT-only
cutoff estimation, held-out OOT evaluation, look-alike overlap, source-of-funds
attribution, pre-TD-maturity hit rate, and online-only client spot checks.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib_cache")

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

SCRIPTS_DIR = Path(__file__).resolve().parent
LOCAL_WORKSPACE = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from db_connector import get_runtime_context, write_json, write_png_meta

DEFAULT_CONFIG = LOCAL_WORKSPACE / "config" / "st01_pilot_config.json"
OFF, ON, UNKNOWN = 0, 1, 2


def _suppress(val: int, min_cell: int) -> tuple[int, bool]:
    if 0 < val < min_cell:
        return 0, True
    return int(val), False


def _load_matrices(con: Any, tables: dict[str, str], pre_td_lo: int, pre_td_hi: int) -> dict[str, Any]:
    """Load dense (C, D) business-day matrices from DuckDB into NumPy."""
    bal_tbl = tables["deposit_balance"]
    flow_tbl = tables["fund_flow"]
    td_tbl = tables["td_contract"]

    clients = [r[0] for r in con.execute(f"SELECT DISTINCT client_key FROM {bal_tbl} ORDER BY 1").fetchall()]
    dates = [r[0] for r in con.execute(f"SELECT DISTINCT dt FROM {bal_tbl} ORDER BY 1").fetchall()]
    c_idx = {k: i for i, k in enumerate(clients)}
    d_idx = {d: j for j, d in enumerate(dates)}
    c_n, d_n = len(clients), len(dates)

    def _alloc() -> np.ndarray:
        return np.full((c_n, d_n), np.nan, dtype=np.float64)

    casa = _alloc()
    td = _alloc()
    ext_in = np.zeros((c_n, d_n), dtype=np.float64)
    ext_out = np.zeros((c_n, d_n), dtype=np.float64)
    int_in = np.zeros((c_n, d_n), dtype=np.float64)
    td_mat_in = np.zeros((c_n, d_n), dtype=np.float64)
    fund_red_in = np.zeros((c_n, d_n), dtype=np.float64)
    sd_mat_in = np.zeros((c_n, d_n), dtype=np.float64)
    banca_in = np.zeros((c_n, d_n), dtype=np.float64)
    max_single_in = np.zeros((c_n, d_n), dtype=np.float64)
    inflow_total = np.zeros((c_n, d_n), dtype=np.float64)
    non_cny_flow = np.zeros((c_n, d_n), dtype=bool)

    rows = con.execute(
        f"""
        SELECT
            b.client_key, b.dt, b.casa_balance, b.td_balance,
            COALESCE(f.external_inflow_amt, 0.0),
            COALESCE(f.external_outflow_amt, 0.0),
            COALESCE(f.internal_inflow_amt, 0.0),
            COALESCE(f.td_maturity_inflow_amt, 0.0),
            COALESCE(f.fund_redumption_inflow_amt, 0.0),
            COALESCE(f.structure_deposit_maturity_inflow_amt, 0.0),
            COALESCE(f.banca_payout_inflow_amt, 0.0),
            COALESCE(f.max_single_inflow, 0.0),
            COALESCE(f.inflow_amt, 0.0),
            COALESCE(f.outflow_amt, 0.0),
            COALESCE(f.c_currency, 'UNKNOWN')
        FROM {bal_tbl} b
        LEFT JOIN {flow_tbl} f USING (client_key, dt)
        """
    ).fetchall()

    for r in rows:
        i = c_idx[r[0]]
        j = d_idx[r[1]]
        casa[i, j] = float(r[2]) if r[2] is not None else np.nan
        td[i, j] = float(r[3]) if r[3] is not None else np.nan
        ext_in[i, j] = float(r[4])
        ext_out[i, j] = float(r[5])
        int_in[i, j] = float(r[6])
        td_mat_in[i, j] = float(r[7])
        fund_red_in[i, j] = float(r[8])
        sd_mat_in[i, j] = float(r[9])
        banca_in[i, j] = float(r[10])
        max_single_in[i, j] = float(r[11])
        inflow_total[i, j] = float(r[12])
        out_amt = float(r[13])
        ccy = str(r[14]) if r[14] is not None else "UNKNOWN"
        if ccy != "CNY" and (inflow_total[i, j] > 0.0 or out_amt > 0.0):
            non_cny_flow[i, j] = True

    pre_td_mask = np.zeros((c_n, d_n), dtype=bool)
    next_td_days = np.full((c_n, d_n), np.nan, dtype=np.float64)
    td_rows = con.execute(
        f"""
        SELECT
            client_key,
            dt,
            MIN(DATEDIFF('day', dt, strptime(CAST(maturity_date AS VARCHAR), '%Y%m%d')::DATE)) AS days_to_mat
        FROM {td_tbl}
        WHERE LOWER(status) = 'active'
          AND DATEDIFF('day', dt, strptime(CAST(maturity_date AS VARCHAR), '%Y%m%d')::DATE) >= 0
        GROUP BY client_key, dt
        """
    ).fetchall()
    for ck, dt, days_m in td_rows:
        i = c_idx.get(ck)
        j = d_idx.get(dt)
        if i is not None and j is not None and days_m is not None:
            dm = float(days_m)
            next_td_days[i, j] = dm
            if pre_td_lo <= dm <= pre_td_hi:
                pre_td_mask[i, j] = True

    return {
        "clients": clients,
        "dates": np.array(dates),
        "casa": casa,
        "td": td,
        "ext_in": ext_in,
        "ext_out": ext_out,
        "int_in": int_in,
        "td_mat_in": td_mat_in,
        "fund_red_in": fund_red_in,
        "sd_mat_in": sd_mat_in,
        "banca_in": banca_in,
        "max_single_in": max_single_in,
        "inflow_total": inflow_total,
        "non_cny_flow": non_cny_flow,
        "pre_td_mask": pre_td_mask,
        "next_td_days": next_td_days,
    }


def _weekly_slope(bal: np.ndarray) -> np.ndarray:
    nw = bal.shape[1] // 5
    close = bal[:, 4 : 5 * nw : 5]
    s = np.full(close.shape, np.nan)
    s[:, 1:] = np.diff(close, axis=1)
    return s


def _baseline(s: np.ndarray, w_: int, k: int) -> np.ndarray:
    c_n, nw = s.shape
    cs = np.concatenate([np.zeros((c_n, 1)), np.cumsum(np.nan_to_num(s), axis=1)], axis=1)
    base = np.full((c_n, nw), np.nan)
    for w in range(w_ + k, nw):
        a, b = w - k - w_ + 1, w - k
        base[:, w] = (cs[:, b + 1] - cs[:, a]) / w_
    return base


def _baseline_scale(bal: np.ndarray, w_: int, k: int) -> tuple[np.ndarray, np.ndarray]:
    """Compute weekly closing balances and W-week baseline mean balance scale."""
    nw = bal.shape[1] // 5
    close = bal[:, 4 : 5 * nw : 5]
    c_n = close.shape[0]
    scale_roll = np.full((c_n, nw), np.nan, dtype=np.float64)
    for w in range(w_ + k, nw):
        win = close[:, w - k - w_ + 1 : w - k + 1]
        has_nan = np.isnan(win).any(axis=1)
        win_safe = np.where(has_nan[:, None], 0.0, win)
        scale_roll[:, w] = np.where(has_nan, np.nan, win_safe.mean(axis=1))
    return close, scale_roll


def _weekly_sum(arr: np.ndarray, nw: int) -> np.ndarray:
    c_n = arr.shape[0]
    trimmed = arr[:, : 5 * nw].reshape(c_n, nw, 5)
    return np.nansum(trimmed, axis=2)


def run_st01_arm(
    data: dict[str, Any],
    arm: dict[str, Any],
    fit_mask: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, float, dict[str, int]]:
    """Run EDF P04 ST01 (abs/rel severity, external-attribution, and total-deposit gates)."""
    w_ = int(arm["W"])
    k = int(arm["k"])
    cutoff_q = float(arm.get("cutoff_q", 0.0))
    include_td = int(arm.get("include_td", 0))
    require_ext = bool(arm.get("require_ext_inflow", False))
    severity_mode = str(arm.get("severity_mode", "abs"))
    min_abs_excess = float(arm.get("min_abs_excess", 0.0))
    min_ext_share = float(arm.get("min_ext_share", 0.0))
    min_ext_weeks = int(arm.get("min_ext_weeks", 0))
    require_total_dep_rise = bool(arm.get("require_total_dep_rise", False))

    if severity_mode not in ("abs", "rel"):
        raise ValueError(f"Unsupported severity_mode: {severity_mode}")

    bal = data["casa"] + data["td"] if include_td else data["casa"]
    s = _weekly_slope(bal)
    c_n, d_n = bal.shape
    nw = s.shape[1]
    base_roll = _baseline(s, w_, k)

    scale_roll: np.ndarray | None = None
    if severity_mode == "rel":
        _, scale_roll = _baseline_scale(bal, w_, k)

    # Fit quantile cutoff strictly on FIT week closing days
    week_close_fit = fit_mask[4 : 5 * nw : 5]
    cutoff = 0.0
    if cutoff_q > 0.0:
        s_fit = s[:, week_close_fit]
        if severity_mode == "abs":
            excess = (s - base_roll)[:, week_close_fit]
            valid_ex = excess[(s_fit > 0) & ~np.isnan(excess)]
            cutoff = float(np.quantile(valid_ex, cutoff_q)) if valid_ex.size else 0.0
        else:
            assert scale_roll is not None
            scale_fit = scale_roll[:, week_close_fit]
            valid_scale = (scale_fit > 0.0) & ~np.isnan(scale_fit)
            rel_excess = np.where(
                valid_scale,
                (s - base_roll)[:, week_close_fit] / np.where(valid_scale, scale_fit, 1.0),
                np.nan,
            )
            valid_rel = rel_excess[(s_fit > 0) & ~np.isnan(rel_excess)]
            cutoff = float(np.quantile(valid_rel, cutoff_q)) if valid_rel.size else 0.0

    wk_net_ext = _weekly_sum(data["ext_in"] - data["ext_out"], nw)
    wk_td_mat = _weekly_sum(data["td_mat_in"], nw)
    wk_red = _weekly_sum(data["fund_red_in"] + data["sd_mat_in"] + data["banca_in"], nw)
    wk_int = _weekly_sum(data["int_in"], nw)
    tot_close = (data["casa"] + data["td"])[:, 4 : 5 * nw : 5]

    enter_n, exit_n = math.ceil(0.75 * k), math.floor(0.25 * k)

    weekly = np.full((c_n, nw), UNKNOWN, dtype=np.int8)
    score = np.full((c_n, nw), np.nan)
    in_ep = np.zeros(c_n, dtype=bool)
    frozen = np.zeros(c_n)
    frozen_scale = np.full(c_n, np.nan)
    low = np.zeros(c_n, dtype=int)

    for w in range(w_ + k, nw):
        base = np.where(in_ep, frozen, base_roll[:, w])
        win = s[:, w - k + 1 : w + 1]
        raw_excess_win = win - base[:, None]
        if severity_mode == "abs":
            undef_scale = np.zeros(c_n, dtype=bool)
            cnt = ((win > 0) & (raw_excess_win > cutoff) & (raw_excess_win >= min_abs_excess)).sum(axis=1)
        else:
            assert scale_roll is not None
            scale = np.where(in_ep, frozen_scale, scale_roll[:, w])
            undef_scale = (~in_ep) & ((scale <= 0.0) | np.isnan(scale))
            safe_scale = np.where(scale > 0.0, scale, 1.0)
            rel_win = raw_excess_win / safe_scale[:, None]
            cnt = np.where(
                undef_scale,
                0,
                ((win > 0) & (rel_win > cutoff) & (raw_excess_win >= min_abs_excess)).sum(axis=1),
            )

        enter_cond = (cnt >= enter_n) & ~undef_scale
        net_ext_win = wk_net_ext[:, w - k + 1 : w + 1].sum(axis=1)
        if require_ext:
            enter_cond &= net_ext_win > 0.0
        if min_ext_share > 0.0:
            pos_ext = np.maximum(net_ext_win, 0.0)
            pool = (
                pos_ext
                + wk_td_mat[:, w - k + 1 : w + 1].sum(axis=1)
                + wk_red[:, w - k + 1 : w + 1].sum(axis=1)
                + wk_int[:, w - k + 1 : w + 1].sum(axis=1)
            )
            ext_share = np.where(pool > 0.0, pos_ext / np.where(pool > 0.0, pool, 1.0), 0.0)
            enter_cond &= (net_ext_win > 0.0) & (ext_share >= min_ext_share)
        if min_ext_weeks > 0:
            ext_wks = (wk_net_ext[:, w - k + 1 : w + 1] > 0.0).sum(axis=1)
            enter_cond &= ext_wks >= min_ext_weeks
        if require_total_dep_rise:
            tot_ok = (~np.isnan(tot_close[:, w])) & (~np.isnan(tot_close[:, w - k])) & (tot_close[:, w] > tot_close[:, w - k])
            enter_cond &= tot_ok

        enter = ~in_ep & enter_cond
        frozen = np.where(enter, base_roll[:, w], frozen)
        if severity_mode == "rel":
            assert scale_roll is not None
            frozen_scale = np.where(enter, scale_roll[:, w], frozen_scale)
        low = np.where(in_ep & (cnt <= exit_n), low + 1, 0)
        leave = in_ep & (low >= 2)
        in_ep = (in_ep | enter) & ~leave
        low = np.where(leave, 0, low)
        weekly[:, w] = np.where(undef_scale, UNKNOWN, np.where(in_ep, ON, OFF))
        score[:, w] = np.where(undef_scale, np.nan, cnt / k)

    d = np.arange(d_n)
    wk = np.clip((d - 4) // 5, 0, nw - 1)
    states = weekly[:, wk].copy()
    warmup_days = min(5 * (w_ + k) + 4, d_n)
    states[:, :warmup_days] = UNKNOWN
    missing_bal = np.isnan(bal)
    states[missing_bal] = UNKNOWN
    sc = score[:, wk]

    reason_counts = {
        "WARMUP_INSUFFICIENT_HISTORY": int((states[:, :warmup_days] == UNKNOWN).sum()),
        "MISSING_BALANCE": int(missing_bal[:, warmup_days:].sum()),
        "NONPOS_BASELINE_SCALE": int(((states[:, warmup_days:] == UNKNOWN) & ~missing_bal[:, warmup_days:]).sum()),
    }
    return states, sc, cutoff, reason_counts


def run_casa_rise_arm(
    data: dict[str, Any],
    arm: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray, float, dict[str, int]]:
    """Run simple L-day CASA relative-rise comparator."""
    L = int(arm["L"])
    r = float(arm["r"])
    bal = data["casa"]
    c_n, d_n = bal.shape
    states = np.full((c_n, d_n), UNKNOWN, dtype=np.int8)
    score = np.full((c_n, d_n), np.nan)
    nonpos_past = 0
    if d_n > L:
        past, now = bal[:, :-L], bal[:, L:]
        ok = (past > 0) & ~np.isnan(past) & ~np.isnan(now)
        nonpos_past = int((~ok).sum())
        rise = np.where(ok, now / np.where(ok, past, 1.0) - 1.0, np.nan)
        states[:, L:] = np.where(~ok, UNKNOWN, np.where(rise > r, ON, OFF))
        score[:, L:] = rise
    reasons = {
        "WARMUP_INSUFFICIENT_HISTORY": int(c_n * min(L, d_n)),
        "NONPOS_OR_MISSING_BASE": nonpos_past,
    }
    return states, score, r, reasons


def _extract_episodes(states: np.ndarray, split_slice: slice) -> list[tuple[int, int, int]]:
    """Extract contiguous ON episodes whose start lies within split_slice (global day indices)."""
    sub = states[:, split_slice]
    offset = split_slice.start or 0
    eps: list[tuple[int, int, int]] = []
    for c in range(sub.shape[0]):
        on = (sub[c] == ON).astype(np.int8)
        if not on.any():
            continue
        diff = np.diff(np.concatenate(([0], on, [0])))
        starts = np.flatnonzero(diff == 1)
        ends = np.flatnonzero(diff == -1) - 1
        for a, b in zip(starts, ends):
            eps.append((c, int(offset + a), int(offset + b)))
    return eps


def _evaluate_arm_split(
    arm_id: str,
    split_name: str,
    states: np.ndarray,
    data: dict[str, Any],
    split_mask: np.ndarray,
    cfg: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Compute non-PII summary & look-alike diagnostics for one arm and split."""
    min_cell = int(cfg["min_cell_size"])
    st03_lb = int(cfg["st03_lookback_bd"])
    sg02_ratio = float(cfg["sg02_burst_ratio"])

    idxs = np.flatnonzero(split_mask)
    split_slice = slice(int(idxs[0]), int(idxs[-1]) + 1)
    sub_states = states[:, split_slice]

    total_cells = sub_states.size
    pct_on = 100.0 * float((sub_states == ON).sum()) / max(total_cells, 1)
    pct_unk = 100.0 * float((sub_states == UNKNOWN).sum()) / max(total_cells, 1)

    # Daily flip rate among decided days
    decided_pair = (sub_states[:, 1:] != UNKNOWN) & (sub_states[:, :-1] != UNKNOWN)
    flips = decided_pair & (sub_states[:, 1:] != sub_states[:, :-1])
    flip_rate = 100.0 * float(flips.sum()) / max(int(decided_pair.sum()), 1)

    episodes = _extract_episodes(states, split_slice)
    n_eps = len(episodes)
    n_eps_s, eps_sup = _suppress(n_eps, min_cell)

    casa = data["casa"]
    tot = casa + data["td"]
    d_n = casa.shape[1]

    durations: list[int] = []
    persist_flags: list[bool] = []
    half_ret_flags: list[bool] = []
    ov_st03 = 0
    ov_sg02 = 0
    ov_red = 0
    ov_int = 0
    ov_tot_flat = 0
    ov_non_cny = 0
    valid_persist = 0
    valid_half_ret = 0
    valid_tot = 0

    for c, a, b in episodes:
        durations.append(b - a + 1)
        lb_a = max(0, a - st03_lb)
        win_a = max(0, a - 15)
        if data["td_mat_in"][c, lb_a : a + 1].sum() > 0:
            ov_st03 += 1
        red_sum = (
            data["fund_red_in"][c, lb_a : a + 1].sum()
            + data["sd_mat_in"][c, lb_a : a + 1].sum()
            + data["banca_in"][c, lb_a : a + 1].sum()
        )
        if red_sum > 0:
            ov_red += 1
        ext_sum = data["ext_in"][c, win_a : a + 1].sum()
        int_sum = data["int_in"][c, win_a : a + 1].sum()
        if int_sum > ext_sum and int_sum > 0:
            ov_int += 1
        buildup = max(float(casa[c, a] - casa[c, win_a]), 1.0)
        if data["max_single_in"][c, win_a : a + 1].max() >= sg02_ratio * buildup:
            ov_sg02 += 1
        if a + 20 < d_n and a >= 5 and not np.isnan(casa[c, a + 20]) and not np.isnan(casa[c, a - 5]):
            valid_persist += 1
            persist_flags.append(bool(casa[c, a + 20] > casa[c, a - 5]))
        if (
            a >= 15
            and a + 20 < d_n
            and not np.isnan(casa[c, a])
            and not np.isnan(casa[c, a - 15])
            and not np.isnan(casa[c, a + 20])
        ):
            buildup_15 = float(casa[c, a] - casa[c, a - 15])
            if buildup_15 > 0.0:
                valid_half_ret += 1
                half_ret_flags.append(bool((casa[c, a + 20] - casa[c, a - 15]) >= 0.5 * buildup_15))
        if a >= 15 and not np.isnan(tot[c, a]) and not np.isnan(tot[c, a - 15]):
            valid_tot += 1
            if tot[c, a] <= tot[c, a - 15]:
                ov_tot_flat += 1
        if data["non_cny_flow"][c, win_a : a + 1].any():
            ov_non_cny += 1

    dur_arr = np.array(durations, dtype=np.float64) if durations else np.array([])
    p25_d, p50_d, p75_d = (
        (round(float(np.quantile(dur_arr, 0.25)), 1),
         round(float(np.quantile(dur_arr, 0.50)), 1),
         round(float(np.quantile(dur_arr, 0.75)), 1))
        if (dur_arr.size >= min_cell)
        else ("", "", "")
    )
    pct_persist = (
        round(100.0 * sum(persist_flags) / valid_persist, 2)
        if valid_persist >= min_cell
        else ""
    )
    pct_half_ret = (
        round(100.0 * sum(half_ret_flags) / valid_half_ret, 2)
        if valid_half_ret >= min_cell
        else ""
    )

    # Pre-TD-maturity hit rate (15..45 calendar days before maturity)
    pre_mask = data["pre_td_mask"][:, split_slice]
    n_pre_elig = int(pre_mask.sum())
    n_pre_on = int((pre_mask & (sub_states == ON)).sum())
    n_pre_on_s, pre_sup = _suppress(n_pre_on, min_cell)
    pre_hit_pct = (
        round(100.0 * n_pre_on / n_pre_elig, 2)
        if n_pre_elig >= min_cell and not pre_sup
        else ""
    )
    n_decided = int((sub_states != UNKNOWN).sum())
    decided_on_pct = 100.0 * float((sub_states == ON).sum()) / max(n_decided, 1)
    pre_td_lift = round(pre_hit_pct / decided_on_pct, 2) if (pre_hit_pct != "" and decided_on_pct > 0.0) else ""

    summary_row = {
        "arm_id": arm_id,
        "split": split_name,
        "n_clients": _suppress(states.shape[0], min_cell)[0],
        "pct_client_days_on": round(pct_on, 3),
        "pct_client_days_unknown": round(pct_unk, 3),
        "n_episodes": n_eps_s,
        "suppressed": eps_sup,
        "ep_duration_p25_bd": p25_d,
        "ep_duration_p50_bd": p50_d,
        "ep_duration_p75_bd": p75_d,
        "daily_flip_rate_pct": round(flip_rate, 3),
        "pct_still_elevated_t20bd": pct_persist,
        "pct_retained_half_buildup_t20bd": pct_half_ret,
        "n_pre_td_flagged": n_pre_on_s,
        "pre_td_hit_rate_pct": pre_hit_pct,
        "pre_td_lift": pre_td_lift,
    }

    denom = max(n_eps, 1)
    lookalike_row = {
        "arm_id": arm_id,
        "split": split_name,
        "n_episodes": n_eps_s,
        "suppressed": eps_sup,
        "pct_st03_td_maturity_overlap": round(100.0 * ov_st03 / denom, 2) if not eps_sup else "",
        "pct_sg02_single_day_burst": round(100.0 * ov_sg02 / denom, 2) if not eps_sup else "",
        "pct_fund_or_sd_redemption_overlap": round(100.0 * ov_red / denom, 2) if not eps_sup else "",
        "pct_internal_transfer_dominant": round(100.0 * ov_int / denom, 2) if not eps_sup else "",
        "pct_total_dep_flat_or_down": round(100.0 * ov_tot_flat / valid_tot, 2) if (not eps_sup and valid_tot >= min_cell) else "",
        "pct_non_cny_flow_overlap": round(100.0 * ov_non_cny / denom, 2) if not eps_sup else "",
    }
    return summary_row, lookalike_row


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def run_pilot(config_path: Path, use_dev_sample: bool = False, do_spot_check: bool = True) -> None:
    cfg = json.loads(config_path.read_text(encoding="utf-8"))
    min_cell = int(cfg["min_cell_size"])
    fit_end_dt = datetime.strptime(cfg["fit_end_date"], "%Y-%m-%d").date()
    pre_lo, pre_hi = int(cfg["pre_td_horizon_days"][0]), int(cfg["pre_td_horizon_days"][1])

    con, export_dir, online_only_dir, tables = get_runtime_context(
        use_dev_sample=use_dev_sample,
        sample_pct=int(cfg.get("dev_sample_pct", 20)),
        sample_seed=int(cfg.get("dev_sample_seed", 42)),
    )
    try:
        data = _load_matrices(con, tables, pre_lo, pre_hi)
    finally:
        con.close()

    dates = data["dates"]
    fit_mask = dates <= fit_end_dt
    oot_mask = dates > fit_end_dt
    c_n, d_n = data["casa"].shape

    arm_outputs: dict[str, np.ndarray] = {}
    arm_cutoffs: dict[str, float] = {}
    unknown_reasons: dict[str, dict[str, int]] = {}
    summary_rows: list[dict[str, Any]] = []
    lookalike_rows: list[dict[str, Any]] = []

    for arm in cfg["arms"]:
        arm_id = arm["arm_id"]
        if arm["kind"] == "st01":
            states, _, cutoff, reasons = run_st01_arm(data, arm, fit_mask)
        elif arm["kind"] == "casa_rise":
            states, _, cutoff, reasons = run_casa_rise_arm(data, arm)
        else:
            raise ValueError(f"Unsupported arm kind: {arm['kind']}")

        arm_outputs[arm_id] = states
        arm_cutoffs[arm_id] = cutoff
        unknown_reasons[arm_id] = reasons

        for split_name, mask in (("FIT", fit_mask), ("OOT", oot_mask)):
            s_row, l_row = _evaluate_arm_split(arm_id, split_name, states, data, mask, cfg)
            summary_rows.append(s_row)
            lookalike_rows.append(l_row)

    _write_csv(export_dir / "arm_summary.csv", summary_rows)
    _write_csv(export_dir / "lookalike_overlap.csv", lookalike_rows)

    # 2. Daily & Monthly incidence CSVs & chart (for key comparison arms)
    preferred_inc = [
        "st01_w8_k3_q0",
        "st01_w8_k3_rel_q50",
        "st01_w8_k3_ext50",
        "st01_w8_k3_ext70",
        "st01_w8_k3_ext50_rel50",
        "casa_rise_l20_r15",
    ]
    inc_arms = [aid for aid in preferred_inc if aid in arm_outputs]
    if len(inc_arms) < 2:
        inc_arms = [a["arm_id"] for a in cfg["arms"][:3]] + [a["arm_id"] for a in cfg["arms"][-2:]]
        inc_arms = list(dict.fromkeys(inc_arms))

    inc_rows: list[dict[str, Any]] = []
    monthly_acc: dict[tuple[str, str, str], list[tuple[float, float]]] = {}
    n_clients_sup = _suppress(c_n, min_cell)[0]
    for j, dt in enumerate(dates):
        split_lbl = "FIT" if fit_mask[j] else "OOT"
        ym = dt.strftime("%Y-%m")
        for arm_id in inc_arms:
            st_col = arm_outputs[arm_id][:, j]
            pct_on = round(100.0 * int((st_col == ON).sum()) / c_n, 3)
            pct_unk = round(100.0 * int((st_col == UNKNOWN).sum()) / c_n, 3)
            inc_rows.append(
                {
                    "dt": dt.isoformat(),
                    "split": split_lbl,
                    "arm_id": arm_id,
                    "n_clients": n_clients_sup,
                    "pct_on": pct_on,
                    "pct_unknown": pct_unk,
                }
            )
            monthly_acc.setdefault((ym, split_lbl, arm_id), []).append((pct_on, pct_unk))
    _write_csv(export_dir / "daily_incidence.csv", inc_rows)

    monthly_rows: list[dict[str, Any]] = []
    for (ym, split_lbl, arm_id), vals in monthly_acc.items():
        monthly_rows.append(
            {
                "year_month": ym,
                "split": split_lbl,
                "arm_id": arm_id,
                "n_clients": n_clients_sup,
                "mean_pct_on": round(sum(v[0] for v in vals) / len(vals), 3),
                "mean_pct_unknown": round(sum(v[1] for v in vals) / len(vals), 3),
            }
        )
    _write_csv(export_dir / "monthly_incidence.csv", monthly_rows)

    fig, ax = plt.subplots(figsize=(10, 4.2))
    for arm_id in inc_arms:
        ys = [100.0 * float((arm_outputs[arm_id][:, j] == ON).sum()) / c_n for j in range(d_n)]
        ax.plot(dates, ys, label=arm_id, linewidth=1.2)
    ax.axvline(fit_end_dt, color="black", linestyle="--", linewidth=1.0, label="FIT | OOT split")
    ax.set_title("Daily ST01 Incidence (% Clients ON) — FIT vs OOT")
    ax.set_ylabel("% Clients ON")
    ax.legend(fontsize=8, ncol=2)
    ax.grid(alpha=0.25)
    fig.tight_layout()
    inc_png = export_dir / "daily_incidence.png"
    fig.savefig(inc_png, dpi=140)
    plt.close(fig)
    write_png_meta(inc_png, "daily_incidence", c_n, "Daily percentage of clients ON per arm across FIT and OOT.")

    # 3. FIT Severity Threshold Sensitivity Curves (abs_base, rel_base, rel_ext50)
    thresh_rows: list[dict[str, Any]] = []
    fit_idxs = np.flatnonzero(fit_mask)
    oot_idxs = np.flatnonzero(oot_mask)
    split_slices: list[tuple[str, slice]] = [("FIT", slice(int(fit_idxs[0]), int(fit_idxs[-1]) + 1))]
    if oot_idxs.size > 0:
        split_slices.append(("OOT", slice(int(oot_idxs[0]), int(oot_idxs[-1]) + 1)))

    curve_specs: list[tuple[str, dict[str, Any], str]] = [
        ("abs_base", {"kind": "st01", "W": 8, "k": 3, "severity_mode": "abs", "include_td": 0}, "CNY/wk"),
        ("rel_base", {"kind": "st01", "W": 8, "k": 3, "severity_mode": "rel", "include_td": 0}, "ratio/wk"),
        (
            "rel_ext50",
            {
                "kind": "st01",
                "W": 8,
                "k": 3,
                "severity_mode": "rel",
                "include_td": 0,
                "min_ext_share": 0.5,
                "min_ext_weeks": 2,
                "require_total_dep_rise": True,
            },
            "ratio/wk",
        ),
    ]
    for curve_id, base_spec, unit in curve_specs:
        for q in [round(0.1 * i, 1) for i in range(10)]:
            probe_arm = {**base_spec, "arm_id": f"{curve_id}_q_{q}", "cutoff_q": q}
            st_q, _, cut_val, _ = run_st01_arm(data, probe_arm, fit_mask)
            s_row, l_row = _evaluate_arm_split(probe_arm["arm_id"], "FIT", st_q, data, fit_mask, cfg)
            thresh_rows.append(
                {
                    "curve_id": curve_id,
                    "cutoff_q": q,
                    "cutoff_value": round(cut_val, 4 if unit == "ratio/wk" else 2),
                    "cutoff_unit": unit,
                    "pct_client_days_on": s_row["pct_client_days_on"],
                    "n_episodes": s_row["n_episodes"],
                    "suppressed": s_row["suppressed"],
                    "pct_still_elevated_t20bd": s_row["pct_still_elevated_t20bd"],
                    "pct_st03_td_maturity_overlap": l_row["pct_st03_td_maturity_overlap"],
                    "pct_sg02_single_day_burst": l_row["pct_sg02_single_day_burst"],
                }
            )
    _write_csv(export_dir / "severity_threshold_curve.csv", thresh_rows)

    fig, (ax_l, ax_r) = plt.subplots(1, 2, figsize=(12.2, 4.2), sharey=False)
    abs_rows = [r for r in thresh_rows if r["curve_id"] == "abs_base"]
    qs_l = [r["cutoff_q"] for r in abs_rows]
    ax_l.plot(qs_l, [r["pct_client_days_on"] for r in abs_rows], marker="o", color="#1f77b4", label="% ON (abs_base)")
    ax_l.set_xlabel("FIT Quantile Cutoff (cutoff_q)")
    ax_l.set_ylabel("% Client-Days ON", color="#1f77b4")
    ax_l2 = ax_l.twinx()
    ax_l2.plot(
        qs_l,
        [r["pct_still_elevated_t20bd"] if r["pct_still_elevated_t20bd"] != "" else np.nan for r in abs_rows],
        marker="s",
        color="#d62728",
        linestyle="--",
        label="% Elevated t+20bd",
    )
    ax_l2.set_ylabel("% Elevated t+20bd", color="#d62728")
    ax_l.set_title("Flat CNY/wk Cutoff (abs_base, FIT)")
    ax_l.grid(alpha=0.25)

    for cid, col, mk in (("rel_base", "#1f77b4", "o"), ("rel_ext50", "#2ca02c", "^")):
        sub = [r for r in thresh_rows if r["curve_id"] == cid]
        ax_r.plot([r["cutoff_q"] for r in sub], [r["pct_client_days_on"] for r in sub], marker=mk, color=col, label=f"% ON ({cid})")
    ax_r.set_xlabel("FIT Quantile Cutoff (cutoff_q)")
    ax_r.set_ylabel("% Client-Days ON")
    ax_r2 = ax_r.twinx()
    for cid, col, ls in (("rel_base", "#d62728", "--"), ("rel_ext50", "#ff7f0e", ":")):
        sub = [r for r in thresh_rows if r["curve_id"] == cid]
        ax_r2.plot(
            [r["cutoff_q"] for r in sub],
            [r["pct_still_elevated_t20bd"] if r["pct_still_elevated_t20bd"] != "" else np.nan for r in sub],
            color=col,
            linestyle=ls,
            label=f"% Elevated ({cid})",
        )
    ax_r2.set_ylabel("% Elevated t+20bd")
    ax_r.set_title("Relative %/wk Cutoff (rel_base vs rel_ext50, FIT)")
    ax_r.legend(fontsize=7, loc="upper right")
    ax_r.grid(alpha=0.25)
    fig.tight_layout()
    thr_png = export_dir / "severity_threshold_curve.png"
    fig.savefig(thr_png, dpi=140)
    plt.close(fig)
    write_png_meta(thr_png, "severity_threshold_curve", c_n, "FIT-only threshold sensitivity curves (abs_base, rel_base, rel_ext50).")

    # 4. Source-of-Funds Attribution (FIT & OOT episodes)
    sof_rows: list[dict[str, Any]] = []
    preferred_sof = [
        "st01_w8_k3_q0",
        "st01_w8_k3_ext50",
        "st01_w8_k3_ext70",
        "st01_w8_k3_ext50_rel50",
        "st01_w8_k3_totdep",
        "casa_rise_l20_r15",
    ]
    sof_plot_arms = [aid for aid in preferred_sof if aid in arm_outputs]
    if not sof_plot_arms:
        sof_plot_arms = [a["arm_id"] for a in cfg["arms"] if a["arm_id"] in arm_outputs][:4]

    for split_lbl, sp_slice in split_slices:
        for arm_cfg in cfg["arms"]:
            aid = arm_cfg["arm_id"]
            eps = _extract_episodes(arm_outputs[aid], sp_slice)
            n_eps_s, sup = _suppress(len(eps), min_cell)
            tot_ext = tot_td = tot_red = tot_int = 0.0
            for c, a, _ in eps:
                w0 = max(0, a - 15)
                tot_ext += float(max(0.0, data["ext_in"][c, w0 : a + 1].sum() - data["ext_out"][c, w0 : a + 1].sum()))
                tot_td += float(data["td_mat_in"][c, w0 : a + 1].sum())
                tot_red += float(
                    data["fund_red_in"][c, w0 : a + 1].sum()
                    + data["sd_mat_in"][c, w0 : a + 1].sum()
                    + data["banca_in"][c, w0 : a + 1].sum()
                )
                tot_int += float(data["int_in"][c, w0 : a + 1].sum())
            denom = max(tot_ext + tot_td + tot_red + tot_int, 1.0)
            sof_rows.append(
                {
                    "arm_id": aid,
                    "split": split_lbl,
                    "n_episodes": n_eps_s,
                    "suppressed": sup,
                    "pct_net_external_inflow": round(100.0 * tot_ext / denom, 2) if not sup else "",
                    "pct_td_maturity_inflow": round(100.0 * tot_td / denom, 2) if not sup else "",
                    "pct_fund_or_sd_redemption": round(100.0 * tot_red / denom, 2) if not sup else "",
                    "pct_internal_inflow": round(100.0 * tot_int / denom, 2) if not sup else "",
                }
            )
    _write_csv(export_dir / "source_of_funds.csv", sof_rows)

    sof_sub_all = [r for r in sof_rows if r["arm_id"] in sof_plot_arms and not r["suppressed"]]
    if sof_sub_all:
        plot_splits = [sp for sp, _ in split_slices if any(r["split"] == sp for r in sof_sub_all)]
        fig, axes = plt.subplots(1, max(len(plot_splits), 1), figsize=(6.2 * max(len(plot_splits), 1), 4.2), sharey=True)
        axes_list = list(np.atleast_1d(axes).ravel())
        comps = [
            ("pct_net_external_inflow", "Net External Inflow", "#2ca02c"),
            ("pct_td_maturity_inflow", "TD Maturity Inflow", "#ff7f0e"),
            ("pct_fund_or_sd_redemption", "Fund / SD / Banca", "#9467bd"),
            ("pct_internal_inflow", "Internal Transfer", "#7f7f7f"),
        ]
        for ax, sp in zip(axes_list, plot_splits):
            sub_sp = [r for r in sof_sub_all if r["split"] == sp]
            labels = [r["arm_id"] for r in sub_sp]
            x = np.arange(len(labels))
            bottom = np.zeros(len(labels))
            for key, lbl, col in comps:
                vals = np.array([float(r[key]) for r in sub_sp])
                ax.bar(x, vals, bottom=bottom, label=lbl, color=col)
                bottom += vals
            ax.set_xticks(x)
            ax.set_xticklabels(labels, rotation=20, ha="right", fontsize=8)
            ax.set_title(f"{sp} Source of Funds [t-15bd, t]")
            ax.set_ylabel("% of Attribution Pool")
            ax.grid(axis="y", alpha=0.25)
        axes_list[0].legend(fontsize=8)
        fig.tight_layout()
        sof_png = export_dir / "source_of_funds.png"
        fig.savefig(sof_png, dpi=140)
        plt.close(fig)
        min_n_sof = min(int(r["n_episodes"]) for r in sof_sub_all)
        write_png_meta(sof_png, "source_of_funds", min_n_sof, "Aggregate source-of-funds shares for FIT and OOT episodes.")

    # 5. Aligned Median / IQR Balance Trajectory around Episode Start t=0 (FIT & OOT)
    pre_bd = int(cfg["trajectory_pre_bd"])
    post_bd = int(cfg["trajectory_post_bd"])
    rel_days = list(range(-pre_bd, post_bd + 1))
    traj_rows: list[dict[str, Any]] = []
    traj_curves: dict[tuple[str, str], tuple[list[int], list[float], list[float], list[float], int]] = {}
    casa = data["casa"]

    preferred_traj = [
        "st01_w8_k3_q0",
        "st01_w8_k3_ext50",
        "st01_w8_k3_ext50_rel50",
        "st01_w8_k3_totdep",
        "casa_rise_l20_r15",
    ]
    traj_plot_arms = [aid for aid in preferred_traj if aid in arm_outputs]
    if not traj_plot_arms:
        traj_plot_arms = sof_plot_arms

    for split_lbl, sp_slice in split_slices:
        for arm_id in traj_plot_arms:
            eps = _extract_episodes(arm_outputs[arm_id], sp_slice)
            ratios: list[np.ndarray] = []
            for c, a, _ in eps:
                if a - pre_bd < 0 or a + post_bd >= d_n:
                    continue
                anchor = casa[c, a - 20] if a >= 20 else np.nan
                if np.isnan(anchor) or anchor <= 0:
                    continue
                seg = casa[c, a - pre_bd : a + post_bd + 1] / anchor
                if not np.isnan(seg).any():
                    ratios.append(seg)
            if len(ratios) >= min_cell:
                mat = np.vstack(ratios)
                n_ep_traj = mat.shape[0]
                p25 = np.quantile(mat, 0.25, axis=0)
                p50 = np.quantile(mat, 0.50, axis=0)
                p75 = np.quantile(mat, 0.75, axis=0)
                traj_curves[(split_lbl, arm_id)] = (rel_days, p25.tolist(), p50.tolist(), p75.tolist(), n_ep_traj)
                for idx_d, d_rel in enumerate(rel_days):
                    traj_rows.append(
                        {
                            "arm_id": arm_id,
                            "split": split_lbl,
                            "rel_bd": d_rel,
                            "n_episodes": n_ep_traj,
                            "casa_ratio_p25": round(float(p25[idx_d]), 4),
                            "casa_ratio_p50": round(float(p50[idx_d]), 4),
                            "casa_ratio_p75": round(float(p75[idx_d]), 4),
                        }
                    )
    _write_csv(export_dir / "aligned_trajectory.csv", traj_rows)

    if traj_curves:
        traj_splits = [sp for sp, _ in split_slices if any(k[0] == sp for k in traj_curves)]
        fig, axes = plt.subplots(1, max(len(traj_splits), 1), figsize=(6.5 * max(len(traj_splits), 1), 4.3), sharey=True)
        axes_list = list(np.atleast_1d(axes).ravel())
        for ax, sp in zip(axes_list, traj_splits):
            for arm_id in traj_plot_arms:
                key = (sp, arm_id)
                if key not in traj_curves:
                    continue
                xs, p25, p50, p75, n_ep_t = traj_curves[key]
                ax.plot(xs, p50, label=f"{arm_id} (n={n_ep_t})", linewidth=1.8)
                ax.fill_between(xs, p25, p75, alpha=0.14)
            ax.axvline(0, color="black", linestyle="--", linewidth=1.0, label="Episode start (t=0)")
            ax.axhline(1.0, color="grey", linestyle=":", linewidth=0.9)
            ax.set_xlabel("Business Days Relative to Episode Start (t=0)")
            ax.set_ylabel("Normalized CASA (vs t-20bd)")
            ax.set_title(f"{sp} Aligned Balance Trajectory (Median + IQR)")
            ax.legend(fontsize=7)
            ax.grid(alpha=0.25)
        fig.tight_layout()
        traj_png = export_dir / "aligned_trajectory.png"
        fig.savefig(traj_png, dpi=140)
        plt.close(fig)
        min_n_traj = min(v[4] for v in traj_curves.values())
        write_png_meta(traj_png, "aligned_trajectory", min_n_traj, "Median and IQR normalized CASA trajectory for FIT and OOT.")

    # 6. Manifest
    manifest = {
        "config_version": cfg["config_version"],
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "use_dev_sample": use_dev_sample,
        "fit_end_date": cfg["fit_end_date"],
        "n_clients": _suppress(c_n, min_cell)[0],
        "n_fit_dates": int(fit_mask.sum()),
        "n_oot_dates": int(oot_mask.sum()),
        "fitted_cutoffs": {k: round(v, 4) for k, v in arm_cutoffs.items()},
        "unknown_reason_counts": unknown_reasons,
    }
    write_json(export_dir / "pilot_run_manifest.json", manifest)

    # 7. Online-only human spot check (NEVER written to export_dir!)
    if do_spot_check:
        spot_arm = next(
            (
                aid
                for aid in ("st01_w8_k3_ext50_rel50", "st01_w8_k3_ext50", "st01_w8_k3_q0")
                if aid in arm_outputs and (arm_outputs[aid] == ON).any()
            ),
            next((aid for aid, st in arm_outputs.items() if (st == ON).any()), None),
        )
        if spot_arm is not None:
            _write_online_spot_check(
                online_only_dir / "spot_check_examples.png",
                data=data,
                states=arm_outputs[spot_arm],
                n_clients=int(cfg.get("spot_check_n_clients", 12)),
                seed=int(cfg.get("spot_check_seed", 20261203)),
                arm_id=spot_arm,
            )

    print(f"ST01 pilot pack written -> {export_dir}")


def _write_online_spot_check(
    out_path: Path,
    data: dict[str, Any],
    states: np.ndarray,
    n_clients: int,
    seed: int,
    arm_id: str = "st01_w8_k3_q0",
) -> None:
    """Plot individual flagged client timelines strictly inside bank_online/online_only_review/."""
    flagged_clients = np.flatnonzero((states == ON).any(axis=1))
    if flagged_clients.size == 0:
        return
    rng = np.random.default_rng(seed)
    chosen = rng.choice(flagged_clients, size=min(n_clients, flagged_clients.size), replace=False)
    cols = 3
    rows = math.ceil(len(chosen) / cols)
    fig, axes = plt.subplots(rows, cols, figsize=(13, 3.0 * rows), sharex=True)
    axes_flat = np.atleast_1d(axes).ravel()
    dates = data["dates"]

    for ax, c in zip(axes_flat, chosen):
        ax.plot(dates, data["casa"][c] / 1000.0, label="CASA (k)", color="#1f77b4", linewidth=1.1)
        ax.plot(dates, data["td"][c] / 1000.0, label="TD (k)", color="#ff7f0e", linewidth=0.9, alpha=0.8)
        net_ext_k = (data["ext_in"][c] - data["ext_out"][c]) / 1000.0
        ax2 = ax.twinx()
        ax2.bar(dates, net_ext_k, color="#2ca02c", alpha=0.35, width=1.5, label="Net Ext Flow (k)")
        ax2.tick_params(axis="y", labelsize=6)
        on_mask = states[c] == ON
        if on_mask.any():
            ax.fill_between(dates, 0, ax.get_ylim()[1], where=on_mask, color="#2ca02c", alpha=0.15, label="ST01 ON")
        ax.set_title(f"Client {data['clients'][c]} ({arm_id}, ONLINE ONLY)", fontsize=8.5)
        ax.tick_params(axis="x", labelsize=7, rotation=25)
        ax.tick_params(axis="y", labelsize=7)
    for ax in axes_flat[len(chosen):]:
        ax.axis("off")
    axes_flat[0].legend(fontsize=7, loc="upper left")
    fig.suptitle(f"ONLINE-ONLY HUMAN SPOT CHECK ({arm_id} — NEVER EXPORT ACROSS AIR-GAP)", fontsize=11)
    fig.tight_layout()
    fig.savefig(out_path, dpi=120)
    plt.close(fig)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rounds 1-3 ST01 pilot validation runner.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--dev-sample", action="store_true")
    parser.add_argument("--no-spot-check", action="store_true")
    args = parser.parse_args(argv)
    run_pilot(
        config_path=args.config,
        use_dev_sample=args.dev_sample,
        do_spot_check=not args.no_spot_check,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
