from katalogi.api.health import MongoCheck
from tests.unit.api.test_api import FakeRepository


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_the_answer_is_reused_until_it_expires() -> None:
    clock, repo = Clock(), FakeRepository([])
    check = MongoCheck(ttl=10, clock=clock)

    assert check.ok(repo)
    clock.now += 9.9
    assert check.ok(repo)
    assert repo.pings == 1

    clock.now += 0.1
    assert check.ok(repo)
    assert repo.pings == 2


def test_an_outage_is_reported_and_noticed_when_it_ends() -> None:
    clock, repo = Clock(), FakeRepository([], healthy=False)
    check = MongoCheck(ttl=10, clock=clock)

    assert not check.ok(repo)
    repo.healthy = True
    assert not check.ok(repo)  # still the cached answer: no extra load on a struggling DB

    clock.now += 10
    assert check.ok(repo)
