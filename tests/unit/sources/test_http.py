import httpx
import pytest

from katalogi.sources.http import RateLimiter, RetryableStatusError, raise_for_retryable


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def test_rate_limiter_spaces_calls() -> None:
    clock = FakeClock()
    limiter = RateLimiter(4, clock=clock, sleep=clock.sleep)

    for _ in range(3):
        limiter.acquire()

    assert clock.sleeps == pytest.approx([0.25, 0.25])


def test_rate_limiter_does_not_sleep_when_calls_are_already_slow() -> None:
    clock = FakeClock()
    limiter = RateLimiter(4, clock=clock, sleep=clock.sleep)

    limiter.acquire()
    clock.now += 1.0
    limiter.acquire()

    assert clock.sleeps == []


@pytest.mark.parametrize(
    ("status", "retryable"), [(200, False), (404, False), (429, True), (500, True), (503, True)]
)
def test_raise_for_retryable(status: int, retryable: bool) -> None:
    response = httpx.Response(status, request=httpx.Request("GET", "https://example.test"))
    if retryable:
        with pytest.raises(RetryableStatusError):
            raise_for_retryable(response)
    else:
        raise_for_retryable(response)


def test_retry_after_header_is_parsed() -> None:
    response = httpx.Response(
        429, headers={"Retry-After": "7"}, request=httpx.Request("GET", "https://example.test")
    )
    assert RetryableStatusError(response).retry_after == 7.0
