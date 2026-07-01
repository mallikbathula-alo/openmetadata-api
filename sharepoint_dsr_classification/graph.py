"""Microsoft Graph SharePoint client."""

from __future__ import annotations

import time
from collections.abc import Iterator
from urllib.parse import quote, urlparse

import httpx

from .models import SharePointDocument, SharePointTarget
from .settings import SharePointDSRSettings


class GraphClient:
    """Small Microsoft Graph client using client-credentials auth."""

    def __init__(self, settings: SharePointDSRSettings):
        self._settings = settings
        self._token: str | None = None
        self._token_expires_at = 0.0
        self._client = httpx.Client(timeout=httpx.Timeout(60.0), follow_redirects=True)

    def close(self) -> None:
        self._client.close()

    def iter_documents(self, target: SharePointTarget) -> Iterator[SharePointDocument]:
        site = self._get_site(target.site_url)
        drive = self._get_drive(site["id"], target.drive_name)
        root_item = self._get_folder_item(drive["id"], target.folder_path)
        yield from self._walk_drive(drive["id"], root_item["id"], target, drive.get("name", "Documents"), "")

    def download(self, document: SharePointDocument) -> bytes:
        response = self._request("GET", f"/drives/{document.drive_id}/items/{document.item_id}/content")
        return response.content

    def _walk_drive(
        self,
        drive_id: str,
        folder_item_id: str,
        target: SharePointTarget,
        drive_name: str,
        current_path: str,
    ) -> Iterator[SharePointDocument]:
        for item in self._list_children(drive_id, folder_item_id):
            name = item.get("name") or ""
            item_path = f"{current_path}/{name}".strip("/")
            if "folder" in item:
                yield from self._walk_drive(drive_id, item["id"], target, drive_name, item_path)
                continue
            if "file" not in item:
                continue
            extension = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            if extension not in self._settings.allowed_extensions:
                continue
            yield SharePointDocument(
                drive_id=drive_id,
                item_id=item["id"],
                name=name,
                web_url=item.get("webUrl", ""),
                path=item_path,
                site_url=target.site_url,
                drive_name=drive_name,
                e_tag=item.get("eTag", "") or item.get("cTag", ""),
                size=int(item.get("size") or 0),
                mime_type=(item.get("file") or {}).get("mimeType", ""),
                created_by=_identity_name(item.get("createdBy") or {}),
                last_modified_by=_identity_name(item.get("lastModifiedBy") or {}),
                created_at=item.get("createdDateTime", ""),
                modified_at=item.get("lastModifiedDateTime", ""),
            )

    def _get_site(self, site_url: str) -> dict:
        parsed = urlparse(site_url)
        site_path = parsed.path.strip("/")
        if not parsed.hostname or not site_path:
            raise ValueError(f"Invalid SharePoint site_url: {site_url}")
        return self._request("GET", f"/sites/{parsed.hostname}:/{quote(site_path)}").json()

    def _get_drive(self, site_id: str, drive_name: str | None) -> dict:
        data = self._request("GET", f"/sites/{site_id}/drives").json()
        drives = data.get("value", [])
        if drive_name:
            for drive in drives:
                if (drive.get("name") or "").lower() == drive_name.lower():
                    return drive
            raise ValueError(f"Drive not found: {drive_name}")
        if not drives:
            raise ValueError(f"No document libraries found for site {site_id}")
        return drives[0]

    def _get_folder_item(self, drive_id: str, folder_path: str) -> dict:
        folder_path = folder_path.strip("/")
        if not folder_path:
            return self._request("GET", f"/drives/{drive_id}/root").json()
        encoded = quote(folder_path)
        return self._request("GET", f"/drives/{drive_id}/root:/{encoded}").json()

    def _list_children(self, drive_id: str, item_id: str) -> list[dict]:
        items: list[dict] = []
        path = f"/drives/{drive_id}/items/{item_id}/children"
        params = {"$top": 200}
        while path:
            data = self._request("GET", path, params=params).json()
            items.extend(data.get("value", []))
            next_link = data.get("@odata.nextLink")
            if next_link:
                path = next_link.replace(self._settings.graph_base_url.rstrip("/"), "")
                params = None
            else:
                path = ""
        return items

    def _request(self, method: str, path: str, params: dict | None = None) -> httpx.Response:
        url = path if path.startswith("http") else self._settings.graph_base_url.rstrip("/") + path
        headers = {"Authorization": f"Bearer {self._access_token()}"}
        last_error: Exception | None = None
        for attempt in range(4):
            try:
                response = self._client.request(method, url, params=params, headers=headers)
                if response.status_code in {429, 503} and attempt < 3:
                    retry_after = int(response.headers.get("Retry-After", "1"))
                    time.sleep(retry_after)
                    continue
                response.raise_for_status()
                return response
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt < 3:
                    time.sleep(2**attempt)
        raise RuntimeError(f"Microsoft Graph request failed: {last_error}")

    def _access_token(self) -> str:
        if self._token and time.time() < self._token_expires_at - 60:
            return self._token
        tenant_id, client_id, client_secret = self._settings.graph_credentials()
        response = self._client.post(
            f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "scope": "https://graph.microsoft.com/.default",
                "grant_type": "client_credentials",
            },
        )
        response.raise_for_status()
        data = response.json()
        self._token = data["access_token"]
        self._token_expires_at = time.time() + int(data.get("expires_in", 3600))
        return self._token


def _identity_name(identity_set: dict) -> str:
    for key in ("user", "application", "device"):
        value = identity_set.get(key)
        if value:
            return value.get("email") or value.get("userPrincipalName") or value.get("displayName") or ""
    return ""

