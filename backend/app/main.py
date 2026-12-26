"""Creates the FastAPI app. Run with: uvicorn app.main:app --port 8000"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api import auth, chat, operator, stores
from app.config import settings
from app.db.core import close_pool, pool
from app.errors import ApiError


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings()
    pool()
    yield
    close_pool()


app = FastAPI(title="Shop Assistant", lifespan=lifespan)
for module in (chat, auth, stores, operator):
    app.include_router(module.router)


@app.exception_handler(ApiError)
async def api_error(_: Request, error: ApiError):
    return JSONResponse(error.body(), status_code=error.status)


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, error: RequestValidationError):
    first = error.errors()[0] if error.errors() else {}
    location = [str(part) for part in first.get("loc", []) if part not in ("body", "query", "path")]
    body = {"code": "invalid_request", "message": first.get("msg", "The request is not valid.")}
    if location:
        body["field"] = location[0]
    return JSONResponse({"error": body}, status_code=422)


@app.get("/api/health")
def health():
    return {"ok": True}
