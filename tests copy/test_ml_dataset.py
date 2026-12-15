from __future__ import annotations

from datetime import datetime, date

from app.models import Barangay, Incident
from scripts.build_ml_dataset import build_panel_rows


def test_monthly_panel_excludes_unknown_labels_and_uses_weather(
    db_session_factory,
):
    with db_session_factory() as db:
        barangay = Barangay(name="Brgy. Panel", city="Tacloban City")
        db.add(barangay)
        db.flush()
        db.add_all(
            [
                Incident(
                    incident_id="PANEL-KNOWN-1",
                    barangay_id=barangay.id,
                    incident_datetime_utc=datetime(2024, 1, 10, 12),
                    mock_fields={"cause": True, "severity": True},
                ),
                Incident(
                    incident_id="PANEL-KNOWN-2",
                    barangay_id=barangay.id,
                    incident_datetime_utc=datetime(2024, 1, 20, 12),
                    mock_fields={"cause": True},
                ),
                Incident(
                    incident_id="PANEL-INFERRED",
                    barangay_id=barangay.id,
                    incident_datetime_utc=datetime(2024, 1, 25, 12),
                    mock_fields={"barangay_inferred": True, "cause": True},
                ),
                Incident(
                    incident_id="PANEL-UNKNOWN",
                    barangay_id=barangay.id,
                    incident_datetime_utc=datetime(2024, 2, 10, 12),
                    mock_fields={"barangay_unknown": True},
                ),
                Incident(
                    incident_id="PANEL-UNMAPPED",
                    barangay_id=None,
                    incident_datetime_utc=datetime(2024, 2, 11, 12),
                    mock_fields={"barangay_unresolved": True},
                ),
            ]
        )
        db.commit()
        weather = [
            {
                "year": 2024,
                "month": month,
                "rainfall_total_mm": 1.0,
                "mean_temperature_max_c": 30.0,
                "mean_humidity_pct": 75.0,
                "maximum_wind_kmh": 20.0,
                "rainy_days": 1,
            }
            for month in (1, 2)
        ]

        rows = build_panel_rows(
            db,
            weather,
            date(2024, 1, 1),
            date(2024, 2, 29),
        )

    assert len(rows) == 2
    assert rows[0]["incident_count"] == 2
    assert rows[0]["target"] == 1
    assert rows[1]["incident_count"] == 0
    assert rows[1]["target"] == 0
    assert rows[0]["rainfall_total_mm"] == 1.0
    assert rows[1]["mean_temperature_max_c"] == 30.0
