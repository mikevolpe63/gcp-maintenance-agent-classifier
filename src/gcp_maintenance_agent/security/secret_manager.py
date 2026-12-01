"""Secure credential injection backed by Google Cloud Secret Manager.

Enforces zero hardcoded API keys or tokens in source code or container images.
In staging/production environments, secrets are fetched exclusively from Google
Cloud Secret Manager via Workload Identity / Application Default Credentials and
cached briefly in memory with bounded TTL.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any

from gcp_maintenance_agent.config.settings import AgentSettings, get_settings


class SecretAccessError(RuntimeError):
    """Raised when a required secret cannot be retrieved from Secret Manager."""

    def __init__(self, secret_id: str, reason: str) -> None:
        self.secret_id = secret_id
        self.reason = reason
        super().__init__(f"Unable to retrieve secret '{secret_id}': {reason}")


@dataclass
class _CachedSecret:
    value: str
    expires_at: float


class SecretManagerProvider:
    """Retrieves secrets from Google Cloud Secret Manager with safe TTL caching."""

    def __init__(
        self,
        settings: AgentSettings | None = None,
        client: Any | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._client = client
        self._cache: dict[str, _CachedSecret] = {}

    def _get_client(self) -> Any:
        if self._client is None:
            try:
                from google.cloud import secretmanager
            except ImportError as exc:
                raise SecretAccessError(
                    "<client>",
                    "google-cloud-secret-manager package is not installed.",
                ) from exc
            self._client = secretmanager.SecretManagerServiceClient()
        return self._client

    def get_secret(
        self,
        secret_id: str,
        *,
        version: str = "latest",
        local_env_fallback: str | None = None,
    ) -> str:
        """Fetch a secret payload by Secret Manager secret ID.

        Args:
            secret_id: Secret Manager secret ID (or full resource name).
            version: Secret version identifier (default: 'latest').
            local_env_fallback: Optional env variable name permitted ONLY when
                ``settings.environment == "local"``.

        Returns:
            Decoded UTF-8 secret value. Never log the returned string.

        Raises:
            SecretAccessError: If the secret cannot be resolved securely.
        """
        if not secret_id:
            raise SecretAccessError("<empty>", "Secret ID must be a non-empty string.")

        cache_key = f"{secret_id}:{version}"
        now = time.monotonic()
        cached = self._cache.get(cache_key)
        if cached is not None and cached.expires_at > now:
            return cached.value

        # Local development fallback is strictly prohibited in staging/production.
        if self._settings.environment == "local" and local_env_fallback:
            env_val = os.getenv(local_env_fallback)
            if env_val:
                self._cache[cache_key] = _CachedSecret(
                    value=env_val,
                    expires_at=now + self._settings.secret_cache_ttl_seconds,
                )
                return env_val

        resource_name = self._build_secret_version_path(secret_id, version)
        try:
            client = self._get_client()
            response = client.access_secret_version(request={"name": resource_name})
            secret_value = response.payload.data.decode("utf-8").strip()
        except SecretAccessError:
            raise
        except Exception as exc:
            raise SecretAccessError(
                secret_id,
                (
                    f"Secret Manager lookup failed for '{resource_name}' "
                    f"({type(exc).__name__}). Verify IAM role "
                    "'roles/secretmanager.secretAccessor' and that the secret version exists."
                ),
            ) from exc

        self._cache[cache_key] = _CachedSecret(
            value=secret_value,
            expires_at=now + self._settings.secret_cache_ttl_seconds,
        )
        return secret_value

    def clear_cache(self) -> None:
        """Evict all cached secret values from memory."""
        self._cache.clear()

    def _build_secret_version_path(self, secret_id: str, version: str) -> str:
        if secret_id.startswith("projects/"):
            if "/versions/" in secret_id:
                return secret_id
            return f"{secret_id}/versions/{version}"
        return (
            f"projects/{self._settings.google_cloud_project}"
            f"/secrets/{secret_id}/versions/{version}"
        )
