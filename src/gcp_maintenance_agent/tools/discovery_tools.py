"""Organization project discovery tool with strict schema validation and guided recovery."""

from __future__ import annotations

from collections import Counter
from typing import Any

from gcp_maintenance_agent.schemas.maintenance import (
    DiscoverProjectsInput,
    DiscoverProjectsOutput,
)
from gcp_maintenance_agent.services.gcp_clients import GcpOrganizationGateway
from gcp_maintenance_agent.tools.validation import build_guided_error, validate_tool_input


async def discover_gcp_organization_projects(
    organization_id: str,
    include_environments: list[str] | None = None,
    label_filter: dict[str, str] | None = None,
    max_projects: int = 500,
) -> dict[str, Any]:
    """Recursively discover every ACTIVE project across a Google Cloud Organization.

    Walks the full Resource Manager hierarchy starting at `organizations/{organization_id}`,
    traversing all nested folders and direct child projects, and classifies each project
    into an operational `environment_tier` (`production`, `staging`, `development`,
    `shared_infrastructure`, or `unknown`).

    Use this tool FIRST during an organization-wide maintenance or deprecation audit so
    downstream collection tools loop over every project in the organization without
    missing workloads hidden inside nested folders.

    IAM Prerequisites:
        The runtime service account requires `roles/resourcemanager.organizationViewer`,
        `roles/resourcemanager.folderViewer`, and `roles/browser` at the organization level.

    Args:
        organization_id: Numeric Google Cloud Organization ID containing 6 to 20 digits
            (for example, `"123456789012"`). Do NOT include the `"organizations/"` prefix.
        include_environments: Optional list of environment tiers to retain. Valid values:
            `["production", "staging", "development", "shared_infrastructure", "unknown"]`.
            Omit or pass an empty list to include all environments.
        label_filter: Optional exact key-value project label constraints (for example,
            `{"tier": "mission-critical"}`). Only projects matching all labels are returned.
        max_projects: Maximum number of active projects to return in one scan (1 to 5000,
            default 500).

    Returns:
        A JSON dictionary matching `DiscoverProjectsOutput` containing:
        - `status`: `"success"` or `"error"` (with guided `recovery_instructions`).
        - `total_projects_discovered`: Total active projects matching filters.
        - `projects_by_environment`: Counts grouped by environment tier.
        - `projects`: List of `GcpProjectRecord` entries (`project_id`, `folder_path`,
          `labels`, `environment_tier`).
        - `skipped_folders`: Any folders skipped due to IAM permission boundaries.
    """
    tool_name = "discover_gcp_organization_projects"
    validated, error = validate_tool_input(
        DiscoverProjectsInput,
        {
            "organization_id": organization_id,
            "include_environments": include_environments or [],
            "label_filter": label_filter or {},
            "max_projects": max_projects,
        },
        tool_name=tool_name,
    )
    if error is not None or validated is None:
        return error or {}

    try:
        gateway = GcpOrganizationGateway()
        projects, skipped_folders = await gateway.discover_projects(
            validated.organization_id,
            max_projects=validated.max_projects,
        )

        if validated.include_environments:
            allowed_envs = set(validated.include_environments)
            projects = [p for p in projects if p.environment_tier in allowed_envs]

        if validated.label_filter:
            projects = [
                p
                for p in projects
                if all(p.labels.get(k) == v for k, v in validated.label_filter.items())
            ]

        env_counts = dict(Counter(p.environment_tier.value for p in projects))
        output = DiscoverProjectsOutput(
            organization_id=validated.organization_id,
            total_projects_discovered=len(projects),
            projects_by_environment=env_counts,
            projects=projects,
            skipped_folders=skipped_folders,
        )
        return output.model_dump(mode="json")
    except Exception as exc:
        return build_guided_error(
            exc,
            tool_name=tool_name,
            context={"organization_id": validated.organization_id},
        )
