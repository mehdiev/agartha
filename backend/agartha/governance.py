"""Model governance routes: versions, explicit promotion and rollback, drift, and outcomes of logged predictions.
Changing the served model needs the analyst role (security.py guards every POST); reading needs no change of state."""
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, StringConstraints

from . import registry, risk
from .ratios import MODEL_FEATURES

router = APIRouter(prefix="/api/v1", tags=["Model governance"])
Version = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{12}$")]


class Promotion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Version


def _versions() -> dict:
    return {"champion": registry.champion_id(), "versions": registry.versions()}


@router.get("/model/versions")
def versions():
    return _versions()


@router.post("/model/promote")
def promote(body: Promotion):
    try:
        registry.promote(body.version)
    except KeyError:
        raise HTTPException(404, "Unknown model version, or its file is missing.")
    risk.reload_served()
    return _versions()


@router.post("/model/rollback")
def rollback():
    try:
        registry.rollback()
    except LookupError as error:
        raise HTTPException(409, str(error))
    risk.reload_served()
    return _versions()


@router.get("/monitoring")
def monitoring(feature: Annotated[str, Query(max_length=40)] = "", shift: Annotated[float, Query(ge=-3, le=3)] = 0.0):
    """Drift of each ratio, outcomes of logged predictions, the held-out test, and optionally a what-if for one ratio."""
    m = risk.get_model()
    if m is None:
        raise HTTPException(409, "No data loaded yet. Load the demo cohort or run the SEC ingest.")
    out = {"model": m.version, "test": m.metrics.get("test"), "drift": registry.drift(m), "outcomes": registry.outcomes(m)}
    if feature:
        if feature not in MODEL_FEATURES:
            raise HTTPException(422, "Unknown ratio.")
        out["simulation"] = registry.simulate(m, feature, shift)
    return out
