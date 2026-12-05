"""Shared PDF output service for HTML-backed report templates."""

from __future__ import annotations

import html as html_lib
import logging
import re
from pathlib import Path
from typing import Any, Iterable, Mapping


_HTML_LANG = re.compile(r"<html\b[^>]*\blang\s*=\s*(['\"])[^'\"]+\1", re.IGNORECASE)
_HTML_TITLE = re.compile(r"<title\b[^>]*>\s*.+?\s*</title\s*>", re.IGNORECASE | re.DOTALL)
_LABELED_SVG = re.compile(
    r"(<svg\b(?=[^>]*\brole\s*=\s*(['\"])img\2)"
    r"(?=[^>]*\baria-label\s*=\s*(['\"])(.*?)\3)[^>]*>)",
    re.IGNORECASE | re.DOTALL,
)
logger = logging.getLogger(__name__)


def _add_svg_titles(source: str) -> str:
    """Supply a PDF alternative text source for labeled inline SVG figures."""
    def add_title(match: re.Match[str]) -> str:
        opening = match.group(1)
        rest = source[match.end():]
        if re.match(r"\s*<title\b", rest, re.IGNORECASE):
            return opening
        title = html_lib.escape(html_lib.unescape(match.group(4)), quote=False)
        return f"{opening}<title>{title}</title>"

    return _LABELED_SVG.sub(add_title, source)


def render_html_to_pdf(
    html: str,
    output_path: str | Path,
    *,
    base_url: str | Path | None = None,
    stylesheets: Iterable[str | Path] = (),
    pdf_variant: str | None = "pdf/ua-1",
) -> str:
    """Render HTML to PDF using shared metadata, stylesheet, and tagging options.

    PDF/UA output requires a document title, a root language, and accessible
    source markup. The standards variant adds tagging and metadata; it cannot
    repair missing alternative text or incorrect HTML semantics by itself.
    """
    from weasyprint import CSS, HTML

    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    if pdf_variant and pdf_variant.lower().startswith("pdf/ua-"):
        if not _HTML_LANG.search(html):
            raise ValueError("PDF/UA output requires a language on the root <html> element")
        if not _HTML_TITLE.search(html):
            raise ValueError("PDF/UA output requires a non-empty <title>")

    html = _add_svg_titles(html)

    css = [CSS(filename=str(path), base_url=str(base_url) if base_url else None) for path in stylesheets]
    options = {"pdf_variant": pdf_variant} if pdf_variant else {}
    HTML(string=html, base_url=str(base_url) if base_url else None).write_pdf(
        target=str(target), stylesheets=css, **options
    )
    if pdf_variant and pdf_variant.lower().startswith("pdf/ua-"):
        _require_tagged_pdf_basics(target, pdf_variant)
    return str(target)


def render_template_html(
    template_name: str,
    context: Mapping[str, Any],
    *,
    template_dir: str | Path,
) -> str:
    """Render a report template with shared escaping and whitespace settings."""
    from jinja2 import Environment, FileSystemLoader

    root = Path(template_dir)
    environment = Environment(
        loader=FileSystemLoader(str(root)),
        autoescape=True,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    return environment.get_template(template_name).render(**dict(context))


def render_template_to_pdf(
    template_name: str,
    context: Mapping[str, Any],
    output_path: str | Path,
    *,
    template_dir: str | Path,
    base_url: str | Path | None = None,
    stylesheets: Iterable[str | Path] = (),
    pdf_variant: str | None = "pdf/ua-1",
) -> str:
    """Render any report template through the shared HTML-to-PDF pipeline."""
    root = Path(template_dir)
    html = render_template_html(template_name, context, template_dir=root)
    return render_html_to_pdf(
        html,
        output_path,
        base_url=base_url or root,
        stylesheets=stylesheets,
        pdf_variant=pdf_variant,
    )


def _require_tagged_pdf_basics(path: Path, pdf_variant: str) -> None:
    """Fail rendering if the output lacks the core tagged-PDF markers."""
    try:
        from pypdf import PdfReader
    except ModuleNotFoundError as exc:
        if exc.name != "pypdf":
            raise
        # WeasyPrint still creates tagged output from pdf_variant. Older
        # containers may not yet include the post-render inspector.
        # Keep report delivery available and make the missing validation
        # dependency visible so rebuilt images can restore the extra check.
        logger.warning(
            "PDF_UA_MARKER_CHECK_SKIPPED reason=pypdf_missing file=%s variant=%s",
            path.name,
            pdf_variant,
        )
        return

    reader = PdfReader(str(path))
    root = reader.trailer["/Root"]
    mark_info = root.get("/MarkInfo")
    mark_info = mark_info.get_object() if mark_info else {}
    viewer_preferences = root.get("/ViewerPreferences")
    viewer_preferences = viewer_preferences.get_object() if viewer_preferences else {}
    metadata_stream = root.get("/Metadata")
    xmp = metadata_stream.get_object().get_data().decode("utf-8", "ignore") if metadata_stream else ""
    ua_part = "1" if pdf_variant.lower() == "pdf/ua-1" else "2"

    missing = []
    if not bool(mark_info.get("/Marked")):
        missing.append("/MarkInfo /Marked")
    struct_tree = root.get("/StructTreeRoot")
    if not struct_tree:
        missing.append("/StructTreeRoot")
    else:
        struct_tree = struct_tree.get_object()
        if not struct_tree.get("/K"):
            missing.append("non-empty structure tree")
    if not root.get("/Lang"):
        missing.append("/Lang")
    if not bool(viewer_preferences.get("/DisplayDocTitle")):
        missing.append("/ViewerPreferences /DisplayDocTitle")
    if f'pdfuaid:part="{ua_part}"' not in xmp:
        missing.append(f"PDF/UA-{ua_part} XMP identification")
    if not reader.metadata or not reader.metadata.title:
        missing.append("document title metadata")
    if missing:
        raise ValueError(f"Tagged PDF is missing required accessibility markers: {', '.join(missing)}")
