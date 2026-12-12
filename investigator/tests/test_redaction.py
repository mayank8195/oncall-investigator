"""Redaction, on values shaped like the ones the system really holds: seeded
emails and merchant IDs (scripts/seed/), the cards k6 sends and the seed's
hashed cards, inside the log lines that carry them."""

import re

import pytest

from app.redaction import Redactor

redactor = Redactor(b"test key")

# Every stand-in looks like this
STAND_IN = re.compile(r"\[(email|card|merchant):[0-9a-f]{6}\]")


def test_hides_a_seeded_email_in_the_gateways_rejected_request_line():
    line = (
        "rejected request: POST /orders: body.customer_email: value is not a valid "
        "email address, input='user48213@example.com;' request_id=7d1c"
    )
    redacted = redactor.redact(line)
    assert "user48213" not in redacted
    assert STAND_IN.search(redacted)[1] == "email"


def test_hides_a_card_number_in_springs_rejected_value_line():
    line = (
        "Field error in object 'chargeRequest' on field 'cardNumber': "
        "rejected value [4111111111111111]"
    )
    assert "4111" not in redactor.redact(line)


@pytest.mark.parametrize(
    "card",
    [
        "4111111111111111",  # k6, approved
        "4000000000000002",  # k6, declined
        "4391752060318429",  # shaped like the seed's: 4 then 15 hashed digits
        "411111111111",  # 12 digits, the shortest
        "4111111111111111111",  # 19 digits, the longest
        "4111 1111 1111 1111",
        "4111-1111-1111-1111",
        "4111 1111 1111 1",  # 13 digits in groups
        "4111 1111 1111 1111 111",  # 19 digits in groups
        "3782 822463 10005",  # American Express grouping
        "3056 930902 5904",  # Diners grouping
    ],
)
def test_hides_card_like_numbers(card):
    assert redactor.redact(f"card={card};") == f"card={redactor.redact(card)};"
    assert STAND_IN.fullmatch(redactor.redact(card))[1] == "card"


def test_hides_a_merchant_id_in_json():
    redacted = redactor.redact('{"merchant_id":"MRC000017","amount_paise":4900}')
    assert "MRC000017" not in redacted
    assert '"amount_paise":4900' in redacted


def test_the_same_value_gets_the_same_stand_in():
    assert redactor.redact("MRC000017") == redactor.redact("MRC000017")
    assert redactor.redact("MRC000017") != redactor.redact("MRC000018")


def test_how_a_value_is_written_does_not_change_its_stand_in():
    assert redactor.redact("User7@Example.COM") == redactor.redact("user7@example.com")
    assert redactor.redact("4111 1111 1111 1111") == redactor.redact("4111111111111111")


def test_an_email_full_of_digits_becomes_one_email_stand_in():
    assert (
        STAND_IN.fullmatch(redactor.redact("user4111111111111111@example.com"))[1]
        == "email"
    )


@pytest.mark.parametrize(
    "text",
    [
        "41111111111",  # 11 digits: too short for a card
        "41111111111111111111",  # 20 digits: too long
        "trace_id=4bf92f3577b34da6a3ce929d0e0e4736",  # digit runs inside hex
        "p95=0.30000000000000004",  # a fraction, not a card
        "at 1765432100000.5",  # a number with a decimal point
        "2026-12-11T09:51:00.123Z",
        "bank_reference=BNK-1A2B3C4D5E6F",
        "order 8000001 for MRC0000171",  # seven digits: not a merchant ID
    ],
)
def test_leaves_evidence_alone(text):
    assert redactor.redact(text) == text


def test_errs_on_the_side_of_hiding():
    # A 13-digit Unix time in milliseconds looks exactly like a short card.
    # Hidden on purpose: the tools write times as dates, and a miss would leak
    assert redactor.redact("ts=1765432100000") != "ts=1765432100000"


def test_redacting_twice_changes_nothing():
    once = redactor.redact("user7@example.com paid MRC000017 with 4111111111111111")
    assert redactor.redact(once) == once


def test_the_key_decides_the_stand_in():
    assert Redactor(b"another key").redact("MRC000017") != redactor.redact("MRC000017")


def test_refuses_an_empty_key():
    with pytest.raises(ValueError):
        Redactor(b"")
