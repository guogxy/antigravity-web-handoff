#!/usr/bin/env python3
"""Submit an iOS handoff to a Grok Chat Automation webhook."""

import argparse
import base64
import binascii
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit
import uuid


MAX_BODY_BYTES = 1024 * 1024
TIMEOUT_SECONDS = 20


def https_url(value):
    try:
        parsed = urlsplit(value)
        valid_port = parsed.port is None or parsed.port > 0
    except ValueError:
        return None
    if (parsed.scheme != "https" or not parsed.hostname or not valid_port
            or parsed.username is not None or parsed.password is not None or "#" in value
            or any(not 33 <= ord(character) <= 126 for character in value)):
        return None
    return parsed


def load_job(path):
    try:
        job = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        raise ValueError("Could not read the handoff JSON file.") from None
    if not isinstance(job, dict):
        raise ValueError("Handoff JSON must be an object.")

    for field in ("job_id", "issue_url", "base_sha", "question"):
        if not isinstance(job.get(field), str) or not job[field].strip():
            raise ValueError(f"Handoff JSON requires a nonempty string '{field}'.")
    if https_url(job["issue_url"]) is None:
        raise ValueError("Handoff 'issue_url' must be an absolute HTTPS URL.")
    if re.fullmatch(r"[0-9a-fA-F]{40}", job["base_sha"]) is None:
        raise ValueError("Handoff 'base_sha' must be a full, 40-character Git commit SHA.")

    try:
        body = json.dumps(job, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    except (ValueError, RecursionError):
        raise ValueError("Handoff JSON could not be encoded as UTF-8 JSON.") from None
    if len(body) > MAX_BODY_BYTES:
        raise ValueError("Handoff JSON exceeds the 1 MiB webhook request limit.")
    return body


def load_config():
    endpoint = https_url(os.environ.get("IOS_HANDOFF_GROK_URL", ""))
    if endpoint is None:
        raise ValueError("Set IOS_HANDOFF_GROK_URL to the HTTPS endpoint copied from Grok.")

    secret = os.environ.get("IOS_HANDOFF_GROK_SECRET", "")
    prefix = "whsec_"
    try:
        key = base64.b64decode(secret[len(prefix):], validate=True) if secret.startswith(prefix) else b""
    except (ValueError, binascii.Error):
        key = b""
    if not key:
        raise ValueError("Set IOS_HANDOFF_GROK_SECRET to the whsec_ signing secret copied from Grok.")
    return endpoint, key


def signed_headers(body, key, delivery_id, timestamp):
    signed = f"{delivery_id}.{timestamp}.".encode() + body
    signature = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode("ascii")
    return {
        "Content-Type": "application/json",
        "webhook-id": delivery_id,
        "webhook-timestamp": timestamp,
        "webhook-signature": f"v1,{signature}",
    }


def send(endpoint, key, body):
    delivery_id = f"msg_{uuid.uuid4().hex}"
    headers = signed_headers(body, key, delivery_id, str(int(time.time())))
    target = endpoint.path or "/"
    if endpoint.query:
        target += f"?{endpoint.query}"

    # A single HTTPS request keeps the secret URL and signature off redirect destinations.
    connection = http.client.HTTPSConnection(endpoint.hostname, endpoint.port, timeout=TIMEOUT_SECONDS)
    try:
        connection.request("POST", target, body=body, headers=headers)
        with connection.getresponse() as response:
            return response.status
    finally:
        connection.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", nargs="?", type=Path, metavar="job.json")
    parser.add_argument("--check", action="store_true", help="Validate locally without sending a request.")
    args = parser.parse_args(argv)
    if args.job is None and not args.check:
        parser.error("job.json is required when sending a request")

    try:
        endpoint, key = load_config()
        body = load_job(args.job) if args.job is not None else None
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2

    if args.check:
        print("Local webhook configuration is valid.")
        return 0

    try:
        status = send(endpoint, key, body)
    except (OSError, http.client.HTTPException, ValueError):
        print("Delivery could not be confirmed. Check Grok run history before retrying.", file=sys.stderr)
        return 1

    if status != 202:
        print(f"Grok webhook returned HTTP {status}. Check Grok run history before retrying.", file=sys.stderr)
        return 1
    print("Grok accepted the request (HTTP 202). See Grok Automations for the result.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
