"""The water price list check: fingerprints, next year's links, refusals and the July list (no network)."""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import check_water_prices as check  # noqa: E402

PRICE_LIST = "https://www.sydneywater.com.au/accounts-billing/paying-your-bill/our-prices/prices-your-home.html"
FEES = "https://www.alburycity.nsw.gov.au/property/rates-fees-and-charges"


def page(*links: tuple[str, str]) -> bytes:
    return ("<html><body>" + "".join(f'<a href="{h}">{t}</a>' for h, t in links) + "</body></html>").encode()


def fake(answers: dict[str, tuple[int, bytes, str]]):
    return lambda url: answers.get(url, (200, page(), "text/html"))


def test_first_sight_is_only_recorded_then_changes_are_reported():
    answers = {FEES: (200, page(("/fees-2026-27.pdf", "Fees 2026-27")), "text/html")}
    state, text = check.monthly({}, "2026-07-01", "2027-01-07", fake(answers))
    assert text == "" and state["sites"][FEES]["kind"] == "page"
    # The page's own text changing doesn't count; its documents do
    answers[FEES] = (200, page(("/fees-2026-27.pdf", "Fees and charges 2026-27")), "text/html")
    assert check.monthly(state, "2026-07-01", "2027-02-07", fake(answers))[1] == ""
    answers[FEES] = (200, page(("/fees-2026-27-v2.pdf", "Fees 2026-27 (revised)")), "text/html")
    state, text = check.monthly(state, "2026-07-01", "2027-03-07", fake(answers))
    assert "Changed since last month" in text and "Albury City Council (fees page)" in text


def test_next_years_prices_are_reported_once():
    answers = {FEES: (200, page(("/draft-fees-2027-2028.pdf", "Draft fees")), "text/html")}
    state, text = check.monthly({}, "2026-07-01", "2027-05-07", fake(answers))
    assert "Next year's prices are linked" in text and "draft-fees-2027-2028.pdf" in text
    assert check.monthly(state, "2026-07-01", "2027-06-07", fake(answers))[1] == ""  # already reported
    assert check.next_year("2026-07-01").search("Fees and Charges 2027/28")
    assert not check.next_year("2026-07-01").search("2026-27")


def test_a_site_that_stops_answering_is_reported():
    answers = {PRICE_LIST: (200, b"%PDF-1.7 prices", "application/pdf")}
    state, _ = check.monthly({}, "2026-07-01", "2027-01-07", fake(answers))
    assert state["sites"][PRICE_LIST]["kind"] == "document"
    answers[PRICE_LIST] = (403, b"", "")
    state, text = check.monthly(state, "2026-07-01", "2027-02-07", fake(answers))
    assert "Refused the check" in text and "answered 403" in text
    # Still refusing: not reported again, and its last fingerprint is kept
    assert check.monthly(state, "2026-07-01", "2027-03-07", fake(answers))[1] == ""
    assert state["sites"][PRICE_LIST]["fingerprint"]


def test_fetched_addresses_are_shown_as_plain_text():
    assert check.safe("https://x.test/a b[c](d)@e`f`.pdf") == "<https://x.test/abcdef.pdf>"
    links = check.page_links("https://x.test/fees/", page(("javascript:alert(1)", "x"), ("../a.pdf", "A")))
    assert links == [("https://x.test/a.pdf", "A")]


def test_july_list_names_utilities_on_last_years_prices():
    assert check.yearly("2026-07-01", dt.date(2027, 6, 30)) == ""  # still this financial year
    text = check.yearly("2026-07-01", dt.date(2027, 7, 3))
    assert "2027-28" in text and "- [ ] Sydney Water (NSW): prices from 2026-07-01" in text
    assert "Water Postcodes (ABS)" in text


def test_an_address_with_non_ascii_characters_is_encoded():
    """Fairfield's fees page has an en dash and a curly quote: urllib sends only ASCII (2026-12-20's first run)."""
    url = "https://www.fairfieldcity.nsw.gov.au/Services/Halls/Community-Halls-–-how-Council’s-fees-work?a=1&b=%20"
    assert check.ascii_url(url) == (
        "https://www.fairfieldcity.nsw.gov.au/Services/Halls/Community-Halls-%E2%80%93-how-Council%E2%80%99s-fees-work"
        "?a=1&b=%20"
    )
    assert check.ascii_url("https://example.com/a-b_c.pdf") == "https://example.com/a-b_c.pdf"
