"""Human-readable per-table progress logging."""

from __future__ import annotations

import threading
from pathlib import Path


class TableProgressLog:
    """Append one readable block for every processed table."""

    def __init__(self, path: str | Path | None):
        self._path = Path(path).expanduser() if path else None
        self._lock = threading.Lock()

    def record(
        self,
        *,
        table_fqn: str,
        parsed_columns: int,
        matched_columns: int,
        operations_applied: int,
        errors: int,
        operations_planned: int | None = None,
        dry_run: bool | None = None,
    ) -> None:
        if not self._path:
            return

        lines = [
            f"Table name: {table_fqn}\n"
            f"    - Parsed columns: {parsed_columns}\n"
            f"    - Matched columns: {matched_columns}\n"
        ]
        if operations_planned is not None:
            lines.append(f"    - Operations planned: {operations_planned}\n")
        lines.append(f"    - Operations applied: {operations_applied}\n")
        if dry_run is not None:
            lines.append(f"    - Dry run: {dry_run}\n")
        lines.append(f"    - Errors: {errors}\n\n")
        block = "".join(lines)

        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a") as handle:
                handle.write(block)
