from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware

from .config import get_settings
from .database import Base, engine
from .routers import auth, inventory, products, procurement, reports, sales, stores, users


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Para producción seria usa migraciones (Alembic) en lugar de create_all.
    Base.metadata.create_all(engine)
    yield


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(
        title="Sistema de Farmacia", version="1.0.0", lifespan=lifespan,
        # En producción no se expone la documentación interactiva
        docs_url=None if s.is_production else "/docs",
        redoc_url=None, openapi_url=None if s.is_production else "/openapi.json",
    )
    if s.allowed_hosts:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=s.allowed_hosts)
    if s.cors_origins:  # por defecto: ningún origen cruzado
        app.add_middleware(CORSMiddleware, allow_origins=s.cors_origins, allow_credentials=False,
                           allow_methods=["GET", "POST", "PATCH"],
                           allow_headers=["Authorization", "Content-Type"])

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; frame-ancestors 'none'" if s.is_production else
            "default-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net data:")
        if s.is_production:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    for r in (auth, users, stores, products, inventory, sales, reports):
        app.include_router(r.router)
    app.include_router(procurement.catalog_router)
    app.include_router(procurement.router)

    @app.get("/health", include_in_schema=False)
    def health():
        return {"status": "ok"}

    return app


app = create_app()
