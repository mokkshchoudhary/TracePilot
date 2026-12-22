from datetime import datetime
from decimal import Decimal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class PriceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]{0,63}$")
    model: str = Field(min_length=1, max_length=128)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    input_per_million: Decimal = Field(ge=0, max_digits=18, decimal_places=6)
    cached_input_per_million: Decimal = Field(ge=0, max_digits=18, decimal_places=6)
    output_per_million: Decimal = Field(ge=0, max_digits=18, decimal_places=6)
    effective_from: AwareDatetime


class PriceCloseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    effective_to: AwareDatetime


class PriceOut(BaseModel):
    id: str
    organization_id: str | None
    provider: str
    model: str
    currency: str
    input_per_million: str
    cached_input_per_million: str
    output_per_million: str
    effective_from: datetime
    effective_to: datetime | None
    is_fictional: bool
