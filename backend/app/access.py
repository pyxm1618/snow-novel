"""Require the two least-privilege roles installed by the deployment bootstrap."""

from sqlalchemy import text

from .db import sessions

ROLE_CHECK = """
    SELECT current_user = :role AND NOT rolsuper AND NOT rolbypassrls
           AND NOT pg_has_role(current_user,c.relowner,'MEMBER')
           AND c.relrowsecurity AND c.relforcerowsecurity
    FROM pg_roles r CROSS JOIN pg_class c
    WHERE r.rolname=current_user AND c.oid='book'::regclass
"""


async def verify_database_role():
    async with sessions().begin() as db:
        allowed = await db.scalar(text(ROLE_CHECK), {"role": "snow_app"})
        if not allowed:
            raise RuntimeError("DATABASE_URL must select the restricted snow_app role")


async def verify_queue_role(connection):
    result = await connection.execute(ROLE_CHECK.replace(":role", "%s"), ("snow_queue",))
    if await result.fetchone() != (True,):
        raise RuntimeError("QUEUE_URL must select the restricted snow_queue role")
