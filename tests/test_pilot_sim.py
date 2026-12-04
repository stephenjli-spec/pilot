"""Unit and end-to-end tests for the air-gapped ST01 pilot simulation."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib_cache")

SIM_ROOT = Path(__file__).resolve().parents[1]
if str(SIM_ROOT) not in sys.path:
    sys.path.insert(0, str(SIM_ROOT))

from bank_online.privacy_gate import PrivacyGateError, validate_export_directory
from bank_online.runner import export_table_heads, run_online_script


class PrivacyGateTests(unittest.TestCase):
    def test_blocks_leaked_client_id_in_csv_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "bad.csv").write_text("group,n_clients,tag\nA,60,K000001\n", encoding="utf-8")
            with self.assertRaises(PrivacyGateError) as ctx:
                validate_export_directory(d, min_cell_size=50)
            self.assertIn("K\\d{6}", str(ctx.exception))

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "bad.json").write_text(json.dumps({"client_key": "X1", "n_clients": 60}), encoding="utf-8")
            with self.assertRaises(PrivacyGateError):
                validate_export_directory(d, min_cell_size=50)

    def test_blocks_small_cell_and_min_max_and_missing_png_meta(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "small.csv").write_text("arm,n_clients,min\ntest,12,1.0\n", encoding="utf-8")
            (d / "chart.png").write_bytes(b"fakepng")
            with self.assertRaises(PrivacyGateError) as ctx:
                validate_export_directory(d, min_cell_size=50)
            msg = str(ctx.exception)
            self.assertIn("forbidden column 'min'", msg)
            self.assertIn("min_cell_size (50)", msg)
            self.assertIn("missing required sidecar 'chart.meta.json'", msg)


class AirGapRunnerTests(unittest.TestCase):
    def test_export_heads_contains_no_real_client_keys(self) -> None:
        heads_dir = export_table_heads()
        summary = (heads_dir / "SCHEMA_SUMMARY.md").read_text(encoding="utf-8")
        self.assertIn("prod_deposit_balance", summary)
        self.assertIn("prod_fund_flow", summary)
        self.assertIn("prod_td_contract", summary)
        for p in heads_dir.glob("*"):
            text = p.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"\bK\d{6}\b", text), f"Unexpected client key in {p.name}")

    def test_round0_profile_dev_sample(self) -> None:
        script = SIM_ROOT / "local_workspace" / "scripts" / "00_profile.py"
        rc = run_online_script(script, ["--dev-sample"], min_cell_size=50)
        self.assertEqual(rc, 0)
        dl = SIM_ROOT / "local_workspace" / "downloads" / "00_profile"
        summary = json.loads((dl / "profile_summary.json").read_text(encoding="utf-8"))
        self.assertTrue(summary["calendar"]["is_business_day_calendar"])
        self.assertGreaterEqual(summary["tables"]["deposit_balance"]["n_clients"], 50)
        self.assertTrue((dl / "privacy_audit.json").is_file())

    def test_round1_st01_pilot_dev_sample_and_isolation(self) -> None:
        script = SIM_ROOT / "local_workspace" / "scripts" / "01_st01_pilot.py"
        rc = run_online_script(script, ["--dev-sample"], min_cell_size=50)
        self.assertEqual(rc, 0)
        dl = SIM_ROOT / "local_workspace" / "downloads" / "01_st01_pilot"
        self.assertTrue((dl / "arm_summary.csv").is_file())
        self.assertTrue((dl / "lookalike_overlap.csv").is_file())
        self.assertTrue((dl / "source_of_funds.csv").is_file())
        self.assertTrue((dl / "severity_threshold_curve.csv").is_file())
        self.assertTrue((dl / "aligned_trajectory.png").is_file())
        self.assertFalse((dl / "spot_check_examples.png").exists())

        manifest = json.loads((dl / "pilot_run_manifest.json").read_text(encoding="utf-8"))
        self.assertGreater(manifest["unknown_reason_counts"]["st01_w8_k3_q0"]["WARMUP_INSUFFICIENT_HISTORY"], 0)
        self.assertGreater(manifest["fitted_cutoffs"]["st01_w8_k3_q50"], 0.0)

        audit = json.loads((dl / "privacy_audit.json").read_text(encoding="utf-8"))
        self.assertEqual(audit["status"], "APPROVED")

        # Verify online-only spot-check exists inside bank_online/online_only_review/
        online_runs = sorted((SIM_ROOT / "bank_online" / "online_only_review").glob("*_01_st01_pilot"))
        self.assertTrue(online_runs)
        self.assertTrue((online_runs[-1] / "spot_check_examples.png").is_file())


if __name__ == "__main__":
    unittest.main()
