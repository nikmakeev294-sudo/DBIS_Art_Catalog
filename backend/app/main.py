import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.adapters.in_api import catalog_routes, logs_routes, system_routes
from app.domain.filters import InvalidQuery
from app.infra.config import settings
from app.infra.container import Container
from app.infra.logging_setup import setup_logging
from app.infra.resilience import ComponentTimeout, ComponentUnavailable

setup_logging()
log = logging.getLogger("app.main")


def create_app(container: Container) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await container.startup()
        log.info("Система запущена (режим сховища: %s)", container.mode)
        yield
        await container.shutdown()
        log.info("Система зупинена")

    app = FastAPI(title="Art Platform", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins,
                       allow_methods=["*"], allow_headers=["*"])

    @app.exception_handler(ComponentUnavailable)
    async def unavailable(request: Request, exc: ComponentUnavailable):
        code = 504 if isinstance(exc, ComponentTimeout) else 503
        log.warning("%s %s -> %s: %s", request.method, request.url.path, code, exc)
        return JSONResponse(status_code=code, content={
            "detail": f"Сервіс тимчасово недоступний: {exc.component} ({exc.reason})", "component": exc.component})

    @app.exception_handler(InvalidQuery)
    async def invalid(request: Request, exc: InvalidQuery):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    app.include_router(system_routes.build_router(container))
    app.include_router(catalog_routes.build_router(container))
    app.include_router(logs_routes.router)
    return app


container = Container()
app = create_app(container)
