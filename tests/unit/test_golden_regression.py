"""Offline deterministic golden regression test suite verifying full org scan & evalset."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gcp_maintenance_agent.cli import run_deterministic_org_scan


@pytest.mark.asyncio
async def test_end_to_end_deterministic_org_scan_golden_regression() -> None:
    """Verify full multi-project scan, impact classification, runbooks, and dual deprecations."""
    report = await run_deterministic_org_scan(
        organization_id="123456789012",
        lookahead_days=90,
        reference_utc_iso="2026-12-01T00:00:00Z",
    )

    assert report["total_projects_scanned"] == 5
    assert report["maintenance_counts_by_impact"]["CRITICAL"] >= 2
    assert len(report["pre_maintenance_runbooks"]) >= 2
    assert len(report["gcp_platform_deprecations"]) == 2
    assert len(report["software_provider_deprecations"]) == 4

    # Verify compound risk detection caught ledger-pg-primary (CRITICAL maintenance + PG13 EOL)
    assert any(
        "ledger-pg-primary" in alert["resource_name"]
        for alert in report["compound_risk_alerts"]
    )
    # Verify proposed HITL actions explicitly require confirmation
    assert len(report["recommended_hitl_actions"]) >= 1


def test_adk_evalset_json_schema_is_valid() -> None:
    """Validate structure of the ADK golden .evalset.json and eval_config.json files."""
    eval_root = Path(__file__).resolve().parents[1] / "eval"
    evalset = json.loads((eval_root / "evalsets" / "maintenance_classifier.evalset.json").read_text())
    config = json.loads((eval_root / "eval_config.json").read_text())

    assert evalset["eval_set_id"] == "gcp_maintenance_classifier_golden_suite"
    assert len(evalset["eval_cases"]) >= 3
    for case in evalset["eval_cases"]:
        assert "eval_id" in case
        assert "session_input" in case
        assert len(case["conversation"]) >= 1
        for turn in case["conversation"]:
            assert "user_content" in turn
            assert "final_response" in turn

    assert config["criteria"]["tool_trajectory_avg_score"] >= 0.8
