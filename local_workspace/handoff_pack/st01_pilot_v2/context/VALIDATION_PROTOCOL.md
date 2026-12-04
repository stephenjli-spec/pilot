# Label-Free State Validation Protocol (`ST01` Pilot)

Real bank production tables do not carry ground-truth State labels. Validate `ST01` (Liquidity Accumulation) through four sequential, falsifiable stages rather than optimizing against sales or campaign outcomes.

## Stage 1 — Schema, Calendar & Observability Check (Round 0)
Before writing any detector formula, run `scripts/00_profile.py` and inspect `downloads/00_profile/`:
1. **Calendar structure:** Verify whether balance rows are business-day-only or calendar-daily (`is_business_day_calendar`, weekday distribution). Never assume 7-day weeks on a 5-day business-day panel.
2. **History depth & missingness:** Check `p5..p95` days per client and null/zero/negative rates. Clients without `W + k + 1` complete weeks of history must output `UNKNOWN`, never `FALSE`/`OFF`.
3. **Currency & join integrity:** Confirm whether amounts are single-currency or mixed-currency, and check 1-to-1 vs. 1-to-many join cardinality across balance, flow, and TD contract tables.
4. **Rival observability:** Note which rival explanations (TD maturities, external inflow bursts, fund redemptions, internal transfers, planned commitments/earmarks) are observable vs. unobservable (`UNKNOWN`).

## Stage 2 — Competing Candidates (Never Test One Formula Alone)
Every pilot run must compare at least three candidate families side-by-side:
1. **EDF canonical structured baseline (`ST01`, `P04` grid):** Weekly accessible-liquid-resource slope minus frozen `W`-week normal-use baseline slope, `k`-of-`n` entry persistence, 2-evaluation exit hysteresis (`W ∈ {4, 8, 13, 26}`, `k ∈ {2, 3, 4}`).
2. **Simple comparator:** e.g., rolling `L`-day relative CASA balance rise (`L=20, r=0.15`).
3. **Hypothesis-specific / Copilot variant:** e.g., canonical `ST01` conditioned on positive net external inflow over the entry window (`st01_w8_k3_ext`) to distinguish *"moving new funds into the bank"* from internal liquidity reshuffling.

## Stage 3 — Falsification & Decomposition Diagnostics (Strict `FIT` vs. `OOT`)
Split by date (`dt <= fit_end_date` is `FIT`; `dt > fit_end_date` is held-out `OOT`). Fit any quantile cutoffs strictly on `FIT`. Export **only** non-customer-specific diagnostics (`n >= 50` per cell, quantiles `p5..p95`, never `min`/`max`):
1. **Calendar incidence stability:** Daily `% ON` and `% UNKNOWN` across `FIT` and `OOT`. Spikes on paydays or month-ends indicate calendar noise.
2. **Physical persistence & flip rate:** Share of flagged episodes whose liquid balance remains above entry baseline at `t + 20bd`, plus episode duration and daily flip rate.
3. **Look-alike overlap:** Share of flagged episodes overlapping `ST03` (recent TD maturity), `SG02` (single-day large inflow spike), fund/structured-deposit redemptions, or internal transfers.
4. **Source-of-funds attribution:** Share of buildup-window inflows coming from net external inflows vs. TD maturities vs. redemptions vs. internal transfers.
5. **Aligned median/IQR trajectory (`t - 40bd .. t + 20bd`):** Visually verifies a genuine multi-week ramp into `t = 0` and sustained retention afterwards rather than a 1-day blip.
6. **Pre-TD-maturity relevance:** Hit rate among clients holding an active TD maturing in `15–45` calendar days after `t = 0` (before the 14-day `SG01` window).

## Stage 4 — Failure-Mode Critique, Online Spot-Check & Threshold Freeze
1. List the top ways each arm could fail (seasonal bonus effects, missing planned-flow rivals, FX revaluation, short-history bias).
2. Human reviewer inspects `online_only_review/<run_id>/spot_check_examples.png` inside the bank environment (~10–15 real timelines, never downloaded) and feeds plain-English observations back into the next iteration.
3. Select the formula and severity threshold manually on `FIT` (`severity_threshold_curve`), verify stability on held-out `OOT`, and record the chosen parameters as declared assumptions.
