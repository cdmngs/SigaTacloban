from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
from typing import Any
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Barangay, Incident, Station
from app.routers.incidents import compute_baseline_risk, has_mock_fields, manila_datetime


MANILA = ZoneInfo("Asia/Manila")
UTC = timezone.utc

REPORT_SECTION_LABELS = {
    "executiveSummary": "Executive summary",
    "cityRisk": "City risk overview",
    "highRiskAreas": "Highest-risk barangays",
    "incidentHistory": "Incident history",
    "trends": "Trends",
    "coverage": "Station coverage",
    "mlSummary": "Risk index methodology",
    "weather": "Weather analysis",
    "riskMap": "Risk map snapshot",
    "whatIf": "What-If scenarios",
}

DEFAULT_REPORT_SECTIONS = [
    "executiveSummary",
    "cityRisk",
    "highRiskAreas",
    "incidentHistory",
    "trends",
    "coverage",
    "mlSummary",
]


def last_full_month_range(today: date | None = None) -> tuple[str, str]:
    today = today or datetime.now(MANILA).date()
    current_month_start = date(today.year, today.month, 1)
    last_day = current_month_start - timedelta(days=1)
    first_day = last_day.replace(day=1)
    return first_day.isoformat(), last_day.isoformat()


def _decimal_total(records: list[Incident], field: str) -> str | None:
    if not records or any(getattr(record, field) is None for record in records):
        return None
    total = sum(
        (Decimal(str(getattr(record, field))) for record in records),
        start=Decimal("0"),
    )
    return format(total, ".2f")


def _integer_total(records: list[Incident], field: str) -> int | None:
    if not records or any(getattr(record, field) is None for record in records):
        return None
    return sum(int(getattr(record, field)) for record in records)


def _month_summary(records: list[Incident]) -> list[dict[str, Any]]:
    grouped: dict[str, list[Incident]] = defaultdict(list)
    for record in records:
        local = manila_datetime(record.incident_datetime_utc)
        if local is not None:
            grouped[local.strftime("%Y-%m")].append(record)

    summaries = []
    for month in sorted(grouped):
        month_records = grouped[month]
        injured = _integer_total(month_records, "injured")
        fatalities = _integer_total(month_records, "fatalities")
        summaries.append(
            {
                "month": month,
                "incidentCount": len(month_records),
                "damagePhp": _decimal_total(month_records, "damage_php"),
                "injured": injured,
                "fatalities": fatalities,
                "casualties": (
                    injured + fatalities
                    if injured is not None and fatalities is not None
                    else None
                ),
            }
        )
    return summaries


def build_report_snapshot(
    db: Session,
    settings: dict[str, Any],
    records: list[Incident],
    *,
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    generated_at = generated_at or datetime.now(UTC)
    generated_at = (
        generated_at.replace(tzinfo=UTC)
        if generated_at.tzinfo is None
        else generated_at.astimezone(UTC)
    )
    generated_at_manila = generated_at.astimezone(MANILA)

    area_id = settings.get("areaId")
    selected_area = None
    if area_id not in (None, ""):
        area = db.get(Barangay, int(area_id))
        if area is not None:
            selected_area = {"id": area.id, "name": area.name}
    area_name = selected_area["name"] if selected_area else "All barangays"

    damage_unknown = sum(record.damage_php is None for record in records)
    injured_unknown = sum(record.injured is None for record in records)
    fatalities_unknown = sum(record.fatalities is None for record in records)
    casualty_unknown = sum(
        record.injured is None or record.fatalities is None for record in records
    )
    mock_count = sum(has_mock_fields(record) for record in records)
    injured = _integer_total(records, "injured")
    fatalities = _integer_total(records, "fatalities")

    history = []
    barangay_ids = {
        record.barangay_id for record in records if record.barangay_id is not None
    }
    barangay_names = {
        row.id: row.name
        for row in db.scalars(
            select(Barangay).where(Barangay.id.in_(barangay_ids))
        ).all()
    } if barangay_ids else {}
    ordered_records = sorted(
        records,
        key=lambda record: record.incident_datetime_utc or datetime.min,
        reverse=True,
    )
    for record in ordered_records:
        local = manila_datetime(record.incident_datetime_utc)
        history.append(
            {
                "incidentId": record.incident_id,
                "date": local.strftime("%Y-%m-%d %H:%M") if local else None,
                "barangay": barangay_names.get(record.barangay_id, "Unknown"),
                "fireClass": record.fire_class,
                "alarmStatus": record.alarm_status,
                "injured": record.injured,
                "fatalities": record.fatalities,
                "damagePhp": (
                    format(Decimal(str(record.damage_php)), ".2f")
                    if record.damage_php is not None
                    else None
                ),
                "containsMockFields": has_mock_fields(record),
            }
        )

    baseline = compute_baseline_risk(db)
    risk_items = [
        {
            "barangayId": item["barangay_id"],
            "barangay": item["barangay"],
            "riskIndex": item["risk_index"],
            "incidentCount": item["incident_count"],
            "reason": item["reason"],
        }
        for item in baseline["items"]
        if item["risk_index"] is not None
        and (
            selected_area is None
            or item["barangayId"] == selected_area["id"]
        )
    ]
    risk_items.sort(
        key=lambda item: (-item["riskIndex"], item["barangay"].casefold())
    )
    computed_scores = [item["riskIndex"] for item in risk_items]
    average_risk = (
        round(sum(computed_scores) / len(computed_scores), 2)
        if computed_scores
        else None
    )
    scored_count = sum(item["risk_index"] is not None for item in baseline["items"])
    barangay_count = len(baseline["items"])
    selected_risk = next(
        (
            item
            for item in baseline["items"]
            if selected_area and item["barangay_id"] == selected_area["id"]
        ),
        None,
    )
    baseline_window = baseline["analysis_window"]
    risk_basis = (
        f"Based on {selected_risk['incident_count'] if selected_risk else sum(item['incident_count'] for item in baseline['items'])} "
        f"incidents, {baseline_window['start_year']}-{baseline_window['end_year']}."
    )

    station_count = db.scalar(select(func.count()).select_from(Station)) or 0
    monthly_trends = _month_summary(records)
    window_start = settings.get("dateStart") or None
    window_end = settings.get("dateEnd") or None
    if window_start and window_end:
        window_label = f"{window_start} through {window_end} (Asia/Manila)"
    elif window_start:
        window_label = f"From {window_start} (Asia/Manila)"
    elif window_end:
        window_label = f"Through {window_end} (Asia/Manila)"
    else:
        window_label = "All available dates (Asia/Manila)"

    section_status = {
        "executiveSummary": {
            "available": bool(records),
            "reason": None if records else "No incidents are recorded in this report window.",
        },
        "cityRisk": {
            "available": bool(computed_scores),
            "reason": (
                None
                if computed_scores
                else (
                    selected_risk["reason"]
                    if selected_risk and selected_risk["reason"]
                    else "No barangays have a computed baseline risk index."
                )
            ),
        },
        "highRiskAreas": {
            "available": bool(risk_items),
            "reason": None if risk_items else "No barangays have enough incident data to rank.",
        },
        "incidentHistory": {
            "available": bool(records),
            "reason": None if records else "No incidents are recorded in this report window.",
        },
        "trends": {
            "available": bool(monthly_trends),
            "reason": (
                None
                if monthly_trends
                else "No dated incidents are available for this report window."
            ),
        },
        "coverage": {
            "available": False,
            "reason": (
                "No fire stations are configured in the database."
                if station_count == 0
                else "Validated station response-area data is not available."
            ),
        },
        "mlSummary": {
            "available": False,
            "reason": "No evaluated model metrics are stored.",
        },
        "weather": {
            "available": False,
            "reason": "Weather observations are not stored as a report-window snapshot.",
        },
        "riskMap": {
            "available": False,
            "reason": "A map image is not available in the report snapshot.",
        },
        "whatIf": {
            "available": False,
            "reason": "No What-If scenario data was selected for this report.",
        },
    }

    return {
        "version": 1,
        "generatedAt": generated_at_manila.isoformat(),
        "title": settings["title"],
        "settings": settings,
        "window": {
            "startDate": window_start,
            "endDate": window_end,
            "label": window_label,
            "timeZone": "Asia/Manila",
        },
        "area": selected_area or {"id": None, "name": area_name},
        "summary": {
            "incidentCount": len(records),
            "totalDamagePhp": _decimal_total(records, "damage_php"),
            "damageUnknownCount": damage_unknown,
            "totalInjured": injured,
            "injuredUnknownCount": injured_unknown,
            "totalFatalities": fatalities,
            "fatalitiesUnknownCount": fatalities_unknown,
            "totalCasualties": (
                injured + fatalities
                if injured is not None and fatalities is not None
                else None
            ),
            "casualtyUnknownCount": casualty_unknown,
            "mockIncidentCount": mock_count,
            "includesMockFields": mock_count > 0,
        },
        "cityRisk": {
            "available": bool(computed_scores),
            "averageRiskIndex": average_risk,
            "scoredBarangayCount": scored_count,
            "barangayCount": barangay_count,
            "analysisWindow": baseline_window,
            "basis": risk_basis,
            "selectedArea": (
                {
                    "barangay": selected_risk["barangay"],
                    "riskIndex": selected_risk["risk_index"],
                    "incidentCount": selected_risk["incident_count"],
                    "reason": selected_risk["reason"],
                }
                if selected_risk
                else None
            ),
        },
        "highRiskAreas": {
            "items": risk_items[:10],
            "basis": risk_basis,
        },
        "incidentHistory": {"items": history},
        "trends": {
            "byMonth": monthly_trends,
            "undatedIncidentCount": sum(
                record.incident_datetime_utc is None for record in records
            ),
        },
        "sectionStatus": section_status,
    }


def _text(value: Any) -> str:
    if value is None or value == "":
        return "—"
    return escape(str(value))


def _table(rows: list[list[Any]], widths: list[float], styles) -> LongTable:
    wrapped = [
        [
            Paragraph(_text(cell), styles["table_header"] if row_index == 0 else styles["table_cell"])
            for cell in row
        ]
        for row_index, row in enumerate(rows)
    ]
    table = LongTable(wrapped, colWidths=widths, repeatRows=1, hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#14324b")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#dbe3e8")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f5f8fa")]),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return table


def render_report_pdf(snapshot: dict[str, Any]) -> bytes:
    buffer = BytesIO()
    includes_mock_fields = snapshot["summary"]["includesMockFields"]
    generated_label = datetime.fromisoformat(snapshot["generatedAt"]).strftime(
        "%d %b %Y, %H:%M"
    )
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=16 * mm,
        leftMargin=16 * mm,
        topMargin=22 * mm,
        bottomMargin=(24 if includes_mock_fields else 18) * mm,
        title=snapshot["title"],
        author="Bureau of Fire Protection - Tacloban City",
    )

    styles = getSampleStyleSheet()
    styles.add(
        ParagraphStyle(
            name="ReportTitle",
            parent=styles["Title"],
            fontName="Helvetica-Bold",
            fontSize=20,
            leading=25,
            textColor=colors.HexColor("#14324b"),
            alignment=TA_CENTER,
            spaceAfter=12,
        )
    )
    styles.add(
        ParagraphStyle(
            name="ReportSection",
            parent=styles["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=13,
            leading=17,
            textColor=colors.HexColor("#156b69"),
            spaceBefore=11,
            spaceAfter=7,
            keepWithNext=True,
        )
    )
    styles.add(
        ParagraphStyle(
            name="ReportBody",
            parent=styles["BodyText"],
            fontName="Helvetica",
            fontSize=9,
            leading=13,
            spaceAfter=5,
        )
    )
    styles.add(
        ParagraphStyle(
            name="ReportSmall",
            parent=styles["BodyText"],
            fontName="Helvetica",
            fontSize=7,
            leading=9,
            textColor=colors.HexColor("#52616b"),
        )
    )
    styles.add(
        ParagraphStyle(
            name="table_cell",
            parent=styles["BodyText"],
            fontName="Helvetica",
            fontSize=7,
            leading=9,
        )
    )
    styles.add(
        ParagraphStyle(
            name="table_header",
            parent=styles["BodyText"],
            fontName="Helvetica-Bold",
            fontSize=7,
            leading=9,
            textColor=colors.white,
        )
    )

    summary = snapshot["summary"]
    story = [
        Paragraph("BUREAU OF FIRE PROTECTION · TACLOBAN CITY", styles["ReportSmall"]),
        Spacer(1, 3 * mm),
        Paragraph(_text(snapshot["title"]), styles["ReportTitle"]),
        Paragraph(f"Reporting period: {_text(snapshot['window']['label'])}", styles["ReportBody"]),
        Paragraph(f"Area: {_text(snapshot['area']['name'])}", styles["ReportBody"]),
        Paragraph(f"Generated: {_text(generated_label)} Asia/Manila", styles["ReportSmall"]),
        Spacer(1, 5 * mm),
    ]

    for section in snapshot["settings"]["sections"]:
        status = snapshot["sectionStatus"].get(section)
        if status is None:
            continue
        label = REPORT_SECTION_LABELS.get(section, section)
        story.append(Paragraph(_text(label), styles["ReportSection"]))
        if not status["available"]:
            story.append(
                Paragraph(
                    f"<b>No data available.</b> {_text(status['reason'])}",
                    styles["ReportBody"],
                )
            )
            continue

        if section == "executiveSummary":
            damage = (
                f"PHP {Decimal(summary['totalDamagePhp']):,.2f}"
                if summary["totalDamagePhp"] is not None
                else f"Unknown ({summary['damageUnknownCount']} incident records)"
            )
            casualties = (
                str(summary["totalCasualties"])
                if summary["totalCasualties"] is not None
                else f"Unknown ({summary['casualtyUnknownCount']} incident records)"
            )
            story.append(
                Paragraph(
                    f"This report covers {summary['incidentCount']} recorded incidents "
                    f"for {_text(snapshot['area']['name'])}. Reported damage is {damage}; "
                    f"reported casualties are {casualties}. Unknown values are not counted as zero.",
                    styles["ReportBody"],
                )
            )
        elif section == "cityRisk":
            risk = snapshot["cityRisk"]
            value = (
                f"{risk['averageRiskIndex']:.2f}"
                if risk["averageRiskIndex"] is not None
                else "—"
            )
            risk_label = (
                f"Selected barangay baseline risk index: "
                f"{risk['selectedArea']['riskIndex'] if risk['selectedArea']['riskIndex'] is not None else '—'}."
                if risk["selectedArea"]
                else f"City average baseline risk index: {value}."
            )
            story.append(
                Paragraph(
                    f"{_text(risk_label)} "
                    f"{risk['scoredBarangayCount']} of {risk['barangayCount']} barangays "
                    f"have a computed score. { _text(risk['basis']) }",
                    styles["ReportBody"],
                )
            )
            if risk["selectedArea"]:
                selected = risk["selectedArea"]
                story.append(
                    Paragraph(
                        f"Selected barangay: {_text(selected['barangay'])}; risk index "
                        f"{selected['riskIndex'] if selected['riskIndex'] is not None else '—'}; "
                        f"based on {selected['incidentCount']} incidents.",
                        styles["ReportBody"],
                    )
                )
        elif section == "highRiskAreas":
            rows = [["Barangay", "Risk index", "Incidents"]]
            rows.extend(
                [
                    [item["barangay"], f"{item['riskIndex']:.2f}", item["incidentCount"]]
                    for item in snapshot["highRiskAreas"]["items"]
                ]
            )
            story.append(_table(rows, [85 * mm, 35 * mm, 45 * mm], styles))
            story.append(Paragraph(_text(snapshot["highRiskAreas"]["basis"]), styles["ReportSmall"]))
        elif section == "incidentHistory":
            rows = [["Incident", "Date (Manila)", "Barangay", "Class", "Injured", "Fatalities", "Damage PHP"]]
            rows.extend(
                [
                    [
                        item["incidentId"],
                        item["date"],
                        item["barangay"],
                        item["fireClass"],
                        item["injured"],
                        item["fatalities"],
                        item["damagePhp"],
                    ]
                    for item in snapshot["incidentHistory"]["items"]
                ]
            )
            story.append(
                _table(
                    rows,
                    [25 * mm, 30 * mm, 38 * mm, 22 * mm, 15 * mm, 17 * mm, 31 * mm],
                    styles,
                )
            )
        elif section == "trends":
            rows = [["Month", "Incidents", "Damage PHP", "Casualties"]]
            rows.extend(
                [
                    [
                        item["month"],
                        item["incidentCount"],
                        item["damagePhp"],
                        item["casualties"],
                    ]
                    for item in snapshot["trends"]["byMonth"]
                ]
            )
            story.append(_table(rows, [42 * mm, 35 * mm, 55 * mm, 35 * mm], styles))
            if snapshot["trends"]["undatedIncidentCount"]:
                story.append(
                    Paragraph(
                        f"{snapshot['trends']['undatedIncidentCount']} incidents have no date "
                        "and are excluded from the monthly trend.",
                        styles["ReportSmall"],
                    )
                )

    def draw_page(canvas, doc):
        canvas.saveState()
        width, height = A4
        canvas.setStrokeColor(colors.HexColor("#dbe3e8"))
        canvas.setLineWidth(0.5)
        canvas.line(16 * mm, height - 15 * mm, width - 16 * mm, height - 15 * mm)
        canvas.setFont("Helvetica-Bold", 8)
        canvas.setFillColor(colors.HexColor("#14324b"))
        canvas.drawString(16 * mm, height - 11 * mm, "SIGATACLOBAN · FIRE RISK REPORT")
        canvas.setStrokeColor(colors.HexColor("#dbe3e8"))
        canvas.line(16 * mm, 16 * mm, width - 16 * mm, 16 * mm)
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#52616b"))
        canvas.drawString(
            16 * mm,
            11 * mm,
            f"Generated {generated_label} Asia/Manila",
        )
        canvas.drawRightString(width - 16 * mm, 11 * mm, f"Page {doc.page}")
        if includes_mock_fields:
            canvas.setFont("Helvetica-Bold", 7)
            canvas.drawString(
                16 * mm,
                6 * mm,
                "Data note: One or more included incident records contain fields marked as mock.",
            )
        canvas.restoreState()

    document.build(story, onFirstPage=draw_page, onLaterPages=draw_page)
    return buffer.getvalue()
