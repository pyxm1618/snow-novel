import os
from importlib import import_module
from importlib.util import find_spec

from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlmodel import SQLModel

from app import platform  # noqa: F401

for name in ("editorial", "memory"):
    if find_spec(f"app.{name}"):
        import_module(f"app.{name}.models")


def included(obj, name, type_, reflected, compare_to):
    if (
        type_ == "table"
        and name.startswith(("memory_", "editorial_"))
        and not find_spec("app." + name.split("_")[0])
    ):
        return False
    return not (type_ == "table" and name.startswith("procrastinate_"))


url = make_url(os.environ["MIGRATION_URL"]).set(drivername="postgresql+psycopg")
with create_engine(url, hide_parameters=True).begin() as connection:
    context.configure(
        connection=connection, target_metadata=SQLModel.metadata, include_object=included
    )
    context.run_migrations()
