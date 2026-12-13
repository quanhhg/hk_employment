"""Run the saved notebooks and PostgreSQL analysis from the project directory."""

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / ".local"
CLUSTER = STATE / "postgres"
SOCKET = STATE / "socket"
PORT = "55432"
DATABASE = "hk_employment"
REPORT = Path.home() / "Documents/Document/personal project/hk_employment/hk_employment_report.pdf"
POSTGRES_APP = Path("/Applications/Postgres.app/Contents/Versions/latest/bin")
APP_PYTHON = Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3"
TABLES = {"655-82101": "key_industries", "210-06306": "workforce_demographics"}


def read_sources():
    """Read only the two extracts and their matching codebooks."""
    raw = ROOT / "data/raw"
    return {table: ((raw / f"Table {table}.csv").read_bytes(),
                    (raw / f"Table_meta {table}.csv").read_bytes()) for table in TABLES}


def read_processed(root=ROOT):
    return {table: (root / f"data/processed/{name}_clean.csv").read_bytes()
            for table, name in TABLES.items()}


def fingerprints(sources, processed):
    """Use the same six SHA-256 values at load time and before publishing."""
    return [{"table_id": table, "source_file": f"Table {table}.csv",
             "source_hash": hashlib.sha256(raw).hexdigest(),
             "metadata_hash": hashlib.sha256(metadata).hexdigest(),
             "processed_hash": hashlib.sha256(processed[table]).hexdigest()}
            for table, (raw, metadata) in sorted(sources.items())]


def pg_tool(name):
    directory = os.environ.get("HK_PG_BIN")
    if directory:
        return str(Path(directory) / name)
    # Prefer the same PostgreSQL distribution for every server/client binary.
    if (POSTGRES_APP / name).is_file():
        return str(POSTGRES_APP / name)
    executable = shutil.which(name)
    if not executable:
        raise RuntimeError(f"Install PostgreSQL 15+ or set HK_PG_BIN (missing {name}).")
    return executable


def psql(database=DATABASE):
    import getpass
    return [pg_tool("psql"), "-X", "--no-password", "-v", "ON_ERROR_STOP=1",
            "-h", str(SOCKET), "-p", PORT, "-U", getpass.getuser(), "-d", database]


def start():
    SOCKET.mkdir(mode=0o700, exist_ok=True)
    if not (CLUSTER / "PG_VERSION").exists():
        # Install a successfully initialized cluster as one directory.
        with TemporaryDirectory(dir=STATE, prefix="init-") as staging:
            candidate = Path(staging) / "postgres"
            subprocess.run([pg_tool("initdb"), "-D", candidate, "--encoding=UTF8", "--locale=C",
                            "--auth-local=peer", "--auth-host=scram-sha-256"], check=True,
                           stdout=subprocess.DEVNULL)
            candidate.rename(CLUSTER)
    ctl = [pg_tool("pg_ctl"), "-D", str(CLUSTER)]
    if subprocess.run([*ctl, "status"], stdout=subprocess.DEVNULL).returncode != 0:
        # Quote the server argument for pg_ctl's shell, including workspace paths with spaces.
        import shlex
        options = shlex.join(["-k", str(SOCKET), "-p", PORT, "-c", "listen_addresses=127.0.0.1",
                              "-c", "unix_socket_permissions=0700"])
        subprocess.run([*ctl, "-l", str(STATE / "postgres.log"), "-o", options, "-w", "start"],
                       check=True)
    exists = subprocess.check_output([*psql("postgres"), "-Atc",
                                      "SELECT 1 FROM pg_database WHERE datname = 'hk_employment'"],
                                     text=True).strip()
    if not exists:
        subprocess.run([*psql("postgres"), "-c", "CREATE DATABASE hk_employment"], check=True)


def clean(notebook_dir):
    # A fresh IPython process per notebook supports display() and propagates cell failures.
    for dataset in TABLES.values():
        name = f"{dataset}_cleaning"
        log = STATE / f"{name}.log"
        print(f"Running {name}.ipynb", flush=True)
        with log.open("w") as stream:
            result = subprocess.run([sys.executable, __file__, "_notebook", name],
                                    cwd=notebook_dir, stdout=stream, stderr=subprocess.STDOUT)
        if result.returncode:
            print(log.read_text()[-3600:], file=sys.stderr)
            raise RuntimeError(f"Cleaning failed. See {log}")


def execute_notebook(name):
    from IPython.core.interactiveshell import InteractiveShell
    shell = InteractiveShell.instance()
    cells = json.loads((ROOT / "notebook" / f"{name}.ipynb").read_text())["cells"]
    for index, cell in enumerate(cells, 1):
        if cell["cell_type"] == "code":
            print(f"Cell {index}", flush=True)
            shell.run_cell("".join(cell["source"])).raise_error()


def refresh():
    # Run the original cells against one fixed copy of the two source pairs.
    # Relative notebook paths work identically in the staging directory.
    sources = read_sources()
    with TemporaryDirectory(dir=STATE, prefix="load-") as folder:
        staging = Path(folder)
        raw = staging / "data/raw"
        raw.mkdir(parents=True)
        (staging / "notebook").mkdir()
        for table, (data, metadata) in sources.items():
            (raw / f"Table {table}.csv").write_bytes(data)
            (raw / f"Table_meta {table}.csv").write_bytes(metadata)
        clean(staging / "notebook")
        if sources != read_sources():
            raise RuntimeError("Source files changed during cleaning. Run the project again.")

        # The hashes and the database load use the very same staged files.
        release = fingerprints(sources, read_processed(staging))
        subprocess.run([*psql(), "--single-transaction", "-v", "release_json=" + json.dumps(release),
                        "-f", ROOT / "sql/refresh.sql"], cwd=staging, check=True)
        # Keep both prior exports if either notebook or any SQL check failed.
        output = ROOT / "data/processed"
        output.mkdir(parents=True, exist_ok=True)
        for name in TABLES.values():
            csv_name = f"{name}_clean.csv"
            (staging / "data/processed" / csv_name).replace(output / csv_name)


def report_python():
    for interpreter in (sys.executable, APP_PYTHON):
        if Path(interpreter).is_file() and subprocess.run(
            [interpreter, "-c", "import reportlab"], stderr=subprocess.DEVNULL
        ).returncode == 0:
            return interpreter
    raise RuntimeError("Install the reportlab dependency in the project Python environment.")


@contextlib.contextmanager
def project_lock():
    STATE.mkdir(mode=0o700, exist_ok=True)
    with (STATE / "pipeline.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    run = commands.add_parser("run", help="clean, reload, analyse, forecast and build the PDF")
    run.add_argument("--report", type=Path, default=REPORT, help="destination PDF")
    for action in ("start", "sql", "stop"):
        commands.add_parser(action)
    args = parser.parse_args()
    with project_lock():
        if args.action == "stop":
            if (CLUSTER / "postmaster.pid").exists():
                subprocess.run([pg_tool("pg_ctl"), "-D", CLUSTER, "-m", "fast", "-w", "stop"], check=True)
            return
        start()
        if args.action == "run":
            interpreter = report_python()
            refresh()
            subprocess.run([interpreter, ROOT / "scripts/report.py", args.report.resolve()],
                           cwd=ROOT, check=True)
        elif args.action == "start":
            print(f"Database {DATABASE}, TCP 127.0.0.1:{PORT}, socket {SOCKET}")
    if args.action == "sql":
        os.execv(psql()[0], psql())


if __name__ == "__main__":
    if sys.argv[1:2] == ["_notebook"]:
        execute_notebook(sys.argv[2])
    else:
        main()
