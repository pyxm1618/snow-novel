"""Opaque revocable cookie sessions. Only token digests are persisted."""

import hashlib
import os
import secrets
from datetime import timedelta
from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from .db import Session, bind_scope
from .models import Account, Login, now

router = APIRouter(prefix="/auth")
hasher = PasswordHasher()
dummy_hash = hasher.hash(secrets.token_urlsafe(32))
COOKIE = "snow_session"
LIFETIME = timedelta(days=14)


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: Annotated[str, Field(min_length=3, max_length=48, pattern=r"^[\p{L}\p{N}_.-]+$")]
    password: SecretStr = Field(min_length=10, max_length=128)


def digest(token: str):
    return hashlib.sha256(token.encode()).hexdigest()


def user(account: Account):
    return {"id": account.id, "username": account.username}


async def current_account(request: Request, db: AsyncSession = Session) -> Account:
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(401, "请先登录")
    account = await db.scalar(
        select(Account).join(Login).where(Login.digest == digest(token), Login.expires_at > now())
    )
    expected = request.headers.get("x-snow-user")
    if not account or (expected is not None and expected != str(account.id)):
        raise HTTPException(401, "登录状态已变更，请重新登录")
    await bind_scope(db, account.id)
    return account


Current = Annotated[Account, Depends(current_account)]


def start_session(account: Account, response: Response, db: AsyncSession):
    token = secrets.token_urlsafe(32)
    db.add(Login(digest=digest(token), owner_id=account.id, expires_at=now() + LIFETIME))
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(LIFETIME.total_seconds()),
        httponly=True,
        secure=os.getenv("COOKIE_SECURE", "true") != "false",
        samesite="strict",
        path="/api",
    )
    return user(account)


@router.post("/register")
async def register(body: Credentials, response: Response, db: AsyncSession = Session):
    password_hash = await run_in_threadpool(hasher.hash, body.password.get_secret_value())
    account = await db.scalar(
        insert(Account)
        .values(username=body.username.casefold(), password_hash=password_hash)
        .on_conflict_do_nothing(index_elements=["username"])
        .returning(Account)
    )
    if account is None:
        raise HTTPException(409, "此用户名不可用")
    return start_session(account, response, db)


@router.post("/login")
async def login(body: Credentials, response: Response, db: AsyncSession = Session):
    account = await db.scalar(select(Account).where(Account.username == body.username.casefold()))
    try:
        await run_in_threadpool(
            hasher.verify,
            account.password_hash if account else dummy_hash,
            body.password.get_secret_value(),
        )
    except VerifyMismatchError:
        raise HTTPException(401, "用户名或密码不正确") from None
    if not account:
        raise HTTPException(401, "用户名或密码不正确")
    return start_session(account, response, db)


@router.get("/me")
async def me(account: Current):
    return user(account)


@router.post("/logout")
async def logout(request: Request, response: Response, db: AsyncSession = Session):
    if token := request.cookies.get(COOKIE):
        session = await db.get(Login, digest(token))
        if session:
            await db.delete(session)
    response.delete_cookie(COOKIE, path="/api")
    return {"ok": True}
