import logging
import time

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.requests import Request

from gateway.auth_routes import router as auth_router
from gateway.booking_routes import router as booking_router
from gateway.catalog_routes import router as catalog_router
from gateway.fleet_routes import router as fleet_router
from gateway.health import router as health_router
from gateway.openapi_docs import create_custom_openapi
from gateway.operations_routes import router as operations_router
from gateway.service_addresses import TAGS_METADATA

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("api-gateway")

app = FastAPI(
    title="Vehicle Rental Management System (Microservices API Gateway)",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_tags=TAGS_METADATA,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(auth_router)
app.include_router(fleet_router)
app.include_router(catalog_router)
app.include_router(booking_router)
app.include_router(operations_router)
app.openapi = create_custom_openapi(app)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    started = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        logger.log(
            logging.ERROR if status_code >= 500 else logging.INFO,
            "%s %s -> %s (%.1f ms)",
            request.method,
            request.url.path,
            status_code,
            (time.perf_counter() - started) * 1000,
        )
