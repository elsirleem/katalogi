"""Cursor pagination: a page ends at a Position, and the cursor is that Position, encoded.

Cursors are opaque to clients (base64url JSON) so the list order can change without breaking
them as an API contract: clients pass `next_cursor` back unchanged.
"""

import base64
import binascii
import json
import re

from fastapi import HTTPException
from pydantic import BaseModel, Field

from katalogi.models import KATALOGI_ID_PATTERN, TitleSummary
from katalogi.serving.mongo import Position, TitleFilter, TitleRepository

_KATALOGI_ID = re.compile(KATALOGI_ID_PATTERN)


class TitlePage(BaseModel):
    items: list[TitleSummary]
    next_cursor: str | None = Field(
        None, description="Pass as `cursor` for the next page; null on the last page."
    )


def encode_cursor(position: Position) -> str:
    raw = json.dumps([position.imdb_votes, position.katalogi_id], separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> Position:
    try:
        votes, katalogi_id = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        valid_votes = votes is None or (type(votes) is int and votes >= 0)
        if not (valid_votes and isinstance(katalogi_id, str) and _KATALOGI_ID.match(katalogi_id)):
            raise ValueError(cursor)
    except (ValueError, TypeError, binascii.Error) as exc:
        raise HTTPException(
            422, "Invalid cursor: pass next_cursor from the previous page unchanged"
        ) from exc
    return Position(votes, katalogi_id)


def fetch_page(
    repo: TitleRepository, title_filter: TitleFilter, cursor: str | None, limit: int
) -> TitlePage:
    after = decode_cursor(cursor) if cursor else None
    rows = repo.list_titles(title_filter, after, limit + 1)  # one extra: is there a next page?
    items = rows[:limit]
    more = len(rows) > limit
    return TitlePage(
        items=items, next_cursor=encode_cursor(Position.of(items[-1])) if more else None
    )
