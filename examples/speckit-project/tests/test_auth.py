import pytest

from src.auth import Account

# Every short id in this file (FR-001...) belongs to the 001-user-auth spec.
pytestmark = pytest.mark.spec("001-user-auth")


@pytest.mark.req("FR-001")
def test_account_locks_after_five_failures():
    a = Account()
    for _ in range(4):
        a.fail()
    assert not a.locked
    a.fail()
    assert a.locked


@pytest.mark.req("FR-002")
def test_success_resets_the_counter():
    a = Account()
    a.fail()
    a.succeed()
    assert a.failed == 0


@pytest.mark.req("SC-001")
def test_locked_account_stays_locked():
    a = Account()
    for _ in range(5):
        a.fail()
    a.succeed()
    assert a.locked
