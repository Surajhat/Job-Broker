"""Request bodies. FastAPI checks them and answers 422 when one is wrong."""

from pydantic import BaseModel, ConfigDict, Field


class NewJob(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a misspelt field is an error

    team: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_-]+$")
    client_key: str = Field(min_length=1, max_length=200)
    gpus: int  # 1, 2, 4 or 8; checked by the broker
    estimated_minutes: int = Field(gt=0, le=60 * 24 * 30)
    priority: str = "normal"


class Completion(BaseModel):
    outcome: str  # succeeded | failed


class ClockAdvance(BaseModel):
    seconds: int = Field(gt=0, le=7 * 24 * 3600)
