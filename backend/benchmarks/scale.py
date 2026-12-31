"""Run a single synthetic workload in its own local PostgreSQL cluster."""

import argparse
import asyncio
import json
import os
import secrets
import signal
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from urllib.parse import urlencode

BACKEND = Path(__file__).resolve().parents[1]


@contextmanager
def service(command, log_path, **variables):
    with log_path.open("xb") as log:
        proc = subprocess.Popen(
            command,
            env={**os.environ, **variables},
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            yield proc
        finally:
            if proc.poll() is not None:
                raise RuntimeError(f"{log_path.name} exited early ({proc.returncode})")
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=45)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=30)
                raise
            if proc.returncode not in (0, -signal.SIGINT):
                raise RuntimeError(f"{log_path.name} shutdown failed ({proc.returncode})")


def bootstrap(pg, out, stack):
    socket = out / "s"
    socket.mkdir(mode=0o700)
    port = str(49152 + secrets.randbelow(16384))
    if len(os.fsencode(socket / f".s.PGSQL.{port}")) >= 104:
        raise ValueError("Choose a shorter absolute path for the Unix socket")
    cluster = out / "pg"
    subprocess.run(
        [
            pg / "initdb",
            "-D",
            cluster,
            "-U",
            "scale_owner",
            "--encoding=UTF8",
            "--no-locale",
            "--auth-local=trust",
            "--auth-host=reject",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    stack.enter_context(
        service(
            [
                pg / "postgres",
                "-D",
                cluster,
                "-h",
                "",
                "-k",
                socket,
                "-p",
                port,
                "-c",
                "unix_socket_permissions=0700",
                "-c",
                "log_min_error_statement=panic",
                "-c",
                "log_parameter_max_length_on_error=0",
            ],
            out / "postgres.log",
        )
    )
    target = ["-h", socket, "-p", port, "-U", "scale_owner", "-d", "postgres"]
    for _ in range(100):
        ready = subprocess.run([pg / "pg_isready", "-q", *target], check=False)
        if ready.returncode == 0:
            break
        time.sleep(0.1)
    else:
        raise TimeoutError("Fresh PostgreSQL cluster not ready")
    subprocess.run(
        [pg / "psql", "-Xq", "-v", "ON_ERROR_STOP=1", *target],
        input=b"""
            CREATE ROLE snow_admin LOGIN;
            CREATE ROLE snow_app LOGIN;
            CREATE ROLE snow_queue LOGIN;
            CREATE DATABASE snow_scale OWNER snow_admin;
        """,
        check=True,
    )
    endpoint = urlencode({"host": socket, "port": port})

    def url(role):
        return f"postgresql://{role}@/snow_scale?{endpoint}"

    for command in (["upgrade", "head"], ["check"]):
        subprocess.run(
            [sys.executable, "-m", "alembic", *command],
            env={**os.environ, "MIGRATION_URL": url("snow_admin")},
            check=True,
        )
    worker = [sys.executable, "-m", "app.queue"]
    stack.enter_context(
        service([*worker, "dispatch"], out / "dispatch.log", QUEUE_URL=url("snow_queue"))
    )
    stack.enter_context(
        service(
            [*worker, "batch"],
            out / "batch.log",
            QUEUE_URL=url("snow_queue"),
            DATABASE_URL=url("snow_app"),
        )
    )
    os.environ.update(DATABASE_URL=url("snow_app"), PRIVATE_STORAGE=str(out / "objects"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="must be new, parent must exist")
    parser.add_argument("--pg-bin", type=Path, required=True, help="PostgreSQL 16 binaries")
    parser.add_argument("--route", choices=["import", "append"], required=True)
    parser.add_argument(
        "--size", type=int, choices=[20000, 2000000, 3000000, 5000000], required=True
    )
    args = parser.parse_args()
    out, pg = args.directory.resolve(), args.pg_bin.resolve(strict=True)
    if out.is_relative_to(BACKEND.parent):
        parser.error("Use a scratch directory outside the checkout")
    if os.getcwd() != str(BACKEND):
        parser.error("Run from the backend directory")
    os.umask(0o077)
    out.mkdir(mode=0o700)
    for sub in ("objects", "cache", "tmp"):
        (out / sub).mkdir(mode=0o700)
    # The CLI owns this process. No inherited DB, model, proxy or service configuration.
    os.environ.clear()
    os.environ.update(
        PATH=os.defpath,
        HOME=str(out),
        TMPDIR=str(out / "tmp"),
        XDG_CACHE_HOME=str(out / "cache"),
        PYTHONDONTWRITEBYTECODE="1",
        LC_ALL="C",
    )
    version = subprocess.check_output([pg / "postgres", "--version"], text=True).strip()
    if "PostgreSQL) 16." not in version:
        raise ValueError("Requires PostgreSQL 16")
    start = time.monotonic()
    with (out / "results.jsonl").open("x", encoding="utf8") as records:

        def emit(stage, **values):
            entry = {"stage": stage, "elapsed_s": round(time.monotonic() - start, 3), **values}
            print(json.dumps(entry, ensure_ascii=False), file=records, flush=True)
            print(f"{entry['elapsed_s']}s {stage}", flush=True)

        emit("start", route=args.route, size=args.size, pg=version, python=sys.version.split()[0])
        with ExitStack() as stack:
            bootstrap(pg, out, stack)
            from .exercise import run

            asyncio.run(run(args.size, args.route, emit))
        emit("finished")


if __name__ == "__main__":
    main()
