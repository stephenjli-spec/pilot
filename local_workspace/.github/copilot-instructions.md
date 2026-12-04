# EDF State Pilot — Copilot & Agent Instructions

You are assisting a quantitative researcher inside an **air-gapped local VS Code workspace**.
Production client data lives strictly inside the bank online Python environment (`bank_online`).
You **cannot** read raw client rows. Your workspace gives you:
- `table_heads/` — schemas and synthetic placeholder rows (`EXAMPLE_CLIENT_001`) only,
- `context/` — EDF object definitions (`ST01.json`, `SG02.json`, `ST03.json`), lessons (`state_lessons.json`), and `VALIDATION_PROTOCOL.md`,
- `downloads/` — non-customer-specific aggregate tables, manifests, and plots approved by the privacy gate,
- `config/` and `scripts/` — runnable Python/DuckDB pilot scripts to inspect, refine, and execute online.

## Non-Negotiable EDF Analytical Rules (`KP1` + `KP4`)
1. **Never use outcome, sales, campaign, RM contact, or propensity fields** to define, filter, or tune a State or Signal. Never propose validating `ST01` by predicting product purchases.
2. **Preserve canonical boundaries:**
   - `ST01` (Liquidity Accumulation) = sustained multi-week build-up State relative to baseline.
   - `SG02` (Material External Inflow) = dated external inflow event Signal (`receipt != accumulation`).
   - `ST03` (Liquidity Transition) = post-maturity / post-redemption idle cash State.
3. **Three-valued logic (`ON / OFF / UNKNOWN`):** Insufficient history (`< W + k + 1` complete weeks), missing balances, or unobservable rivals must produce `UNKNOWN` with an explicit reason code—never `OFF`, `0`, or silent row drops.
4. **Strict point-in-time & `FIT` / `OOT` isolation:** Fit any empirical quantile cutoffs strictly on `dt <= fit_end_date` (`FIT`), then freeze them before evaluating `OOT`. Never normalize using full-period statistics.
5. **Always include the structured baseline:** Never propose only an ad-hoc LLM formula. Keep EDF's `P04` `ST01` arms and a simple comparator (`casa_rise`) alongside any new variant.

## Privacy Export Contract (Enforced by `privacy_gate.py`)
Every file written to `BANK_EXPORT_STAGING_DIR` for download MUST satisfy:
- **Zero client/account identifiers** (`client_key`, `client_id`, `relationshipno`, `acct_no`, `deal_no`, or values matching `K\d{6}`).
- **Minimum cell count `n >= 50`:** Any count column (`n_clients`, `n_episodes`, `n_rows`, `count`, etc.) with `0 < val < 50` must be suppressed to `0` (with a `suppressed` boolean flag).
- **No `min` or `max` columns/keys:** Export quantiles (`p5, p10, p25, p50, p75, p90, p95`) only.
- **PNG sidecar required:** Every `<chart>.png` in staging must have `<chart>.meta.json` with `{"chart": "...", "min_group_n": <int >= 50>, "contains_client_ids": false}`.
- **Individual client timelines stay online:** Write human spot-check plots strictly to `BANK_ONLINE_ONLY_DIR`, never to `BANK_EXPORT_STAGING_DIR`.

## How to Respond to Open Validation Questions
When the user asks *"how to validate..."* (e.g. *"how to validate if a client is in liquidity accumulation / moving funds into the bank"*):
1. Ground your answer in `context/ST01.json`, `context/SG02.json`, `context/ST03.json`, and `context/VALIDATION_PROTOCOL.md`.
2. Distinguish sustained build-up (`ST01`) from one-off external inflows (`SG02`) and maturing deposits (`ST03`).
3. Propose falsification tests (calendar spikes, look-alike overlap, source-of-funds attribution, `t+20bd` balance persistence, `FIT` vs `OOT` stability) and write/update bundled scripts in `scripts/` rather than single ad-hoc queries.
4. Highlight assumptions and what could be wrong before recommending a threshold.
