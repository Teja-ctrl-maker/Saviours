import os
from pathlib import Path

APPROVAL_API_KEY=os.getenv("APPROVAL_API_KEY","").strip()
HITL_EXPOSURE_THRESHOLD=float(os.getenv("HITL_EXPOSURE_THRESHOLD","850000"))
HITL_CONFIDENCE_THRESHOLD=float(os.getenv("HITL_CONFIDENCE_THRESHOLD","0.85"))

volume_path = os.getenv("RAILWAY_VOLUME_MOUNT_PATH")
if volume_path:
    default_database = Path(volume_path) / "supplyguard.db"
elif os.getenv("RAILWAY_ENVIRONMENT_ID"):
    default_database = Path("/tmp/supplyguard-v3.sqlite3")
else:
    default_database = Path("supplyguard.db")

DATABASE_PATH = os.getenv("DATABASE_PATH") or default_database


def database_storage() -> str:
    """Describe where the configured database lives without exposing the path."""
    if not os.getenv("RAILWAY_ENVIRONMENT_ID"):
        return "local"
    if volume_path and Path(DATABASE_PATH).resolve().is_relative_to(Path(volume_path).resolve()):
        return "railway_volume"
    return "deployment_local"
