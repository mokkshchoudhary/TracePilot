from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from tracepilot_api.db import get_db

router = APIRouter(tags=["health"])


@router.get("/health/live", operation_id="health_live")
def live():
    return {"status": "live"}


@router.get("/health/ready", operation_id="health_ready")
def ready(db: Session = Depends(get_db)):  # noqa: B008
    try:
        db.execute(text("SELECT 1"))
        cfg = Config("alembic.ini")
        cfg.set_main_option("script_location", "migrations")
        head = ScriptDirectory.from_config(cfg).get_current_head()
        current = MigrationContext.configure(db.connection()).get_current_revision()
        if current != head:
            raise RuntimeError("schema is not current")
        return {"status": "ready"}
    except Exception:
        from fastapi import HTTPException

        raise HTTPException(
            503,
            detail={
                "error": {
                    "code": "unavailable",
                    "message": "Database or schema is unavailable.",
                    "details": [],
                }
            },
        ) from None
