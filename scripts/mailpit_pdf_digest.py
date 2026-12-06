#!/usr/bin/env python3
"""Show what Mailpit received for one report email: body size and each attachment's SHA-256.

Compare the PDF digest printed here with the draft's attachment digest (shown under the
draft in Approvals, and returned by the API as ``attachment.sha256``). Standard library
only; reads the local development Mailpit API.

    python3 scripts/mailpit_pdf_digest.py                     # the latest message
    python3 scripts/mailpit_pdf_digest.py --message-id '<key@eaios.local>'
    python3 scripts/mailpit_pdf_digest.py --expect-sha256 <digest>   # exit 1 on mismatch
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.parse
import urllib.request
from typing import Any


def get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=10) as response:  # noqa: S310 - local Mailpit
        data: bytes = response.read()
    return data


def get_json(url: str) -> Any:
    return json.loads(get(url))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--api", default="http://127.0.0.1:8025", help="Mailpit base URL")
    parser.add_argument("--message-id", help="Message-ID header (default: the latest message)")
    parser.add_argument("--expect-sha256", help="fail unless exactly one PDF has this digest")
    args = parser.parse_args(argv)
    api = args.api.rstrip("/")

    if args.message_id:
        bare = args.message_id.strip().strip("<>")
        query = urllib.parse.urlencode({"query": f"message-id:{bare}", "limit": 5})
        found = get_json(f"{api}/api/v1/search?{query}")["messages"]
        found = [m for m in found if m.get("MessageID") == bare]
    else:
        found = get_json(f"{api}/api/v1/messages?limit=1")["messages"]
    if not found:
        print("No such message in Mailpit.", file=sys.stderr)
        return 1
    message = get_json(f"{api}/api/v1/message/{found[0]['ID']}")
    text = message.get("Text") or ""
    print(f"Subject:    {message.get('Subject')}")
    print(f"Message-ID: <{message.get('MessageID')}>")
    print(f"To:         {', '.join(a.get('Address', '') for a in message.get('To') or [])}")
    print(f"Body:       {len(text.splitlines())} lines, {len(text)} characters")
    pdfs = []
    for part in message.get("Attachments") or []:
        content = get(f"{api}/api/v1/message/{message['ID']}/part/{part['PartID']}")
        digest = hashlib.sha256(content).hexdigest()
        print(f"Attachment: {part.get('FileName')} {part.get('ContentType')} {len(content)} bytes")
        print(f"  SHA-256:  {digest}")
        if part.get("ContentType") == "application/pdf":
            pdfs.append(digest)
    print(f"PDF attachments: {len(pdfs)}")
    if args.expect_sha256:
        ok = pdfs == [args.expect_sha256.lower()]
        print("Digest matches the reviewed file." if ok else "Digest does NOT match.")
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
