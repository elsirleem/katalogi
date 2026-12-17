import pytest
from fastapi import HTTPException

from katalogi.api.pagination import decode_cursor, encode_cursor
from katalogi.serving.mongo import Position


@pytest.mark.parametrize("votes", [3_274_269, 0, None])
def test_cursor_round_trips(votes: int | None) -> None:
    position = Position(votes, "kt_958c9df0c86c28c5")
    cursor = encode_cursor(position)

    assert decode_cursor(cursor) == position
    assert cursor.isascii() and "=" not in cursor  # safe in a query string as is


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "%%%",
        encode_cursor(Position(1, "kt_958c9df0c86c28c5"))[:-3],
        "WyJhIiwia3RfOTU4YzlkZjBjODZjMjhjNSJd",  # ["a","kt_958c9df0c86c28c5"]: votes not a number
        "W3RydWUsImt0Xzk1OGM5ZGYwYzg2YzI4YzUiXQ",  # [true, ...]: a bool is not a vote count
        "Wy0xLCJrdF85NThjOWRmMGM4NmMyOGM1Il0",  # [-1, ...]
        "WzEsMiwzXQ",  # [1,2,3]
    ],
)
def test_bad_cursors_are_rejected(cursor: str) -> None:
    with pytest.raises(HTTPException) as exc:
        decode_cursor(cursor)
    assert exc.value.status_code == 422
