"""
OpenMetadata Enrichment Agent - Proxy-Aware HTTP Client
========================================================

This module provides a robust HTTP client that routes all requests through
the SDM (StringDM) proxy while handling authentication, retries, and errors.

Why a Custom Client?
-------------------
The official openmetadata-ingestion SDK doesn't natively support proxy routing
with custom auth headers. This client wraps httpx to:
1. Route all requests through the SDM proxy endpoint
2. Inject both SDM proxy auth headers and OM API auth headers
3. Handle SSL certificate verification for self-signed certs
4. Implement exponential backoff retry logic
5. Map HTTP errors to meaningful exceptions

HTTP Error Handling:
- 401 Unauthorized: Invalid/expired OM JWT token
- 403 Forbidden: Valid auth but insufficient permissions
- 404 Not Found: Asset doesn't exist (by FQN or ID)
- 429 Too Many Requests: Rate limit exceeded (check Retry-After)
- 500+ Server Error: OM server issue, retry with backoff
"""

import httpx
import time
import random
from typing import Optional, Dict, Any, Union, Tuple
from dataclasses import dataclass
from enum import Enum
import ssl

from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    retry_if_exception_type,
    before_sleep_log,
    RetryError
)

from .config import AgentConfig, SDMProxyConfig, OpenMetadataConfig, RetryConfig
from .logging_module import EnrichmentLogger, get_logger


class HTTPMethod(Enum):
    """Supported HTTP methods for OM API calls."""
    GET = "GET"
    POST = "POST"
    PUT = "PUT"
    PATCH = "PATCH"
    DELETE = "DELETE"


@dataclass
class APIResponse:
    """
    Wrapper for API responses with convenience methods.
    
    Attributes:
        status_code: HTTP status code
        data: Parsed JSON response (dict or list)
        headers: Response headers
        raw_text: Raw response body (for debugging)
    """
    status_code: int
    data: Optional[Union[Dict, list]]
    headers: Dict[str, str]
    raw_text: str
    
    @property
    def is_success(self) -> bool:
        return 200 <= self.status_code < 300
    
    @property
    def is_error(self) -> bool:
        return self.status_code >= 400


# Custom exceptions for specific error conditions
class OMAPIError(Exception):
    """Base exception for OpenMetadata API errors."""
    def __init__(self, message: str, status_code: int = 0, response_body: str = ""):
        super().__init__(message)
        self.status_code = status_code
        self.response_body = response_body


class AuthenticationError(OMAPIError):
    """401 - Invalid or expired authentication credentials."""
    pass


class AuthorizationError(OMAPIError):
    """403 - Valid auth but insufficient permissions for this operation."""
    pass


class NotFoundError(OMAPIError):
    """404 - Requested asset/entity does not exist."""
    pass


class RateLimitError(OMAPIError):
    """429 - Rate limit exceeded, should retry after delay."""
    def __init__(self, message: str, retry_after: Optional[int] = None, **kwargs):
        super().__init__(message, **kwargs)
        self.retry_after = retry_after  # Seconds to wait before retry


class ServerError(OMAPIError):
    """5xx - Server-side error, typically transient."""
    pass


class ProxyError(OMAPIError):
    """Error communicating with or authenticating to the SDM proxy."""
    pass


class ProxyAwareClient:
    """
    HTTP client that routes OpenMetadata API calls through an SDM proxy.
    
    Architecture:
    ```
    Your Code -> ProxyAwareClient -> SDM Proxy -> OpenMetadata Server
                      |                  |
                 Add OM Auth       Add Proxy Auth
                 Headers           Handle SSL
    ```
    
    The client:
    1. Builds the full URL by combining proxy base + OM API path
    2. Merges SDM proxy auth headers with OM API auth headers
    3. Handles SSL verification (using custom CA bundle if provided)
    4. Implements retry logic for transient failures
    5. Maps HTTP errors to typed exceptions
    
    Usage:
        config = AgentConfig.load_from_env()
        client = ProxyAwareClient(config)
        
        # GET request
        response = client.get("/api/v1/tables", params={"limit": 100})
        
        # PATCH request (for updates)
        response = client.patch(
            "/api/v1/tables/default.mydb.users",
            json_data=[{"op": "add", "path": "/description", "value": "User table"}]
        )
    """
    
    def __init__(
        self,
        config: AgentConfig,
        logger: Optional[EnrichmentLogger] = None
    ):
        """
        Initialize the proxy-aware client.
        
        Args:
            config: Full agent configuration
            logger: Optional logger instance (uses global if not provided)
        """
        self._config = config
        self._logger = logger or get_logger()
        self._client: Optional[httpx.Client] = None
        
        # Build retry decorator based on config
        self._retry_decorator = self._build_retry_decorator(config.retry)
    
    def _build_retry_decorator(self, retry_config: RetryConfig):
        """
        Build a tenacity retry decorator with exponential backoff.
        
        Retry behavior:
        - Retries on: ServerError, RateLimitError, connection timeouts
        - Does NOT retry on: AuthenticationError, AuthorizationError, NotFoundError
        - Uses exponential backoff: wait = initial * (multiplier ^ attempt)
        - Adds jitter to prevent thundering herd
        """
        return retry(
            stop=stop_after_attempt(retry_config.max_attempts),
            wait=wait_exponential(
                multiplier=retry_config.backoff_multiplier,
                min=retry_config.initial_wait_seconds,
                max=retry_config.max_wait_seconds
            ),
            retry=retry_if_exception_type((ServerError, RateLimitError, httpx.TimeoutException)),
            reraise=True
        )
    
    def _get_client(self) -> httpx.Client:
        """
        Get or create the httpx client with proper SSL configuration.
        
        SSL Configuration:
        - If ssl_ca_bundle is set, use that CA bundle for verification
        - If ssl_verify is False, disable verification (not recommended!)
        - Otherwise, use system default CA bundle
        """
        if self._client is None:
            # Build SSL context
            verify: Union[bool, str, ssl.SSLContext] = True
            
            if not self._config.sdm_proxy.ssl_verify:
                verify = False
            elif self._config.sdm_proxy.ssl_ca_bundle:
                verify = self._config.sdm_proxy.ssl_ca_bundle
            
            # Configure HTTP proxy if provided
            proxy = self._config.sdm_proxy.http_proxy if self._config.sdm_proxy.http_proxy else None
            
            self._client = httpx.Client(
                timeout=httpx.Timeout(self._config.request_timeout_seconds),
                verify=verify,
                proxy=proxy,
                # Don't follow redirects automatically - we want to see them
                follow_redirects=False
            )
        
        return self._client
    
    def _build_headers(self, extra_headers: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        """
        Build complete headers for an API request.
        
        Combines:
        1. SDM proxy authentication headers
        2. OM API authentication headers (Bearer token)
        3. Standard content-type headers
        4. Any extra headers passed in
        """
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        
        # Add SDM proxy auth headers
        headers.update(self._config.sdm_proxy.get_proxy_headers())
        
        # Add OM API auth headers
        headers.update(self._config.openmetadata.get_auth_headers())
        
        # Add any extra headers
        if extra_headers:
            headers.update(extra_headers)
        
        return headers
    
    def _build_url(self, path: str) -> str:
        """
        Build full URL for the request.
        
        The SDM proxy forwards requests to OM, so we construct:
        {proxy_base_url}{om_api_path}
        
        Example:
        - Proxy: https://sdm-proxy.company.com:8443
        - Path: /api/v1/tables
        - Result: https://sdm-proxy.company.com:8443/api/v1/tables
        """
        # Ensure path starts with /
        if not path.startswith('/'):
            path = '/' + path
        
        return f"{self._config.sdm_proxy.base_url}{path}"
    
    def _handle_response(self, response: httpx.Response, method: str, path: str) -> APIResponse:
        """
        Process HTTP response and raise appropriate exceptions for errors.
        
        Error Mapping:
        - 401 -> AuthenticationError: Check your OM JWT/API key
        - 403 -> AuthorizationError: User lacks permission for this action
        - 404 -> NotFoundError: Asset doesn't exist
        - 429 -> RateLimitError: Back off and retry
        - 5xx -> ServerError: Transient, will be retried
        """
        status = response.status_code
        body = response.text
        
        # Try to parse JSON response
        data = None
        try:
            data = response.json()
        except Exception:
            pass  # Not JSON, that's okay for some responses
        
        api_response = APIResponse(
            status_code=status,
            data=data,
            headers=dict(response.headers),
            raw_text=body
        )
        
        # Log the API call
        self._logger.log_api_call(
            method=method,
            path=path,
            status_code=status,
            duration_ms=response.elapsed.total_seconds() * 1000,
            success=api_response.is_success,
            error=body if api_response.is_error else None
        )
        
        # Handle error responses
        if status == 401:
            raise AuthenticationError(
                f"Authentication failed. Check your OM JWT token or API key. Response: {body}",
                status_code=status,
                response_body=body
            )
        
        elif status == 403:
            raise AuthorizationError(
                f"Permission denied for {method} {path}. Your user/bot lacks required permissions. Response: {body}",
                status_code=status,
                response_body=body
            )
        
        elif status == 404:
            raise NotFoundError(
                f"Resource not found: {path}. The asset may not exist or FQN may be incorrect. Response: {body}",
                status_code=status,
                response_body=body
            )
        
        elif status == 429:
            # Check for Retry-After header
            retry_after = response.headers.get('Retry-After')
            retry_seconds = int(retry_after) if retry_after else None
            raise RateLimitError(
                f"Rate limit exceeded. Retry after {retry_after or 'backoff'} seconds.",
                retry_after=retry_seconds,
                status_code=status,
                response_body=body
            )
        
        elif status >= 500:
            raise ServerError(
                f"Server error {status} from OM. This is typically transient. Response: {body}",
                status_code=status,
                response_body=body
            )
        
        elif status >= 400:
            # Other client errors (400, 409, 422, etc.)
            raise OMAPIError(
                f"API error {status} for {method} {path}. Response: {body}",
                status_code=status,
                response_body=body
            )
        
        return api_response
    
    def request(
        self,
        method: HTTPMethod,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        json_data: Optional[Any] = None,
        extra_headers: Optional[Dict[str, str]] = None
    ) -> APIResponse:
        """
        Make an HTTP request through the SDM proxy to OM.
        
        This is the core request method with retry logic. All convenience
        methods (get, post, patch, etc.) delegate to this.
        
        Args:
            method: HTTP method (GET, POST, PATCH, PUT, DELETE)
            path: API path (e.g., "/api/v1/tables")
            params: Query parameters
            json_data: JSON body for POST/PATCH/PUT
            extra_headers: Additional headers to include
            
        Returns:
            APIResponse with parsed data
            
        Raises:
            AuthenticationError: 401 responses
            AuthorizationError: 403 responses
            NotFoundError: 404 responses
            RateLimitError: 429 responses (will be retried automatically)
            ServerError: 5xx responses (will be retried automatically)
            OMAPIError: Other error responses
        """
        # Wrap the actual request in retry decorator
        @self._retry_decorator
        def _do_request():
            url = self._build_url(path)
            headers = self._build_headers(extra_headers)
            
            client = self._get_client()
            
            try:
                response = client.request(
                    method=method.value,
                    url=url,
                    params=params,
                    json=json_data,
                    headers=headers
                )
                return self._handle_response(response, method.value, path)
            
            except httpx.ProxyError as e:
                raise ProxyError(f"Failed to connect to SDM proxy: {e}")
            
            except httpx.ConnectError as e:
                raise ProxyError(f"Connection to SDM proxy failed: {e}")
            
            except httpx.TimeoutException as e:
                # This will be retried by tenacity
                raise
        
        try:
            return _do_request()
        except RetryError as e:
            # All retries exhausted
            raise OMAPIError(f"Request failed after all retry attempts: {e.last_attempt.exception()}")
    
    # Convenience methods for common HTTP verbs
    
    def get(
        self,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        **kwargs
    ) -> APIResponse:
        """
        Make a GET request.
        
        Used for: Listing assets, fetching single assets, searching.
        """
        return self.request(HTTPMethod.GET, path, params=params, **kwargs)
    
    def post(
        self,
        path: str,
        json_data: Any,
        **kwargs
    ) -> APIResponse:
        """
        Make a POST request.
        
        Used for: Creating new assets (though less common via this agent).
        """
        return self.request(HTTPMethod.POST, path, json_data=json_data, **kwargs)
    
    def put(
        self,
        path: str,
        json_data: Any,
        **kwargs
    ) -> APIResponse:
        """
        Make a PUT request.
        
        OM PUT Semantics:
        - PUT replaces the ENTIRE entity with the provided data
        - All fields not in the request body are removed/reset
        - Use PATCH for partial updates (preferred for enrichment)
        """
        return self.request(HTTPMethod.PUT, path, json_data=json_data, **kwargs)
    
    def patch(
        self,
        path: str,
        json_data: Any,
        extra_headers: Optional[Dict[str, str]] = None,
        **kwargs
    ) -> APIResponse:
        """
        Make a PATCH request for partial updates.
        
        OM PATCH Semantics:
        - Uses JSON Patch format (RFC 6902)
        - Only specified fields are modified
        - Request body is an array of patch operations:
          [
            {"op": "add", "path": "/description", "value": "My description"},
            {"op": "add", "path": "/tags/0", "value": {"tagFQN": "PII.Sensitive"}}
          ]
        
        Patch Operations:
        - "add": Add a value (or replace if exists)
        - "remove": Remove a value
        - "replace": Replace existing value
        - "move": Move a value from one path to another
        - "copy": Copy a value
        - "test": Test that a value equals expected (for conditional updates)
        
        This is the PREFERRED method for enrichment as it:
        1. Only touches the fields you specify
        2. Doesn't accidentally overwrite other metadata
        3. Is more efficient (smaller payloads)
        """
        # OM requires this content type for JSON Patch
        headers = extra_headers or {}
        headers["Content-Type"] = "application/json-patch+json"
        
        return self.request(HTTPMethod.PATCH, path, json_data=json_data, extra_headers=headers, **kwargs)
    
    def delete(
        self,
        path: str,
        **kwargs
    ) -> APIResponse:
        """
        Make a DELETE request.
        
        Used for: Removing assets (use with caution!).
        """
        return self.request(HTTPMethod.DELETE, path, **kwargs)
    
    def close(self):
        """Close the underlying HTTP client."""
        if self._client:
            self._client.close()
            self._client = None
    
    def __enter__(self):
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False


def create_client(config: AgentConfig, logger: Optional[EnrichmentLogger] = None) -> ProxyAwareClient:
    """Factory function to create a configured ProxyAwareClient."""
    return ProxyAwareClient(config, logger)
