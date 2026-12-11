"""Run the real PostgreSQL memory suite on a disposable loopback cluster.

Requires PostgreSQL with pgvector installed and server/client tools in PATH, a non-root account, and the
backend's locked dependencies already installed. Does not start Docker, read
a daily database, or download models or dependencies.
"""

import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ("pg_config", "initdb", "pg_ctl", "createdb", "pg_dump", "pg_restore", "uv")
TEST_FILE = "test_memory_integration.py"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _run(work: Path) -> int:
    cluster = work / "cluster"
    password = secrets.token_urlsafe(24)
    pwfile = work / "bootstrap-password"
    with pwfile.open("x", encoding="ascii") as file:
        pwfile.chmod(0o600)
        file.write(password + "\n")
    port = str(_free_port())
    # Never inherit a libpq service name, host override, passfile or certificate selection.
    pg_env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    subprocess.run(["initdb", "-D", str(cluster), "-U", "doghunt", f"--pwfile={pwfile}",
                    "--auth-local=trust", "--auth-host=scram-sha-256", "--no-locale", "--encoding=UTF8"],
                   env=pg_env, stdout=subprocess.DEVNULL, check=True, timeout=30)
    ctl = ["pg_ctl", "-D", str(cluster)]
    try:
        subprocess.run([*ctl, "-l", str(work / "postgres.log"), "-o", f"-h 127.0.0.1 -p {port} -k {work}",
                        "-w", "start"], env=pg_env, check=True, timeout=30)
        subprocess.run(["createdb", "-h", str(work), "-p", port, "-U", "doghunt", "doghunt"],
                       env=pg_env, check=True, timeout=10)
        env = dict(pg_env, DOGHUNT_TEST_INTEGRATION="1", DOGHUNT_TEST_DB_NAME="doghunt_isolated_itest",
                   DOGHUNT_DB_HOST="127.0.0.1", DOGHUNT_DB_PORT=port, DOGHUNT_DB_NAME="doghunt",
                   DOGHUNT_DB_USER="doghunt", DOGHUNT_DB_PASSWORD=password, DOGHUNT_MODEL_BASE_URL="",
                   DOGHUNT_MODEL_API_KEY="", DOGHUNT_EMBEDDING_DIM="16", DOGHUNT_DB_STATEMENT_TIMEOUT_MS="2000",
                   DOGHUNT_DB_ECHO="false")
        command = ["uv", "run", "--offline", "--locked", "--no-sync", "python", "-m", "unittest",
                   "discover", "-s", "tests", "-p", TEST_FILE, "-v"]
        result = subprocess.run(command, cwd=ROOT / "backend", env=env, text=True, check=False,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90)
        print(result.stdout.replace(password, "***"), end="", flush=True)
        if result.returncode:
            return result.returncode
        if not re.search(r"^Ran [1-9][0-9]* tests? in ", result.stdout, re.MULTILINE) or "skipped=" in result.stdout:
            print("PostgreSQL acceptance requires actual tests with no skipped cases.", file=sys.stderr)
            return 1
        return 0
    finally:
        status = subprocess.run([*ctl, "status"], env=pg_env, stdout=subprocess.DEVNULL, timeout=10)
        if status.returncode == 0:
            subprocess.run([*ctl, "-m", "fast", "-w", "stop"], env=pg_env, check=True, timeout=30)


def main() -> int:
    missing = [tool for tool in TOOLS if shutil.which(tool) is None]
    if missing:
        print("Missing PostgreSQL test tools: " + ", ".join(missing), file=sys.stderr)
        return 2
    sharedir = subprocess.check_output(["pg_config", "--sharedir"], text=True).strip()
    if not (Path(sharedir) / "extension" / "vector.control").exists():
        print("This PostgreSQL installation needs pgvector for migration 0003.", file=sys.stderr)
        return 2
    if os.geteuid() == 0:
        print("Use a non-root account to test a disposable PostgreSQL cluster.", file=sys.stderr)
        return 2
    try:
        # Short, private directory prevents Unix socket path length problems on macOS.
        with TemporaryDirectory(prefix="doghunt-pg-", dir="/tmp") as directory:
            return _run(Path(directory))
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as error:
        print(f"Disposable PostgreSQL run failed: {type(error).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
