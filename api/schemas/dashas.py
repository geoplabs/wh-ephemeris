from pydantic import BaseModel, Field
from typing import Optional, List, Literal, Dict, Any
from .charts import ChartInput

Level = Literal[1, 2, 3]  # Maha, Antar, and Pratyantar hierarchy depth

class DashaOptions(BaseModel):
    levels: Level = 2
    ayanamsha: str = "lahiri"  # KP etc. via chart_input.options if you prefer

class DashaComputeRequest(BaseModel):
    chart_input: ChartInput
    options: DashaOptions = DashaOptions()

class DashaPeriod(BaseModel):
    level: int
    lord: str
    start: str  # ISO date
    end: str    # ISO date
    start_utc: Optional[str] = None  # exact half-open period boundary
    end_utc: Optional[str] = None
    parent: Optional[str] = None  # maha lord for antars
    mahadasha: Optional[str] = None
    antardasha: Optional[str] = None
    pratyantardasha: Optional[str] = None
    mahadasha_start: Optional[str] = None
    antardasha_start: Optional[str] = None
    pratyantardasha_start: Optional[str] = None

class DashaComputeResponse(BaseModel):
    meta: Dict[str, Any]
    periods: List[DashaPeriod]
