from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from .charts import ChartInput
from .interpret import NatalOptions
from .reports import Branding


class NatalReportRequest(BaseModel):
    """Request for an asynchronously generated natal chart PDF."""

    chart_input: ChartInput
    name: Optional[str] = Field(default=None, max_length=160)
    place_label: Optional[str] = Field(default=None, max_length=240)
    options: NatalOptions = Field(default_factory=NatalOptions)
    include_interpretation: bool = True
    include_remedies: bool = True
    include_dasha: bool = True
    llm: bool = False
    customer_id: Optional[str] = Field(default=None, max_length=160)
    branding: Optional[Branding] = None
    idempotency_key: Optional[str] = Field(default=None, max_length=200)

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
