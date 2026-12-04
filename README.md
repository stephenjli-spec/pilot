# Air-Gapped State Pilot Simulation (`ST01` Liquidity Accumulation)

This folder simulates your exact bank environment on top of the 3,000-client synthetic panel (`03_data/derived/st01_benchmark_v1/panel/`), enforcing the air-gap between **production client data** (`bank_online/`) and your **local Copilot / Antigravity workspace** (`local_workspace/`).

## Architecture

| Folder | Simulates | Can Copilot / Antigravity open it? |
|---|---|---|
| `bank_online/` | Online bank Python/SQL environment with raw tables (`prod_deposit_balance`, `prod_fund_flow`, `prod_td_contract`), privacy export gate, and online-only client spot-check plots | **No** (rehearse by opening *only* `local_workspace/` in VS Code) |
| `local_workspace/` | Your local VS Code + Copilot/Antigravity workspace: `.github/copilot-instructions.md`, `context/` (`KP2`/`KP4` cards + protocol), `table_heads/`, `scripts/`, `config/`, and privacy-approved `downloads/` | **Yes** — and this entire folder can be ported straight to your bank |

---

## Quickstart (Rehearsing the Air-Gap Loop)

Run these commands from the repository root (`/Volumes/2TWD/Project/Enterprise Decision Framework`):

### 1. Export table heads (schemas + fake `EXAMPLE_CLIENT_001` rows only)
```bash
python3 02_implementation/state_pilot_sim/bank_online/runner.py --export-heads
```
Populates `local_workspace/table_heads/SCHEMA_SUMMARY.md` and `*.json`. Zero real client rows leave `bank_online/`.

### 2. Round 0 — Data & calendar profiler
```bash
python3 02_implementation/state_pilot_sim/bank_online/runner.py \
  --run 02_implementation/state_pilot_sim/local_workspace/scripts/00_profile.py
```
Downloads `profile_summary.json`, `profile_numeric_quantiles.csv`, and `profile_categoricals.csv` into `local_workspace/downloads/00_profile/` after passing `privacy_gate.py`.

### 3. Round 1 — Fast dev iteration (`--dev-sample`)
```bash
python3 02_implementation/state_pilot_sim/bank_online/runner.py \
  --run 02_implementation/state_pilot_sim/local_workspace/scripts/01_st01_pilot.py -- --dev-sample
```

### 4. Rounds 2–3 — Full `FIT` vs. held-out `OOT` diagnostic pack
```bash
python3 02_implementation/state_pilot_sim/bank_online/runner.py \
  --run 02_implementation/state_pilot_sim/local_workspace/scripts/01_st01_pilot.py
```
Outputs approved non-PII tables & charts into `local_workspace/downloads/01_st01_pilot/`:
- `arm_summary.csv` (incidence, `UNKNOWN` rate, episode duration IQR, flip rate, `t+20bd` physical persistence, pre-TD-maturity hit rate `15–45d` before maturity)
- `daily_incidence.csv` + `daily_incidence.png`
- `severity_threshold_curve.csv` + `severity_threshold_curve.png` (for manual threshold selection on `FIT`)
- `lookalike_overlap.csv` (`ST03` TD maturity, `SG02` 1-day burst, fund/SD redemptions, internal transfers)
- `source_of_funds.csv` + `source_of_funds.png` (answers *"moving new external funds into the bank"* vs. internal reshuffling)
- `aligned_trajectory.csv` + `aligned_trajectory.png` (median + IQR balance curve `t-40bd .. t+20bd`)
- `pilot_run_manifest.json` + `privacy_audit.json`

Meanwhile, `spot_check_examples.png` (12 individual flagged client timelines) stays strictly inside `bank_online/online_only_review/<run_id>/` and is **never** downloaded to `local_workspace/downloads/`.

---

## Rehearsing with VS Code Antigravity / Copilot

1. Open **`02_implementation/state_pilot_sim/local_workspace/`** as its own VS Code window.
2. Ask the assistant: *"How should we validate if a client is in a state of liquidity accumulation, i.e. moving funds into the bank? Inspect `table_heads/`, `context/`, and `downloads/` first."*
3. Review its proposed edits to `config/st01_pilot_config.json` or `scripts/01_st01_pilot.py`, then execute them from your terminal via `bank_online/runner.py --run ...`.
4. Spot-check `bank_online/online_only_review/<run_id>/spot_check_examples.png` yourself and feed plain-English observations back into your VS Code chat.

## Porting `local_workspace/` to Your Bank Environment

1. Copy `local_workspace/` into your bank VS Code repo.
2. Replace `table_heads/` with your real production table heads.
3. Update `scripts/db_connector.py` (~10 lines) to point `prod_deposit_balance`, `prod_fund_flow`, and `prod_td_contract` at your bank Spark/Hive/Snowflake/warehouse read-only views, and adjust column names in `00_profile.py` / `01_st01_pilot.py` with Copilot.
4. Update `fit_end_date` and `dev_sample_pct` (e.g. `1`) in `config/st01_pilot_config.json`.
