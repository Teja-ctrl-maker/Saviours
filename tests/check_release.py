"""Read-only release checks for the local app or its Railway service."""

import argparse
import hashlib
import json
from urllib.parse import quote
from urllib.request import urlopen


def check(base, incident=None, expected=None):
    def get(path):
        with urlopen(base + path, timeout=30) as response:
            return json.load(response)

    health = get("/health")
    if health.get("database") != "ready" or health.get("status") != "ok":
        raise RuntimeError("Database unavailable")
    if base.startswith("https://") and health.get("storage") != "railway_volume":
        raise RuntimeError("Expected Railway volume")
    result = get("/api/intelligence/HIST-058219?question=contract")
    if (
        result["dataset"] != "SYNTHETIC"
        or result["execution_allowed"]
        or result["gross"] != 4200000
        or result["citation"] not in result["answer"]
    ):
        raise RuntimeError("Risk explorer release mismatch")
    if incident:
        report = get("/api/v1/incidents/" + quote(incident, safe=""))
        digest = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()
        if expected and digest != expected:
            raise RuntimeError("Saved report changed")
        print("Incident digest", digest)
    print("PASS", health["storage"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--incident")
    parser.add_argument("--expected")
    args = parser.parse_args()
    if args.expected and not args.incident:
        parser.error("--expected requires --incident")
    check(
        "https://saviours-private-production.up.railway.app"
        if args.live
        else "http://127.0.0.1:8794",
        args.incident,
        args.expected,
    )
