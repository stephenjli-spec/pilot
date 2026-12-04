# ST01 Pilot Run 2 (`st01-pilot-0.2`) — Handoff Pack

This self-contained pack lets you run **Pilot Run 2** on another computer (either inside the `bank_online` simulator or directly against your bank read-only warehouse views) and verify that only safe, aggregate diagnostics come back across the air-gap.

---

## 1. What This Pack Tests

Pilot Run 2 compares **9 candidate rules** side-by-side across the first 18 months (`FIT`: through `2025-06-30`) and the held-out last 6 months (`OOT`: `2025-07-01` onward) to see which rule best captures **clients steadily moving new money into the bank**:

* **Baselines:**
  * `st01_w8_k3_q0` — 3-week balance ramp vs. 8-week normal baseline (`q=0`, flat CNY cutoff).
  * `st01_w8_k3_q50` — same rule with a median flat weekly cutoff (`q=0.5`).
  * `casa_rise_l20_r15` — simple 20-day `+15%` checking balance comparator.
* **Size-Fair (Relative) Cutoff:**
  * `st01_w8_k3_rel_q50` — scales each client's buildup against their own 8-week average balance instead of using one flat CNY cutoff for both small and large accounts.
* **Strict Outside-Money Filters (fixing Run 1's weak `> 0` check):**
  * `st01_w8_k3_ext50` — outside inflows must be **>= 50%** of the buildup pool, occur in **>= 2 separate weeks**, and **total deposits (`CASA + TD`) must rise**.
  * `st01_w8_k3_ext70` — stricter **>= 70%** outside-money share + `>= 2` weeks + total deposits rising.
  * `st01_w8_k3_ext50_rel50` — combines the `>= 50%` outside-money gate with the relative `q=0.5` cutoff.
  * `st01_w8_k4_ext50` — allows 3-of-4 weeks instead of 3 consecutive weeks (lets clients pause 1 week while moving funds).
  * `st01_w8_k3_totdep` — tracks `CASA + TD` directly with `>= 50%` outside-money share.

---

## 2. Pack Contents

```text
st01_pilot_v2/
├── HANDOFF_README.md                  # This guide
├── MANIFEST.json                      # SHA-256 checksums for integrity verification
├── requirements.txt                   # Python package requirements
├── config/
│   └── st01_pilot_config.json         # Pilot Run 2 configuration (9 arms, st01-pilot-0.2)
├── context/
│   └── VALIDATION_PROTOCOL.md         # 4-stage label-free validation protocol
├── scripts/
│   ├── 00_profile.py                  # Round 0 schema, calendar, and missingness profiler
│   ├── 01_st01_pilot.py               # Pilot Run 2 detector & diagnostic generator
│   ├── db_connector.py                # Thin database & output-directory connector
│   └── verify_exports.py              # Air-gap privacy & completeness checker
└── table_heads/
    ├── SCHEMA_SUMMARY.md              # Required view columns & types
    ├── prod_deposit_balance.json
    ├── prod_fund_flow.json
    └── prod_td_contract.json
```

---

## 3. Prerequisites on the Target Computer

* **Python 3.10+**
* Packages in `requirements.txt`:
  ```bash
  pip install -r requirements.txt
  ```

Optional integrity check after unzipping:
```bash
python3 -c "import hashlib, json, pathlib; m=json.loads(pathlib.Path('MANIFEST.json').read_text()); bad=[f['path'] for f in m['files'] if hashlib.sha256(pathlib.Path(f['path']).read_bytes()).hexdigest()!=f['sha256']]; assert not bad, bad; print('OK:', len(m['files']), 'files verified')"
```

---

## 4. How to Run on the Other Computer

### Mode A — Using the `state_pilot_sim` / `bank_online/runner.py` Simulator
If the other computer already has the `state_pilot_sim` repository:

1. Copy `config/st01_pilot_config.json` and `scripts/01_st01_pilot.py` into that repo's `local_workspace/config/` and `local_workspace/scripts/`.
2. Do a quick smoke test on the 20% dev sample first, then run on full production views (via `bank_online/runner.py`, which sets `BANK_ONLINE_ENV=1` and audits exports).

### Mode B — Running in a Real Bank Python / Warehouse Environment
1. Confirm your read-only views match `table_heads/SCHEMA_SUMMARY.md` (`prod_deposit_balance`, `prod_fund_flow`, `prod_td_contract`).
2. Edit the connection block in `scripts/db_connector.py` (lines 35–44) so `con` points to your warehouse read-only session (note: `01_st01_pilot.py` expects `con.execute(sql).fetchall()` and DuckDB-style `DATEDIFF` / `strptime` in the TD maturity query—adjust SQL dialect in `_load_matrices` if your warehouse is Spark/Hive/Snowflake).
3. Set the required environment variables (pointing `BANK_ONLINE_ONLY_DIR` somewhere **outside** your export folder):
   ```bash
   export BANK_ONLINE_ENV=1
   export BANK_EXPORT_STAGING_DIR=/path/to/export_staging/01_st01_pilot
   export BANK_ONLINE_ONLY_DIR=/path/to/online_only_review/01_st01_pilot
   ```
4. *(Recommended if running on a new dataset)* Run the Round 0 profiler first:
   ```bash
   export BANK_EXPORT_STAGING_DIR=/path/to/export_staging/00_profile
   python3 scripts/00_profile.py --config config/st01_pilot_config.json
   ```
5. Run Pilot Run 2:
   ```bash
   export BANK_EXPORT_STAGING_DIR=/path/to/export_staging/01_st01_pilot
   python3 scripts/01_st01_pilot.py --config config/st01_pilot_config.json
   ```

---

## 5. Before Bringing Anything Back (Privacy & Export Check)

Run the standalone export checker on your staging folder before copying files across the air-gap:

```bash
python3 scripts/verify_exports.py --export-dir "$BANK_EXPORT_STAGING_DIR" --min-cell-size 50
```

Only transfer files when it prints **`PASS`**.

* **SAFE to bring back (`BANK_EXPORT_STAGING_DIR/`):**
  1. `arm_summary.csv`
  2. `lookalike_overlap.csv`
  3. `daily_incidence.csv`
  4. `monthly_incidence.csv`
  5. `severity_threshold_curve.csv`
  6. `severity_threshold_curve.png` + `severity_threshold_curve.meta.json`
  7. `source_of_funds.csv`
  8. `source_of_funds.png` + `source_of_funds.meta.json`
  9. `aligned_trajectory.csv`
  10. `aligned_trajectory.png` + `aligned_trajectory.meta.json`
  11. `daily_incidence.png` + `daily_incidence.meta.json`
  12. `pilot_run_manifest.json`
  *(Plus `privacy_audit.json` if your runner generates one.)*

* **NEVER bring back (`BANK_ONLINE_ONLY_DIR/`):**
  * `spot_check_examples.png` — contains real client IDs and individual account timelines.

---

## 6. Human Spot-Check Guide (Done On-Site on the Bank Computer)

Open `BANK_ONLINE_ONLY_DIR/spot_check_examples.png` directly on the bank computer (~12 flagged client timelines for `st01_w8_k3_ext50_rel50`) and jot down plain-English answers to share back alongside the CSVs:

1. **Do the green `ST01 ON` shaded bands line up with multi-week green outside-inflow bars?**
2. **Are maturing term deposits (`TD` dropping while `CASA` rises) still sneaking through?**
3. **Do any flagged timelines look like normal salary or bonus noise instead of new money accumulation?**
4. **Does the duration of the green `ON` band match when you'd want an RM to see the client?**
