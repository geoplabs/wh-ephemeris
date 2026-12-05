from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any
from .charts import ChartInput


class RemediesOptions(BaseModel):
    allow_gemstones: bool = True


class RemedyItem(BaseModel):
    planet: str
    issue: str
    recommendation: str
    gemstone: Optional[str] = None
    selection_basis: List[str] = Field(default_factory=list)
    functional_beneficence: Optional[str] = None
    gemstone_tradition: Optional[str] = None
    gemstone_rationale: Optional[str] = None
    cautions: List[str] = Field(default_factory=list)


class RemediesComputeRequest(BaseModel):
    chart_input: ChartInput
    options: RemediesOptions = RemediesOptions()


class RemediesComputeResponse(BaseModel):
    meta: Dict[str, Any]
    remedies: List[RemedyItem]
