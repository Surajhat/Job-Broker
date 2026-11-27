"""Endpoints for teams: jobs, queue, nodes, cost report and the clock."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from app.api.schemas import ClockAdvance, Completion, NewJob
from app.models.errors import InvalidRequest
from app.models.timestamps import parse_time, to_iso
from app.services.broker import Broker
from app.services.costs import cost_report

router = APIRouter(prefix="/v1")
# Added by main.py only when ALLOW_CLOCK_CONTROL=true (demos and tests).
clock_control = APIRouter(prefix="/v1")


def get_broker(request: Request) -> Broker:
    return request.app.state.broker


BrokerDep = Annotated[Broker, Depends(get_broker)]


def readable(record: dict) -> dict:
    """Show stored epoch times as ISO 8601."""
    return {k: to_iso(v) if k.endswith(("_at", "_since")) else v for k, v in record.items()}


@router.post("/jobs", status_code=201)
def submit(job: NewJob, response: Response, broker: BrokerDep):
    record, created = broker.submit(**job.model_dump())
    if not created:
        response.status_code = 200  # same client_key again: here is the first job
    return readable(record)


@router.get("/jobs/{job_id}")
def get_job(job_id: int, broker: BrokerDep):
    return readable(broker.get_job(job_id))


@router.post("/jobs/{job_id}/cancel")
def cancel(job_id: int, broker: BrokerDep):
    return readable(broker.cancel(job_id))


@router.post("/jobs/{job_id}/complete")
def complete(job_id: int, body: Completion, broker: BrokerDep):
    return readable(broker.complete(job_id, body.outcome))


@router.get("/queue")
def queue(broker: BrokerDep):
    return [readable(j) for j in broker.queue()]


@router.get("/nodes")
def nodes(broker: BrokerDep):
    return [readable(n) for n in broker.nodes()]


@router.get("/reports/cost")
def costs(broker: BrokerDep, start: str | None = None, end: str | None = None):
    """Times are ISO 8601. Defaults: from the beginning up to the simulated now."""
    try:
        with broker.lock:
            now = broker.now
            from_s = parse_time(start) if start else 0
            to_s = parse_time(end) if end else now
            if to_s < from_s:
                raise InvalidRequest("end must not be before start")
            report = cost_report(broker.db, now, from_s, to_s)
    except ValueError as error:
        raise InvalidRequest(f"bad time: {error}") from error
    return {"start": to_iso(from_s), "end": to_iso(to_s), **report}


@router.get("/clock")
def clock(broker: BrokerDep):
    return {"now": to_iso(broker.now), "sim_speed": broker.settings.sim_speed}


@clock_control.post("/clock/advance")
def advance(body: ClockAdvance, broker: BrokerDep):
    with broker.lock:
        target = broker.now + body.seconds
        while broker.now < target:  # tick along the way, not only at the end
            broker.tick(min(broker.now + 30, target))
        return {"now": to_iso(broker.now)}
