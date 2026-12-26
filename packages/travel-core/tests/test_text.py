import pytest

from travel_core.tools.text import is_clear_yes, money, normalize_name, normalize_reference, redact


@pytest.mark.parametrize(
    "spoken",
    ["BRV4K2", "brv-4k2", "B R V 4 K 2", "bravo romeo victor four kilo two", "Bravo, Romeo, Victor, 4, Kilo, 2"],
)
def test_spoken_references(spoken):
    assert normalize_reference(spoken) == "BRV4K2"


def test_a_reference_that_spells_a_code_word_is_kept():
    assert normalize_reference("sierra") == "SIERRA"


def test_names_ignore_accents_and_punctuation():
    assert normalize_name("D'Souza") == normalize_name("d souza")
    assert normalize_name("Muñoz") == normalize_name("munoz")


@pytest.mark.parametrize("text", ["Yes.", "yeah, go ahead", "Yes please, cancel it", "Sure", "sí"])
def test_clear_yes(text):
    assert is_clear_yes(text)


@pytest.mark.parametrize(
    "text",
    ["No.", "yes but the later one", "yes... wait, no", "how much was it?", "don’t do it", "okay hmm", "", "yesterday"],
)
def test_not_a_clear_yes(text):
    assert not is_clear_yes(text)


def test_redacts_cards_and_emails_but_not_ordinary_numbers():
    assert redact("card 4242 4242 4242 4242 thanks") == "card [redacted] thanks"
    assert "four" not in redact("it's " + "four two " * 8)
    assert redact("mail a.b@example.com") == "mail [redacted]"
    assert redact("flight SK482 at 13:40 on 10 January") == "flight SK482 at 13:40 on 10 January"


def test_money():
    assert money(150000, "INR") == "1,500 INR"
    assert money(18950, "USD") == "189.50 USD"
