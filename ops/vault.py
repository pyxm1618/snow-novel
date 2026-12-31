"""Offline, physical PG16 backup and isolated PITR for a dedicated Snow Novel cluster."""

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

SNAPSHOT = Path(__file__).with_name("state.sql")
SAFE_PATH = re.compile(r"/[a-zA-Z0-9_./-]+")
DATABASE = "snow"


def check(condition, message):
    if not condition:
        raise SystemExit(message)


def fresh(path):
    check(
        path.is_absolute() and SAFE_PATH.fullmatch(str(path)),
        "Use an absolute simple path",
    )
    check(path.resolve() == path, "Target cannot contain symlinks or parent references")
    check(
        not path.exists() and not path.is_symlink(),
        "Target already exists, refusing reuse",
    )
    path.mkdir(mode=0o700)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def regular_files(root):
    check(root.is_dir() and not root.is_symlink(), "Invalid backup source")
    for path in root.iterdir():
        check(not path.is_symlink(), "Unexpected link in backup")
        if path.is_dir():
            yield from regular_files(path)
        else:
            check(path.is_file(), "Unexpected special file in backup")
            yield path


def inventory(root):
    return {
        path.relative_to(root).as_posix(): digest(path) for path in regular_files(root)
    }


def sql(query):
    return subprocess.run(
        ["psql", "-X", "-w", "-qAt", "-v", "ON_ERROR_STOP=1", "-d", DATABASE],
        text=True,
        input=query,
        capture_output=True,
        check=True,
    ).stdout.strip()


def isolated():
    check(
        sql("""
        SELECT current_user = 'postgres'
            AND current_setting('server_version_num')::integer / 10000 = 16
            AND NOT pg_is_in_recovery()
            AND NOT EXISTS (SELECT FROM pg_tablespace WHERE spcname NOT IN ('pg_global','pg_default'))
            AND NOT EXISTS (SELECT FROM pg_database WHERE datname NOT IN
                ('snow','postgres','template0','template1'))
            AND NOT EXISTS (SELECT FROM pg_stat_activity WHERE backend_type = 'client backend'
                AND pid <> pg_backend_pid())
    """)
        == "t",
        "Require stopped writers and a dedicated, writable PostgreSQL 16 cluster",
    )


def audit(objects):
    isolated()
    hashes = inventory(objects)
    remaining = set(hashes)
    counts = {"ready": 0, "uploading": 0, "failed": 0}
    uploads = sql("""
        SELECT replace(owner_id::text, '-', ''), replace(book_id::text, '-', ''),
               replace(id::text, '-', ''), size, chunk_size, status, sha256, received
          FROM public.upload ORDER BY id
    """)
    for row in uploads.splitlines():
        owner, book, key, size, chunk, status, expected, received = row.split("|")
        size, chunk = int(size), int(chunk)
        indices = json.loads(received)
        label = f"Import {key}"
        check(
            size > 0 and chunk > 0 and status in counts, f"{label} has invalid metadata"
        )
        check(
            isinstance(indices, list)
            and all(type(i) is int for i in indices)
            and indices == sorted(set(indices)),
            f"{label} has invalid chunk numbers",
        )
        full = hashlib.sha256()
        for i in indices:
            name = f"{owner}/{book}/{key}/{i}"
            check(
                0 <= i * chunk < size and name in remaining,
                f"{label} missing chunk {i}",
            )
            path = objects / name
            check(
                path.stat().st_size == min(size - chunk * i, chunk),
                f"{label} bad length {i}",
            )
            full.update(path.read_bytes())
            remaining.remove(name)
        complete = len(indices) == (size + chunk - 1) // chunk
        check(status != "ready" or complete, f"{label} published with gaps")
        if complete and status != "failed":
            check(full.hexdigest() == expected, f"{label} original SHA-256 mismatch")
        counts[status] += 1
    check(
        not remaining, f"{len(remaining)} unaccounted files. Preserve and investigate"
    )
    state = sql(SNAPSHOT.read_text())
    check(
        "alembic_version|" in state and "edition|" in state,
        "Missing application schema",
    )
    return {"database": state, "objects": hashes, "imports": counts}


def save_wal(base, source, destination, point):
    # The segment size can vary. Let PostgreSQL enumerate the exact inclusive interval.
    label = (base / "backup_label").read_text()
    start = re.search(r"^START WAL LOCATION: ([0-9A-F]+/[0-9A-F]+) ", label)
    check(start, "Missing checkpoint location")
    end, stamp = sql(
        f"SELECT pg_create_restore_point('{point}'), clock_timestamp()"
    ).split("|")
    check(re.fullmatch(r"[0-9A-F]+/[0-9A-F]+", end), "Missing recovery LSN")
    sql("SELECT pg_switch_wal()")
    segments = sql(f"""
        WITH pos AS (SELECT '{start[1]}'::pg_lsn AS lo, '{end}'::pg_lsn AS hi,
                     pg_size_bytes(current_setting('wal_segment_size')) AS step)
        SELECT DISTINCT pg_walfile_name(lo + distance) FROM pos,
            generate_series(0, hi - lo, step) AS distance
        UNION SELECT pg_walfile_name(hi) FROM pos
    """).splitlines()
    check(segments, "No WAL segments selected")
    destination.mkdir()
    deadline = time.monotonic() + 120
    for segment in sorted(segments):
        check(re.fullmatch(r"[0-9A-F]{24}", segment), "Invalid WAL name")
        path = source / segment
        while not path.exists():
            check(time.monotonic() < deadline, f"WAL archive missing {segment}")
            time.sleep(0.5)
        check(path.is_file() and not path.is_symlink(), "Invalid WAL file")
        shutil.copyfile(path, destination / segment)
    return stamp, end


def verify_base(base, wal):
    for path in regular_files(base):
        check(path.name != "postmaster.pid", "Unexpected live cluster inside backup")
    subprocess.run(["pg_verifybackup", "-q", "-w", wal, base], check=True)


def backup(args):
    target = args.bundle
    check(args.socket.is_absolute(), "Use the dedicated local database socket")
    os.environ["PGHOST"] = str(args.socket)
    check(
        re.fullmatch(r"[a-zA-Z0-9._-]{1,80}", args.release),
        "Invalid release identifier",
    )
    check(sql("SHOW archive_mode") == "on", "Continuous WAL archiving required")
    check(
        not target.resolve().is_relative_to(args.objects.resolve()),
        "Backup inside originals",
    )
    isolated()
    fresh(target)
    base = target / "base"
    wal = target / "wal"
    expected = audit(args.objects)
    subprocess.run(
        [
            "pg_basebackup",
            "-w",
            "--no-clean",
            "--checkpoint=fast",
            "--wal-method=none",
            "--manifest-checksums=SHA256",
            "-D",
            base,
        ],
        check=True,
    )
    point = "snow_" + uuid.uuid4().hex
    stamp, lsn = save_wal(base, args.wal, wal, point)
    verify_base(base, wal)
    shutil.copytree(args.objects, target / "objects", symlinks=True)
    check(
        audit(target / "objects") == expected, "Application state changed during backup"
    )
    manifest = {
        "release": args.release,
        "point": point,
        "time": stamp,
        "lsn": lsn,
        "base": digest(base / "backup_manifest"),
        "wal": inventory(wal),
        **expected,
    }
    os.sync()
    with (target / "manifest.json").open("x") as stream:
        json.dump(manifest, stream, sort_keys=True)
    os.sync()
    print(f"Backup complete {point} {stamp} SHA256 {digest(target / 'manifest.json')}")


def verify_copy(data, wal, point, objects, manifest):
    with tempfile.TemporaryDirectory(prefix="snow-", dir="/tmp") as socket:
        os.environ["PGHOST"] = socket
        settings = {
            "listen_addresses": "",
            "unix_socket_directories": socket,
            "archive_mode": "off",
            "hot_standby": "off",
            "restore_command": f"cp {wal}/%f %p",
            "recovery_target_name": point,
            "recovery_target_action": "promote",
            "log_statement": "none",
            "log_min_error_statement": "panic",
            "log_parameter_max_length_on_error": "0",
        }
        options = shlex.join([f"--{k}={v}" for k, v in settings.items()])
        (data / "recovery.signal").touch(exist_ok=False)
        control = ["pg_ctl", "-D", data, "-w", "-t", "1800"]
        try:
            subprocess.run(
                [*control, "-l", data.parent / "recovery.log", "-o", options, "start"],
                check=True,
            )
            # pg_ctl may report consistency before recovery has reached the target.
            deadline = time.monotonic() + 1800
            while subprocess.run(
                ["pg_isready", "-q", "-d", DATABASE], check=False
            ).returncode:
                check(
                    (data / "postmaster.pid").is_file() and time.monotonic() < deadline,
                    "PITR failed or timed out. Inspect the isolated recovery.log",
                )
                time.sleep(0.5)
            for field, value in audit(objects).items():
                check(
                    value == manifest[field], f"Recovered {field} differs from backup"
                )
        finally:
            if (data / "postmaster.pid").is_file():
                subprocess.run([*control, "-m", "fast", "stop"], check=True)


def restore(args):
    source = args.bundle
    check(
        not args.target.resolve().is_relative_to(source.resolve()),
        "Target inside backup",
    )
    check(
        SAFE_PATH.fullmatch(str(source)) and source.resolve() == source,
        "Unsafe bundle path",
    )
    manifest_path = source / "manifest.json"
    check(digest(manifest_path) == args.checksum, "Manifest digest mismatch")
    manifest = json.loads(manifest_path.read_text())
    point = manifest["point"]
    check(re.fullmatch("snow_[0-9a-f]{32}", point), "Invalid recovery target")
    check(
        digest(source / "base/backup_manifest") == manifest["base"],
        "Base digest mismatch",
    )
    check(inventory(source / "wal") == manifest["wal"], "WAL digest mismatch")
    check(
        inventory(source / "objects") == manifest["objects"],
        "Originals digest mismatch",
    )
    verify_base(source / "base", source / "wal")
    fresh(args.target)
    data = args.target / "pgdata"
    objects = args.target / "objects"
    shutil.copytree(source / "base", data, symlinks=True)
    shutil.copytree(source / "objects", objects, symlinks=True)
    verify_base(data, source / "wal")
    verify_copy(data, source / "wal", point, objects, manifest)
    print(
        f"Restore verified {point} release {manifest['release']} {manifest['imports']}"
    )


def main():
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--password-file", type=Path)
    commands = cli.add_subparsers(required=True)
    save = commands.add_parser("backup")
    save.add_argument("bundle", type=Path)
    save.add_argument("--release", required=True)
    save.add_argument("--objects", type=Path, default=Path("/objects"))
    save.add_argument("--socket", type=Path, default=Path("/var/run/postgresql"))
    save.add_argument("--wal", type=Path, default=Path("/wal"))
    save.set_defaults(run=backup)
    recover = commands.add_parser("restore")
    recover.add_argument("bundle", type=Path)
    recover.add_argument("target", type=Path)
    recover.add_argument("--checksum", required=True)
    recover.set_defaults(run=restore)
    args = cli.parse_args()
    for key in list(os.environ):
        if key.startswith("PG"):
            del os.environ[key]
    os.environ.update(PGUSER="postgres", PGDATABASE=DATABASE, PGPORT="5432")
    if args.password_file:
        os.environ["PGPASSWORD"] = args.password_file.read_text().strip()
    started = time.monotonic()
    args.run(args)
    print(f"Elapsed {time.monotonic() - started:.2f}s")


if __name__ == "__main__":
    main()
