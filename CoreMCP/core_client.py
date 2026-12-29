"""HTTP-only client for the existing Jarvis Core API."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

import httpx

try:
    from .config import CoreMCPConfig
except ImportError:  # Support `python server.py` launched by an MCP host.
    from config import CoreMCPConfig


_WINDOWS_PATH = re.compile(r"(?i)(?<![\w])(?:[a-z]:\\|\\\\)[^\s\"'<>]+")
_POSIX_PATH = re.compile(r"(?<![:\w])/(?:[\w. -]+/)*[\w. -]+")


class CoreClientError(Exception):
    """Safe, user-facing failure while calling Core API."""

    def __init__(self, message: str):
        super().__init__(message)
        self.public_message = message


class CoreAPIError(CoreClientError):
    """An HTTP error returned by Core API."""

    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        super().__init__(f"Core API returned HTTP {status_code}: {detail}")


class CoreAPIUnavailableError(CoreClientError):
    """Core API could not be contacted within the configured timeout."""


class CoreAPIProtocolError(CoreClientError):
    """Core API returned an unexpected response."""


def _safe_detail(value: Any, status_code: int) -> str:
    if status_code >= 500 and not (
        isinstance(value, str) and value.startswith("Recovery required:")
    ):
        return "Core API reported an internal error; check Core API logs."
    if not isinstance(value, str) or not value.strip():
        return "Core API request failed."

    detail = value.strip()
    detail = _WINDOWS_PATH.sub("[path omitted]", detail)
    detail = _POSIX_PATH.sub("[path omitted]", detail)
    return detail[:500]


class CoreAPIClient:
    """Calls Core's stable HTTP routes; it never accesses Core internals or storage."""

    def __init__(
        self,
        config: CoreMCPConfig | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.config = config or CoreMCPConfig.from_env()
        self._http = httpx.AsyncClient(
            base_url=self.config.core_api_base_url,
            timeout=self.config.request_timeout_seconds,
            follow_redirects=False,
            trust_env=False,
            headers={"Accept": "application/json"},
            transport=transport,
        )
        self._closed = False

    async def __aenter__(self) -> CoreAPIClient:
        return self

    async def __aexit__(self, exc_type, exc_value, traceback) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if not self._closed:
            await self._http.aclose()
            self._closed = True

    async def _request(
        self,
        method: str,
        route: str,
        *,
        payload: dict[str, Any] | None = None,
        has_payload: bool = False,
    ) -> Any:
        if self._closed:
            raise CoreClientError("Core API client is closed; restart the MCP server.")
        try:
            if has_payload:
                response = await self._http.request(method, route, json=payload)
            else:
                response = await self._http.request(method, route)
        except httpx.TimeoutException:
            raise CoreAPIUnavailableError(
                "Core API request timed out. Check that Core API is running and "
                "increase JARVIS_CORE_API_TIMEOUT_SECONDS if appropriate."
            ) from None
        except httpx.RequestError:
            raise CoreAPIUnavailableError(
                "Core API is unavailable. Start Core API separately and verify "
                "JARVIS_CORE_API_BASE_URL."
            ) from None

        try:
            body = response.json()
        except ValueError:
            body = None

        if response.status_code >= 400:
            detail = body.get("detail") if isinstance(body, dict) else None
            safe_detail = _safe_detail(detail, response.status_code)
            raise CoreAPIError(response.status_code, safe_detail)
        if response.status_code >= 300:
            raise CoreAPIProtocolError(
                "Core API returned an unexpected redirect; verify "
                "JARVIS_CORE_API_BASE_URL."
            )

        if body is None or not isinstance(body, (dict, list)):
            raise CoreAPIProtocolError(
                "Core API returned an unexpected response format; check Core API logs."
            )
        return body

    @staticmethod
    def _id(resource_id: str) -> str:
        return quote(resource_id, safe="")

    async def create(
        self,
        resource_type: str,
        name: str,
        parent_id: str | None = None,
        content: str = "",
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/resources",
            payload={
                "resource_type": resource_type,
                "name": name,
                "parent_id": parent_id,
                "content": content,
            },
            has_payload=True,
        )

    async def read(self, resource_id: str) -> dict[str, Any]:
        return await self._request(
            "GET", f"/resources/{self._id(resource_id)}"
        )

    async def edit(
        self, resource_id: str, content: str, mode: str = "replace"
    ) -> dict[str, Any]:
        return await self._request(
            "PUT",
            f"/resources/{self._id(resource_id)}",
            payload={"content": content, "mode": mode},
            has_payload=True,
        )

    async def rename(self, resource_id: str, name: str) -> dict[str, Any]:
        return await self._request(
            "PATCH",
            f"/resources/{self._id(resource_id)}/name",
            payload={"name": name},
            has_payload=True,
        )

    async def move(
        self, resource_id: str, parent_id: str | None = None
    ) -> dict[str, Any]:
        return await self._request(
            "PATCH",
            f"/resources/{self._id(resource_id)}/location",
            payload={"parent_id": parent_id},
            has_payload=True,
        )

    async def delete(self, resource_id: str) -> dict[str, Any]:
        return await self._request(
            "DELETE", f"/resources/{self._id(resource_id)}"
        )

    async def search_core(self, query: str) -> dict[str, Any]:
        return await self._request("GET", f"/search/{quote(query, safe='')}")

    async def create_task(
        self,
        project_id: str,
        name: str,
        description: str = "",
        parent_task_id: str | None = None,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/projects/{self._id(project_id)}/tasks",
            payload={
                "name": name,
                "description": description,
                "parent_task_id": parent_task_id,
            },
            has_payload=True,
        )

    async def update_task_status(self, task_id: str, status: str) -> dict[str, Any]:
        return await self._request(
            "PUT",
            f"/tasks/{self._id(task_id)}/status",
            payload={"status": status},
            has_payload=True,
        )
