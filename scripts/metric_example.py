"""Example script demonstrating how to use `OpenMetadataMetricAccess`.

Run (after setting env and activating venv):

    python scripts/metric_example.py

This is a safe example: it first checks for existence and only prints the
create/patch payloads unless you uncomment the actual create/patch calls.
"""

from pathlib import Path
import sys

# Allow running this file directly via: python scripts/metric_example.py
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.openmetadata_metrics import OpenMetadataMetricAccess


def main():
    om = OpenMetadataMetricAccess.from_env()
    try:
        name = "example_metric"
        try:
            existing = om.get_metric(name)
        except Exception as exc:
            print("Failed to query OpenMetadata metric endpoint.")
            print(f"Error: {exc}")
            print("Hint: configure SSL/proxy settings in .env (e.g., SDM_SSL_CA_BUNDLE or SDM_SSL_VERIFY=false for local testing).")
            return
        print("Existing metric:", existing)

        body = {
            "name": name,
            "displayName": "Example Metric",
            "description": "Metric created by example script",
            # Add other Metric fields expected by your OM deployment
        }

        if not existing:
            print("Would create metric with body:", body)
            # To actually create, uncomment:
            # created = om.create_metric(body)
            # print("Created:", created)
        else:
            ops = [{"op": "add", "path": "/description", "value": "Updated description from example"}]
            print("Would patch metric with operations:", ops)
            # To actually patch, uncomment:
            # patched = om.patch_metric(name, ops)
            # print("Patched:", patched)
    finally:
        om.close()


if __name__ == "__main__":
    main()
