from app.engine.trace import CASH, follow
from tests.people import MULE, SECOND_MULE, SHOP, VICTIM, minute, paid


def test_money_is_followed_through_accounts_to_cash():
    theft = paid("TX-1", VICTIM, MULE, 50_000, 0)
    onward = paid("TX-2", MULE, SECOND_MULE, 30_000, 3)
    cash = paid("TX-3", SECOND_MULE, CASH, 10_000, 5)
    trace = follow([theft], {MULE: [theft, onward], SECOND_MULE: [onward, cash]})
    assert {name: holding.remaining for name, holding in trace.holdings.items()} == {MULE: 20_000, SECOND_MULE: 20_000}
    assert (trace.stolen, trace.cashed_out) == (50_000, 10_000)
    assert not trace.unexplored


def test_only_as_much_as_arrived_counts_as_stolen():
    theft = paid("TX-1", VICTIM, MULE, 20_000, 0)
    bigger = paid("TX-2", MULE, SECOND_MULE, 35_000, 2)
    trace = follow([theft], {MULE: [theft, bigger]})
    assert trace.holdings[SECOND_MULE].arrived == 20_000


def test_everyday_spending_and_earlier_payments_are_left_out():
    theft = paid("TX-1", VICTIM, MULE, 20_000, 10)
    groceries = paid("TX-2", MULE, SHOP, 450, 12)
    before = paid("TX-3", MULE, SECOND_MULE, 5_000, 4)
    trace = follow([theft], {MULE: [theft, groceries, before]})
    assert set(trace.holdings) == {MULE}


def test_two_branches_that_meet_again_are_added_up():
    theft = paid("TX-1", VICTIM, MULE, 40_000, 0)
    one = paid("TX-2", MULE, SHOP, 15_000, 1)
    two = paid("TX-3", MULE, SECOND_MULE, 25_000, 2)
    back = paid("TX-4", SHOP, SECOND_MULE, 15_000, 3)
    trace = follow([theft], {MULE: [one, two], SHOP: [back], SECOND_MULE: []})
    assert trace.holdings[SECOND_MULE].remaining == 40_000
    assert len(trace.holdings[SECOND_MULE].arrivals) == 2


def test_the_trail_ends_at_an_honest_business():
    theft = paid("TX-1", VICTIM, SHOP, 8_000, 0)
    supplier = paid("TX-2", SHOP, SECOND_MULE, 8_000, 5)
    trace = follow([theft], {SHOP: [supplier]}, stop_at=frozenset({SHOP}))
    assert set(trace.holdings) == {SHOP}


def test_frozen_money_cannot_move_on():
    theft = paid("TX-1", VICTIM, MULE, 30_000, 0)
    later = paid("TX-2", MULE, SECOND_MULE, 30_000, 9)
    trace = follow([theft], {MULE: [later]}, frozen={MULE: [(minute(6), 30_000)]})
    assert trace.holdings[MULE].remaining == 30_000


def test_a_bank_that_hides_the_receiver_ends_our_sight():
    theft = paid("TX-1", VICTIM, MULE, 30_000, 0)
    hidden = paid("TX-2", MULE, None, 12_000, 2)
    assert follow([theft], {MULE: [hidden]}).out_of_sight == 12_000
