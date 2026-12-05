"""A worker process for ``test_documents_ingestion``: runs the real ingestion task, stops at
a stage, reports it on stdout and waits there to be killed."""

from __future__ import annotations

import sys

from app.tasks import documents


def main(job_id: str, tenant_id: str, stage: str) -> None:
    def fault(name: str) -> None:
        if name == stage:
            print("blocked", flush=True)
            sys.stdin.read()  # the parent never writes: only its SIGKILL ends this process

    documents._get_runner().fault = fault
    documents.ingest_document(job_id, tenant_id)


if __name__ == "__main__":
    main(*sys.argv[1:])
