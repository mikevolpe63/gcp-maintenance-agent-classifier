"""Dual deprecation auditing for GCP platform deprecations and software-provider EOL cycles.

Separates and categorizes:
1. GCP_PLATFORM deprecations (Recommender API `google.cloud.deprecation.GeneralRecommender`
   and GCP-native services, APIs, machine types, and images).
2. SOFTWARE_PROVIDER & SHARED_MANAGED_RUNTIME deprecations (upstream DB engines,
   Kubernetes minor versions, OS distributions, language runtimes, and orchestration
   frameworks verified against public `endoflife.date` API + embedded curated public catalog).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

import httpx

from gcp_maintenance_agent.config.settings import AgentSettings, get_settings
from gcp_maintenance_agent.observability.logging import get_logger
from gcp_maintenance_agent.schemas.deprecation import (
    DeprecationCategory,
    DeprecationFinding,
    DeprecationLifecycleStatus,
    DeprecationSourceType,
    SoftwareInventoryItem,
)
from gcp_maintenance_agent.schemas.maintenance import EnvironmentTier, ImpactTier

logger = get_logger(__name__)

_MANAGED_RUNTIME_GCP_SERVICES = frozenset(
    {
        "Cloud SQL",
        "AlloyDB",
        "GKE",
        "Memorystore",
        "Cloud Functions",
        "Cloud Run",
        "Cloud Composer",
        "Dataproc",
        "App Engine",
    }
)


@dataclass(frozen=True)
class SoftwareCycleRecord:
    """Public upstream vendor lifecycle metadata for a specific software version cycle."""

    product_slug: str
    display_name: str
    provider_name: str
    category: DeprecationCategory
    cycle: str
    eol_date: str  # YYYY-MM-DD
    recommended_target: str
    documentation_url: str
    gcp_extended_support_note: str = ""


# Curated public upstream vendor EOL catalog (used as fast baseline + offline fallback).
# Sources: official upstream vendor lifecycle schedules & https://endoflife.date
CURATED_SOFTWARE_EOL_CATALOG: dict[tuple[str, str], SoftwareCycleRecord] = {
    # Databases
    ("postgresql", "12"): SoftwareCycleRecord(
        product_slug="postgresql",
        display_name="PostgreSQL",
        provider_name="PostgreSQL Global Development Group",
        category=DeprecationCategory.DATABASE_ENGINE_EOL,
        cycle="12",
        eol_date="2024-11-14",
        recommended_target="PostgreSQL 16 or 17",
        documentation_url="https://www.postgresql.org/support/versioning/",
        gcp_extended_support_note="Cloud SQL Extended Support incurs additional charges after standard support ends.",
    ),
    ("postgresql", "13"): SoftwareCycleRecord(
        product_slug="postgresql",
        display_name="PostgreSQL",
        provider_name="PostgreSQL Global Development Group",
        category=DeprecationCategory.DATABASE_ENGINE_EOL,
        cycle="13",
        eol_date="2025-11-13",
        recommended_target="PostgreSQL 16 or 17",
        documentation_url="https://www.postgresql.org/support/versioning/",
        gcp_extended_support_note="Evaluate Cloud SQL major-version in-place upgrade or DMS cutover to avoid Extended Support fees.",
    ),
    ("postgresql", "14"): SoftwareCycleRecord(
        product_slug="postgresql",
        display_name="PostgreSQL",
        provider_name="PostgreSQL Global Development Group",
        category=DeprecationCategory.DATABASE_ENGINE_EOL,
        cycle="14",
        eol_date="2026-11-12",
        recommended_target="PostgreSQL 16 or 17",
        documentation_url="https://www.postgresql.org/support/versioning/",
        gcp_extended_support_note="Plan Cloud SQL major version upgrade before November 2026 upstream EOL.",
    ),
    ("postgresql", "15"): SoftwareCycleRecord(
        product_slug="postgresql",
        display_name="PostgreSQL",
        provider_name="PostgreSQL Global Development Group",
        category=DeprecationCategory.DATABASE_ENGINE_EOL,
        cycle="15",
        eol_date="2027-11-11",
        recommended_target="PostgreSQL 16 or 17",
        documentation_url="https://www.postgresql.org/support/versioning/",
    ),
    ("postgresql", "16"): SoftwareCycleRecord(
        product_slug="postgresql",
        display_name="PostgreSQL",
        provider_name="PostgreSQL Global Development Group",
        category=DeprecationCategory.DATABASE_ENGINE_EOL,
        cycle="16",
        eol_date="2028-11-09",
        recommended_target="PostgreSQL 16 or 17",
        documentation_url="https://www.postgresql.org/support/versioning/",
    ),
    ("mysql", "5.7"): SoftwareCycleRecord(
        product_slug="mysql",
        display_name="MySQL",
        provider_name="Oracle Corporation (MySQL)",
        category=DeprecationCategory.DATABASE_ENGINE_EOL,
        cycle="5.7",
        eol_date="2023-10-31",
        recommended_target="MySQL 8.0 or 8.4 LTS",
        documentation_url="https://www.mysql.com/support/eol-notice.html",
        gcp_extended_support_note="MySQL 5.7 is past upstream EOL and subject to Cloud SQL Extended Support surcharges.",
    ),
    ("mysql", "8.0"): SoftwareCycleRecord(
        product_slug="mysql",
        display_name="MySQL",
        provider_name="Oracle Corporation (MySQL)",
        category=DeprecationCategory.DATABASE_ENGINE_EOL,
        cycle="8.0",
        eol_date="2026-04-30",
        recommended_target="MySQL 8.4 LTS",
        documentation_url="https://www.mysql.com/support/eol-notice.html",
        gcp_extended_support_note="Upgrade Cloud SQL MySQL 8.0 instances to MySQL 8.4 LTS prior to Extended Support billing.",
    ),
    ("mysql", "8.4"): SoftwareCycleRecord(
        product_slug="mysql",
        display_name="MySQL",
        provider_name="Oracle Corporation (MySQL)",
        category=DeprecationCategory.DATABASE_ENGINE_EOL,
        cycle="8.4",
        eol_date="2032-04-30",
        recommended_target="MySQL 8.4 LTS",
        documentation_url="https://www.mysql.com/support/eol-notice.html",
    ),
    ("mssqlserver", "2017"): SoftwareCycleRecord(
        product_slug="mssqlserver",
        display_name="Microsoft SQL Server",
        provider_name="Microsoft Corporation",
        category=DeprecationCategory.DATABASE_ENGINE_EOL,
        cycle="2017",
        eol_date="2027-10-12",
        recommended_target="SQL Server 2022",
        documentation_url="https://learn.microsoft.com/en-us/lifecycle/products/sql-server-2017",
    ),
    ("redis", "6.0"): SoftwareCycleRecord(
        product_slug="redis",
        display_name="Redis",
        provider_name="Redis Ltd. / Linux Foundation",
        category=DeprecationCategory.DATABASE_ENGINE_EOL,
        cycle="6.0",
        eol_date="2024-06-30",
        recommended_target="Redis 7.2 or Memorystore for Valkey",
        documentation_url="https://cloud.google.com/memorystore/docs/redis/supported-versions",
    ),
    ("redis", "6.2"): SoftwareCycleRecord(
        product_slug="redis",
        display_name="Redis",
        provider_name="Redis Ltd. / Linux Foundation",
        category=DeprecationCategory.DATABASE_ENGINE_EOL,
        cycle="6.2",
        eol_date="2025-12-31",
        recommended_target="Redis 7.2 or Memorystore for Valkey",
        documentation_url="https://cloud.google.com/memorystore/docs/redis/supported-versions",
    ),
    ("redis", "7.0"): SoftwareCycleRecord(
        product_slug="redis",
        display_name="Redis",
        provider_name="Redis Ltd. / Linux Foundation",
        category=DeprecationCategory.DATABASE_ENGINE_EOL,
        cycle="7.0",
        eol_date="2026-08-31",
        recommended_target="Redis 7.2 or Memorystore for Valkey",
        documentation_url="https://cloud.google.com/memorystore/docs/redis/supported-versions",
    ),
    # Kubernetes
    ("kubernetes", "1.28"): SoftwareCycleRecord(
        product_slug="kubernetes",
        display_name="Kubernetes",
        provider_name="Cloud Native Computing Foundation (Kubernetes)",
        category=DeprecationCategory.KUBERNETES_VERSION_EOL,
        cycle="1.28",
        eol_date="2024-10-28",
        recommended_target="Kubernetes 1.32+ (GKE Regular Channel)",
        documentation_url="https://kubernetes.io/releases/",
        gcp_extended_support_note="GKE Extended Channel or auto-upgrade policies apply once standard support expires.",
    ),
    ("kubernetes", "1.29"): SoftwareCycleRecord(
        product_slug="kubernetes",
        display_name="Kubernetes",
        provider_name="Cloud Native Computing Foundation (Kubernetes)",
        category=DeprecationCategory.KUBERNETES_VERSION_EOL,
        cycle="1.29",
        eol_date="2025-02-28",
        recommended_target="Kubernetes 1.32+ (GKE Regular Channel)",
        documentation_url="https://kubernetes.io/releases/",
        gcp_extended_support_note="Check GKE release schedule; versions past standard support trigger forced upgrades or Extended Channel fees.",
    ),
    ("kubernetes", "1.30"): SoftwareCycleRecord(
        product_slug="kubernetes",
        display_name="Kubernetes",
        provider_name="Cloud Native Computing Foundation (Kubernetes)",
        category=DeprecationCategory.KUBERNETES_VERSION_EOL,
        cycle="1.30",
        eol_date="2025-06-28",
        recommended_target="Kubernetes 1.32+ (GKE Regular Channel)",
        documentation_url="https://kubernetes.io/releases/",
    ),
    ("kubernetes", "1.31"): SoftwareCycleRecord(
        product_slug="kubernetes",
        display_name="Kubernetes",
        provider_name="Cloud Native Computing Foundation (Kubernetes)",
        category=DeprecationCategory.KUBERNETES_VERSION_EOL,
        cycle="1.31",
        eol_date="2025-10-28",
        recommended_target="Kubernetes 1.33+ (GKE Regular Channel)",
        documentation_url="https://kubernetes.io/releases/",
    ),
    ("kubernetes", "1.32"): SoftwareCycleRecord(
        product_slug="kubernetes",
        display_name="Kubernetes",
        provider_name="Cloud Native Computing Foundation (Kubernetes)",
        category=DeprecationCategory.KUBERNETES_VERSION_EOL,
        cycle="1.32",
        eol_date="2026-02-28",
        recommended_target="Kubernetes 1.33+ (GKE Regular Channel)",
        documentation_url="https://kubernetes.io/releases/",
    ),
    ("kubernetes", "1.33"): SoftwareCycleRecord(
        product_slug="kubernetes",
        display_name="Kubernetes",
        provider_name="Cloud Native Computing Foundation (Kubernetes)",
        category=DeprecationCategory.KUBERNETES_VERSION_EOL,
        cycle="1.33",
        eol_date="2026-06-28",
        recommended_target="Kubernetes 1.34+ (GKE Regular Channel)",
        documentation_url="https://kubernetes.io/releases/",
    ),
    # Language Runtimes
    ("python", "3.8"): SoftwareCycleRecord(
        product_slug="python",
        display_name="Python",
        provider_name="Python Software Foundation",
        category=DeprecationCategory.RUNTIME_LANGUAGE_EOL,
        cycle="3.8",
        eol_date="2024-10-07",
        recommended_target="Python 3.12 or 3.13",
        documentation_url="https://devguide.python.org/versions/",
    ),
    ("python", "3.9"): SoftwareCycleRecord(
        product_slug="python",
        display_name="Python",
        provider_name="Python Software Foundation",
        category=DeprecationCategory.RUNTIME_LANGUAGE_EOL,
        cycle="3.9",
        eol_date="2025-10-31",
        recommended_target="Python 3.12 or 3.13",
        documentation_url="https://devguide.python.org/versions/",
    ),
    ("python", "3.10"): SoftwareCycleRecord(
        product_slug="python",
        display_name="Python",
        provider_name="Python Software Foundation",
        category=DeprecationCategory.RUNTIME_LANGUAGE_EOL,
        cycle="3.10",
        eol_date="2026-10-31",
        recommended_target="Python 3.12 or 3.13",
        documentation_url="https://devguide.python.org/versions/",
    ),
    ("python", "3.11"): SoftwareCycleRecord(
        product_slug="python",
        display_name="Python",
        provider_name="Python Software Foundation",
        category=DeprecationCategory.RUNTIME_LANGUAGE_EOL,
        cycle="3.11",
        eol_date="2027-10-31",
        recommended_target="Python 3.12 or 3.13",
        documentation_url="https://devguide.python.org/versions/",
    ),
    ("nodejs", "18"): SoftwareCycleRecord(
        product_slug="nodejs",
        display_name="Node.js",
        provider_name="OpenJS Foundation (Node.js)",
        category=DeprecationCategory.RUNTIME_LANGUAGE_EOL,
        cycle="18",
        eol_date="2025-04-30",
        recommended_target="Node.js 22 LTS or 24 LTS",
        documentation_url="https://nodejs.org/en/about/previous-releases",
    ),
    ("nodejs", "20"): SoftwareCycleRecord(
        product_slug="nodejs",
        display_name="Node.js",
        provider_name="OpenJS Foundation (Node.js)",
        category=DeprecationCategory.RUNTIME_LANGUAGE_EOL,
        cycle="20",
        eol_date="2026-04-30",
        recommended_target="Node.js 22 LTS or 24 LTS",
        documentation_url="https://nodejs.org/en/about/previous-releases",
    ),
    ("nodejs", "22"): SoftwareCycleRecord(
        product_slug="nodejs",
        display_name="Node.js",
        provider_name="OpenJS Foundation (Node.js)",
        category=DeprecationCategory.RUNTIME_LANGUAGE_EOL,
        cycle="22",
        eol_date="2027-04-30",
        recommended_target="Node.js 22 LTS or 24 LTS",
        documentation_url="https://nodejs.org/en/about/previous-releases",
    ),
    ("dotnet", "6.0"): SoftwareCycleRecord(
        product_slug="dotnet",
        display_name=".NET",
        provider_name="Microsoft Corporation",
        category=DeprecationCategory.RUNTIME_LANGUAGE_EOL,
        cycle="6.0",
        eol_date="2024-11-12",
        recommended_target=".NET 8.0 LTS or 10.0 LTS",
        documentation_url="https://dotnet.microsoft.com/en-us/platform/support/policy/dotnet-core",
    ),
    ("dotnet", "8.0"): SoftwareCycleRecord(
        product_slug="dotnet",
        display_name=".NET",
        provider_name="Microsoft Corporation",
        category=DeprecationCategory.RUNTIME_LANGUAGE_EOL,
        cycle="8.0",
        eol_date="2026-11-10",
        recommended_target=".NET 10.0 LTS",
        documentation_url="https://dotnet.microsoft.com/en-us/platform/support/policy/dotnet-core",
    ),
    # Operating Systems
    ("debian", "10"): SoftwareCycleRecord(
        product_slug="debian",
        display_name="Debian",
        provider_name="Debian Project",
        category=DeprecationCategory.OS_IMAGE_EOL,
        cycle="10",
        eol_date="2024-06-30",
        recommended_target="Debian 12 (Bookworm) or Debian 13",
        documentation_url="https://wiki.debian.org/LTS",
    ),
    ("debian", "11"): SoftwareCycleRecord(
        product_slug="debian",
        display_name="Debian",
        provider_name="Debian Project",
        category=DeprecationCategory.OS_IMAGE_EOL,
        cycle="11",
        eol_date="2026-08-31",
        recommended_target="Debian 12 (Bookworm) or Debian 13",
        documentation_url="https://wiki.debian.org/LTS",
    ),
    ("ubuntu", "20.04"): SoftwareCycleRecord(
        product_slug="ubuntu",
        display_name="Ubuntu LTS",
        provider_name="Canonical Ltd.",
        category=DeprecationCategory.OS_IMAGE_EOL,
        cycle="20.04",
        eol_date="2025-05-31",
        recommended_target="Ubuntu 24.04 LTS",
        documentation_url="https://ubuntu.com/about/release-cycle",
    ),
    ("ubuntu", "22.04"): SoftwareCycleRecord(
        product_slug="ubuntu",
        display_name="Ubuntu LTS",
        provider_name="Canonical Ltd.",
        category=DeprecationCategory.OS_IMAGE_EOL,
        cycle="22.04",
        eol_date="2027-06-01",
        recommended_target="Ubuntu 24.04 LTS",
        documentation_url="https://ubuntu.com/about/release-cycle",
    ),
    ("rhel", "7"): SoftwareCycleRecord(
        product_slug="rhel",
        display_name="Red Hat Enterprise Linux",
        provider_name="Red Hat, Inc.",
        category=DeprecationCategory.OS_IMAGE_EOL,
        cycle="7",
        eol_date="2024-06-30",
        recommended_target="RHEL 9",
        documentation_url="https://access.redhat.com/support/policy/updates/errata",
    ),
    ("rhel", "8"): SoftwareCycleRecord(
        product_slug="rhel",
        display_name="Red Hat Enterprise Linux",
        provider_name="Red Hat, Inc.",
        category=DeprecationCategory.OS_IMAGE_EOL,
        cycle="8",
        eol_date="2029-05-31",
        recommended_target="RHEL 9",
        documentation_url="https://access.redhat.com/support/policy/updates/errata",
    ),
    # Orchestration Frameworks
    ("apache-airflow", "2.7"): SoftwareCycleRecord(
        product_slug="apache-airflow",
        display_name="Apache Airflow",
        provider_name="Apache Software Foundation",
        category=DeprecationCategory.ORCHESTRATION_FRAMEWORK_EOL,
        cycle="2.7",
        eol_date="2025-02-18",
        recommended_target="Apache Airflow 2.10+ (Cloud Composer 3)",
        documentation_url="https://airflow.apache.org/docs/apache-airflow/stable/installation/supported-versions.html",
    ),
    ("apache-airflow", "2.9"): SoftwareCycleRecord(
        product_slug="apache-airflow",
        display_name="Apache Airflow",
        provider_name="Apache Software Foundation",
        category=DeprecationCategory.ORCHESTRATION_FRAMEWORK_EOL,
        cycle="2.9",
        eol_date="2025-10-08",
        recommended_target="Apache Airflow 2.10+ (Cloud Composer 3)",
        documentation_url="https://airflow.apache.org/docs/apache-airflow/stable/installation/supported-versions.html",
    ),
}

_PROVIDER_DEFAULTS: dict[str, tuple[str, str, DeprecationCategory]] = {
    "postgresql": (
        "PostgreSQL",
        "PostgreSQL Global Development Group",
        DeprecationCategory.DATABASE_ENGINE_EOL,
    ),
    "mysql": ("MySQL", "Oracle Corporation (MySQL)", DeprecationCategory.DATABASE_ENGINE_EOL),
    "mssqlserver": (
        "Microsoft SQL Server",
        "Microsoft Corporation",
        DeprecationCategory.DATABASE_ENGINE_EOL,
    ),
    "redis": ("Redis", "Redis Ltd. / Linux Foundation", DeprecationCategory.DATABASE_ENGINE_EOL),
    "kubernetes": (
        "Kubernetes",
        "Cloud Native Computing Foundation (Kubernetes)",
        DeprecationCategory.KUBERNETES_VERSION_EOL,
    ),
    "python": ("Python", "Python Software Foundation", DeprecationCategory.RUNTIME_LANGUAGE_EOL),
    "nodejs": ("Node.js", "OpenJS Foundation (Node.js)", DeprecationCategory.RUNTIME_LANGUAGE_EOL),
    "go": ("Go", "Go Open Source Project", DeprecationCategory.RUNTIME_LANGUAGE_EOL),
    "dotnet": (".NET", "Microsoft Corporation", DeprecationCategory.RUNTIME_LANGUAGE_EOL),
    "debian": ("Debian", "Debian Project", DeprecationCategory.OS_IMAGE_EOL),
    "ubuntu": ("Ubuntu LTS", "Canonical Ltd.", DeprecationCategory.OS_IMAGE_EOL),
    "rhel": ("Red Hat Enterprise Linux", "Red Hat, Inc.", DeprecationCategory.OS_IMAGE_EOL),
    "windows-server": (
        "Windows Server",
        "Microsoft Corporation",
        DeprecationCategory.OS_IMAGE_EOL,
    ),
    "apache-airflow": (
        "Apache Airflow",
        "Apache Software Foundation",
        DeprecationCategory.ORCHESTRATION_FRAMEWORK_EOL,
    ),
}


def _parse_iso_date(raw: str) -> date:
    cleaned = raw.strip()[:10]
    return date.fromisoformat(cleaned)


def compute_lifecycle_status(
    eol_date_iso: str,
    *,
    reference_date: date | None = None,
    warning_horizon_days: int = 365,
) -> tuple[int, DeprecationLifecycleStatus, bool]:
    """Compute days until EOL, lifecycle urgency status, and whether to flag the item."""
    ref = reference_date or datetime.now(timezone.utc).date()
    eol_dt = _parse_iso_date(eol_date_iso)
    days_left = (eol_dt - ref).days

    if days_left < 0:
        return days_left, DeprecationLifecycleStatus.PAST_EOL, True
    if days_left <= 90:
        return days_left, DeprecationLifecycleStatus.CRITICAL_WINDOW, True
    if days_left <= 180:
        return days_left, DeprecationLifecycleStatus.UPCOMING_EOL, True
    if days_left <= warning_horizon_days:
        return days_left, DeprecationLifecycleStatus.DEPRECATED_LONG_HORIZON, True
    return days_left, DeprecationLifecycleStatus.SUPPORTED, False


def _severity_for_deprecation(
    lifecycle_status: DeprecationLifecycleStatus,
    environment_tier: EnvironmentTier,
) -> ImpactTier:
    is_prod = environment_tier in (
        EnvironmentTier.PRODUCTION,
        EnvironmentTier.SHARED_INFRASTRUCTURE,
    )
    if lifecycle_status == DeprecationLifecycleStatus.PAST_EOL:
        return ImpactTier.CRITICAL if is_prod else ImpactTier.HIGH
    if lifecycle_status == DeprecationLifecycleStatus.CRITICAL_WINDOW:
        return ImpactTier.CRITICAL if is_prod else ImpactTier.HIGH
    if lifecycle_status == DeprecationLifecycleStatus.UPCOMING_EOL:
        return ImpactTier.HIGH if is_prod else ImpactTier.MEDIUM
    if lifecycle_status in (
        DeprecationLifecycleStatus.DEPRECATED_LONG_HORIZON,
        DeprecationLifecycleStatus.EXTENDED_SUPPORT_ONLY,
    ):
        return ImpactTier.MEDIUM if is_prod else ImpactTier.LOW
    return ImpactTier.INFORMATIONAL


def classify_gcp_deprecation_category(text: str) -> DeprecationCategory:
    """Categorize a GCP platform deprecation notice from Recommender or asset metadata."""
    lower = text.lower()
    if any(k in lower for k in ("api", "v1beta", "v1alpha", "endpoint", "beta api")):
        return DeprecationCategory.API_SUNSET
    if any(k in lower for k in ("machine type", "n1", "m1", "gpu", "hardware", "cpu platform")):
        return DeprecationCategory.MACHINE_OR_HARDWARE_EOL
    if any(k in lower for k in ("image", "cos-", "debian", "ubuntu", "windows-server", "os ")):
        return DeprecationCategory.OS_IMAGE_EOL
    if any(k in lower for k in ("kubernetes", "gke", "podsecuritypolicy", "ingress")):
        return DeprecationCategory.KUBERNETES_VERSION_EOL
    if any(k in lower for k in ("runtime", "python", "nodejs", "java", "go1", "gen 1", "gen1")):
        return DeprecationCategory.RUNTIME_LANGUAGE_EOL
    if any(k in lower for k in ("retire", "shutdown", "discontinu", "sunset", "decommission")):
        return DeprecationCategory.SERVICE_RETIREMENT
    return DeprecationCategory.BREAKING_CHANGE


class DeprecationCatalogService:
    """Evaluates software-provider EOL cycles using endoflife.date + curated offline catalog."""

    def __init__(
        self,
        settings: AgentSettings | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._http_client = http_client
        self._live_cache: dict[str, list[dict[str, Any]]] = {}

    async def _fetch_endoflife_cycles(self, product_slug: str) -> list[dict[str, Any]]:
        """Query the public endoflife.date API for live upstream lifecycle dates."""
        if not self._settings.enable_endoflife_live_api:
            return []
        if product_slug in self._live_cache:
            return self._live_cache[product_slug]

        url = f"https://endoflife.date/api/v1/products/{product_slug}"
        try:
            if self._http_client is not None:
                response = await self._http_client.get(url, timeout=5.0)
            else:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    response = await client.get(url)
            if response.status_code == 200:
                payload = response.json()
                releases = payload.get("result", {}).get("releases", [])
                if isinstance(releases, list):
                    self._live_cache[product_slug] = releases
                    return releases
        except Exception as exc:
            logger.debug(
                "endoflife_api_fallback_to_catalog",
                product_slug=product_slug,
                error_type=type(exc).__name__,
            )
        return []

    async def lookup_cycle(
        self,
        product_slug: str,
        version_cycle: str,
    ) -> SoftwareCycleRecord | None:
        """Resolve EOL record from curated catalog or live endoflife.date API."""
        slug = product_slug.lower().strip()
        cycle = version_cycle.strip()

        curated = CURATED_SOFTWARE_EOL_CATALOG.get((slug, cycle))
        if curated is not None:
            return curated

        # Fallback to live endoflife.date API for newer or unlisted version cycles.
        releases = await self._fetch_endoflife_cycles(slug)
        for release in releases:
            name = str(release.get("name", "")).strip()
            eol_from = release.get("eolFrom")
            if name == cycle and isinstance(eol_from, str) and len(eol_from) >= 10:
                display, provider, category = _PROVIDER_DEFAULTS.get(
                    slug,
                    (slug.title(), f"{slug.title()} Upstream Maintainers", DeprecationCategory.RUNTIME_LANGUAGE_EOL),
                )
                return SoftwareCycleRecord(
                    product_slug=slug,
                    display_name=display,
                    provider_name=provider,
                    category=category,
                    cycle=cycle,
                    eol_date=eol_from[:10],
                    recommended_target=f"Latest supported {display} LTS/stable release",
                    documentation_url=f"https://endoflife.date/{slug}",
                )
        return None

    async def evaluate_software_inventory(
        self,
        items: list[SoftwareInventoryItem],
        *,
        warning_horizon_days: int = 365,
        reference_date_iso: str = "",
    ) -> tuple[list[DeprecationFinding], list[str]]:
        """Evaluate detected software items and return categorized vendor deprecation findings."""
        ref_date = _parse_iso_date(reference_date_iso) if reference_date_iso else None
        findings: list[DeprecationFinding] = []
        unmapped: list[str] = []

        for idx, item in enumerate(items):
            record = await self.lookup_cycle(item.product_slug, item.version_cycle)
            if record is None:
                unmapped.append(f"{item.product_slug}:{item.version_cycle}")
                continue

            days_left, status, flagged = compute_lifecycle_status(
                record.eol_date,
                reference_date=ref_date,
                warning_horizon_days=warning_horizon_days,
            )
            severity = _severity_for_deprecation(status, item.environment_tier)

            source_type = (
                DeprecationSourceType.SHARED_MANAGED_RUNTIME
                if item.gcp_service in _MANAGED_RUNTIME_GCP_SERVICES
                else DeprecationSourceType.SOFTWARE_PROVIDER
            )

            recommendations = [
                f"Plan upgrade from {record.display_name} {record.cycle} to {record.recommended_target}.",
                f"Validate application compatibility and dependencies in staging before upgrading `{item.resource_name}`.",
            ]
            if record.gcp_extended_support_note and source_type == DeprecationSourceType.SHARED_MANAGED_RUNTIME:
                recommendations.append(record.gcp_extended_support_note)
            if status == DeprecationLifecycleStatus.PAST_EOL:
                recommendations.insert(
                    0,
                    f"URGENT: {record.display_name} {record.cycle} passed upstream EOL on "
                    f"{record.eol_date}; no upstream security patches are issued. Prioritize remediation.",
                )

            findings.append(
                DeprecationFinding(
                    finding_id=f"sw-dep-{idx + 1:04d}-{item.project_id}-{record.product_slug}-{record.cycle}",
                    project_id=item.project_id,
                    location=item.location,
                    gcp_service=item.gcp_service,
                    resource_name=item.resource_name,
                    source_type=source_type,
                    provider_name=record.provider_name,
                    category=record.category,
                    product_or_api=f"{record.display_name} {record.cycle}",
                    current_version=record.cycle,
                    recommended_target_version=record.recommended_target,
                    eol_or_sunset_date=record.eol_date,
                    days_until_eol=days_left,
                    lifecycle_status=status,
                    severity=severity,
                    flagged_for_action=flagged,
                    summary=(
                        f"{record.display_name} {record.cycle} ({record.provider_name}) on "
                        f"{item.gcp_service} `{item.resource_name}` has EOL {record.eol_date} "
                        f"({status.value})."
                    ),
                    migration_recommendations=recommendations,
                    documentation_url=record.documentation_url,
                    environment_tier=item.environment_tier,
                )
            )

        # Sort most urgent (lowest days_until_eol / highest severity) first.
        findings.sort(key=lambda f: (not f.flagged_for_action, f.days_until_eol, f.project_id))
        return findings, sorted(set(unmapped))
