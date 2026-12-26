import pytest

from clientele.http.keepalive import Keepalive


def test_ping_after_the_interval_and_then_give_up():
    state = Keepalive(20)
    assert (state.ping_due(), state.remaining) == (False, 20)
    state.add_wait(15)
    assert (state.ping_due(), state.remaining) == (False, 5)
    state.add_wait(6)
    assert (state.ping_due(), state.remaining) == (True, 20)
    state.add_wait(20)
    with pytest.raises(ConnectionError, match="did not answer a ping within 20 seconds"):
        state.ping_due()


def test_any_data_starts_again():
    state = Keepalive(20)
    state.add_wait(20)
    assert state.ping_due()
    state.add_wait(19)
    state.data_received()
    state.add_wait(20)

    assert state.ping_due()


def test_no_interval_means_no_pings():
    state = Keepalive(None)
    state.add_wait(10_000)

    assert (state.ping_due(), state.remaining) == (False, None)
