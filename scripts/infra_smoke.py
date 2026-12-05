"""Exercise the optional teaching services running in local Docker Compose."""

from contextlib import closing
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import subprocess
import sys
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]


def compose(*args: str) -> str:
    result = subprocess.run(
        ["docker", "compose", "--profile", "infra", *args],
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=25,
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"docker compose {' '.join(args[:3])}: {detail}")
    return result.stdout.strip()


def loopback_port(service: str, container_port: int) -> int:
    host, separator, port = compose("port", service, str(container_port)).rpartition(":")
    if not separator or host != "127.0.0.1" or not port.isdecimal():
        raise RuntimeError(f"Expected a published loopback port for {service}.")
    return int(port)


def request(port: int, method: str, path: str, payload: dict | None = None) -> bytes:
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    with closing(HTTPConnection("127.0.0.1", port, timeout=8)) as connection:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        result = response.read()
        if response.status != 200:
            raise RuntimeError(f"{method} {path} returned HTTP {response.status}.")
        return result


def check_redis() -> str:
    key = f"orderflow:infra-smoke:{uuid4().hex}"
    expected = "refund-cn@18#R001"
    if compose("exec", "-T", "redis", "redis-cli", "--raw", "SET", key, expected, "NX", "EX", "60") != "OK":
        raise RuntimeError("Redis did not create the temporary teaching key.")
    try:
        if compose("exec", "-T", "redis", "redis-cli", "--raw", "GET", key) != expected:
            raise RuntimeError("Redis returned a different value.")
    finally:
        compose("exec", "-T", "redis", "redis-cli", "--raw", "DEL", key)
    return expected


def check_postgres() -> str:
    # Use the configured teaching credentials without publishing a database port.
    value = compose(
        "exec", "-T", "postgres", "sh", "-ec",
        'export PGPASSWORD="$POSTGRES_PASSWORD" PGCONNECT_TIMEOUT=3; '
        'exec psql -X -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" '
        '-At -v ON_ERROR_STOP=1 -c "SELECT current_database()"',
    )
    if value != "orderflow_lab":
        raise RuntimeError("PostgreSQL query returned an unexpected database name.")
    return value


def check_qdrant() -> str:
    port = loopback_port("qdrant", 6333)
    request(port, "GET", "/readyz")
    collection = f"/collections/orderflow_smoke_{uuid4().hex}"
    request(port, "PUT", collection, {"vectors": {"size": 3, "distance": "Cosine"}})
    try:
        request(
            port,
            "PUT",
            f"{collection}/points?wait=true",
            {"points": [
                {"id": 1, "vector": [1, 0, 0], "payload": {"rule_id": "R001"}},
                {"id": 2, "vector": [0, 1, 0], "payload": {"rule_id": "fixture-secondary"}},
            ]},
        )
        result = json.loads(request(
            port, "POST", f"{collection}/points/query",
            {"query": [1, 0, 0], "limit": 1, "with_payload": True},
        ))
        points = result["result"]["points"]
        if len(points) != 1 or points[0]["payload"]["rule_id"] != "R001":
            raise RuntimeError("Qdrant did not return the expected nearest fixture.")
    finally:
        request(port, "DELETE", collection)
    return "R001"


def main() -> int:
    try:
        request(loopback_port("app", 8100), "GET", "/health/ready")
        results = {
            "orderflow_ready": True,
            "redis_roundtrip": check_redis(),
            "postgres_selected_database": check_postgres(),
            "qdrant_nearest_rule": check_qdrant(),
        }
    except (OSError, RuntimeError, HTTPException, subprocess.SubprocessError, ValueError, KeyError) as error:
        print(f"Infrastructure smoke failed. {error}", file=sys.stderr)
        return 1
    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
