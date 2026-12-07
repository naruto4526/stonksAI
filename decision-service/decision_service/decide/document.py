"""Find, download and read the document behind an event, once, and keep its text.

Copies are tried in this order: the company's PDF on NSE, the PDF on BSE, a ZIP (its largest
PDF), then NSE's XBRL form. NSE and BSE usually post the same file (32 of 33 events in the
document test), so the first copy that reads is enough.
"""

from __future__ import annotations

import hashlib

from .. import documents
from ..http import HttpClient
from ..models import attachment_key
from ..timeutil import to_iso, utcnow

MIN_TEXT_CHARS = 200  # less than this (a scan with a one-line cover) leaves nothing to judge


def _rank(copy) -> tuple:
    url = (copy["attachment_url"] or "").lower().split("?")[0]
    kind = 0 if url.endswith(".pdf") else 1 if url.endswith(".zip") else 2 if url.endswith(".xml") else 3
    return (kind, 0 if copy["exchange"] == "NSE" else 1)


def ranked_copies(copies) -> list:
    """Distinct attachments of an event, best first."""
    seen, out = set(), []
    for copy in sorted(copies, key=_rank):
        key = (copy["exchange"], attachment_key(copy["attachment_url"]))
        if copy["attachment_url"] and key not in seen:
            seen.add(key)
            out.append(copy)
    return out


def get_document(store, event_id: int, client: HttpClient, out_dir) -> dict:
    """The event's document as a dict (a documents row), or {"error": ...} if no copy could be read.

    The first copy that reads fully wins. If every copy looks scanned (little text a page, often a
    typed cover letter in front of scanned pages), the one with the most text is used, marked scanned.
    """
    existing = store.document_for_event(event_id)
    if existing is not None:
        return dict(existing)
    problems, partial = [], None
    for copy in ranked_copies(store.event_copies(event_id)):
        key = attachment_key(copy["attachment_url"])
        fetched = documents.fetch_cached(client, copy["attachment_url"], copy["exchange"], key, out_dir)
        label = f"{copy['exchange']} {key}"
        if fetched["error"]:
            problems.append(f"{label}: {fetched['error']}")
            continue
        try:
            text, info = documents.extract_text(fetched["body"], fetched["kind"])
        except Exception as exc:
            problems.append(f"{label}: {type(exc).__name__}: {exc}"[:200])
            continue
        if info.get("error") or not text.strip():
            problems.append(f"{label}: {info.get('error') or 'no text'}")
            continue
        row = {
            "event_id": event_id, "exchange": copy["exchange"], "source": copy["source"],
            "url": fetched["url"], "kind": fetched["kind"], "bytes": len(fetched["body"]),
            "sha256": hashlib.sha256(fetched["body"]).hexdigest(), "pages": info.get("pages"),
            "chars": len(text), "scanned": int(bool(info.get("scanned"))), "text": text,
            "fetched_at": to_iso(utcnow()), "fetch_ms": fetched["elapsed_ms"], "extract_ms": info.get("extract_ms"),
        }
        if row["scanned"]:
            problems.append(f"{label}: looks scanned ({info.get('chars', 0):,} characters of text)")
            if partial is None or row["chars"] > partial["chars"]:
                partial = row
            continue
        row["id"] = store.save_document(**row)
        return row
    if partial is not None and partial["chars"] >= MIN_TEXT_CHARS:
        partial["id"] = store.save_document(**partial)
        return partial
    return {"error": "; ".join(problems) or "no attachment"}
