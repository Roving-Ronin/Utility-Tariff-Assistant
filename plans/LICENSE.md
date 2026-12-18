# Plan library licence

The plan library, everything in this `plans/` folder (the plan files, the index, `checks.json`, `retired.json`,
`meters.json` and the country tables such as `AU/retailers.json` and `AU/postcodes.json`), is licensed under the
**Creative Commons Attribution 4.0 International licence (CC BY 4.0)**:
<https://creativecommons.org/licenses/by/4.0/> (legal code: <https://creativecommons.org/licenses/by/4.0/legalcode>).

The same goes for the plan browser's data built from it (`data/` on
<https://roving-ronin.github.io/Utility-Tariff-Assistant/>).

The code that reads and builds it (the integration, `scripts/`, `site/`) stays under the repository's GPL-3.0
licence (`LICENSE` at the top of the repository).

## Attribution

Credit the library as, for example:

> Plan data: Utility Tariff Assistant plan library (https://github.com/Roving-Ronin/Utility-Tariff-Assistant), CC BY 4.0

and say if you changed it.

## What the licence covers

It covers the library's own work: how the plans are written down (the plan format, period ids and names, seasons,
tiers), the conversions, notes, checks and the tables built from them.

The prices, times and plan details themselves are published by the retailers. They come from:

- **Energy Made Easy**: the Australian Energy Regulator's Energy Product Reference Data (Consumer Data Right),
  supplied to the AER by the retailers. `AU/retailers.json` and `AU/postcodes.json` are built from the same data.
- **Synergy** and **Horizon Power** (WA): their published price pages and the WA Government's DEBS schedule.
- Plans submitted by people using the library, checked against the retailer's Basic Plan Information Document.

This licence claims no rights in the retailers' or the AER's material, and gives none beyond what they allow. The
AER's own material on Energy Made Easy is CC BY 4.0, but content supplied by third parties (the retailers' plans)
is excluded from that.

## Contributions

Plan submissions, corrections and confirmations (issues and pull requests) are accepted under this licence: by
sending one you agree that what you add to the library may be shared under CC BY 4.0.

## No warranty

The library is provided as is, without warranty of any kind (CC BY 4.0, section 5). Plans can be out of date or
wrong: check a plan against your retailer's Basic Plan Information Document or Energy Made Easy before relying on it.
