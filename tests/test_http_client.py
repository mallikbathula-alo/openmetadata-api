"""
Tests for src/http_client.py – proxy-aware HTTP client.
"""
import pytest
from unittest.mock import MagicMock, patch, PropertyMock

from src.http_client import (
    APIResponse,
    HTTPMethod,
    OMAPIError,
    AuthenticationError,
    AuthorizationError,
    NotFoundError,
    RateLimitError,
    ServerError,
    ProxyError,
    ProxyAwareClient,
)


# ---------------------------------------------------------------------------
# APIResponse
# ---------------------------------------------------------------------------

class TestAPIResponse:
    def test_is_success_2xx(self):
        for code in (200, 201, 204, 299):
            r = APIResponse(status_code=code, data={}, headers={}, raw_text="")
            assert r.is_success is True

    def test_is_error_4xx_5xx(self):
        for code in (400, 401, 403, 404, 429, 500, 503):
            r = APIResponse(status_code=code, data={}, headers={}, raw_text="")
            assert r.is_error is True

    def test_is_success_false_for_errors(self):
        r = APIResponse(status_code=404, data=None, headers={}, raw_text="not found")
        assert r.is_success is False

    def test_is_error_false_for_success(self):
        r = APIResponse(status_code=200, data={}, headers={}, raw_text="ok")
        assert r.is_error is False


# ---------------------------------------------------------------------------
# Exception hierarchy
# ---------------------------------------------------------------------------

class TestExceptionHierarchy:
    def test_all_inherit_from_om_api_error(self):
        for cls in (AuthenticationError, AuthorizationError, NotFoundError,
                    ServerError, ProxyError):
            assert issubclass(cls, OMAPIError)

    def test_rate_limit_error_has_retry_after(self):
        err = RateLimitError("too many requests", retry_after=30, status_code=429)
        assert err.retry_after == 30
        assert isinstance(err, OMAPIError)

    def test_om_api_error_stores_status_and_body(self):
        err = OMAPIError("bad", status_code=400, response_body="details")
        assert err.status_code == 400
        assert err.response_body == "details"


# ---------------------------------------------------------------------------
# ProxyAwareClient – header / URL building
# ---------------------------------------------------------------------------

class TestProxyAwareClientHeaders:
    def test_build_headers_contains_content_type(self, mock_client):
        headers = mock_client._build_headers()
        assert headers["Content-Type"] == "application/json"
        assert headers["Accept"] == "application/json"

    def test_build_headers_includes_om_auth(self, mock_client):
        headers = mock_client._build_headers()
        assert "Authorization" in headers
        assert headers["Authorization"].startswith("Bearer ")

    def test_build_headers_includes_sdm_token(self, mock_client):
        headers = mock_client._build_headers()
        assert "X-SDM-Auth-Token" in headers
        assert headers["X-SDM-Auth-Token"] == "test-sdm-token"

    def test_build_headers_merges_extra(self, mock_client):
        extra = {"X-Trace-Id": "abc123"}
        headers = mock_client._build_headers(extra_headers=extra)
        assert headers["X-Trace-Id"] == "abc123"

    def test_build_url_prepends_proxy_base(self, mock_client):
        url = mock_client._build_url("/api/v1/tables")
        assert url == "https://sdm-proxy.example.com:8443/api/v1/tables"

    def test_build_url_adds_leading_slash(self, mock_client):
        url = mock_client._build_url("api/v1/tables")
        assert url.startswith("https://sdm-proxy.example.com:8443/")


# ---------------------------------------------------------------------------
# ProxyAwareClient – _handle_response error mapping
# ---------------------------------------------------------------------------

def _make_httpx_response(status_code: int, text: str = "", headers: dict = None):
    """Build a minimal mock that looks enough like httpx.Response."""
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text
    resp.headers = headers or {}
    resp.json.return_value = {}
    resp.elapsed.total_seconds.return_value = 0.01
    return resp


class TestHandleResponse:
    def test_200_returns_api_response(self, mock_client):
        raw = _make_httpx_response(200)
        raw.json.return_value = {"data": []}
        result = mock_client._handle_response(raw, "GET", "/api/v1/tables")
        assert result.is_success
        assert result.status_code == 200

    def test_401_raises_authentication_error(self, mock_client):
        raw = _make_httpx_response(401, "Unauthorized")
        with pytest.raises(AuthenticationError):
            mock_client._handle_response(raw, "GET", "/api/v1/tables")

    def test_403_raises_authorization_error(self, mock_client):
        raw = _make_httpx_response(403, "Forbidden")
        with pytest.raises(AuthorizationError):
            mock_client._handle_response(raw, "GET", "/api/v1/tables")

    def test_404_raises_not_found_error(self, mock_client):
        raw = _make_httpx_response(404, "Not Found")
        with pytest.raises(NotFoundError):
            mock_client._handle_response(raw, "GET", "/api/v1/tables/missing")

    def test_429_raises_rate_limit_error(self, mock_client):
        raw = _make_httpx_response(429, "Too Many Requests", {"Retry-After": "10"})
        with pytest.raises(RateLimitError) as exc_info:
            mock_client._handle_response(raw, "GET", "/api/v1/tables")
        assert exc_info.value.retry_after == 10

    def test_500_raises_server_error(self, mock_client):
        raw = _make_httpx_response(500, "Internal Server Error")
        with pytest.raises(ServerError):
            mock_client._handle_response(raw, "GET", "/api/v1/tables")

    def test_400_raises_om_api_error(self, mock_client):
        raw = _make_httpx_response(400, "Bad Request")
        with pytest.raises(OMAPIError):
            mock_client._handle_response(raw, "POST", "/api/v1/tables")


# ---------------------------------------------------------------------------
# ProxyAwareClient – patch sets correct Content-Type
# ---------------------------------------------------------------------------

class TestPatchContentType:
    def test_patch_sets_json_patch_content_type(self, mock_client):
        """patch() must override Content-Type to application/json-patch+json."""
        captured_headers = {}

        def fake_request(method, path, **kwargs):
            captured_headers.update(kwargs.get("extra_headers", {}))
            return APIResponse(status_code=200, data={}, headers={}, raw_text="")

        mock_client.request = fake_request
        mock_client.patch("/api/v1/tables/fqn", json_data=[])
        assert captured_headers.get("Content-Type") == "application/json-patch+json"


# ---------------------------------------------------------------------------
# ProxyAwareClient – context manager
# ---------------------------------------------------------------------------

class TestClientContextManager:
    def test_close_called_on_exit(self, mock_client):
        with mock_client:
            pass
        # _client mock should have been set to None after close
        assert mock_client._client is None
