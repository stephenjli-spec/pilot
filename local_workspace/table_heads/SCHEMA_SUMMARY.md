# Production Table Heads (Air-Gapped Schema Export)

These schemas reflect the online bank views. Example rows use **synthetic placeholders**
(`EXAMPLE_CLIENT_001`)—no real production rows are exported across the air-gap.

## `prod_deposit_balance`

| Column | Type | Nullable |
|---|---|---|
| `client_key` | `VARCHAR` | YES |
| `casa_balance` | `DOUBLE` | YES |
| `td_balance` | `DOUBLE` | YES |
| `dt` | `DATE` | YES |

## `prod_fund_flow`

| Column | Type | Nullable |
|---|---|---|
| `client_key` | `VARCHAR` | YES |
| `c_currency` | `VARCHAR` | YES |
| `inflow_amt` | `DOUBLE` | YES |
| `outflow_amt` | `DOUBLE` | YES |
| `net_flow_amt` | `DOUBLE` | YES |
| `external_inflow_amt` | `DOUBLE` | YES |
| `external_outflow_amt` | `DOUBLE` | YES |
| `internal_inflow_amt` | `DOUBLE` | YES |
| `internal_outflow_amt` | `DOUBLE` | YES |
| `td_maturity_inflow_amt` | `DOUBLE` | YES |
| `fund_redumption_inflow_amt` | `DOUBLE` | YES |
| `structure_deposit_maturity_inflow_amt` | `DOUBLE` | YES |
| `banca_payout_inflow_amt` | `DOUBLE` | YES |
| `max_single_inflow` | `DOUBLE` | YES |
| `dt` | `DATE` | YES |

## `prod_td_contract`

| Column | Type | Nullable |
|---|---|---|
| `client_key` | `VARCHAR` | YES |
| `c_currency` | `VARCHAR` | YES |
| `principal_ccy` | `DOUBLE` | YES |
| `placement_date` | `BIGINT` | YES |
| `maturity_date` | `BIGINT` | YES |
| `original_tenor_days` | `BIGINT` | YES |
| `status` | `VARCHAR` | YES |
| `rollover` | `VARCHAR` | YES |
| `dt` | `DATE` | YES |
