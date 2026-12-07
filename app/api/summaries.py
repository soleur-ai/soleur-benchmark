"""AI judge profile of the models (app/model_summary.py): one call per model, started from the Overview."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import model_summary
from ..judge import JudgeError
from ..state import db, settings
from .compare import strengths_data

router = APIRouter()


class SummaryIn(BaseModel):
    model: str
    harness: str
    judge: str | None = None


@router.post("/api/strengths/summary")
async def write_summary(body: SummaryIn):
    """Writes (or rewrites) the one-line profile of a model x harness with the AI judge. Paid API: costs tokens."""
    config = f"{body.model}|{body.harness}"
    entry = strengths_data()["configs"].get(config)
    if entry is None:
        raise HTTPException(404, "this model has no graded answer yet")
    try:
        return await model_summary.summarize(db, settings, config, entry, body.judge)
    except JudgeError as e:
        raise HTTPException(e.status, str(e))
