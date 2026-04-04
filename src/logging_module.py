"""
OpenMetadata Enrichment Agent - Structured Logging Module
==========================================================

Provides JSON-formatted audit logging for all enrichment operations.
Each log entry includes structured fields for easy parsing and analysis.

Log Fields:
- timestamp: ISO 8601 format
- level: DEBUG, INFO, WARNING, ERROR, CRITICAL
- event: Canonical event name (e.g., "asset_enriched", "api_error")
- asset_fqn: Fully Qualified Name of the affected asset
- asset_type: Entity type (table, dashboard, etc.)
- operation: Specific enrichment operation performed
- status: success, failure, skipped
- details: Additional context as nested object
- error: Error details if status=failure
- duration_ms: Operation duration in milliseconds
"""

import logging
import json
import sys
from datetime import datetime, timezone
from typing import Optional, Dict, Any
from pathlib import Path
from dataclasses import dataclass, field, asdict
from contextlib import contextmanager
import time
import traceback

from pythonjsonlogger import json as jsonlogger

from .config import LoggingConfig


@dataclass
class EnrichmentLogRecord:
    """
    Structured log record for enrichment operations.
    
    All enrichment actions produce one of these records for auditability.
    The record captures what was done, to which asset, and whether it succeeded.
    """
    
    # When the event occurred
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    
    # Canonical event name for filtering/alerting
    event: str = ""
    
    # Asset identification
    asset_fqn: Optional[str] = None  # Fully Qualified Name
    asset_type: Optional[str] = None  # table, dashboard, pipeline, etc.
    asset_id: Optional[str] = None   # UUID
    
    # Operation details
    operation: Optional[str] = None  # add_description, add_tag, set_owner, etc.
    status: str = "success"  # success, failure, skipped
    
    # Operation metadata
    field_name: Optional[str] = None  # Which field was modified
    old_value: Optional[Any] = None   # Previous value (for auditing)
    new_value: Optional[Any] = None   # New value set
    
    # Error information
    error_type: Optional[str] = None
    error_message: Optional[str] = None
    error_traceback: Optional[str] = None
    
    # Performance tracking
    duration_ms: Optional[float] = None
    
    # Request/response details (for debugging)
    http_method: Optional[str] = None
    http_path: Optional[str] = None
    http_status_code: Optional[int] = None
    
    # Additional context
    details: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary, removing None values for cleaner output."""
        data = asdict(self)
        return {k: v for k, v in data.items() if v is not None and v != {} and v != ""}


class StructuredJsonFormatter(jsonlogger.JsonFormatter):
    """
    Custom JSON formatter that merges our structured fields with standard logging.
    
    Ensures all log output is valid JSON for ingestion by log aggregators
    (Splunk, ELK, Datadog, etc.)
    """
    
    def add_fields(self, log_record: Dict, record: logging.LogRecord, message_dict: Dict):
        """Add standard fields and merge with any extra structured data."""
        super().add_fields(log_record, record, message_dict)
        
        # Ensure timestamp is ISO format
        log_record['timestamp'] = datetime.now(timezone.utc).isoformat()
        log_record['level'] = record.levelname
        log_record['logger'] = record.name
        
        # If the message is an EnrichmentLogRecord, flatten it
        if hasattr(record, 'enrichment_record'):
            enrichment_data = record.enrichment_record.to_dict()
            log_record.update(enrichment_data)


class EnrichmentLogger:
    """
    High-level logging interface for enrichment operations.
    
    Usage:
        logger = EnrichmentLogger.setup(config.logging)
        
        # Log an enrichment action
        logger.log_enrichment(
            event="description_added",
            asset_fqn="default.analytics.user_events",
            asset_type="table",
            operation="add_description"
        )
        
        # Use context manager for timing
        with logger.operation_context("add_tag", asset_fqn="...") as ctx:
            # perform operation
            ctx.set_result(success=True)
    """
    
    def __init__(self, logger: logging.Logger, config: LoggingConfig):
        self._logger = logger
        self._config = config
    
    @classmethod
    def setup(cls, config: LoggingConfig) -> 'EnrichmentLogger':
        """
        Configure and return the enrichment logger.
        
        Sets up both console and optional file handlers with JSON formatting.
        """
        logger = logging.getLogger('om_enrichment_agent')
        logger.setLevel(getattr(logging, config.level.upper()))
        logger.handlers.clear()  # Remove any existing handlers
        
        # Create formatter based on config
        if config.format == 'json':
            formatter = StructuredJsonFormatter(
                '%(timestamp)s %(level)s %(name)s %(message)s'
            )
        else:
            # Plain text format for development
            formatter = logging.Formatter(
                '%(asctime)s | %(levelname)-8s | %(name)s | %(message)s'
            )
        
        # Console handler (always enabled)
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setFormatter(formatter)
        logger.addHandler(console_handler)
        
        # File handler (if configured)
        if config.file_path:
            # Ensure directory exists
            log_path = Path(config.file_path)
            log_path.parent.mkdir(parents=True, exist_ok=True)
            
            file_handler = logging.FileHandler(config.file_path)
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)
        
        return cls(logger, config)
    
    def _log(self, level: int, record: EnrichmentLogRecord):
        """Internal method to emit a structured log record."""
        # Create a LogRecord with the enrichment data attached
        extra = {'enrichment_record': record}
        
        # Use the event name as the message for text format
        message = record.event or "enrichment_operation"
        if record.asset_fqn:
            message = f"{message} | {record.asset_fqn}"
        
        self._logger.log(level, message, extra=extra)
    
    def log_enrichment(
        self,
        event: str,
        asset_fqn: Optional[str] = None,
        asset_type: Optional[str] = None,
        operation: Optional[str] = None,
        status: str = "success",
        **kwargs
    ):
        """
        Log an enrichment operation.
        
        Args:
            event: Canonical event name (e.g., "tag_added", "owner_set")
            asset_fqn: Fully Qualified Name of the asset
            asset_type: Entity type (table, dashboard, etc.)
            operation: Operation performed
            status: success, failure, or skipped
            **kwargs: Additional fields (old_value, new_value, etc.)
        """
        record = EnrichmentLogRecord(
            event=event,
            asset_fqn=asset_fqn,
            asset_type=asset_type,
            operation=operation,
            status=status,
            **kwargs
        )
        
        level = logging.INFO if status == "success" else logging.WARNING
        if status == "failure":
            level = logging.ERROR
        
        self._log(level, record)
    
    def log_error(
        self,
        event: str,
        error: Exception,
        asset_fqn: Optional[str] = None,
        asset_type: Optional[str] = None,
        include_traceback: bool = True,
        **kwargs
    ):
        """
        Log an error with full context.
        
        Args:
            event: Error event name (e.g., "api_error", "auth_failure")
            error: The exception that occurred
            asset_fqn: Asset being processed when error occurred
            include_traceback: Whether to include full traceback
        """
        record = EnrichmentLogRecord(
            event=event,
            asset_fqn=asset_fqn,
            asset_type=asset_type,
            status="failure",
            error_type=type(error).__name__,
            error_message=str(error),
            error_traceback=traceback.format_exc() if include_traceback else None,
            **kwargs
        )
        self._log(logging.ERROR, record)
    
    def log_api_call(
        self,
        method: str,
        path: str,
        status_code: int,
        duration_ms: float,
        success: bool = True,
        error: Optional[str] = None
    ):
        """Log an API call for debugging and performance tracking."""
        record = EnrichmentLogRecord(
            event="api_call",
            http_method=method.upper(),
            http_path=path,
            http_status_code=status_code,
            duration_ms=duration_ms,
            status="success" if success else "failure",
            error_message=error
        )
        level = logging.DEBUG if success else logging.WARNING
        self._log(level, record)
    
    def log_discovery(
        self,
        asset_type: str,
        count: int,
        page: Optional[int] = None,
        total: Optional[int] = None
    ):
        """Log asset discovery progress."""
        record = EnrichmentLogRecord(
            event="assets_discovered",
            asset_type=asset_type,
            details={
                "count": count,
                "page": page,
                "total": total
            }
        )
        self._log(logging.INFO, record)
    
    def log_run_start(self, config_summary: Dict[str, Any]):
        """Log the start of an enrichment run."""
        record = EnrichmentLogRecord(
            event="enrichment_run_started",
            details=config_summary
        )
        self._log(logging.INFO, record)
    
    def log_run_complete(
        self,
        assets_processed: int,
        enrichments_applied: int,
        errors: int,
        duration_seconds: float
    ):
        """Log the completion of an enrichment run."""
        record = EnrichmentLogRecord(
            event="enrichment_run_completed",
            status="success" if errors == 0 else "partial",
            details={
                "assets_processed": assets_processed,
                "enrichments_applied": enrichments_applied,
                "errors_encountered": errors,
                "duration_seconds": round(duration_seconds, 2)
            }
        )
        self._log(logging.INFO, record)
    
    @contextmanager
    def operation_context(
        self,
        operation: str,
        asset_fqn: Optional[str] = None,
        asset_type: Optional[str] = None
    ):
        """
        Context manager for timing and logging operations.
        
        Usage:
            with logger.operation_context("add_tag", asset_fqn="...") as ctx:
                # perform operation
                result = api.add_tag(...)
                ctx.set_new_value(result)
        """
        ctx = OperationContext(
            logger=self,
            operation=operation,
            asset_fqn=asset_fqn,
            asset_type=asset_type
        )
        start_time = time.perf_counter()
        try:
            yield ctx
        except Exception as e:
            ctx.set_error(e)
            raise
        finally:
            duration_ms = (time.perf_counter() - start_time) * 1000
            ctx.finalize(duration_ms)


@dataclass
class OperationContext:
    """Context for tracking operation status within a with block."""
    
    logger: 'EnrichmentLogger'
    operation: str
    asset_fqn: Optional[str]
    asset_type: Optional[str]
    
    _status: str = "success"
    _old_value: Any = None
    _new_value: Any = None
    _error: Optional[Exception] = None
    _details: Dict[str, Any] = field(default_factory=dict)
    
    def set_old_value(self, value: Any):
        self._old_value = value
    
    def set_new_value(self, value: Any):
        self._new_value = value
    
    def set_error(self, error: Exception):
        self._error = error
        self._status = "failure"
    
    def set_skipped(self, reason: str = ""):
        self._status = "skipped"
        self._details['skip_reason'] = reason
    
    def add_detail(self, key: str, value: Any):
        self._details[key] = value
    
    def finalize(self, duration_ms: float):
        """Emit the final log record for this operation."""
        if self._error:
            self.logger.log_error(
                event=f"{self.operation}_failed",
                error=self._error,
                asset_fqn=self.asset_fqn,
                asset_type=self.asset_type,
                duration_ms=duration_ms
            )
        else:
            self.logger.log_enrichment(
                event=f"{self.operation}_{'completed' if self._status == 'success' else 'skipped'}",
                asset_fqn=self.asset_fqn,
                asset_type=self.asset_type,
                operation=self.operation,
                status=self._status,
                old_value=self._old_value,
                new_value=self._new_value,
                duration_ms=duration_ms,
                details=self._details if self._details else None
            )


# Create a module-level logger instance for convenience
_default_logger: Optional[EnrichmentLogger] = None


def get_logger() -> EnrichmentLogger:
    """Get the global enrichment logger instance."""
    global _default_logger
    if _default_logger is None:
        # Create with default config if not initialized
        _default_logger = EnrichmentLogger.setup(LoggingConfig())
    return _default_logger


def initialize_logger(config: LoggingConfig) -> EnrichmentLogger:
    """Initialize the global logger with specific configuration."""
    global _default_logger
    _default_logger = EnrichmentLogger.setup(config)
    return _default_logger
