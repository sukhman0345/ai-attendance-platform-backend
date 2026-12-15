import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.ai.prompts import check_prompts
from app.api.deps import get_services
from app.api.v1 import api_router
from app.core.config import settings
from app.core.exceptions import AppError, AuthenticationError
from app.core.tokens import signing_key
from app.db.setup import prepare_database
from app.mcp_server.http import MCPEndpoint

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    signing_key()  # fail fast when AUTH_SECRET_KEY is missing outside development
    check_prompts()  # and when a file in prompts/ is missing or has a wrong placeholder
    services = app.dependency_overrides.get(get_services, get_services)()
    if settings.data_backend == "database" and settings.database_auto_setup:
        await prepare_database(settings.database_url, settings.csv_data_path)  # only if it is empty
    await services.repos.load_all()  # warm the in-memory cache
    logger.info("Data backend '%s' loaded", settings.data_backend)
    async with mcp_endpoint.running():
        logger.info("MCP server available at /mcp (%d tools)", len(mcp_endpoint.mcp.registry.all()) + 3)
        yield


def _current_services():
    return app.dependency_overrides.get(get_services, get_services)()


mcp_endpoint = MCPEndpoint(_current_services)


app = FastAPI(
    title="AI Attendance Platform API",
    version="0.1.0",
    description="Backend API for the AI-powered attendance platform.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(AppError)
async def app_error_handler(_: Request, exc: AppError) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if isinstance(exc, AuthenticationError) else None
    return JSONResponse(status_code=exc.status_code, headers=headers,
                        content={"error": {"code": exc.code, "message": exc.message, "details": exc.details}})


@app.exception_handler(Exception)
async def unhandled_error_handler(_: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error")
    return JSONResponse(status_code=500,
                        content={"error": {"code": "internal_error", "message": "Something went wrong"}})


@app.get("/health", tags=["Health"])
async def health_check():
    return {"status": "healthy"}


app.include_router(api_router)
# Attendance MCP server (streamable HTTP). Same access tokens as the REST API.
app.add_route("/mcp", mcp_endpoint, include_in_schema=False)
