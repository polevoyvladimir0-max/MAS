"""PDF generation service using WeasyPrint + Jinja2."""

import logging
from pathlib import Path

import jinja2

logger = logging.getLogger(__name__)


# ── SSRF protection ──────────────────────────────────────────────────────


def _blocked_url_fetcher(url: str, timeout=None, ssl_context=None):
    """Block all external resource loading. Only data: URIs are allowed."""
    if url.startswith("data:"):
        from weasyprint.urls import default_url_fetcher

        return default_url_fetcher(url, timeout=timeout, ssl_context=ssl_context)
    logger.warning("Blocked external URL in PDF render: %s", url)
    raise ValueError(f"External URL loading is blocked for security: {url}")


# ── Singleton ────────────────────────────────────────────────────────────

_pdf_generator: "PDFGenerator | None" = None


def get_pdf_generator() -> "PDFGenerator":
    """Return singleton PDFGenerator instance."""
    global _pdf_generator
    if _pdf_generator is None:
        _pdf_generator = PDFGenerator()
    return _pdf_generator


# ── Generator ────────────────────────────────────────────────────────────


class PDFGenerator:
    """Generate clinical note PDFs using WeasyPrint."""

    def __init__(self, template_dir: str | Path | None = None):
        if template_dir is None:
            template_dir = Path(__file__).parent.parent / "templates"
        self.env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(template_dir)),
            autoescape=True,
            undefined=jinja2.StrictUndefined,
        )
        self.env.filters["format_date"] = self._format_date
        self.env.filters["format_datetime"] = self._format_datetime
        self.env.filters["fdi_display"] = lambda n: f"{n // 10}.{n % 10}" if isinstance(n, int) else str(n)

    @staticmethod
    def _format_date(dt) -> str:
        if dt is None:
            return ""
        if hasattr(dt, "strftime"):
            return dt.strftime("%d.%m.%Y")
        return str(dt)

    @staticmethod
    def _format_datetime(dt) -> str:
        if dt is None:
            return ""
        if hasattr(dt, "strftime"):
            return dt.strftime("%d.%m.%Y %H:%M")
        return str(dt)

    def render_html(
        self,
        note,
        encounter,
        patient,
        doctor,
        clinic,
    ) -> str:
        """Render clinical note as HTML string."""
        template = self.env.get_template("clinical_note.html")

        # Build draft dict — handle both dict and None
        draft = note.draft_json or {}

        # Normalize teeth — ensure each tooth has endo_details as dict
        teeth = draft.get("teeth", [])
        for tooth in teeth:
            if tooth.get("endo_details") and not isinstance(tooth["endo_details"], dict):
                logger.warning(
                    "Unexpected endo_details type for tooth %s: %s (expected dict, got %s)",
                    tooth.get("fdi_number"),
                    tooth["endo_details"],
                    type(tooth["endo_details"]).__name__,
                )
                tooth["endo_details"] = {}

        return template.render(
            clinic=clinic,
            patient=patient,
            encounter=encounter,
            doctor=doctor,
            draft=draft,
            warnings=note.validation_warnings or [],
            approved_at=note.approved_at,
        )

    def generate_pdf(self, html: str) -> bytes:
        """Convert HTML to PDF bytes. External URLs are blocked (SSRF protection)."""
        from weasyprint import HTML

        logger.info("Generating PDF from HTML (%d chars)", len(html))
        pdf_bytes = HTML(string=html, url_fetcher=_blocked_url_fetcher).write_pdf()
        logger.info("PDF generated: %d bytes", len(pdf_bytes))
        return pdf_bytes
