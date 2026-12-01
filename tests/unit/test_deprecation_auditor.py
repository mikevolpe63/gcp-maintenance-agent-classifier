"""Unit tests for dual GCP platform and software-provider deprecation auditing."""

from __future__ import annotations

import pytest

from gcp_maintenance_agent.schemas.deprecation import (
    DeprecationCategory,
    DeprecationLifecycleStatus,
    DeprecationSourceType,
    SoftwareInventoryItem,
)
from gcp_maintenance_agent.schemas.maintenance import EnvironmentTier, ImpactTier
from gcp_maintenance_agent.services.deprecation_catalog import (
    DeprecationCatalogService,
    classify_gcp_deprecation_category,
)
from gcp_maintenance_agent.tools.deprecation_tools import (
    audit_gcp_platform_deprecations,
    audit_software_provider_deprecations,
)


@pytest.mark.asyncio
async def test_software_provider_catalog_distinguishes_managed_vs_self_managed() -> None:
    """Managed GCP runtimes (Cloud SQL/GKE) vs self-managed VM OS must have distinct source types."""
    catalog = DeprecationCatalogService()
    items = [
        SoftwareInventoryItem(
            project_id="payments-prod-01",
            location="us-central1",
            gcp_service="Cloud SQL",
            resource_name="//sqladmin.googleapis.com/projects/payments-prod-01/instances/pg13",
            product_slug="postgresql",
            version_cycle="13",
            environment_tier=EnvironmentTier.PRODUCTION,
        ),
        SoftwareInventoryItem(
            project_id="sandbox-dev-01",
            location="us-central1-a",
            gcp_service="Compute Engine",
            resource_name="//compute.googleapis.com/projects/sandbox-dev-01/zones/us-central1-a/instances/vm1",
            product_slug="ubuntu",
            version_cycle="20.04",
            environment_tier=EnvironmentTier.DEVELOPMENT,
        ),
    ]

    findings, unmapped = await catalog.evaluate_software_inventory(
        items,
        reference_date_iso="2026-12-01",
    )

    assert unmapped == []
    assert len(findings) == 2

    pg = next(f for f in findings if "PostgreSQL" in f.product_or_api)
    assert pg.source_type == DeprecationSourceType.SHARED_MANAGED_RUNTIME
    assert pg.provider_name == "PostgreSQL Global Development Group"
    assert pg.category == DeprecationCategory.DATABASE_ENGINE_EOL
    assert pg.lifecycle_status == DeprecationLifecycleStatus.PAST_EOL
    assert pg.severity == ImpactTier.CRITICAL
    assert pg.flagged_for_action is True

    ubuntu = next(f for f in findings if "Ubuntu" in f.product_or_api)
    assert ubuntu.source_type == DeprecationSourceType.SOFTWARE_PROVIDER
    assert ubuntu.provider_name == "Canonical Ltd."
    assert ubuntu.category == DeprecationCategory.OS_IMAGE_EOL
    assert ubuntu.flagged_for_action is True


@pytest.mark.asyncio
async def test_dual_deprecation_tools_separate_gcp_and_software_providers() -> None:
    """GCP platform deprecations and software-provider deprecations must be audited separately."""
    gcp_res = await audit_gcp_platform_deprecations(
        project_ids=["analytics-prod-02", "shared-net-core-01"],
        reference_date_iso="2026-12-01",
    )
    sw_res = await audit_software_provider_deprecations(
        organization_id="123456789012",
        reference_date_iso="2026-12-01",
    )

    assert gcp_res["status"] == "success"
    assert gcp_res["flagged_findings_count"] >= 2
    assert all(f["source_type"] == "GCP_PLATFORM" for f in gcp_res["findings"])
    assert all(f["provider_name"] == "Google Cloud" for f in gcp_res["findings"])

    assert sw_res["status"] == "success"
    assert sw_res["flagged_findings_count"] >= 4
    providers = set(sw_res["counts_by_provider"].keys())
    assert "PostgreSQL Global Development Group" in providers
    assert "Cloud Native Computing Foundation (Kubernetes)" in providers
    assert "Python Software Foundation" in providers
    assert "Canonical Ltd." in providers


def test_gcp_deprecation_category_classifier() -> None:
    """Verify keyword mapping for GCP platform deprecation categories."""
    assert classify_gcp_deprecation_category("Compute Engine v1beta API sunset") == DeprecationCategory.API_SUNSET
    assert classify_gcp_deprecation_category("N1 machine type hardware deprecation") == DeprecationCategory.MACHINE_OR_HARDWARE_EOL
    assert classify_gcp_deprecation_category("Cloud Functions Gen 1 retirement") == DeprecationCategory.RUNTIME_LANGUAGE_EOL
