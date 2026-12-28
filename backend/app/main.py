from contextlib import asynccontextmanager
from importlib import import_module
from importlib.util import find_spec

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from . import auth, transfer, writing
from .access import verify_database_role
from .db import sessions


@asynccontextmanager
async def lifespan(app):
    await verify_database_role()
    try:
        yield
    finally:
        await sessions().kw["bind"].dispose()


app = FastAPI(title="Snow Novel", lifespan=lifespan)


@app.middleware("http")
async def local_requests(request: Request, call_next):
    if request.method not in {"GET", "HEAD", "OPTIONS"} and (
        request.headers.get("x-snow-novel") != "1"
        or request.headers.get("sec-fetch-site") == "cross-site"
    ):
        return JSONResponse({"detail": "请从本站发起操作"}, status_code=403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    # Never echo request values: they can contain credentials and manuscript text.
    return JSONResponse({"detail": "输入格式有误，请检查字段、长度及段号"}, status_code=422)


@app.exception_handler(SQLAlchemyError)
async def unavailable(request, exc):
    return JSONResponse({"detail": "数据库操作未完成，请保留本机记录并重试"}, status_code=503)


@app.get("/api/health")
async def health():
    return {"ok": True}


for module in (auth, writing, transfer):
    app.include_router(module.router, prefix="/api")

for name in ("editorial", "memory"):
    if find_spec(f"app.{name}"):
        app.include_router(import_module(f"app.{name}.api").router, prefix="/api")
