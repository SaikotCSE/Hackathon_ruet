import pytest

from app.engine.search import claimed_ids, claimed_total, is_another_loss, match_payments
from tests.people import MULE, SECOND_MULE, SHOP, VICTIM, minute, paid

FIRST = paid("TX-10001", VICTIM, MULE, 12_000, 0)
SECOND = paid("TX-10002", VICTIM, SECOND_MULE, 9_000, 2)
OLD_SHOP = [paid("TX-10003", VICTIM, SHOP, 9_000, -60 * 24 * 30), paid("TX-10004", VICTIM, SHOP, 9_000, 1)]


def find(named, total=None, count=None, payments=(FIRST, SECOND, *OLD_SHOP)):
    return match_payments(named, payments, {VICTIM}, reported_at=minute(10), total=total, count=count)


def test_a_second_payment_is_found_from_the_total():
    found = find([FIRST], total=21_000)
    assert [payment.ref for payment in found.payments] == ["TX-10001", "TX-10002"]
    assert found.unsure is None


def test_without_an_id_the_amount_leads_to_the_payment():
    assert find([], total=9_000).payments == [SECOND]


def test_a_shop_the_caller_pays_every_month_is_not_swept_in():
    assert all(payment.target != SHOP for payment in find([FIRST], total=21_000).payments)


def test_a_total_that_does_not_fit_is_reported_and_the_records_win():
    found = find([FIRST], total=50_000, payments=(FIRST,))
    assert (found.payments, bool(found.unsure)) == ([FIRST], True)


def test_nothing_is_guessed_when_several_payments_could_be_meant():
    assert find([]).payments == []


@pytest.mark.parametrize(
    ("total", "payment", "is_another"),
    [
        (15_000, paid("TX-10005", VICTIM, "OH-0005", 15_000, 1), True),
        # The same sum again means the same loss, unless it left after they had written.
        (12_000, paid("TX-10005", VICTIM, "OH-0005", 12_000, 1), False),
        (12_000, paid("TX-10005", VICTIM, "OH-0005", 12_000, 6), True),
        # Together with the first payment it makes the new sum, so it belongs to the first loss.
        (20_000, paid("TX-10005", VICTIM, "OH-0005", 8_000, 1), False),
        # Nothing in the records fits, so nothing speaks for a second loss.
        (77_000, paid("TX-10005", VICTIM, "OH-0005", 15_000, 1), False),
    ],
)
def test_someone_who_names_another_sum_may_mean_a_second_theft(total, payment, is_another):
    times = {"first_reported_at": minute(5), "reported_at": minute(10)}
    assert is_another_loss(total, [FIRST], [FIRST, payment], {VICTIM}, **times) == is_another


def test_a_later_message_can_raise_the_total():
    first, second = {"amount_total": 12_000}, {"amount_total": 21_000}
    assert claimed_total([first, second, {"amount_total": None}], []) == 21_000


def test_ids_and_amounts_are_read_from_answers_in_bangla_digits():
    assert claimed_ids(["আমার TX-১০০০১ দেখুন"], ["TX-10002", None]) == ["TX-10002", "TX-10001"]
    assert claimed_total([{"amount_total": 5_000}], ["mot 21,000 taka"]) == 21_000
