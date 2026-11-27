"""Endpoints for operators: liveness, readiness and metrics."""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from app.services.metrics import metrics_text

router = APIRouter()


@router.get("/healthz")
def healthz(request: Request):
    """Can the process answer? A failure here means: restart it."""
    ticker = request.app.state.ticker
    if ticker is not None and not ticker.is_alive():
        return JSONResponse({"status": "ticker thread died"}, status_code=503)
    return {"status": "ok"}


@router.get("/readyz")
def readyz(request: Request):
    """Is it doing its job: database readable and scheduler ticking?"""
    broker, ticker = request.app.state.broker, request.app.state.ticker
    with broker.lock:
        broker.db.execute("SELECT 1 FROM meta").fetchone()
    if ticker is not None:
        stale = ticker.seconds_since_success()
        if stale > max(30, broker.settings.tick_real_s * 5):
            return JSONResponse({"status": f"no good tick for {stale:.0f}s"}, status_code=503)
    return {"status": "ready"}


@router.get("/metrics", response_class=PlainTextResponse)
def metrics(request: Request):
    broker, ticker = request.app.state.broker, request.app.state.ticker
    errors = ticker.errors if ticker else 0
    stale = ticker.seconds_since_success() if ticker else 0
    with broker.lock:
        return metrics_text(broker, errors, stale)
