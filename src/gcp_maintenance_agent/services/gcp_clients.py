"""Bounded-concurrency Google Cloud API gateway for organization-wide scanning.

Integrates official public Google Cloud Python SDKs:
- `google-cloud-resource-manager` (`FoldersClient`, `ProjectsClient`)
- `google-cloud-maintenance-api` (`MaintenanceClient`)
- `google-cloud-servicehealth` (`ServiceHealthClient`)
- `google-cloud-recommender` (`RecommenderClient`)
- `google-cloud-asset` (`AssetServiceClient`)

Supports an offline deterministic mock mode (`USE_MOCK_GCP_DATA=true`) backed by
synthetic public fixture data for local demos and CI evaluation runs.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

from gcp_maintenance_agent.config.settings import AgentSettings, get_settings
from gcp_maintenance_agent.observability.logging import get_logger
from gcp_maintenance_agent.observability.tracing import get_tracer
from gcp_maintenance_agent.schemas.deprecation import (
    DeprecationFinding,
    DeprecationSourceType,
    SoftwareInventoryItem,
)
from gcp_maintenance_agent.schemas.maintenance import (
    EnvironmentTier,
    GcpProjectRecord,
    ImpactTier,
    MaintenanceControlType,
    RawMaintenanceEvent,
)
from gcp_maintenance_agent.services.deprecation_catalog import (
    classify_gcp_deprecation_category,
    compute_lifecycle_status,
)

logger = get_logger(__name__)
tracer = get_tracer(__name__)

_DEFAULT_FIXTURE_PATH = (
    Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "mock_org_snapshot.json"
)


class GcpApiError(RuntimeError):
    """Structured wrapper around upstream Google Cloud API exceptions."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "INTERNAL_ERROR",
        retryable: bool = False,
        missing_api: str = "",
        required_role: str = "",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.missing_api = missing_api
        self.required_role = required_role


def infer_environment_tier(
    project_id: str,
    labels: dict[str, str] | None = None,
    folder_path: list[str] | None = None,
) -> EnvironmentTier:
    """Infer workload criticality tier from project labels, folder path, and naming."""
    label_vals = " ".join(f"{k}={v}" for k, v in (labels or {}).items()).lower()
    folder_text = " ".join(folder_path or []).lower()
    combined = f"{project_id.lower()} {label_vals} {folder_text}"

    if any(tok in combined for tok in ("shared-net", "shared-infra", "host-project", "platform-core", "security-core")):
        return EnvironmentTier.SHARED_INFRASTRUCTURE
    if re.search(r"\b(prod|production|prd)\b", combined) or "env=prod" in combined:
        return EnvironmentTier.PRODUCTION
    if re.search(r"\b(stage|staging|stg|preprod|uat)\b", combined) or "env=staging" in combined:
        return EnvironmentTier.STAGING
    if re.search(r"\b(dev|development|sandbox|sbx|test|qa)\b", combined) or "env=dev" in combined:
        return EnvironmentTier.DEVELOPMENT
    return EnvironmentTier.UNKNOWN


def _extract_software_from_asset(
    asset: Any,
    project_environments: dict[str, EnvironmentTier],
) -> list[SoftwareInventoryItem]:
    """Parse Cloud Asset Inventory ResourceSearchResult into software inventory records."""
    asset_type = str(getattr(asset, "asset_type", ""))
    name = str(getattr(asset, "name", ""))
    location = str(getattr(asset, "location", "global") or "global")
    attrs = dict(getattr(asset, "additional_attributes", {}) or {})

    # Extract project_id from asset name if present (e.g., //sqladmin.googleapis.com/projects/{id}/...)
    proj_match = re.search(r"/projects/([^/]+)", name)
    project_id = proj_match.group(1) if proj_match else str(getattr(asset, "project", ""))
    env_tier = project_environments.get(project_id, infer_environment_tier(project_id))

    items: list[SoftwareInventoryItem] = []

    if asset_type == "sqladmin.googleapis.com/Instance":
        db_ver = str(attrs.get("databaseVersion", "")).upper()
        if db_ver.startswith("POSTGRES_"):
            cycle = db_ver.replace("POSTGRES_", "").replace("_", ".")
            items.append(
                SoftwareInventoryItem(
                    project_id=project_id,
                    location=location,
                    gcp_service="Cloud SQL",
                    resource_name=name,
                    product_slug="postgresql",
                    version_cycle=cycle,
                    environment_tier=env_tier,
                )
            )
        elif db_ver.startswith("MYSQL_"):
            cycle = db_ver.replace("MYSQL_", "").replace("_", ".")
            items.append(
                SoftwareInventoryItem(
                    project_id=project_id,
                    location=location,
                    gcp_service="Cloud SQL",
                    resource_name=name,
                    product_slug="mysql",
                    version_cycle=cycle,
                    environment_tier=env_tier,
                )
            )
        elif db_ver.startswith("SQLSERVER_"):
            match = re.search(r"(2017|2019|2022)", db_ver)
            if match:
                items.append(
                    SoftwareInventoryItem(
                        project_id=project_id,
                        location=location,
                        gcp_service="Cloud SQL",
                        resource_name=name,
                        product_slug="mssqlserver",
                        version_cycle=match.group(1),
                        environment_tier=env_tier,
                    )
                )

    elif asset_type == "container.googleapis.com/Cluster":
        k8s_ver = str(attrs.get("currentMasterVersion", ""))
        ver_match = re.match(r"(\d+\.\d+)", k8s_ver)
        if ver_match:
            items.append(
                SoftwareInventoryItem(
                    project_id=project_id,
                    location=location,
                    gcp_service="GKE",
                    resource_name=name,
                    product_slug="kubernetes",
                    version_cycle=ver_match.group(1),
                    environment_tier=env_tier,
                )
            )

    elif asset_type in (
        "cloudfunctions.googleapis.com/CloudFunction",
        "cloudfunctions.googleapis.com/Function",
    ):
        runtime = str(attrs.get("runtime", "")).lower()
        py_match = re.match(r"python(\d)(\d+)", runtime)
        node_match = re.match(r"nodejs(\d+)", runtime)
        dotnet_match = re.match(r"dotnet(\d+)", runtime)
        if py_match:
            items.append(
                SoftwareInventoryItem(
                    project_id=project_id,
                    location=location,
                    gcp_service="Cloud Functions",
                    resource_name=name,
                    product_slug="python",
                    version_cycle=f"{py_match.group(1)}.{py_match.group(2)}",
                    environment_tier=env_tier,
                )
            )
        elif node_match:
            items.append(
                SoftwareInventoryItem(
                    project_id=project_id,
                    location=location,
                    gcp_service="Cloud Functions",
                    resource_name=name,
                    product_slug="nodejs",
                    version_cycle=node_match.group(1),
                    environment_tier=env_tier,
                )
            )
        elif dotnet_match:
            items.append(
                SoftwareInventoryItem(
                    project_id=project_id,
                    location=location,
                    gcp_service="Cloud Functions",
                    resource_name=name,
                    product_slug="dotnet",
                    version_cycle=f"{dotnet_match.group(1)}.0",
                    environment_tier=env_tier,
                )
            )

    elif asset_type == "redis.googleapis.com/Instance":
        redis_ver = str(attrs.get("redisVersion", "")).upper()
        ver_match = re.search(r"REDIS_(\d+)_(\d+)", redis_ver)
        if ver_match:
            items.append(
                SoftwareInventoryItem(
                    project_id=project_id,
                    location=location,
                    gcp_service="Memorystore",
                    resource_name=name,
                    product_slug="redis",
                    version_cycle=f"{ver_match.group(1)}.{ver_match.group(2)}",
                    environment_tier=env_tier,
                )
            )

    elif asset_type == "compute.googleapis.com/Instance":
        os_text = json.dumps(attrs).lower()
        for slug, pattern in (
            ("debian", r"debian-(\d+)"),
            ("ubuntu", r"ubuntu-(\d{2})(\d{2})"),
            ("rhel", r"rhel-(\d+)"),
        ):
            match = re.search(pattern, os_text)
            if match:
                cycle = (
                    f"{match.group(1)}.{match.group(2)}"
                    if slug == "ubuntu"
                    else match.group(1)
                )
                items.append(
                    SoftwareInventoryItem(
                        project_id=project_id,
                        location=location,
                        gcp_service="Compute Engine",
                        resource_name=name,
                        product_slug=slug,
                        version_cycle=cycle,
                        environment_tier=env_tier,
                    )
                )
                break

    return items


class GcpOrganizationGateway:
    """Async multi-project GCP gateway with bounded fan-out and OpenTelemetry spans."""

    def __init__(
        self,
        settings: AgentSettings | None = None,
        *,
        fixture_path: Path | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._fixture_path = fixture_path or _DEFAULT_FIXTURE_PATH
        self._fixture_cache: dict[str, Any] | None = None

    def _load_fixture(self) -> dict[str, Any]:
        if self._fixture_cache is None:
            with self._fixture_path.open("r", encoding="utf-8") as fh:
                self._fixture_cache = json.load(fh)
        return self._fixture_cache

    async def discover_projects(
        self,
        organization_id: str,
        *,
        max_projects: int = 500,
    ) -> tuple[list[GcpProjectRecord], list[str]]:
        """Recursively traverse a GCP organization & all folders to list active projects."""
        with tracer.start_as_current_span("gcp.org.discover_projects") as span:
            span.set_attribute("gcp.organization_id", organization_id)

            if self._settings.use_mock_gcp_data:
                fixture = self._load_fixture()
                projects = [
                    GcpProjectRecord.model_validate(item)
                    for item in fixture.get("projects", [])
                ][:max_projects]
                span.set_attribute("gcp.projects_discovered", len(projects))
                return projects, list(fixture.get("skipped_folders", []))

            return await asyncio.to_thread(
                self._discover_projects_live,
                organization_id,
                max_projects,
            )

    def _discover_projects_live(
        self,
        organization_id: str,
        max_projects: int,
    ) -> tuple[list[GcpProjectRecord], list[str]]:
        try:
            from google.api_core import exceptions as gcp_exceptions
            from google.cloud import resourcemanager_v3
        except ImportError as exc:
            raise GcpApiError(
                "google-cloud-resource-manager is not installed.",
                code="INTERNAL_ERROR",
            ) from exc

        folders_client = resourcemanager_v3.FoldersClient()
        projects_client = resourcemanager_v3.ProjectsClient()

        discovered: list[GcpProjectRecord] = []
        skipped_folders: list[str] = []

        def _walk(parent_resource: str, path_names: list[str]) -> None:
            if len(discovered) >= max_projects:
                return

            try:
                for project in projects_client.list_projects(parent=parent_resource):
                    if len(discovered) >= max_projects:
                        break
                    if project.state != resourcemanager_v3.Project.State.ACTIVE:
                        continue
                    labels = dict(project.labels)
                    project_number = project.name.split("/")[-1]
                    discovered.append(
                        GcpProjectRecord(
                            project_id=project.project_id,
                            project_number=project_number,
                            display_name=project.display_name,
                            parent=parent_resource,
                            folder_path=list(path_names),
                            labels=labels,
                            environment_tier=infer_environment_tier(
                                project.project_id, labels, path_names
                            ),
                            state="ACTIVE",
                        )
                    )
            except gcp_exceptions.PermissionDenied:
                skipped_folders.append(parent_resource)
                return

            try:
                for folder in folders_client.list_folders(parent=parent_resource):
                    if len(discovered) >= max_projects:
                        break
                    _walk(folder.name, [*path_names, folder.display_name])
            except gcp_exceptions.PermissionDenied:
                skipped_folders.append(parent_resource)

        try:
            _walk(f"organizations/{organization_id}", [])
        except gcp_exceptions.PermissionDenied as exc:
            raise GcpApiError(
                f"Permission denied listing hierarchy for organizations/{organization_id}.",
                code="PERMISSION_DENIED",
                required_role="roles/resourcemanager.organizationViewer + roles/resourcemanager.folderViewer + roles/browser",
            ) from exc
        except gcp_exceptions.ServiceUnavailable as exc:
            raise GcpApiError(
                "Cloud Resource Manager API is temporarily unavailable.",
                code="UPSTREAM_TIMEOUT",
                retryable=True,
            ) from exc

        return discovered, skipped_folders

    async def fetch_project_maintenances(
        self,
        project_ids: list[str],
        *,
        project_environments: dict[str, EnvironmentTier] | None = None,
    ) -> tuple[list[RawMaintenanceEvent], dict[str, str]]:
        """Loop over all projects concurrently to collect Unified Maintenance & project PSH events."""
        with tracer.start_as_current_span("gcp.maintenance.fetch_all_projects") as span:
            span.set_attribute("gcp.project_count", len(project_ids))

            if self._settings.use_mock_gcp_data:
                fixture = self._load_fixture()
                allowed = set(project_ids)
                events = [
                    RawMaintenanceEvent.model_validate(item)
                    for item in fixture.get("maintenance_events", [])
                    if item.get("project_id") in allowed
                ]
                errors = {
                    k: v
                    for k, v in fixture.get("maintenance_project_errors", {}).items()
                    if k in allowed
                }
                span.set_attribute("gcp.events_found", len(events))
                return events, errors

            env_map = project_environments or {}
            semaphore = asyncio.Semaphore(self._settings.max_concurrent_projects)
            all_events: list[RawMaintenanceEvent] = []
            project_errors: dict[str, str] = {}

            async def _scan_one(pid: str) -> None:
                async with semaphore:
                    try:
                        proj_events = await asyncio.to_thread(
                            self._fetch_single_project_maintenance_live,
                            pid,
                            env_map.get(pid, infer_environment_tier(pid)),
                        )
                        all_events.extend(proj_events)
                    except GcpApiError as err:
                        project_errors[pid] = f"[{err.code}] {err}"
                    except Exception as exc:
                        project_errors[pid] = f"[{type(exc).__name__}] {exc}"

            await asyncio.gather(*(_scan_one(pid) for pid in project_ids))
            span.set_attribute("gcp.events_found", len(all_events))
            span.set_attribute("gcp.project_errors", len(project_errors))
            return all_events, project_errors

    def _fetch_single_project_maintenance_live(
        self,
        project_id: str,
        environment_tier: EnvironmentTier,
    ) -> list[RawMaintenanceEvent]:
        from google.api_core import exceptions as gcp_exceptions
        from google.cloud.maintenance_api_v1 import (
            ListResourceMaintenancesRequest,
            MaintenanceClient,
        )

        client = MaintenanceClient()
        parent = f"projects/{project_id}/locations/-"
        events: list[RawMaintenanceEvent] = []

        try:
            pager = client.list_resource_maintenances(
                request=ListResourceMaintenancesRequest(parent=parent)
            )
            for item in pager:
                resource = getattr(item, "resource", None)
                maintenance = getattr(item, "maintenance", None)
                resource_name = str(getattr(resource, "resource_name", "") or item.name)
                resource_type = str(getattr(resource, "type", ""))
                location = str(getattr(resource, "location", "global") or "global")
                service_name = _friendly_service_name(resource_type or resource_name)

                category_name = str(
                    getattr(
                        getattr(maintenance, "maintenance_category", None),
                        "name",
                        "MAINTENANCE_CATEGORY_UNSPECIFIED",
                    )
                )
                if category_name not in (
                    "INFRASTRUCTURE",
                    "SERVICE_UPDATE",
                    "PLANNED_MAINTENANCE",
                    "MAINTENANCE_CATEGORY_UNSPECIFIED",
                ):
                    category_name = "MAINTENANCE_CATEGORY_UNSPECIFIED"

                controls: list[MaintenanceControlType] = []
                for ctrl in getattr(item, "controls", []):
                    ctrl_name = str(getattr(getattr(ctrl, "control", None), "name", ""))
                    if ctrl_name in MaintenanceControlType._value2member_map_:
                        controls.append(MaintenanceControlType(ctrl_name))

                start_ts = getattr(item, "maintenance_scheduled_start_time", None)
                end_ts = getattr(item, "maintenance_scheduled_end_time", None)
                start_iso = start_ts.isoformat() if start_ts else ""
                end_iso = end_ts.isoformat() if end_ts else ""
                if not start_iso:
                    continue

                is_stateful = any(
                    tok in service_name.lower()
                    for tok in ("sql", "alloydb", "spanner", "memorystore", "redis", "filestore")
                )
                disruption_type = _infer_disruption_type(service_name, category_name)

                events.append(
                    RawMaintenanceEvent(
                        event_id=item.name.split("/")[-1],
                        source_api="unified_maintenance_api",
                        project_id=project_id,
                        location=location,
                        service_name=service_name,
                        resource_name=resource_name,
                        resource_type=resource_type,
                        title=str(getattr(maintenance, "title", "") or f"{service_name} Scheduled Maintenance"),
                        description=str(getattr(maintenance, "description", "")),
                        maintenance_category=category_name,  # type: ignore[arg-type]
                        state=str(getattr(getattr(item, "state", None), "name", "SCHEDULED")),
                        scheduled_start_time=start_iso,
                        scheduled_end_time=end_iso,
                        user_controllable=bool(getattr(item, "user_controllable", False)),
                        available_controls=controls,
                        is_stateful=is_stateful,
                        has_high_availability=False,
                        expected_disruption_type=disruption_type,  # type: ignore[arg-type]
                        environment_tier=environment_tier,
                        labels=dict(getattr(item, "labels", {}) or {}),
                    )
                )
        except gcp_exceptions.PermissionDenied as exc:
            raise GcpApiError(
                f"Access denied or maintenance.googleapis.com disabled in project '{project_id}'.",
                code="API_NOT_ENABLED" if "disabled" in str(exc).lower() else "PERMISSION_DENIED",
                missing_api="maintenance.googleapis.com",
                required_role="roles/maintenance.viewer",
            ) from exc

        return events

    async def fetch_organization_service_health_events(
        self,
        organization_id: str,
        *,
        include_incidents: bool = True,
    ) -> list[RawMaintenanceEvent]:
        """Fetch organization-level Personalized Service Health planned maintenance & incidents."""
        with tracer.start_as_current_span("gcp.servicehealth.list_org_events") as span:
            span.set_attribute("gcp.organization_id", organization_id)

            if self._settings.use_mock_gcp_data:
                fixture = self._load_fixture()
                events = [
                    RawMaintenanceEvent.model_validate(item)
                    for item in fixture.get("service_health_events", [])
                ]
                return events

            return await asyncio.to_thread(
                self._fetch_org_service_health_live,
                organization_id,
                include_incidents,
            )

    def _fetch_org_service_health_live(
        self,
        organization_id: str,
        include_incidents: bool,
    ) -> list[RawMaintenanceEvent]:
        from google.api_core import exceptions as gcp_exceptions
        from google.cloud import servicehealth_v1

        client = servicehealth_v1.ServiceHealthClient()
        parent = f"organizations/{organization_id}/locations/global"
        events: list[RawMaintenanceEvent] = []

        try:
            request = servicehealth_v1.ListOrganizationEventsRequest(parent=parent)
            for item in client.list_organization_events(request=request):
                category = str(getattr(getattr(item, "category", None), "name", ""))
                if not include_incidents and category == "INCIDENT":
                    continue
                start_ts = getattr(item, "start_time", None)
                end_ts = getattr(item, "end_time", None)
                start_iso = start_ts.isoformat() if start_ts else ""
                if not start_iso:
                    continue

                impacts = getattr(item, "event_impacts", [])
                service_name = "Google Cloud Service"
                location = "global"
                if impacts:
                    first = impacts[0]
                    service_name = str(
                        getattr(getattr(first, "product", None), "product_name", service_name)
                    )
                    location = str(
                        getattr(getattr(first, "location", None), "location_name", location)
                    )

                events.append(
                    RawMaintenanceEvent(
                        event_id=item.name.split("/")[-1],
                        source_api="personalized_service_health",
                        project_id="organization-wide",
                        location=location,
                        service_name=service_name,
                        resource_name=item.name,
                        title=str(getattr(item, "title", "Personalized Service Health Event")),
                        description=str(getattr(item, "description", "")),
                        maintenance_category="PLANNED_MAINTENANCE",
                        state=str(getattr(getattr(item, "state", None), "name", "ACTIVE")),
                        scheduled_start_time=start_iso,
                        scheduled_end_time=end_ts.isoformat() if end_ts else "",
                        user_controllable=False,
                        is_stateful=False,
                        has_high_availability=False,
                        expected_disruption_type="UNKNOWN",
                        environment_tier=EnvironmentTier.SHARED_INFRASTRUCTURE,
                    )
                )
        except gcp_exceptions.PermissionDenied as exc:
            raise GcpApiError(
                f"Unable to read Personalized Service Health for organizations/{organization_id}.",
                code="PERMISSION_DENIED",
                missing_api="servicehealth.googleapis.com",
                required_role="roles/servicehealth.viewer",
            ) from exc

        return events

    async def fetch_gcp_platform_deprecations(
        self,
        project_ids: list[str],
        *,
        regions: list[str],
        project_environments: dict[str, EnvironmentTier] | None = None,
        reference_date_iso: str = "",
    ) -> tuple[list[DeprecationFinding], dict[str, str]]:
        """Loop over all projects to query `google.cloud.deprecation.GeneralRecommender`."""
        with tracer.start_as_current_span("gcp.recommender.fetch_deprecations") as span:
            span.set_attribute("gcp.project_count", len(project_ids))

            if self._settings.use_mock_gcp_data:
                fixture = self._load_fixture()
                allowed = set(project_ids)
                findings = [
                    DeprecationFinding.model_validate(item)
                    for item in fixture.get("gcp_deprecations", [])
                    if item.get("project_id") in allowed
                ]
                return findings, {}

            env_map = project_environments or {}
            semaphore = asyncio.Semaphore(self._settings.max_concurrent_projects)
            findings: list[DeprecationFinding] = []
            project_errors: dict[str, str] = {}

            async def _scan_project(pid: str) -> None:
                async with semaphore:
                    try:
                        proj_findings = await asyncio.to_thread(
                            self._fetch_single_project_deprecations_live,
                            pid,
                            regions,
                            env_map.get(pid, infer_environment_tier(pid)),
                            reference_date_iso,
                        )
                        findings.extend(proj_findings)
                    except GcpApiError as err:
                        project_errors[pid] = f"[{err.code}] {err}"
                    except Exception as exc:
                        project_errors[pid] = f"[{type(exc).__name__}] {exc}"

            await asyncio.gather(*(_scan_project(pid) for pid in project_ids))
            findings.sort(key=lambda f: (not f.flagged_for_action, f.days_until_eol, f.project_id))
            return findings, project_errors

    def _fetch_single_project_deprecations_live(
        self,
        project_id: str,
        regions: list[str],
        environment_tier: EnvironmentTier,
        reference_date_iso: str,
    ) -> list[DeprecationFinding]:
        from datetime import date

        from google.api_core import exceptions as gcp_exceptions
        from google.cloud import recommender_v1

        client = recommender_v1.RecommenderClient()
        recommender_id = "google.cloud.deprecation.GeneralRecommender"
        ref_date = date.fromisoformat(reference_date_iso[:10]) if reference_date_iso else None
        results: list[DeprecationFinding] = []

        for location in regions:
            parent = client.recommender_path(
                project=project_id,
                location=location,
                recommender=recommender_id,
            )
            try:
                for rec in client.list_recommendations(parent=parent):
                    description = str(getattr(rec, "description", ""))
                    subtype = str(getattr(rec, "recommender_subtype", "DEPRECATION"))
                    category = classify_gcp_deprecation_category(f"{subtype} {description}")

                    # Extract sunset date if surfaced in recommendation overview metadata.
                    overview = dict(getattr(getattr(rec, "content", None), "overview", {}) or {})
                    eol_date = str(overview.get("deprecationDate") or overview.get("sunsetDate") or "2026-12-31")[:10]
                    days_left, status, flagged = compute_lifecycle_status(
                        eol_date,
                        reference_date=ref_date,
                    )
                    severity = (
                        ImpactTier.CRITICAL
                        if status.value in ("PAST_EOL", "CRITICAL_WINDOW")
                        and environment_tier == EnvironmentTier.PRODUCTION
                        else ImpactTier.HIGH
                        if flagged
                        else ImpactTier.LOW
                    )
                    results.append(
                        DeprecationFinding(
                            finding_id=rec.name.split("/")[-1],
                            project_id=project_id,
                            location=location,
                            gcp_service=str(overview.get("service", "Google Cloud")),
                            resource_name=str(overview.get("resource", rec.name)),
                            source_type=DeprecationSourceType.GCP_PLATFORM,
                            provider_name="Google Cloud",
                            category=category,
                            product_or_api=str(overview.get("deprecatedFeature", subtype)),
                            current_version=str(overview.get("currentVersion", "")),
                            recommended_target_version=str(overview.get("recommendedVersion", "Supported GA alternative")),
                            eol_or_sunset_date=eol_date,
                            days_until_eol=days_left,
                            lifecycle_status=status,
                            severity=severity,
                            flagged_for_action=flagged,
                            summary=description or f"GCP deprecation recommendation ({subtype}).",
                            migration_recommendations=[
                                f"Review Recommender finding `{rec.name.split('/')[-1]}` and migrate away from deprecated GCP feature before {eol_date}.",
                                "Test migration in staging and verify IAM/API bindings after cutover.",
                            ],
                            documentation_url=str(overview.get("documentationUrl", "https://cloud.google.com/terms/deprecation")),
                            environment_tier=environment_tier,
                        )
                    )
            except gcp_exceptions.PermissionDenied as exc:
                raise GcpApiError(
                    f"Recommender API access denied in project '{project_id}'.",
                    code="PERMISSION_DENIED",
                    missing_api="recommender.googleapis.com",
                    required_role="roles/recommender.viewer",
                ) from exc
            except gcp_exceptions.NotFound:
                continue

        return results

    async def inventory_software_stacks(
        self,
        organization_id: str,
        *,
        project_ids: list[str] | None = None,
        project_environments: dict[str, EnvironmentTier] | None = None,
    ) -> list[SoftwareInventoryItem]:
        """Inventory deployed databases, GKE clusters, runtimes, and VMs across the organization."""
        with tracer.start_as_current_span("gcp.asset.inventory_software_stacks") as span:
            span.set_attribute("gcp.organization_id", organization_id)

            if self._settings.use_mock_gcp_data:
                fixture = self._load_fixture()
                allowed = set(project_ids) if project_ids else None
                items = [
                    SoftwareInventoryItem.model_validate(item)
                    for item in fixture.get("software_inventory", [])
                    if allowed is None or item.get("project_id") in allowed
                ]
                span.set_attribute("gcp.software_items_found", len(items))
                return items

            return await asyncio.to_thread(
                self._inventory_software_live,
                organization_id,
                set(project_ids) if project_ids else None,
                project_environments or {},
            )

    def _inventory_software_live(
        self,
        organization_id: str,
        allowed_projects: set[str] | None,
        project_environments: dict[str, EnvironmentTier],
    ) -> list[SoftwareInventoryItem]:
        from google.api_core import exceptions as gcp_exceptions
        from google.cloud.asset_v1 import AssetServiceClient, SearchAllResourcesRequest

        client = AssetServiceClient()
        request = SearchAllResourcesRequest(
            scope=f"organizations/{organization_id}",
            asset_types=[
                "sqladmin.googleapis.com/Instance",
                "container.googleapis.com/Cluster",
                "cloudfunctions.googleapis.com/CloudFunction",
                "cloudfunctions.googleapis.com/Function",
                "redis.googleapis.com/Instance",
                "compute.googleapis.com/Instance",
            ],
        )
        items: list[SoftwareInventoryItem] = []
        try:
            for asset in client.search_all_resources(request=request):
                extracted = _extract_software_from_asset(asset, project_environments)
                for record in extracted:
                    if allowed_projects is None or record.project_id in allowed_projects:
                        items.append(record)
        except gcp_exceptions.PermissionDenied as exc:
            raise GcpApiError(
                f"Cloud Asset Inventory search denied on organizations/{organization_id}.",
                code="PERMISSION_DENIED",
                missing_api="cloudasset.googleapis.com",
                required_role="roles/cloudasset.viewer",
            ) from exc

        return items


def _friendly_service_name(raw_type: str) -> str:
    lower = raw_type.lower()
    if "sqladmin" in lower or "cloudsql" in lower:
        return "Cloud SQL"
    if "alloydb" in lower:
        return "AlloyDB"
    if "container" in lower or "gke" in lower:
        return "GKE"
    if "redis" in lower or "memorystore" in lower:
        return "Memorystore"
    if "interconnect" in lower:
        return "Cloud Interconnect"
    if "compute" in lower:
        return "Compute Engine"
    if "looker" in lower:
        return "Looker"
    return raw_type or "Google Cloud Service"


def _infer_disruption_type(service_name: str, category_name: str) -> str:
    svc = service_name.lower()
    if "sql" in svc or "alloydb" in svc or "memorystore" in svc:
        return "FAILOVER_CONNECTION_RESET"
    if "gke" in svc:
        return "ROLLING_NODE_RESTART"
    if "interconnect" in svc:
        return "HARD_DOWNTIME"
    if "compute" in svc and category_name == "INFRASTRUCTURE":
        return "LIVE_MIGRATION_NO_DOWNTIME"
    return "UNKNOWN"
