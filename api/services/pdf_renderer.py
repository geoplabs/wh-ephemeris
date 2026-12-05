"""PDF rendering helpers for reports."""

import os
import re
import logging
from pathlib import Path
from typing import Dict, Any, List, Optional

from .pdf_generation import render_html_to_pdf, render_template_html, render_template_to_pdf
from .report_editorial_quality import audit_rendered_pdf_advisory

logger = logging.getLogger(__name__)

CAREER_PDF_RENDERER_ENV = "CAREER_PDF_RENDERER"
CAREER_PDF_RENDERERS = {"reportlab", "weasyprint"}


def get_career_pdf_renderer() -> str:
    """Return the configured career PDF backend; ReportLab is the release default."""
    renderer = os.getenv(CAREER_PDF_RENDERER_ENV, "reportlab").strip().lower()
    if renderer not in CAREER_PDF_RENDERERS:
        allowed = ", ".join(sorted(CAREER_PDF_RENDERERS))
        raise ValueError(
            f"Invalid {CAREER_PDF_RENDERER_ENV}={renderer!r}; expected one of: {allowed}"
        )
    return renderer

# Optional feature switch for the legacy ReportLab fallbacks on non-career paths.
USE_WEASY = os.getenv("USE_WEASY", "true").lower() == "true"
if USE_WEASY:  # pragma: no cover - optional dependency
    try:
        import weasyprint  # noqa: F401
        HAVE_WEASY = True
    except Exception:  # pragma: no cover
        HAVE_WEASY = False
else:  # pragma: no cover - legacy ReportLab fallback
    HAVE_WEASY = False


def _safe_branding(branding: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Return branding with a CSS-safe primary color for HTML PDF templates."""
    clean = dict(branding or {})
    primary_hex = clean.get("primary_hex")
    if not isinstance(primary_hex, str) or not re.fullmatch(
        r"#[0-9a-fA-F]{6}", primary_hex.strip()
    ):
        primary_hex = "#C53030"
    clean["primary_hex"] = primary_hex.strip()
    return clean


def _render_story_yearly(out_path: Path, payload: Dict[str, Any]) -> None:
    """Render an interpreted yearly report using ReportLab fallback."""

    from reportlab.lib.pagesizes import A4  # type: ignore
    from reportlab.pdfgen import canvas  # type: ignore
    from reportlab.lib.units import cm  # type: ignore
    import textwrap

    report = payload.get("report") or {}
    meta = report.get("meta") or {}
    year = meta.get("year") or meta.get("target_year") or "Yearly Forecast"
    generated_at = payload.get("generated_at")

    def draw_wrapped(cvs: Any, text: str, x: float, y: float, width: float, leading: float = 12) -> float:
        cvs.setFont("Helvetica", 10)
        lines = []
        for paragraph in filter(None, (text or "").split("\n")):
            lines.extend(textwrap.wrap(paragraph, width=int(width / 5)))
            lines.append("")
        for line in lines:
            cvs.drawString(x, y, line)
            y -= leading
        return y

    c = canvas.Canvas(str(out_path), pagesize=A4)
    W, H = A4
    c.setTitle(f"{year} Story Report")

    # Cover / header
    c.setFont("Helvetica-Bold", 18)
    c.drawString(2 * cm, H - 2 * cm, f"{year} Story-Level Forecast")
    profile = meta.get("profile_name") or meta.get("user_id")
    if profile:
        c.setFont("Helvetica", 12)
        c.drawString(2 * cm, H - 3 * cm, f"For: {profile}")
    if generated_at:
        c.setFont("Helvetica", 10)
        c.drawString(2 * cm, H - 3.8 * cm, f"Generated: {generated_at}")

    c.showPage()

    # Year at a glance
    yag = report.get("year_at_glance") or {}
    c.setFont("Helvetica-Bold", 16)
    c.drawString(2 * cm, H - 2 * cm, "Year at a Glance")
    y = H - 3 * cm
    commentary = yag.get("commentary") or "Stay curious and steady throughout the year."
    y = draw_wrapped(c, commentary, 2 * cm, y, W - 4 * cm)
    c.setFont("Helvetica-Bold", 12)
    c.drawString(2 * cm, y, "Top Events")
    y -= 0.4 * cm
    c.setFont("Helvetica", 10)
    for ev in yag.get("top_events", [])[:6]:
        summary = ev.get("summary") or "Key turning point"
        c.drawString(2 * cm, y, f"- {ev.get('date') or ''} {ev.get('title')}: {summary}")
        y -= 0.45 * cm
        if y < 3 * cm:
            c.showPage()
            y = H - 2 * cm

    # Eclipses & Lunations
    c.showPage()
    c.setFont("Helvetica-Bold", 16)
    c.drawString(2 * cm, H - 2 * cm, "Eclipses & Lunations")
    y = H - 3 * cm
    for ec in report.get("eclipses_and_lunations", [])[:10]:
        c.setFont("Helvetica-Bold", 11)
        c.drawString(2 * cm, y, f"{ec.get('date')}: {ec.get('kind')}")
        y -= 0.35 * cm
        y = draw_wrapped(c, ec.get("guidance") or "Reflect and stay grounded.", 2 * cm, y, W - 4 * cm)
        y -= 0.2 * cm
        if y < 3 * cm:
            c.showPage()
            y = H - 2 * cm

    # Monthly sections
    for month in report.get("months", [])[:12]:
        c.showPage()
        c.setFont("Helvetica-Bold", 16)
        c.drawString(2 * cm, H - 2 * cm, str(month.get("month")))
        y = H - 3 * cm

        y = draw_wrapped(c, "Overview: " + (month.get("overview") or ""), 2 * cm, y, W - 4 * cm)
        y = draw_wrapped(c, "Career & Finance: " + (month.get("career_and_finance") or ""), 2 * cm, y, W - 4 * cm)
        y = draw_wrapped(c, "Relationships & Family: " + (month.get("relationships_and_family") or ""), 2 * cm, y, W - 4 * cm)
        y = draw_wrapped(c, "Health & Energy: " + (month.get("health_and_energy") or ""), 2 * cm, y, W - 4 * cm)

        c.setFont("Helvetica-Bold", 12)
        c.drawString(2 * cm, y, "Planner Actions")
        y -= 0.4 * cm
        c.setFont("Helvetica", 10)
        for action in month.get("planner_actions", [])[:6]:
            c.drawString(2 * cm, y, f"• {action}")
            y -= 0.35 * cm
            if y < 3 * cm:
                c.showPage()
                y = H - 2 * cm
                c.setFont("Helvetica", 10)

        c.setFont("Helvetica-Bold", 12)
        c.drawString(2 * cm, y, "High Score Days")
        y -= 0.4 * cm
        c.setFont("Helvetica", 10)
        for ev in month.get("high_score_days", [])[:6]:
            c.drawString(2 * cm, y, f"- {ev.get('date')}: {ev.get('transit_body')} to {ev.get('natal_body')} ({ev.get('aspect')})")
            y -= 0.35 * cm
            if y < 3 * cm:
                c.showPage()
                y = H - 2 * cm
                c.setFont("Helvetica", 10)

        c.setFont("Helvetica-Bold", 12)
        c.drawString(2 * cm, y, "Caution Days")
        y -= 0.4 * cm
        c.setFont("Helvetica", 10)
        for ev in month.get("caution_days", [])[:6]:
            c.drawString(2 * cm, y, f"- {ev.get('date')}: {ev.get('transit_body')} to {ev.get('natal_body')} ({ev.get('aspect')})")
            y -= 0.35 * cm
            if y < 3 * cm:
                c.showPage()
                y = H - 2 * cm
                c.setFont("Helvetica", 10)

    # Appendices
    c.showPage()
    c.setFont("Helvetica-Bold", 16)
    c.drawString(2 * cm, H - 2 * cm, "Appendix A: All Events")
    y = H - 3 * cm
    c.setFont("Helvetica", 10)
    for ev in report.get("appendix_all_events", [])[:60]:
        text = f"{ev.get('date')}: {ev.get('transit_body')} to {ev.get('natal_body')} ({ev.get('aspect')}) {ev.get('user_friendly_summary') or ''}"
        y = draw_wrapped(c, text, 2 * cm, y, W - 4 * cm, leading=11)
        if y < 3 * cm:
            c.showPage()
            y = H - 2 * cm

    c.showPage()
    c.setFont("Helvetica-Bold", 16)
    c.drawString(2 * cm, H - 2 * cm, "Appendix B: Glossary")
    y = H - 3 * cm
    c.setFont("Helvetica", 10)
    for term, definition in (report.get("glossary") or {}).items():
        y = draw_wrapped(c, f"{term}: {definition}", 2 * cm, y, W - 4 * cm, leading=11)
        if y < 3 * cm:
            c.showPage()
            y = H - 2 * cm

    c.showPage()
    c.setFont("Helvetica-Bold", 16)
    c.drawString(2 * cm, H - 2 * cm, "Appendix C: Interpretation Index")
    y = H - 3 * cm
    c.setFont("Helvetica", 10)
    for term, definition in (report.get("interpretation_index") or {}).items():
        y = draw_wrapped(c, f"{term}: {definition}", 2 * cm, y, W - 4 * cm, leading=11)
        if y < 3 * cm:
            c.showPage()
            y = H - 2 * cm

    c.showPage()
    c.save()


def _render_reportlab(out_path: Path, payload: Dict[str, Any]) -> None:
    """Render a minimal PDF using ReportLab."""

    # If the payload already contains a structured report (story-level yearly),
    # render a more narrative PDF instead of the natal snapshot fallback.
    if "report" in payload:
        _render_story_yearly(out_path, payload)
        return

    from reportlab.lib.pagesizes import A4  # type: ignore
    from reportlab.pdfgen import canvas  # type: ignore
    from reportlab.lib.units import cm  # type: ignore

    c = canvas.Canvas(str(out_path), pagesize=A4)
    W, H = A4
    c.setTitle("Western Natal Report")
    c.setFont("Helvetica-Bold", 16)
    c.drawString(2 * cm, H - 2 * cm, "Western Natal Report (Dev)")

    c.setFont("Helvetica", 10)
    meta = payload.get("meta", {})
    tz = payload.get("chart_input", {}).get("place", {}).get("tz", "")
    c.drawString(2 * cm, H - 3 * cm, f"System: {meta.get('zodiac','tropical')}  House: {meta.get('house_system','placidus')}")
    if tz:
        c.drawString(2 * cm, H - 3.6 * cm, f"Place tz: {tz}")

    # bodies table (first 8)
    y = H - 5 * cm
    c.setFont("Helvetica-Bold", 11)
    c.drawString(2 * cm, y, "Bodies")
    y -= 0.5 * cm
    c.setFont("Helvetica", 10)
    for b in payload.get("bodies", [])[:8]:
        c.drawString(
            2 * cm,
            y,
            f"{b['name']:>8}: {b['sign']}  {b.get('house') or '-'}  {b['lon']:.2f}°",
        )
        y -= 0.45 * cm

    # aspects (first 8)
    y -= 0.3 * cm
    c.setFont("Helvetica-Bold", 11)
    c.drawString(2 * cm, y, "Aspects")
    y -= 0.5 * cm
    c.setFont("Helvetica", 10)
    for a in payload.get("aspects", [])[:8]:
        c.drawString(2 * cm, y, f"{a['p1']} {a['type']} {a['p2']} (orb {a['orb']}°)")
        y -= 0.45 * cm
        if y < 2 * cm:
            c.showPage()
            y = H - 2 * cm

    c.showPage()
    c.save()


def render_western_natal_pdf(
    payload: Dict[str, Any],
    out_path: str,
    branding: Optional[Dict[str, Any]] = None,
    template_name: str = "western_natal.html.j2",
) -> str:
    """Render a PDF to ``out_path`` using the selected template."""

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    branding = _safe_branding(branding)

    if HAVE_WEASY:
        from pathlib import Path as _P

        tpl_dir = _P(__file__).resolve().parent.parent / "templates" / "reports"
        CSS_FILENAME = tpl_dir / "report.css"
        render_template_to_pdf(
            template_name,
            {"data": payload, "branding": branding or {}, "css_href": "report.css"},
            out,
            template_dir=tpl_dir,
            base_url=tpl_dir,
            stylesheets=[CSS_FILENAME],
            pdf_variant="pdf/ua-1",
        )
        audit_rendered_pdf_advisory(out, "western_natal")
        return str(out)
    else:
        logger.warning("PDF_RENDERER_FALLBACK report_type=western_natal backend=reportlab accessibility=untagged")
        _render_reportlab(out, payload)
        audit_rendered_pdf_advisory(out, "western_natal")
        return str(out)


def render_viewmodel_pdf(
    viewmodel: dict,
    out_path: str,
    branding: Dict[str, Any] | None = None,
    template_name: str = "full_natal.html.j2",
) -> str:
    """Render a PDF from a pre-built viewmodel."""

    tpl_dir = Path(__file__).parent.parent / "templates" / "reports"
    branding = _safe_branding(branding)
    if HAVE_WEASY:
        out = Path(out_path)
        render_template_to_pdf(
            template_name,
            {"vm": viewmodel, "branding": branding or {}, "css_href": "report.css"},
            out,
            template_dir=tpl_dir,
            base_url=tpl_dir,
            pdf_variant="pdf/ua-1",
        )
        audit_rendered_pdf_advisory(out, "natal_viewmodel")
        return str(out)
    else:
        from reportlab.pdfgen import canvas

        logger.warning("PDF_RENDERER_FALLBACK report_type=natal_viewmodel backend=reportlab accessibility=untagged")
        c = canvas.Canvas(out_path)
        c.setTitle("Full Natal Report")
        c.drawString(72, 800, "Full Natal Report")
        c.drawString(
            72,
            780,
            f"System: {viewmodel['header']['system']}  Zodiac: {viewmodel['header']['zodiac']}",
        )
        c.showPage()
        c.save()
        audit_rendered_pdf_advisory(out_path, "natal_viewmodel")
        return out_path


def render_career_forecast_pdf(
    career_forecast: Dict[str, Any],
    out_path: str,
    branding: Optional[Dict[str, Any]] = None,
) -> str:
    """Render a career report with the configured ReportLab or WeasyPrint backend."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    branding = _safe_branding(branding)
    if str((career_forecast.get("header") or {}).get("system") or "").casefold() == "vedic":
        from .divisional_charts import validate_vedic_d1_placement_consistency

        validate_vedic_d1_placement_consistency(
            career_forecast.get("career_chart") or {},
            career_forecast.get("career_profile") or {},
        )
    renderer = get_career_pdf_renderer()
    if renderer == "reportlab":
        rendered = _render_career_forecast_reportlab(career_forecast, out, branding)
    else:
        html, template_dir = render_career_forecast_html(career_forecast, branding)
        rendered = render_html_to_pdf(
            html,
            out,
            base_url=template_dir,
            pdf_variant="pdf/ua-1",
        )
    logger.info("CAREER_PDF_RENDERED backend=%s path=%s", renderer, out.name)
    audit_rendered_pdf_advisory(rendered, "career_forecast")
    return rendered


def render_career_forecast_html(
    career_forecast: Dict[str, Any],
    branding: Optional[Dict[str, Any]] = None,
) -> tuple[str, Path]:
    """Build the PDF's HTML with autoescaping enabled for all user values."""
    tpl_dir = Path(__file__).parent.parent / "templates" / "reports"
    from .career_inference_layout import (
        _promotion_objective_evidence,
        career_inference_sections,
        promotion_objective_timing_highlight,
        vedic_monthly_label_rows,
        vedic_monthly_reference_rows,
        western_planetary_analysis_context,
        western_timing_reference_rows,
    )
    from .career_pathways import (
        western_career_path_context,
        western_career_path_overview_context,
    )
    from .career_inferences import validate_career_inferences
    from .career_event_forecast import monthly_event_rows
    from .career_monthly_forecast import monthly_career_display_rows, monthly_career_method_summary

    report = career_forecast.get("report_content") or {}
    if report.get("career_inferences"):
        validate_career_inferences(report["career_inferences"], career_forecast, report)
    if report.get("career_story"):
        from .career_story import validate_career_story

        validate_career_story(report["career_story"], career_forecast, report)
    html = render_template_html(
        "career_forecast_medium.html.j2",
        {
            "vm": career_forecast,
            "r": report,
            "inference_sections": career_inference_sections(report, career_forecast),
            "western_planetary_analysis": western_planetary_analysis_context(career_forecast, report),
            "western_timing_reference_rows": western_timing_reference_rows(report),
            "vedic_monthly_label_rows": vedic_monthly_label_rows(report),
            "vedic_monthly_reference_rows": vedic_monthly_reference_rows(report),
            "career_path_context": western_career_path_context(career_forecast, report),
            "career_path_overview": western_career_path_overview_context(career_forecast, report),
            "promotion_objective_evidence": _promotion_objective_evidence(report),
            "promotion_objective_timing": promotion_objective_timing_highlight(report),
            "event_month_rows": monthly_event_rows(report["event_forecast"]) if report.get("event_forecast") else [],
            "monthly_timing_rows": monthly_career_display_rows(report.get("monthly_forecast") or {}, report.get("event_forecast") or {}),
            "monthly_method_notes": monthly_career_method_summary(report.get("monthly_forecast") or {}, report.get("event_forecast") or {}),
            "branding": _safe_branding(branding),
            "css_href": "report.css",
        },
        template_dir=tpl_dir,
    )
    return html, tpl_dir



def _render_career_forecast_reportlab(
    career_forecast: Dict[str, Any],
    out: Path,
    branding: Dict[str, Any],
) -> str:
    """Render the medium career report with its paginated vector layout."""
    from .career_pdf_layout import render_career_reportlab

    return render_career_reportlab(career_forecast, out, branding)
