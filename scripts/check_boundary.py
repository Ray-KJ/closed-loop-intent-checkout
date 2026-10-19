"""Run inside LLM in default Compose mode; check the previously open host routes."""

import os
import socket


def must_be_unreachable(host, port):
    try:
        with socket.create_connection((host, port), timeout=2):
            pass
    except OSError:
        print(f"LLM boundary: {host}:{port} unreachable")
        return
    raise AssertionError(f"LLM can reach {host}:{port}; use default Compose without backend ports")


assert not any(
    key.startswith(("POSTGRES_", "CORE_DB_")) or key == "DATABASE_URL" for key in os.environ
), "LLM must not receive database credentials"
must_be_unreachable("db", 5432)
must_be_unreachable("host.docker.internal", 5434)
must_be_unreachable("host.docker.internal", 8000)
