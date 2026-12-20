"""Watch the water utilities' price lists (workflow Water Price Lists).

Water prices have no feed: each utility publishes its own price list, so the library's water plans are kept by hand
in plans/AU/Water/utilities.json. This script never reads prices. It only says when something needs a person:

    python scripts/check_water_prices.py --issue FILE          # monthly: what changed since last month
    python scripts/check_water_prices.py --yearly --issue FILE # July: utilities still on last year's prices

Monthly, it fetches each utility's price list (`source.url`) and each NSW council's fees page (providers.json), and
compares a fingerprint with the last run's (plans/AU/Water/price_checks.json): a document's bytes, or for a web page
the set of documents it links to (pages change every visit; their documents don't). The issue lists what changed,
links that name next year's prices ("2027-28") and sites that refused the check after answering before. A site seen
for the first time is only recorded. Fetched pages are other people's text: only http(s) links go further, shown as
plain addresses.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

ROOT = Path(__file__).resolve().parent.parent
WATER = ROOT / "plans" / "AU" / "Water"
STATE = WATER / "price_checks.json"
USER_AGENT = "utility-tariff-assistant water price list check (+https://github.com/Roving-Ronin/Utility-Tariff-Assistant)"
DOCUMENT = re.compile(r"\.(pdf|docx?|xlsx?)(?:$|[?#])", re.IGNORECASE)
MAX_BYTES = 30 * 1024 * 1024
MAX_LINKS = 10  # next year's links shown per site

Fetch = Callable[[str], tuple[int, bytes, str]]


def fetch(url: str) -> tuple[int, bytes, str]:
    """(HTTP status, body, content type); status 0 when the site couldn't be reached."""
    try:
        request = urllib.request.Request(ascii_url(url), headers={"User-Agent": USER_AGENT})  # noqa: S310 (http(s) only)
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            return response.status, response.read(MAX_BYTES), response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as err:
        return err.code, b"", ""
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return 0, b"", ""


def ascii_url(url: str) -> str:
    """The address with any non-ASCII character percent-encoded (a page's own link with an en dash or curly quote)."""
    return quote(url, safe=":/?#[]@!$&'()*+,;=%~")


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join("".join(self._text).split())))
            self._href = None


def page_links(url: str, body: bytes) -> list[tuple[str, str]]:
    """The page's links as (absolute http(s) address, text)."""
    parser = _Links()
    parser.feed(body.decode("utf-8", "replace"))
    out = []
    for href, text in parser.links:
        address = urljoin(url, href.strip())
        if urlsplit(address).scheme in ("http", "https"):
            out.append((address.split("#")[0], text[:120]))
    return out


def fingerprint(url: str, body: bytes, content_type: str) -> tuple[str, str, list[tuple[str, str]]]:
    """(kind, fingerprint, links): a document's own bytes; a page by the documents it links to."""
    if "html" not in content_type.lower() and (DOCUMENT.search(url) or body[:5] == b"%PDF-"):
        return "document", hashlib.sha256(body).hexdigest(), []
    links = page_links(url, body)
    documents = sorted({address for address, _ in links if DOCUMENT.search(address)})
    return "page", hashlib.sha256("\n".join(documents).encode()).hexdigest(), links


def next_year(effective_from: str) -> re.Pattern[str]:
    """Names of the financial year after the library's ('2027-28', '2027-2028', '2027/28', '2027_28')."""
    start = int(effective_from[:4]) + 1
    return re.compile(rf"(?<!\d){start}\s*[-–/_ ]\s*(?:20)?{(start + 1) % 100:02d}(?!\d)")


def safe(address: str) -> str:
    """A fetched address as plain text: no markdown, no mentions, cut short."""
    return "<" + re.sub(r"[\s<>`\[\]()@]", "", address)[:200] + ">"


def sites() -> dict[str, str]:
    """Address -> who it's for: each utility's price list, then each NSW council's fees page."""
    out: dict[str, str] = {}
    for utility in json.loads((WATER / "utilities.json").read_text())["utilities"]:
        out.setdefault(utility["source"]["url"], f"{utility['utility']} (price list in the library)")
    providers = WATER / "providers.json"
    if providers.exists():
        for council in json.loads(providers.read_text())["councils"]:
            if council.get("fees_page"):
                out.setdefault(council["fees_page"], f"{council['council']} (fees page)")
    return {url: who for url, who in out.items() if urlsplit(url).scheme in ("http", "https")}


def monthly(state: dict[str, Any], effective_from: str, today: str, get: Fetch = fetch) -> tuple[dict[str, Any], str]:
    """(the new state, the issue's text or '' when nothing needs a person)."""
    pattern = next_year(effective_from)
    checks = dict(state.get("sites", {}))
    changed, upcoming, refused = [], [], []
    for url, who in sites().items():
        before = checks.get(url, {})
        status, body, content_type = get(url)
        if status != 200 or not body:
            checks[url] = {**before, "status": status, "checked": today}
            if before.get("status") == 200:
                refused.append(f"- {who}: {safe(url)} answered {status or 'nothing'} (it answered before)")
            continue
        kind, mark, links = fingerprint(url, body, content_type)
        if before.get("fingerprint") and before["fingerprint"] != mark:
            changed.append(f"- {who}: {safe(url)} ({'the document' if kind == 'document' else 'its documents'} changed)")
        found = [address for address, text in links if pattern.search(address) or pattern.search(text)]
        new = sorted(set(found) - set(before.get("next_year", ())))
        if new:
            upcoming.append(f"- {who}: " + ", ".join(safe(a) for a in new[:MAX_LINKS]))
        checks[url] = {"kind": kind, "fingerprint": mark, "status": 200, "checked": today,
                       **({"next_year": sorted(set(found))} if found else {})}
    for url in set(checks) - set(sites()):
        del checks[url]  # a site no longer in the tables
    new_state = {"format": "water_price_checks", "version": 1, "checked": today,
                 "about": "Written by scripts/check_water_prices.py (workflow Water Price Lists): fingerprints only, "
                          "never prices or page text.",
                 "sites": dict(sorted(checks.items()))}
    if not (changed or upcoming or refused):
        return new_state, ""
    parts = [f"The monthly check of the water price lists ({today}) found something to look at. The library's water "
             "prices are kept by hand in `plans/AU/Water/utilities.json`: update a utility there from its price list "
             "(or let a water request do it), then run `scripts/build_water_plans.py`."]
    if upcoming:
        parts += ["", "**Next year's prices are linked**", *upcoming]
    if changed:
        parts += ["", "**Changed since last month**", *changed]
    if refused:
        parts += ["", "**Refused the check this month**", *refused]
    return new_state, "\n".join(parts) + "\n"


def yearly(effective_from: str, today: dt.date) -> str:
    """The July checklist: utilities whose plans start before this financial year."""
    year_start = dt.date(today.year if today.month >= 7 else today.year - 1, 7, 1)
    behind = []
    for utility in json.loads((WATER / "utilities.json").read_text())["utilities"]:
        starts = {plan.get("effective_from", effective_from) for plan in utility["plans"]}
        latest = max(starts)
        if dt.date.fromisoformat(latest) < year_start:
            behind.append(f"- [ ] {utility['utility']} ({utility['state']}): prices from {latest}, "
                          f"price list {safe(utility['source']['url'])}")
    if not behind:
        return ""
    fy = f"{year_start.year}-{(year_start.year + 1) % 100:02d}"
    return "\n".join([
        f"Water utilities still on last year's prices for {fy}. Councils adopt their fees in June and July and "
        "Victoria's and Queensland's prices start 1 July, so the new lists are usually out by August.",
        "", *behind, "",
        "- [ ] When the ABS publishes new council boundaries (usually July), run **Water Postcodes (ABS)**, and after "
        "adding a council or area too.",
        "",
        "Update each in `plans/AU/Water/utilities.json` (its prices, `effective_from` and source), then run "
        "`scripts/build_water_plans.py` and `scripts/build_index.py`.",
    ]) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--yearly", action="store_true", help="the July list of utilities on last year's prices")
    parser.add_argument("--issue", type=Path, help="write the issue's text here when there's something to look at")
    args = parser.parse_args(argv)
    effective_from = json.loads((WATER / "utilities.json").read_text())["effective_from"]
    today = dt.datetime.now(dt.UTC).date()
    if args.yearly:
        text = yearly(effective_from, today)
    else:
        state = json.loads(STATE.read_text()) if STATE.exists() else {}
        new_state, text = monthly(state, effective_from, today.isoformat())
        STATE.write_text(json.dumps(new_state, indent=2, ensure_ascii=False) + "\n")
        print(f"{len(new_state['sites'])} sites checked")
    if text and args.issue:
        args.issue.write_text(text)
    print(text or "Nothing to look at")
    return 0


if __name__ == "__main__":
    sys.exit(main())
