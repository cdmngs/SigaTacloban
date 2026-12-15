from sqlalchemy import inspect
from fastapi import HTTPException, status
from sqlalchemy.orm import Session


def require_ml_tables(db: Session) -> None:
    required = {
        "ml_runs",
        "ml_model_versions",
        "ml_predictions",
        "weather_history_cache",
    }
    existing = set(inspect(db.get_bind()).get_table_names())
    if not required.issubset(existing):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error": {
                    "code": "ML_TABLES_NOT_MIGRATED",
                    "message": "ML tables are not migrated; run scripts/migrate.py",
                }
            },
        )
