"""Stored table files for the row tests, without a database: parsed, joined and cut into
passages by the application's own code, then read back."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

import pytest

from app.documents import checked, store, table_rows
from app.documents.chunker import chunk_document
from app.documents.parsers import parse_csv, parse_xlsx
from tests.integration.retrieval_support import csv_of, xlsx_of


def stored(title: str, data: bytes) -> tuple[checked.Source, list[Any]]:
    doc = parse_xlsx(data) if data[:2] == b"PK" else parse_csv(data)
    source = checked.Source(uuid.uuid4(), title, 1, 1, doc.text, "0" * 64)
    return source, list(chunk_document(doc))


def csv_file(title: str, rows: Sequence[Sequence[str]]) -> tuple[checked.Source, list[Any]]:
    return stored(title, csv_of(rows))


def excel(title: str, sheets: dict[str, Any]) -> tuple[checked.Source, list[Any]]:
    return stored(title, xlsx_of(sheets))


def planned(
    monkeypatch: pytest.MonkeyPatch,
    question: str,
    *files: tuple[checked.Source, list[Any]],
    original: str | None = None,
) -> checked.Plan | None:
    """``table_rows.plan`` over these files; the database reads are replaced."""

    sources = [s for s, _ in files]
    chunks = {s.document_id: c for s, c in files}
    monkeypatch.setattr(store, "table_files", lambda *_: list(chunks))
    monkeypatch.setattr(store, "document_chunks", lambda *_: chunks)
    monkeypatch.setattr(checked, "read", lambda *_a, **_k: checked.Scan(sources=tuple(sources)))
    row = SimpleNamespace(required_dataset_id=None)
    elig: Any = SimpleNamespace(point_ids=(), candidates=dict.fromkeys(chunks, row))
    conn: Any = None
    found = table_rows.plan(conn, uuid.uuid4(), elig, question, original)
    if found is None:
        return None
    for statement in found[0].statements:
        made_again(statement)
    return found[0]


def made_again(statement: checked.Statement) -> None:
    """What the workflow checks before publication: the same rows give the same words."""

    source = statement.spans[0].source
    row: Any = SimpleNamespace(
        document_id=source.document_id,
        version=1,
        generation=1,
        canonical_text=source.text,
        text_sha256=source.text_sha256,
    )
    sentence = {"text": statement.text, "rows": statement.rows}
    assert table_rows.problem(sentence, source.title, row) is None
