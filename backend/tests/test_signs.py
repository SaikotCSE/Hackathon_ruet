from dataclasses import replace
from datetime import date

from app.city.records import Month
from app.engine.signs import Nature, check_account
from app.engine.trace import CASH
from app.rules.model import ActivityRange
from tests.people import MULE, SHOP, VICTIM, account, minute, paid


def test_an_account_that_gets_more_than_a_usual_month_at_once_is_suspicious():
    theft = paid("TX-1", VICTIM, MULE, 40_000, 0)
    check = check_account(account(MULE, usual=6_000), [theft], [theft])
    assert check.nature == Nature.SUSPICIOUS
    assert [sign.code for sign in check.signs] == ["large_for_account"]


def test_money_that_leaves_at_once_is_a_sign_even_when_the_amount_is_usual():
    theft = paid("TX-1", VICTIM, MULE, 5_000, 0)
    cash = paid("TX-2", MULE, CASH, 5_000, 4)
    check = check_account(account(MULE, usual=30_000), [theft, cash], [theft])
    assert check.nature == Nature.SUSPICIOUS
    assert "4 minutes" in check.signs[0].text


def test_a_busy_shop_with_usual_takings_is_ordinary():
    sale = paid("TX-1", VICTIM, SHOP, 9_000, 0)
    others = [paid(f"TX-{i}", f"DW-9{i:03}", SHOP, 2_000, -i) for i in range(2, 8)]
    check = check_account(account(SHOP, "BUSINESS", usual=150_000), [sale, *others], [sale])
    assert check.nature == Nature.ORDINARY


def test_a_shop_that_suddenly_gets_far_more_than_usual_is_not_excused():
    payment = paid("TX-1", VICTIM, SHOP, 400_000, 0)
    assert check_account(account(SHOP, "BUSINESS", usual=50_000), [payment], [payment]).nature == Nature.SUSPICIOUS


def test_one_weak_sign_proves_nothing():
    payment = paid("TX-1", VICTIM, MULE, 3_000, 0)
    new_sim = account(MULE, usual=30_000, sim_changed=minute(-600))
    assert check_account(new_sim, [payment], [payment]).nature == Nature.UNCLEAR


def test_silence_and_a_new_sim_together_are_suspicious():
    payment = paid("TX-1", VICTIM, MULE, 35_000, 0)
    months = tuple(Month(name, 60_000 if name < "2026-12" else 0, 0, 1) for name in ("2026-10", "2026-11", "2026-12"))
    quiet = account(MULE, months=months, sim_changed=minute(-600))
    check = check_account(quiet, [payment], [payment])
    assert {sign.code for sign in check.signs} == {"silent_before", "sim_changed"}
    assert check.nature == Nature.SUSPICIOUS


def test_a_first_sum_that_is_usual_for_such_an_account_is_only_a_weak_sign():
    manual = ActivityRange(account_type="PERSONAL", monthly_received=60_000)
    for amount, nature in ((20_000, Nature.UNCLEAR), (90_000, Nature.SUSPICIOUS)):
        payment = paid("TX-1", VICTIM, MULE, amount, 0)
        assert check_account(account(MULE, usual=0), [payment], [payment], usual=manual).nature == nature


def test_semester_fees_are_ordinary_only_when_they_go_on_to_a_university():
    season = ActivityRange(
        account_type="STUDENT", monthly_received=60_000, until=date(2027, 4, 1), paid_on_to=["university", "college"]
    )
    from_home, fee = paid("TX-1", VICTIM, MULE, 45_000, 0), paid("TX-2", MULE, "BC-0100", 44_000, 20)
    student, seen = account(MULE, "STUDENT", usual=5_000), [from_home, fee]
    ordinary = check_account(student, seen, [from_home], season=season, paid_on=[fee])
    assert (ordinary.nature, [sign.code for sign in ordinary.signs]) == (Nature.ORDINARY, ["seasonal"])
    assert check_account(student, seen, [from_home], season=season).nature == Nature.SUSPICIOUS


def test_first_time_payers_are_counted_also_where_the_bank_hides_their_names():
    def arrives(ref, after, dealt_before):
        return replace(paid(ref, "BC-0001", "SK-0009", 2_000, after), source=None, dealt_before=dealt_before)

    hidden = account("SK-0009", usual=50_000, owner=None, balance=None)
    theft, again = (paid(ref, VICTIM, "SK-0009", 2_000, after) for ref, after in (("TX-1", 0), ("TX-2", 1)))
    victims_own = [arrives("TX-1", 0, False), arrives("TX-2", 1, False)]
    alone = check_account(hidden, victims_own, [theft, again])
    assert "strangers" not in [sign.code for sign in alone.signs]
    others = [arrives("TX-3", 2, False), arrives("TX-4", 3, True)]
    check = check_account(hidden, [*victims_own, *others], [theft, again])
    [sign] = [sign for sign in check.signs if sign.code == "strangers"]
    assert sign.text.startswith("2 people")
