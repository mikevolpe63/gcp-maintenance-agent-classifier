"""ADK CLI entrypoint exposing `app` and `root_agent` for `adk web`, `adk eval`, and deployment."""

from gcp_maintenance_agent.app import build_adk_app, build_runner

app = build_adk_app()
root_agent = app.root_agent

__all__ = ["app", "build_adk_app", "build_runner", "root_agent"]
