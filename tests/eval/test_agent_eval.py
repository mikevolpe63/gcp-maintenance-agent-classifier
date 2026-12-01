"""Automated ADK Golden Evaluation Suite powered by google.adk.evaluation.AgentEvaluator."""

from __future__ import annotations

from pathlib import Path

import pytest

EVAL_DIR = Path(__file__).resolve().parent
EVALSET_PATH = EVAL_DIR / "evalsets" / "maintenance_classifier.evalset.json"
EVAL_CONFIG_PATH = EVAL_DIR / "eval_config.json"


@pytest.mark.eval
@pytest.mark.asyncio
async def test_maintenance_classifier_golden_evalset() -> None:
    """Run ADK AgentEvaluator against the golden multi-turn regression dataset."""
    from google.adk.evaluation.agent_evaluator import AgentEvaluator

    await AgentEvaluator.evaluate(
        agent_module="gcp_maintenance_agent",
        eval_dataset_file_path_or_dir=str(EVALSET_PATH),
        config_file_path=str(EVAL_CONFIG_PATH),
    )
