"""Starts the service: reads settings, wires the parts together, runs the web server.

    python -m app.main
"""

import logging
import time
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api import health, routes
from app.config import Settings, load_dotenv
from app.database.connection import connect
from app.logs import setup_logging
from app.models.errors import BrokerError
from app.provider.fake import FakeProvider
from app.scheduler.ticker import Ticker
from app.services.broker import Broker

log = logging.getLogger("broker")


def create_app(settings: Settings | None = None, run_ticker: bool = True) -> FastAPI:
    """Build the app. Tests pass run_ticker=False so time moves only when they say."""
    settings = settings or Settings.from_env()
    provider = FakeProvider(settings.provider_db_path, seed=settings.provider_seed)
    broker = Broker(connect(settings.db_path), provider, settings, start_time=int(time.time()))
    ticker = Ticker(broker) if run_ticker else None

    @asynccontextmanager
    async def lifespan(_app):
        broker.tick(broker.now)  # catch up with the provider before taking requests
        if ticker:
            ticker.start()
        log.info("started")
        yield
        if ticker:
            ticker.stop()
        log.info("stopped")

    app = FastAPI(title="GPU Job Broker", lifespan=lifespan)
    app.state.broker = broker
    app.state.ticker = ticker
    app.include_router(routes.router)
    if settings.allow_clock_control:
        app.include_router(routes.clock_control)
    app.include_router(health.router)

    @app.exception_handler(BrokerError)
    def refused(_request: Request, error: BrokerError):
        return JSONResponse({"detail": str(error)}, status_code=error.status)

    return app


def main() -> None:
    load_dotenv()  # values from .env, unless the real environment already has them
    settings = Settings.from_env()
    setup_logging(settings.log_level)
    uvicorn.run(
        create_app(settings),
        host=settings.api_host,
        port=settings.api_port,
        log_config=None,  # keep our JSON logging
        access_log=False,
    )


if __name__ == "__main__":
    main()
