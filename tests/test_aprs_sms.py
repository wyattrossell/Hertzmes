"""Texts to and from a telephone through the APRS text gateway: the words only (nothing is sent)."""

import pytest

from hertzmes import aprs_sms, ax25


def test_a_number_is_put_the_way_the_gateway_takes_it():
    assert aprs_sms.number("606-555-0123") == "6065550123"
    assert aprs_sms.number("(606) 555 0123") == "6065550123"
    assert aprs_sms.number("+1 606 555 0123") == "6065550123"       # no 1 in front
    assert aprs_sms.number("61412345678") == "61412345678"           # Australia: eleven
    assert aprs_sms.number("+44 7700 900123") == "447700900123"      # United Kingdom: twelve
    for bad in ("555-0123", "", "bob", "606555012345678"):
        with pytest.raises(ValueError):
            aprs_sms.number(bad)
    assert aprs_sms.pretty("6065550123") == "606-555-0123"


def test_a_text_is_shaped_as_the_how_to_page_gives_it_and_fits_one_message():
    assert aprs_sms.compose("987-654-3210", "No cell coverage. Get me on the radio!") == \
        "@9876543210 No cell coverage. Get me on the radio!"
    room = aprs_sms.room("9876543210")
    assert room == 55
    longest = aprs_sms.compose("9876543210", "x" * room)
    assert len(longest) == ax25.MESSAGE_MAX and ax25.message_info(aprs_sms.GATEWAY, longest, "1")
    with pytest.raises(ValueError, match="Too long by 1"):
        aprs_sms.compose("9876543210", "x" * (room + 1))
    with pytest.raises(ValueError):
        aprs_sms.compose("9876543210", "   ")


def test_what_a_packet_cannot_carry_is_changed_or_left_out():
    assert aprs_sms.plain("I\u2019m  late \u2014 back\nat 5 \u201csharp\u201d") == "I'm late - back at 5 \"sharp\""
    assert aprs_sms.plain("ok {1} a|b ~c \U0001F600 caf\u00e9") == "ok 1} ab c caf"
    assert aprs_sms.lost_in("ok \U0001F600 caf\u00e9 {") == "\U0001F600\u00e9{"
    ax25.message_info("SMS", aprs_sms.compose("9876543210", "a {b} | ~ \u00e9 ok"), "2")     # nothing refused


def test_an_answer_from_the_telephone_is_read_and_other_words_of_the_gateway_are_not():
    assert aprs_sms.parse("@9876543210 Did you forget your cellphone?") == ("9876543210", "Did you forget your cellphone?")
    assert aprs_sms.parse("@447700900123 hello") == ("447700900123", "hello")
    assert aprs_sms.parse("That number has not opted in.") is None
    assert aprs_sms.parse("@bobby hi") is None
    assert aprs_sms.is_gateway("sms") and aprs_sms.is_gateway("SMS-0") and not aprs_sms.is_gateway("SMSGTE")


def test_names_for_numbers_are_kept_here():
    class Store(dict):
        def set(self, k, v):
            self[k] = v
    book = aprs_sms.Phones(Store())
    assert book.named("6065550123") == "606-555-0123" and book.find("606 555 0123") == "6065550123"
    book.keep("6065550123", "Dana")
    assert book.find("dana") == "6065550123" and book.named("6065550123") == "Dana (606-555-0123)"
    book.keep("6065550123", "")
    assert book.all() == {}
    with pytest.raises(ValueError):
        book.find("dana")
