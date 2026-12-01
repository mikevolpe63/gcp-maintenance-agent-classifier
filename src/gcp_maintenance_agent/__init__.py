"""GCP Organization Maintenance Classifier & Dual Deprecation Auditor Agent."""

from __future__ import annotations

from typing import Any

__all__ = ["app", "root_agent"]
__version__ = "1.0.0"


def __getattr__(name: str) -> Any:
    """Lazily expose `app` and `root_agent` for ADK discovery without eager submodule side effects."""
    if name in ("app", "root_agent"):
        from gcp_maintenance_agent import agent

        return getattr(agent, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
