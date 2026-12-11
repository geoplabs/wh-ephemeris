from pydantic import BaseModel
from typing import Optional, Dict, Any, Literal

from .charts import ChartInput



class Branding(BaseModel):
    """Optional branding information for a report."""

    logo_url: Optional[str] = None
    primary_hex: Optional[str] = "#C53030"


class ReportCreateRequest(BaseModel):
    """Request payload for enqueuing a report render job."""

    product: str = "western_natal_pdf"
    chart_input: ChartInput
    partner_chart_input: Optional[ChartInput] = None
    options: Optional[Dict[str, Any]] = None
    branding: Optional[Branding] = Branding()
    idempotency_key: Optional[str] = None


class ReportStatus(BaseModel):
    """Current status of a report job."""

    report_id: str
    status: Literal["queued", "processing", "done", "error"]
    download_url: Optional[str] = None
    error: Optional[str] = None


class ReportSubmissionStatus(ReportStatus):
    """Submission response; a guest capability link is returned once for delivery."""

    # Contains a high-entropy bearer token in the URL fragment. Fragments are
    # not sent to the API or included in normal HTTP access logs. The trusted
    # application may prefix its configured public API origin before emailing.
    guest_access_url: Optional[str] = None


class ReportListItem(BaseModel):
    """Minimal account-owned summary; never contains chart input or report content."""

    report_id: str
    product: str
    status: Literal["queued", "processing", "done", "error"]
    created_at: float
    updated_at: int
    download_url: Optional[str] = None


class ReportListResponse(BaseModel):
    reports: list[ReportListItem]
    next_cursor: Optional[str] = None

