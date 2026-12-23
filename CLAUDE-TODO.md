# CLAUDE-TODO

Work that's planned, waiting on something, or decided against, with what's needed to pick it up again. Read
this at the start of a session (CLAUDE.md points here); update it when an item moves, and delete items once
they're released. Newest decisions win: date each status line. Once something is built, its rules and traps go
in CLAUDE.md and its item here goes (git history keeps the design notes).

## Waiting

### Option 1: UTA provides tariffs, UBA tracks usage and bills, one shared engine
**Status (2026-12-20):** decided (maintainer 2026-12-19); the split is in both repos' CLAUDE.md. Released: stage 1 (UTE
v0.1.0b1), stage 2 (v2.0.0b7: this repo uses the package), stage 3 (UBA v0.1.0b8 / b9 counts gas and water), stage 4
(UBA v0.1.0b11, UTE 0.4.x, v2.0.0b10: UBA compares plans). **Stage 5 built for v2.0.0b11 (2026-12-20): UTA drops what
has moved.** **No migrations** (maintainer 2026-12-20: the only user, no automations; deleting and reinstalling is fine
where quicker): old entities and store keys are just left behind or dropped.
- **Goes**: Active Tariff's totals (import cost, export compensation, supply charge(s), demand, control loads' cost and
  supply; today / total / lifetime), `calibrate`, snapshots and the plan log, **Cheapest Plan**, the plan entries' **bill
  estimates**, demand meters and Demand Peak sensors (a demand charge isn't a price per kWh), the **comparison card**.
  Gas: totals, usage sensors (MJ, m³, per period), Gas Bill, Gas Cheapest Plan, gas plans' bill estimates,
  `enter_gas_bill`, `record_gas_meter_reading`, the Meter Reading number, finished bills. Water: totals (usage cost,
  fixed charges, bill), usage sensor, *Water bill includes* and the statistics rewrite (`water_statistics.py`),
  `enter_water_bill`, `read_water_bill`, `record_water_meter_reading`, the Meter Reading number, finished bills.
- **Stays**: plans, the library, update entities, the plan in use and scheduled switches, every price sensor with its
  forecasts, supply and fixed charge rates, the `_used` capped-period sensors, bill periods (`start_bill_period`,
  `billing_*`: tiers reset on them, and UBA reads them), `backfill` (replays the ledgers, so tier positions are right
  after setup). The least counting the prices need: electricity's ledgers (tiers), gas's meter per day with its
  heating value (options, else the Victorian zone) for the block this bill has reached, water's kL per day for the step
  reached; the water plans' Report step (library requests) keeps `water_bills.request_link` / `figures`.
- **Contract** (both CLAUDE.md lists, with this PR and UBA's): UBA's supply charge falls back to
  `active_tariff_supply_charge_rate` (the totals go; an install naming a total in UBA's settings picks the rate again);
  devices linked by `via_device_id`; `water_fixed_billing` no longer pre-filled into UBA.
- **After it's installed**: the maintainer deletes UTA's leftover entities (or reinstalls), points the Energy
  dashboard's gas and water at UBA's usage sensors, and picks UBA's supply charge again if it named a UTA total.

### Rename to Utility Tariff Assistant
**Status (2026-12-16):** repo renamed (maintainer 2026-12-15) and v1.x set to pre-releases; the rebrand is the
v2.0.0b1 PR, with UBA v0.1.0b5 reading the new domain. After both merge: the maintainer removes Energy Tariff
Assistant from his Home Assistant, installs Utility Tariff Assistant (HACS, "Show beta versions") and adds his plans
again; update the Energy Manager fork's library address (the old one redirects until then). Remove this item once
v2.0.0b1 is installed and working.

### Before telling people to install it
**Status (2026-12-10):** stable releases are out (v1.0.0, v1.1.0, v1.2.0, the last published from #170). Still left
from the old "first stable release" list:
- The README still opens with "Under development: please don't install this yet." Remove it when the maintainer is
  happy for others to install.
- The Google Drive backup workflow is still **disabled** (maintainer 2026-12-02: it would back up on every push). Add
  its three secrets and enable it when development settles.
- v1.0.0 and v1.1.0 were published with GitHub's generated notes, so CHANGELOG.md jumps from v0.2.0b3 to v1.2.0.
  Release through Auto Release (a `## vX.Y.Z (date)` section) from now on.

### Full import (staged rollout)
**Status (2026-12-10):** **stage 3** (Residential + Business, all pricing, no limit; `scripts/import_schedule.json`)
since 2026-12-02. Every scheduled stage 3 run so far succeeded: VIC 12-04 (Residential 53 min / Business 50 min),
SA 12-05 (28 / 20), ACT 12-06 (21 / 18), TAS 12-07 (25 / 19), NSW 12-09 (78 / 61): far under the 6-hour job limit.
QLD's scheduled runs were dropped by GitHub; run by hand 12-10 (#172, #173). Scheduled runs start hours late (NSW's
~10 h) and a late one can cancel a queued run in the same concurrency group, so check each state ran. Left: read the stage 3 PRs' skip reasons (for "Plans the format can't express yet" below). NT later.

### Plans the format can't express yet (watching, not planned)
**Status (2026-12-03):** maintainer: keep track, see if needed; not adding for now. NSW Residential by hand (run
46878165730, PR #121): 642 of ~3,600 not converted. Reasons seen (about 300 of them; the PR lists the first 200, the
log the rest): **yearly limits** (the engine's tiers reset daily, monthly or per bill, not yearly): usage stepping
after so many kWh **per year** (`P1Y`, mostly AGL "General Supply All Time", also Shoulder / Free Usage Period) ~170;
feed-in capped **per year** ("Solar Surplus FiT", "Solar FIT") ~125. Also Alinta demand charges whose text gives
other months than the tariff period (42: right to skip, the data contradicts itself) and EnergyAustralia plans
labelled "option 1" with no other option (25: could be read as the only feed-in). If added: a `year` tier reset
(from the plan's start, or 1 July when the plan says so) and a lone labelled option as the plan's feed-in. Recount
from the stage 3 PRs (every state, Residential and Business) before deciding.

### Utility Bill Assistant (the other repo)
**Status (2026-12-12):** UBA (`Roving-Ronin/Utility-Bill-Assistant`) reads UTA's entities, attributes and Active
Tariff's billing options: the list is in CLAUDE.md, "Read by Utility Bill Assistant", and the same list is in UBA's
CLAUDE.md. Before renaming or changing anything on it, change UBA too (a linked PR there). Gas is released (v1.4.0):
the Gas Tariff's entities and options are on both lists as **available, not read yet**, for UBA's gas view; UBA
leaves UTA's gas plan entries out of its electricity choices by their `fuel` (UBA #4). Water (v1.5.0-v1.5.2) is on both
lists the same way (this repo's #197, UBA #6; water plan entries left out by `fuel` too). UBA's gas and water bill entry
would call `enter_gas_bill` / `enter_water_bill` rather than keep its own. Findings for UBA
go in an issue there, linked here.

### Gas (released in v1.4.0)
**Status (2026-12-11):** released in v1.4.0 (#176, #182-#189): gas plans from Energy Made Easy (weekly imports, the
weekly EME check, pruning and renaming), the plan browser's Gas choice, and in Home Assistant the Gas Tariff device,
gas plans from the library, enter_gas_bill and Victoria's heating value zones. How it works is in CLAUDE.md ("Gas
plans", "Gas Tariff", "Gas heating values", "Gas coverage and postcodes"). Left:
- **Check the first Monday runs** (2026-12-14): Import Gas Plans (Residential 01:13 UTC, then Business 05:13 UTC,
  the first Business gas import) finished before the EME check (15:13 UTC); **Gas Heating Values (AEMO)** (Sundays
  23:37 UTC) reached NEMWeb from GitHub (Synergy refuses GitHub's runners) and committed the table.
- **South Australia's typical heat value** (38.61 MJ/m³, correction 1.0139: maintainer 2026-12-10, from the SA
  Government) wasn't added: no source page checked. Until then SA uses the last bill's figures, like every state
  outside Victoria.
- **Dual-fuel plans:** none listed today (checked 2026-12-10).
- **Entering a bill** (maintainer 2026-12-10, electricity, gas and water): confirm the period's start (suggested:
  the day after the last bill's read date) and the read that made this bill. Gas and water have it (enter_gas_bill,
  enter_water_bill in v1.5.2). For electricity it's UBA's (`invoices.py`): **with UTA**, UBA sets the start through UTA's
  `start_bill_period` (one set of periods); **without UTA**, UBA keeps the starts and reads itself. UTA stays
  optional for UBA (in UBA's to-do too).

### Water charges (planned, after gas; v1.5.x)
**Status (2026-12-11):** stage 1 (library, plan browser, water requests) built on branch `water-library`, not pushed.
Goulburn checked against the maintainer's 2026-27 water notice (figures only): sewer $864 and access $221 a year on the
**water notice** (not the rates notice), a quarter of each billed in advance per calendar quarter, usage in arrears;
Tariff 1's daily allowance rises with the meter size (20mm 0.80 kL ... 150mm 46.23), rates the same; usage within 5c
(the notice rounds). Then the council's 2026-27 appendices (C5-C9, link from the maintainer): access by meter size for
Goulburn and Marulan, Marulan's sewer $1,043; residential sewer the same for every size. Next: stage 2, Home Assistant.
- **Done in stage 1** (maintainer 2026-12-11: majors + Goulburn; postcodes from the ABS; an optional water meter;
  sewerage and other water-bill charges in; stormwater only where it's on the water bill; meter sizes where the price
  list sizes charges; one plan per utility area): format version 3 (CLAUDE.md, Water plans). 22 plans, 19 utilities:
  Sydney Water, Hunter Water, Central Coast Council, Goulburn Mulwaree (Goulburn, Marulan), Queanbeyan-Palerang,
  Cootamundra-Gundagai, Snowy Valleys, Icon Water, Yarra Valley Water, South East Water, Greater Western Water
  (central, western), Barwon Water, Urban Utilities, Unitywater (Moreton Bay, Noosa), City of Gold Coast, SA Water,
  Water Corporation (Perth), TasWater, Power and Water. Postcodes: 1,473 with a supply area; councils for 2,644.
- **Missing figures** (2026-12-11, after the maintainer's links): TasWater's size tables (both fixed charges rise with
  size); larger-meter sewerage for GWW western and TasWater; GWW western's water service fee ($116.16 on GWW's page vs
  $242.33 in the government notice used: check a bill). Unitywater Sunshine Coast (prices not verified). The ~90 other
  NSW councils and the regional utilities: through water requests.
- **NSW providers** (2026-12-11, branch `water-nsw-councils`): `providers.json` for all 128 NSW councils (81 supply
  their own water; 76 fees pages found from their home pages); the plan browser names a postcode's usual provider with
  its fees page, and requests pre-fill it. Prices added: Riverina Water (Wagga Wagga, Lockhart), Upper Lachlan,
  Hilltops (Young, Harden, Boorowa). Their revenue policies don't say what period Upper Lachlan's 200 kL and Boorowa's
  67 kL steps are (taken as a year's and a quarter's: a bill settles it). Wingecarribee and Yass Valley added from
  their 2026-27 lists. **Notices** (maintainer 2026-12-11): a charge is taken as on the water notice unless the
  utility says otherwise; charges on the council's rates notice are left out (Queanbeyan-Palerang's access and sewer,
  Yass Valley's access), and water requests neither compare nor draft them. Next batch: Albury, Orange, Bathurst,
  Dubbo, Tamworth, Port Macquarie-Hastings, Shoalhaven, Eurobodalla.
- **Water requests** (built): the issue form and workflow; HA's part (read the bill with AI Task, the figures into the
  form's JSON block) is stage 2. Not built: the Coverage page listing open requests (needs the GitHub API at build).
- **Stage 2, Home Assistant** (agreed 2026-12-11; **part 1 released in v1.5.0** (2026-12-11): the Water Tariff device, water plans from the library, the home's settings, notice-style fixed charges, totals with each bill's parts kept. **Part 2 built 2026-12-11** (v1.5.1): Water bill includes, its recount and the statistics rewrite. **Part 3 built 2026-12-12** (v1.5.2): Enter water bill, Read water bill (AI Task, figures only), Report this area's water prices; water added to both repos' UBA contract lists (UBA PR). Next: UBA's water view reads them): a "Water Tariff" device on Active Tariff (as gas's: made once water
  is used); water plans from the library (Fuel: Water; the postcode step from the water table); **meter size** asked
  when the plan has `meter_sizes` (default 20mm, its sizes only); **connected to sewer?** (default yes when it has
  sewer charges); optional charges (a stormwater area) and property-value figures asked; an optional water meter (L or
  kL, `total_increasing`). Entities: price per kL (the step reached), usage cost, the daily fees rate (access +
  sewerage + other), daily fees totals (each charge too), and **Water bill** (today / this bill / lifetime) whose
  make-up is a setting (usage only; + water access; + sewerage, the default; + other). Changing it **recalculates
  every stored bill and lifetime** from each bill's stored parts (kL, usage, access, sewerage, other; kept
  indefinitely, daily detail for recent days); bills entered from invoices keep their figures. Try rewriting HA's
  recorded statistics so the Energy dashboard history matches; else a fresh start (`last_reset`). Councils (Goulburn) bill fixed
  charges as a quarter of the yearly figure per calendar quarter, in advance, while usage covers the meter-read period:
  the bill estimate must follow the notice's own periods, not days x the daily rate. Bill estimate = the
  water notice's charges (councils: usage; utilities: everything). Enter water bill (reads, figures; from a PDF or photo
  with AI Task, asking only for the charges) and **Suggest this area / report these prices** (a pre-filled
  `water_rates.yml` link, figures only: the postcode stays in Home Assistant and is typed on GitHub). UBA's contract lists.
- **No import schedule** (maintainer 2026-12-11): a yearly update by hand of `utilities.json` each August, after the
  1 July prices (in Yearly). **Water Price Lists** workflow (maintainer 2026-12-11, branch `water-nsw-councils`):
  monthly on the 7th, an issue when a price list or NSW fees page changed, links next year's prices or stopped
  answering; early July, the checklist of utilities on last year's prices. Prices are never read automatically.

### Sibling plans: labels by network tariff
Released (b10): identical siblings merged, the rest labelled by controlled loads / demand. Not done: labels by
network tariff ("interval meter", "basic meter", "Sun Soaker"), which the CDR feed doesn't carry (identical
records apart from `planId`); needs EME's site API (`api.energymadeeasy.gov.au/consumerplan/plan/<id>`, `tags`) in
the importer.

### Validating plans
Built: Confirm this plan (plan browser and HA), 2 confirmations = Confirmed, the weekly EME check and badges.
Later: the badges in HA's library steps.

### Plan browser
Later: a plan comparison (two plans' cost for a typical day).

## Next
- **Fair use policies: the other retailers** (maintainer 2026-12-23). **Status (2026-12-23):** OVO and Powershop in
  `plans/AU/fair_use.json`. GloBird: its FOUR4FREE terms have no fair use policy (its plan page says "fair usage
  conditions" apply; its 50 kWh cap is priced, in the plans); left out until a policy is found. Still to read, each
  retailer's own policy (only retailers with free-window or EV plans in the library): CovaU, Origin, Kogan, 1st
  Energy, Tango, Alinta, ENGIE, Sumo, AGL, EnergyAustralia, Red, GEE, Dodo, Amber, Lumo, iO, Momentum. Noted in
  passing: EnergyAustralia's Solar Sharer says its 24 kWh cap is "calculated across your billing period" (an
  average over the bill), where the library resets it daily: check that plan's tier reset.
- **Every NSW water utility in the library** (maintainer 2026-12-20). **Status (2026-12-23):** batch 1 in a PR:
  Shoalhaven, Eurobodalla, Bega Valley, Snowy Monaro, Oberon, Port Macquarie-Hastings, Bathurst, Cowra, Central Tablelands Water (working out from the Southern
  Tablelands, the maintainer having said "do councils" without an order). Their postcodes were added to
  `plans/AU/Water/postcodes.json` from `councils.json`'s shares (the same 10% rule) as the ABS files can't be fetched
  here: the next **Water Postcodes (ABS)** run rebuilds it the same way. Bathurst's 250 kL step is taken as yearly (unstated). Started and left for a later batch:
  Lithgow (2026-27 document not found yet), Hay (2026/27 figures found:
  filtered access $180, $1.43/kL to 300 kL then $2.14, sewer $900; which notice not found),
  Singleton ($2.84/kL; sewer $989.31 on the rates notice). **Batch 2 (2026-12-24)** in a PR: Hay, Singleton,
  Ballina, Albury, Byron (adopted 2026-27 figures found; Albury's from the budget's pricing model). Hay, Albury and Byron
  don't say which notice carries which charge (taken as the water notice, flagged); Hay's 300 kL and Albury's 225 kL
  steps taken as yearly. Looked at and left (no adopted 2026-27 figures found yet): Lithgow (access $515, sewer $1,240;
  usage not found), Dubbo ($2.57/kL; access and sewer not found), Parkes ($2.25/kL; access and sewer not found), Tweed,
  Kempsey (pages show older years), Moree Plains (draft only), Orange, Tamworth, Armidale (new structure from July 2026).
  **Major centres first** (maintainer 2026-12-24: capitals done, then the large centres, then back to the small NSW
  councils), one PR a batch. **Batch 3** (2026-12-24): Logan, Redland, Townsville (Standard and Water Watchers plans),
  Cairns, Central Highlands Water (Ballarat), Coliban Water (Bendigo). Left: Toowoomba (no council price document
  found, only others' summaries), Unitywater Sunshine Coast (its price page couldn't be opened here). **Batch 4**
  (2026-12-24): Mackay (usage only: access and sewer on the rates notice), Fitzroy River Water (Rockhampton), Bundaberg
  (half-yearly steps as `bill` resets), Gippsland Water, Goulburn Valley Water, North East Water (Wodonga, Wangaratta,
  Benalla prices). Left: Wide Bay Water (Fraser Coast: only the usage price found, $2.76/kL), Coffs Harbour and Tweed
  (no 2026-27 figures found). **Batch 5** (2026-12-24): Aqwest (Bunbury) and Busselton Water (from WA's 2026 water
  charges regulations), Wannon Water (group A towns). Left: Water Corporation country towns (the regulations' town
  classes are in Schedules 10 and 11, not read yet), Lower Murray Water (its quarterly step limits change with the
  season: 50 / 100 kL in Jul-Sep and Apr-Jun, 100 / 200 kL in Oct-Mar, which the format can't express; sewerage is a
  formula), Gladstone (five schemes; only Agnes Water's $5.29/kL found), Orange, Dubbo, Tamworth (no adopted 2026-27
  water figures found).
  No feed: each goes into
  `plans/AU/Water/utilities.json` by hand from its adopted 2026-27 Revenue Policy / Fees & Charges (start from its
  `fees_page` in `plans/AU/Water/providers.json`), with the pages as `source.document`, then `build_water_plans.py`
  (and `--check`), water tests; `needs_review` until confirmed. Rates-notice charges stay out; quirks (combined access
  charges, villages with their own prices) are flagged in the PR, never guessed. Batches of 8-10, one PR each.
  Covered now: Sydney Water (36 councils), Hunter Water (6), Riverina Water and 8 self-supplying councils. **Left:
  73 councils that supply their own water** (`water: "the council"` in providers.json, not in utilities.json),
  plus **Central Tablelands Water** (county council, 2 councils) and **Essential Water** (Broken Hill). The water
  request form keeps drafting entries as people ask, in parallel.
- Library steps: show "retailers with no library plans here yet" (from `plans/AU/retailers.json`) as a prompt to
  share one.
- Control loads in Build a plan.

## Yearly
- **Water prices** (each August, after the 1 July changes; maintainer 2026-12-11): for each utility in
  `plans/AU/Water/utilities.json`, read its new price list (its `source`), update the prices, `effective_from` and
  `checked`, run `scripts/build_water_plans.py` (adds the new files, ends the old ones) and `build_index.py`. QLD:
  the state bulk water charge too. The Water Price Lists workflow opens the checklist issue in early July. Last done:
  2026-12-11 (set up, 2026-27 prices).
- **Review the "cents entered as dollars" rule** (each August, after the 1 July price changes; maintainer
  2026-12-01; a scheduled task reminds): are $2/kWh and $20/day still above every real price (demand-heavy
  business plans, new tariffs)? Are 5c-$1.50/kWh and 20c-$10/day still the believable ranges? List the library's
  highest rates and supply charges and the plans carrying the "cents entered as dollars" note; adjust
  `CENTS_LIMITS` in `engine/importers/cdr.py` if needed. Last reviewed: 2026-12-01 (set up).

## Later (not started)
- **New Zealand** (researched 2026-12-02): NZ's Open Electricity (Customer and Product Data Act 2025) requires every
  retailer offering generally available tariffs to provide product data (tariff plans) from **1 July 2027**;
  ~15,000 plans, 39 network reporting regions. Until then: no public feed (Powerswitch has negotiated data; ahiko.nz
  sells an API). When the standard is published: an importer for its format, NZ networks (EDBs) and regions,
  NZ GST (15%), `Pacific/Auckland`; the plan format already has `country`. Check the standards in 2027 H1.
  Others: US has NREL/OpenEI's Utility Rate Database (free API key, 3,700+ utilities, quality varies); UK only
  per-supplier APIs (Octopus) until its Tariff Interoperability rules (consulted May 2026).
- **Scale** (measured 2026-12-02 at 1,558 plans): the plan browser build is ~4.7 KB a plan (~175 MB at AU + NZ,
  under Pages' 1 GB); split its per-state files by customer type too if NSW's (~5 MB) feels slow. Workflow
  checkouts are depth 1, so git history isn't a cost for years. `plans/retired.json` (~150 bytes a pruned plan):
  drop entries after a few years if it grows.
- **Use live Energy Made Easy in Home Assistant**: state → DNSP → retailer → plan converted on the spot, with the
  library as fallback.
- **Wholesale-priced retailers** (Amber, Localvolts: prices follow the market, updated every 5 minutes): no fixed
  plan exists to convert. Would need a live price source (their APIs, or an existing HA integration's price
  sensor) as a plan's import/export price, metered by the same ledgers.
- **Wizard: edit the current plan** (pre-fill the steps from the entry's plan, e.g. after a price change) rather
  than building from scratch.
- **Wizard: more of the format:** public holidays as Sunday/Saturday, seasons, demand charges, controlled load.
- **Check shared plans automatically:** a workflow on `plan`-labelled issues that runs `validate_plans.py` on the
  pasted Plan JSON and comments the errors/warnings (read the body only via `github-script` or `env:`).
- **Plan comparison: library plans not added** (maintainer 2026-12-02): price plans you haven't added on your usage
  (an action fetching a few library plans and replaying the statistics through them). The comparison of added plans
  is built (bill estimates, Cheapest Plan).
- **Discounts / concessions / GST-exclusive plans** in the bill estimate.

## Decided against (and why)
- **`_used` sensors for capped control-load rates** (maintainer 2026-12-02): no library plan has one and the
  maintainer has never seen one; the meters would still price such a cap correctly (the ledger tiers every
  stream), only the visible counter is missing. Revisit if such a plan turns up.
- **Translated names for Active tariff's entities** (maintainer 2026-12-01): HA translates names only with
  `has_entity_name`, which puts the device name first ("Active Tariff Grid - Import Price"), and renaming the
  device to "Grid" would change names people pick in the Energy dashboard. They keep `_attr_name`.
- **Postcode data from Australia Post, G-NAF or community CSVs** (2026-12-01): Australia Post's files are for
  non-commercial reference only, G-NAF has its own EULA, community CSVs mix sources of unclear licence. ABS Postal
  Areas (CC BY 4.0) instead. A reverse-geocoding service: the location would leave Home Assistant.
- **MIT licence** (2026-11-20): the repo was already GPL-3.0 from Phase 1; maintainer chose to keep GPL-3.0.
- **Adding tariff plans to utility_meter_next_gen (cabberley/utility_meter_evolved)** (2026-11-20): a second
  integration's worth of code in someone else's project, and Abode Power Tariffs (Apache-2.0) couldn't be copied
  into MIT code anyway. Built here instead, written fresh (Abode used only as a reference).
- **Driving a `utility_meter` select at period boundaries** (Abode's approach) (2026-11-20): the ledger meters
  directly, splitting increases across boundaries by time instead of crediting whichever tariff is selected.
- **Re-reading the source at boundary ticks** (2026-11-20): moves the baseline forward and defeats the time split
  (see CLAUDE.md).
