# Changelog

Every release opens with a **TL;DR**: a handful of short bullets, rewritten as a whole
whenever an entry is added. Entries are direct: symptom, cause, fix, with the issue link and
credit where there is one.

## v2.0.1 (2026-12-28)

Home Assistant - Marketplace submission: a release made after the HACS and hassfest validation actions passed, as
the Marketplace asks. Nothing changes in how the integration works; coming from v2.0.0 there's nothing to do. Utility
Tariff Engine stays at 0.6.0; Utility Bill Assistant needs no update.

### TL;DR
- **Home Assistant - Marketplace submission:** released after the validation actions passed
- **Integration categories:** the manifest lists Energy and Water, so the Marketplace files it under both

### Changed
- **Manifest categories** (#283): `manifest.json` gains `"categories": ["energy", "water"]` (energy covers electricity
  and gas). The HACS validation warned that the manifest had none
  (https://contributors.home-assistant.io/core/integrations/categories/); its checks pass without warnings now.

## v2.0.0 (2026-12-28)

The first stable release of Utility Tariff Assistant: it installs from HACS or the Marketplace without "Show beta
versions". Coming from v2.0.0b17 there's nothing to do. Utility Tariff Engine stays at 0.6.0; Utility Bill Assistant
needs no update.

### TL;DR
- **Ready to install:** the "under development" warning is gone from the README
- **Using the price sensors**, a new README section: which sensor to give the Energy dashboard, EMHASS, HAEO and
  Nimbus for electricity, gas and water, and why switching plans needs nothing re-pointed
- **A plan form per fuel** on GitHub: electricity, gas and water, each with its network to pick from a list

### What it does
- Australian electricity, gas and water tariff plans from the shared plan library (Energy Made Easy, updated weekly;
  Synergy and Horizon Power in WA; water from councils' and utilities' own price lists), found from your postcode, or
  built from your bill
- Price sensors with forecasts (3 days by default, 1 to 7) for the plan in use, which keep their names when you switch
  plans: `sensor.uta_grid_import_price` / `_export_price`, `sensor.uta_gas_import_price_m3` / `_mj`,
  `sensor.uta_water_import_price`, and the daily charges
- Capped rates, gas blocks and water steps tracked against your meters, controlled loads, scheduled plan switches and
  library updates

### Changed
- **README:** the "under development" warning and the old "v0.1 test builds" status are gone; the opening says what
  the integration covers today (gas and water included, no costs or totals since v2.0.0b11), and **Using the price
  sensors** sets out each sensor's use, including the Energy dashboard's *Use an entity with current price* for grid
  consumption, return to grid, gas and water.
- **GitHub issue forms** (no change in Home Assistant): **Electricity plan**, **Gas plan** (new) and **Water prices**
  forms, each taking corrections, and **Confirm a plan** for all three. The electricity and gas forms' network is a
  drop-down kept up to date with the library each week. The water form opens again: a `: ` in one of its descriptions
  stopped GitHub reading it.

## v2.0.0b17 (2026-12-24)

A pre-release: it installs from HACS with "Show beta versions" on. Utility Tariff Engine stays at 0.6.0; Utility Bill
Assistant needs no update.

### TL;DR
- Price forecasts now go **3 days ahead** by default (they were 2), for HAEO, EMHASS and Nimbus
- **Price forecast** in Active Tariff's settings: 1 to 7 days
- Plans not in use forecast a day ahead

### Added
- **Price forecast** (Active Tariff → Configure): how far ahead the plan in use's price sensors and
  `sensor.uta_grid_import_price` / `_export_price` forecast, from 1 day (24 hours) to 7 days (168 hours). Changing it,
  or switching plans, rebuilds the forecasts at once without reloading the plans. Longer forecasts make the
  `forecast` / `forecasts` attributes bigger (about 25-30 KB each at 7 days); they're never recorded.

### Changed
- The default forecast is 3 days (72 hours, 144 half-hour slots in `forecasts`), up from 48 hours. EMHASS templates
  that slice `[:48]` still take the next 24 hours.
- Plans that aren't in use forecast 24 hours ahead instead of 48: only the plan in use feeds the optimisers, and a day
  is enough to point one at another plan for a what-if run.

## v2.0.0b16 (2026-12-23)

A pre-release: it installs from HACS with "Show beta versions" on. Needs Utility Tariff Engine 0.6.0 (installed with
it); update Utility Bill Assistant to v0.1.0b23 at the same time.

### TL;DR
- **EV Plan** in the library's Plan type step and the plan browser's filter: plans whose name says they're sold for
  electric vehicles
- Plan types are in title case: Single Rate, Time of Use, Demand, Controlled Load, EV Plan
- Nine more NSW water utilities in the library

### Added
- **EV Plan** plan type. Energy Made Easy has no field for it, so it's found by the plan's name: "EV" as its own
  capitals ("The EV Plan", "EVMax", "EASYEV", "EV Flex Charge") or "electric vehicle". Ticked, only EV plans list;
  unticked, they list with the rest. About a hundred plans today (ENGIE, OVO, GloBird, CovaU, Synergy).
- Water plans for Shoalhaven, Eurobodalla, Bega Valley, Snowy Monaro, Oberon, Port Macquarie-Hastings, Bathurst, Cowra
  and Central Tablelands Water (2026-27 prices; rates-notice charges left out, as for every water plan).

### Changed
- Plan type names are title case. They're values in the library's index, so v2.0.0b15's Plan type step no longer
  matches them: update to this release. Plan browser links with the old names still work.
- The library no longer writes a plan a second time when Energy Made Easy keeps listing it after its end date (194
  such copies merged into the originals).

### Removed
- The one-off Energy Manager importer and its tests (the library comes from Energy Made Easy; Energy Manager reads
  this library).

## v2.0.0b15 (2026-12-20)

A pre-release: it installs from HACS with "Show beta versions" on. Needs Utility Tariff Engine 0.5.0 (installed with
it); update Utility Bill Assistant to its release on the same engine at the same time.

### TL;DR
- **Current Step** for gas and water: the block or step this bill has reached, where it ends so far and how much is
  left before the next
- Diagnostics that don't apply to your plan aren't made at all, rather than showing as unavailable
- **Step 1 Allowance** says how often it resets in its name and shows whole litres

### Added
- `sensor.uta_gas_current_step` and `sensor.uta_water_current_step` (diagnostics): the step number, its rate, what this
  bill has counted towards the steps, where this step ends so far and what's left before the next (MJ for gas, litres
  for water), from the engine's new step function, the same that sets the price.

### Changed
- Gas Current Step is made only for plans with more than one block; water Meter Size only for plans priced by meter
  size, and Step 1 Allowance and Current Step only for plans with steps. Choosing another plan brings them back or
  removes them, with the same entity IDs.
- Step 1 Allowance is named **Step 1 Allowance (Daily)**, **(Quarterly)** or **(Yearly)** for the plan in use (the
  entity ID stays the same), and shows whole litres, as does Meter Size.
- Utility Tariff Engine 0.5.0.

## v2.0.0b14 (2026-12-20)

A pre-release: it installs from HACS with "Show beta versions" on.

### TL;DR
- **Water meter size and step 1 allowance** on the Water Tariff device (diagnostics), the allowance with how much of it
  this bill has used
- The meter size setting says it's sometimes called the connection size

### Added
- `sensor.uta_water_meter_size` (mm): the meter size your water plan is priced on (your setting, else the plan's
  default). Only for plans priced by meter size.
- `sensor.uta_water_step_1_allowance` (L): the water the cheaper first step covers for your meter size (Goulburn: 800 L
  a day on 20 mm, 1,300 L on 25 mm), with how often it resets, the rate inside and above it and every step. A daily
  allowance on a meter read every few months is applied over the bill, as the allowance times the bill's days, so it
  also shows **Allowance this bill** and **Used this bill**: those decide the price, not any one day's use. Only for
  plans with steps.
- Neither keeps long-term statistics: they're settings and prices, not measurements.

### Changed
- The water settings' **Meter size** help: "sometimes called the connection size", as some councils' notices say.

## v2.0.0b13 (2026-12-20)

A pre-release: it installs from HACS with "Show beta versions" on.

### TL;DR
- **Nothing written to your config folder any more**: plans are kept in their entries, everything else in Home
  Assistant's own storage
- After updating you can delete `/config/utility_tariff_assistant/` (it isn't read)

### Removed
- **The plan files for other tools** (`utility_tariff_assistant/active/<plan>.json` and `active.json`): every plan is
  already kept in its config entry, and other tools read prices from the price sensors and their forecasts, or plans
  from the library ([docs/using-plans.md](docs/using-plans.md)).
- **Built plans saved as files** (`utility_tariff_assistant/plans/`): a plan built step by step is kept in its entry,
  like any other, and **Share this plan** still makes the library submission link. The **plan file in my config
  folder** source is unchanged, for a file you put there yourself.

## v2.0.0b12 (2026-12-20)

A pre-release: it installs from HACS with "Show beta versions" on.

### TL;DR
- **Gas heating value and correction factor sensors** on the Gas Tariff device (diagnostics), with where each figure
  came from

### Added
- `sensor.uta_gas_heating_value` (MJ/m³) and `sensor.uta_gas_correction_factor`: the figures turning the gas meter's m³
  into MJ today, which the m³ price and the block reached are worked out with. They belong to your gas network and your
  meter, not to a plan, so every gas plan uses the same pair. Each has a **Source** attribute: the Victorian heating
  value zone (AEMO, with the zone), your setting, or typical. Before, they were only attributes on the price sensors.

## v2.0.0b11 (2026-12-20)

A pre-release: it installs from HACS with "Show beta versions" on.

### TL;DR
- **Utility Tariff Assistant provides the tariffs, nothing more** (Option 1, stage 5): prices with forecasts, supply
  and fixed charge rates, the plan in use and scheduled switches, the plan library
- **Costs, totals, bill estimates, Cheapest Plan, the comparison card, bill and reading actions and Meter Reading are
  gone**: they're [Utility Bill Assistant](https://github.com/Roving-Ronin/Utility-Bill-Assistant)'s
- Gas and water count their meters only for the block or step a price has reached
- After updating: point the Energy dashboard's costs at the price sensors (or Utility Bill Assistant's totals), and its
  gas and water at Utility Bill Assistant's usage sensors

### Removed
- **Electricity**: Active Tariff's totals (Import Cost, Export Compensation, Supply Charge(s), Demand Charge, Control
  Load cost and supply; Today / Total / Lifetime), the **Set total** action (`calibrate`), Cheapest Plan
  (`sensor.uta_grid_cheapest_plan`) with its `actual`, each plan's Bill Estimate - Total / Last Bill, the demand peak
  sensors (a demand charge isn't a price per kWh), and the plan comparison card (`custom:uta-plan-comparison-card`).
- **Gas**: the usage sensors (MJ, m³, today and this bill), Import Cost, Supply Charge and Gas Bill totals, Gas
  Cheapest Plan, each gas plan's bill estimates, **Enter gas bill**, **Record gas meter reading** and Meter Reading
  (`number.uta_gas_meter_reading`).
- **Water**: the usage sensor, Usage Cost, Fixed Charges and Water Bill totals, *Water bill includes* (and the
  statistics rewrite that went with it), *Fixed charges are billed*, **Enter water bill**, **Read water bill**,
  **Record water meter reading** and Meter Reading (`number.uta_water_meter_reading`). **Report this area's water
  prices** stays in a water plan's settings.
- Their entities are removed from Home Assistant at the first start; the stores keep their old keys, unused. Utility
  Bill Assistant has all of it, and counted gas and water from these stores when it was set up.

### Changed
- The gas price uses the heating value from the gas settings (or the Victorian zone's), not the last bill entered.
- **Backfill from statistics** only replays the plans' meters (the caps), as there are no totals to rebuild.
- The README describes Utility Tariff Assistant as prices only, pointing to Utility Bill Assistant for the rest.

## v2.0.0b10 (2026-12-20)

A pre-release: it installs from HACS with "Show beta versions" on.

### TL;DR
- Uses **Utility Tariff Engine 0.4.1**, the same as Utility Bill Assistant v0.1.0b11 (Home Assistant loads one copy
  of the engine for both)
- `holidays` is no longer capped below 0.110, so it installs on Home Assistant 2026.12.3 (which ships 0.111)

### Fixed
- The manifest's `holidays` requirement has no upper limit: Home Assistant 2026.12.3 ships 0.111, which the old
  `<0.110` excluded (hassfest refused it, and pip could have installed an older copy beside Home Assistant's).

### Changed
- Utility Tariff Engine 0.4.1 (0.4.0b1, and the same `holidays` fix): adds `compare.PlanMeter` (Utility Tariff Assistant's bill-estimate arithmetic,
  relicensed MIT) for Utility Bill Assistant's plan comparison, and gas bills by the MJ they print. Utility Tariff
  Assistant's own comparison is unchanged until stage 5 retires it.

## v2.0.0b9 (2026-12-19)

A pre-release: it installs from HACS with "Show beta versions" on.

### TL;DR
- Uses **Utility Tariff Engine 0.3.0b1**, the same as Utility Bill Assistant v0.1.0b9 (Home Assistant loads one copy
  of the engine for both). Nothing changes here

### Changed
- Utility Tariff Engine 0.3.0b1: adds the counters' backfill from the recorder and the gas bill figure limits Utility
  Bill Assistant uses. Utility Tariff Assistant's own gas and water code doesn't use those parts, and its gas bill
  limits (30-45 MJ/m³, 0.8-1.2) are the same.

## v2.0.0b8 (2026-12-19)

A pre-release: it installs from HACS with "Show beta versions" on.

### TL;DR
- **Fixes Utility Bill Assistant v0.1.0b8 failing to start** ("module 'utility_tariff_engine.gas' has no attribute
  'blocks_on'"): both integrations now use the same Utility Tariff Engine, v0.2.0b1

### Fixed
- Utility Tariff Assistant asked for Utility Tariff Engine 0.1.0b1 and Utility Bill Assistant for 0.2.0b1. Home
  Assistant loads one copy of a package for every integration, so whichever loaded first won: Utility Bill Assistant got
  0.1.0b1's gas module beside 0.2.0b1's counters, and each restart could install the other version again. Utility
  Tariff Assistant now asks for 0.2.0b1 too (it only adds to 0.1.0b1: nothing changes here).

## v2.0.0b7 (2026-12-19)

A pre-release: it installs from HACS with "Show beta versions" on.

### TL;DR
- The pricing engine is now the **Utility Tariff Engine** package, shared with Utility Bill Assistant so both price
  plans the same way. Nothing changes in how plans are priced; Home Assistant installs the package with this release

### Changed
- The rate, forecast, bill period, ledger, demand, gas and water maths moved to the
  [Utility Tariff Engine](https://github.com/Roving-Ronin/Utility-Tariff-Engine) (MIT, PyPI `utility-tariff-engine`),
  pinned at v0.1.0b1 (`manifest.json` `requirements`). The code is the same as v2.0.0b6's; the plan library's tooling
  (importers, postcodes, plan IDs and names) stays here. The plan format's JSON Schema moved with it.

## v2.0.0b6 (2026-12-19)

A pre-release: it installs from HACS with "Show beta versions" on.

### TL;DR
- **Enter a gas bill** now says what the bill comes to on the plan in use (usage, supply charge and total), as Enter a
  water bill already did, so Utility Bill Assistant can check your retailer's gas bill against it
- The plan browser link stands out more (README button and tip, and in the plan steps)

### Added
- `enter_gas_bill`'s response adds `usage_cost`, `supply` and `bill`: what the bill's days come to on the plan in use,
  counted again from the bill's own heating value, correction factor and reads. Utility Bill Assistant v0.1.0b7 passes a
  gas bill entered there on to this action and checks the retailer's amount against `bill`.

### Changed
- The plan browser link: a button and a tip in the README, and a clearer pointer in the plan steps.

## v2.0.0b5 (2026-12-19)

A pre-release: it installs from HACS with "Show beta versions" on.

### TL;DR
- **Meter Reading** for gas and water: shows what the meter should read now; type in what it does read to record a
  reading (no meter sensor) or line Home Assistant up with the dial (with one)
- **Record water meter reading**, as gas's, so homes without a water sensor count usage between bills
- **Correct the reading only** fixes a wrong reading or starts a new meter without counting usage
- The README says which sensors to give the Energy dashboard, EMHASS, HAEO and Nimbus

### Added
- `number.uta_gas_meter_reading` (m³) and `number.uta_water_meter_reading` (kL), on the Gas and Water Tariff devices.
  Without a meter sensor it shows the last reading, and a figure typed in is a new reading: the usage since is spread
  over the days in between and priced. With a meter sensor it follows the sensor, and a figure typed in lines it up
  with the dial from then on (usage and costs stay as the sensor counted them; the last few corrections are in its
  attributes).
- **Record water meter reading** (`utility_tariff_assistant.record_water_meter_reading`), for water meters without a
  sensor.
- **Correct the reading only** on both Record … meter reading actions: moves the reading (lower too) and counts
  nothing.
- README: **Which sensors to use elsewhere**: Active Tariff's price and cost sensors follow the plan in use, so
  switching plans needs no change in the Energy dashboard or an optimiser; each plan's own sensors are for comparing.

### Fixed
- Without a water meter sensor, **Enter water bill** didn't add to `sensor.uta_water_usage` (it stayed unavailable);
  it now does, and its end read becomes the last reading.
- **A bill's meter reads are definitive**: a reading entered by hand never changes the days an entered bill covers,
  and a bill entered after your readings keeps its own reads for its days, with the days after it re-spread from its
  end read to your last reading. A hand reading over days no bill covers reprices a finished bill period it reaches
  back into.

## v2.0.0b4 (2026-12-18)

A pre-release: it installs from HACS with "Show beta versions" on.

### TL;DR
- **Gas Bill:** usage + supply charge in one figure, today, this bill and lifetime, as water's
- **Gas used today and this bill**, in MJ and m³
- **No gas meter sensor needed:** record readings by hand with **Record gas meter reading**, and a bill's reads now
  count when there's no sensor

### Added
- `sensor.uta_gas_bill_today` / `_total` / `_lifetime`: the gas bill so far (usage + supply charge).
- `sensor.uta_gas_usage_mj_today` / `_total` and `sensor.uta_gas_usage_m3_today` / `_total`: gas used today and this
  bill, on your gas bill periods (m³ for a volume meter).
- **Record gas meter reading** (`utility_tariff_assistant.record_gas_meter_reading`): what the meter shows and the day
  you read it. The first reading is the starting point; each one after spreads the gas used since evenly over the
  days in between, priced on the gas plan in use. For meters without a sensor (it's refused when one is set).

### Fixed
- **Enter gas bill**'s start and end reads were ignored without a gas meter sensor, so usage (and its cost) stayed at
  zero. They now spread the bill's gas over its days, and its end read becomes the last reading.

## v2.0.0b3 (2026-12-18)

A pre-release: it installs from HACS with "Show beta versions" on.

### TL;DR
- **Plan type step lists exactly what you tick:** Time of use alone now lists Time of use plans without demand or
  controlled load; tick Demand (includes) or Controlled load (includes) to list plans with them
- **Tick boxes, not a drop-down**, under "Select the type of electricity plan"

### Fixed
- The plan library's Plan type step listed controlled load and demand plans when only Time of use (or Single rate) was
  ticked (Red Energy's Time of use plans came with all their CL variants). Demand and Controlled load now count only
  when ticked; leaving them unticked leaves those plans out. Nothing ticked still lists every plan.
- The step showed its types in a drop-down; it now shows tick boxes, with the extras labelled "(includes)".

## v2.0.0b2 (2026-12-18)

A pre-release: it installs from HACS with "Show beta versions" on.

### TL;DR
- **Plan type step in the plan library:** after choosing a retailer, tick Single rate, Time of use, Demand or
  Controlled load to list only those plans, as the plan browser's Plan type filter does

### Added
- **Plan library: plan type.** A new step after the retailer offers the plan types that retailer's plans have. Ticking
  Single rate and Time of use lists either; Demand and Controlled load list only plans that have them; ticking none lists
  every plan. It's skipped when the retailer's plans are all one kind, and for gas and water. A choice that leaves no
  plans says so and asks again.

### Changed
- The library index lists each electricity plan's types (`plan_types`), worked out the same way as the plan browser's
  filter (now one shared function).

## v2.0.0b1 (2026-12-16)

Energy Tariff Assistant is now **Utility Tariff Assistant**: it prices electricity, gas and water, not just energy. A
pre-release: it installs from HACS with "Show beta versions" on.

### TL;DR
- **New name, new integration:** Utility Tariff Assistant (domain `utility_tariff_assistant`). It doesn't take over
  an Energy Tariff Assistant install: remove that one, install this, and add your plans again
- **Entity IDs start `uta_`** (`sensor.uta_grid_import_price`...); the plan comparison card is
  `custom:uta-plan-comparison-card`
- **New addresses:** the repository is `Roving-Ronin/Utility-Tariff-Assistant` and the plan browser is at
  https://roving-ronin.github.io/Utility-Tariff-Assistant/ (old repository links redirect; the old plan browser
  address doesn't)

### Changed
- The integration's domain, folder and actions (`utility_tariff_assistant.enter_water_bill`...), its stored data,
  built plans' folder (`utility_tariff_assistant/plans/` in the config folder), entity IDs (`uta_` in place of `eta_`)
  and the card's name. Unique IDs (`active_tariff_*`, `{entry_id}_*`) are unchanged.
- The name everywhere: Home Assistant, HACS, the README, the plan browser, the issue forms and the logos.
- The plan library's tables (postcodes, retailers, heating values, known meters...) name themselves `uta_…` now; tables
  still marked `eta_…` are read too. Plan files, their format and their paths are unchanged, and the old repository
  name still serves the library.
- The downloads badge counts stable releases from v2.0.0 on only.

## Earlier releases (as Energy Tariff Assistant)

Released as Energy Tariff Assistant (domain `energy_tariff_assistant`, entity IDs `eta_`) before the rename on
2026-12-15. Its v1.x releases are marked as pre-releases on GitHub.

## v1.5.2 (2026-12-12)

Needs **Home Assistant 2026.11 or newer**. Entries, meters and entity IDs carry over.

### TL;DR
- **Enter water bill:** give a bill's period and the kL used (or its meter reads); the days are recounted and priced
- **Read water bill:** an AI Task reads a bill's photo or PDF in Home Assistant and returns its figures only
- **Report this area's water prices:** a pre-filled request to confirm or correct the library's prices (no postcode,
  no bill)

### Added
- **Enter water bill** (action `energy_tariff_assistant.enter_water_bill`): a bill's start and end with the kL used,
  or the meter reads at each end. Its kL are spread over its days (scaled to them when a water meter counted those
  days) and priced on the plan in use, the response gives the bill's usage cost, fixed charges and total, and the day
  after the end starts the next water bill period. Optional **next read** sets when the following period rolls. Works
  without a water meter: usage costs then come from the bills you enter. Entering a bill again replaces it.
- **Read water bill** (action `energy_tariff_assistant.read_water_bill`): an AI Task entity (any you've set up, or
  the one you pick) reads a bill's image or PDF from the media browser. Only figures are asked for and kept: dates,
  reads, kL, the prices and the provider; never names, addresses or account numbers. The response holds the reading
  and a pre-filled water request link; with **enter** on, the bill is entered too.
- **Report this area's water prices** (a water plan entry's settings): a link to the plan library's water request form
  filled with the plan's own prices, your meter size and sewer, to confirm them or correct what your bill shows. Your
  postcode stays in Home Assistant: type it on GitHub.

## v1.5.1 (2026-12-12)

Needs **Home Assistant 2026.11 or newer**. Entries, meters and entity IDs carry over.

### TL;DR
- **Water bill includes:** choose what the Water Bill totals add to usage (access, sewerage, everything)
- Changing it recounts every bill, and the recorded history is rewritten to match (no jump in the Energy dashboard)
- **Fixed:** Enter gas bill failed with the recorder running (every normal install)

### Added
- **Water bill includes** (Water Tariff settings): usage only; usage and water access; usage, water access and
  sewerage (the default); or everything on the water notice (drainage, Parks and other charges too). Pick it to match
  the entity you use for water costs, such as the Energy dashboard's "entity tracking the total costs". Changing it
  recounts every stored bill from its parts, and the Water Bill totals' hourly statistics are rewritten so their
  history shows the new make-up. The recorder's 5-minute statistics (about the last ten days) can't be rewritten and
  age out as they are.

### Changed
- The Water Bill totals now leave out drainage and other charges unless you choose **Everything** (v1.5.0 counted
  every fixed charge on the notice). Usage Cost and Fixed Charges are unchanged.

### Fixed
- **Enter gas bill** (v1.4.0) stopped with "unexpected keyword argument 'statistic_ids'" whenever the recorder was
  running: reading the gas meter's statistics passed an argument the recorder's executor doesn't take.

## v1.5.0 (2026-12-11)

Needs **Home Assistant 2026.11 or newer**. Entries, meters and entity IDs carry over.

### TL;DR
- **Water:** add your water utility's plan from the library, and a **Water Tariff** device prices it for your home
- Meter size, sewer connection, optional and property-value charges are asked when the plan has them
- Usage steps are priced over the bill's days, as a quarterly read is billed; the water meter is optional
- Fixed charges by the day, or a quarter in advance each calendar quarter, as your council bills them

### Added
- **Water Tariff:** a third device on Active Tariff, made once a water plan is added: the next kL's price, water
  usage (`sensor.eta_water_usage`, m³, for the Energy dashboard's water), your fixed charges a day (each in its
  attributes), usage cost, fixed charges and the **water bill** (both) today, this bill and lifetime, and
  `select.eta_water_active_tariff_plan`. Its settings: the water meter (optional), meter size, sewer, charges that
  apply, property-value figures, how fixed charges are billed and water's own bill periods (meter reads by default).
- **Water plans from the library:** the library steps ask Electricity, Gas or Water; water plans are found by
  postcode (no plan IDs). Water plan entries get price and fixed charges sensors and library updates (a new year's
  prices for the same utility and area).
- Only charges on the water notice are counted (a council's rates notice is left out).
- **Meters from the Energy dashboard:** the water and gas settings suggest the meter you've already added to the
  Energy dashboard (Water / Gas consumption), and say how to price it there without counting it twice.

### Changed
- Water plans pasted or from a file are used, not refused. Replacing a water plan takes only water plans.
- A water plan entry has no **Share** (water prices come in through a water request on the plan browser).

## v1.4.0 (2026-12-11)

Needs **Home Assistant 2026.11 or newer**. Entries, meters and entity IDs carry over; Active Tariff's device is now
called **Electricity Tariff**.

### TL;DR
- **Gas:** add gas plans from the library, and a **Gas Tariff** device prices your gas meter, bill by bill
- **Enter gas bill** reprices a bill's days with its heat value, correction factor and meter reads
- **Victoria:** AEMO's daily heating value for your zone fills the days no bill covers
- **Next scheduled meter read:** the next bill period starts by itself the day after the date on your bill

### Added
- **Gas Tariff:** a second device on Active Tariff for gas, made once a gas plan is added: gas usage in MJ and m³
  (`sensor.eta_gas_usage_mj` for the Energy dashboard), the price now per MJ and per m³, cost and supply charge
  today, this bill and lifetime, the cheapest gas plan, and `select.eta_gas_active_tariff_plan`. Its settings: the
  gas meter, heat value, correction factor and gas's own bill periods. A gas-only setup has no Electricity Tariff.
- **Gas plans from the library:** the library steps ask Electricity or Gas. At a postcode in two gas pricing zones
  (Goulburn 2580), each retailer's plans come from one zone, as in the plan browser. Gas plan entries get price,
  supply charge and bill estimate sensors and library updates.
- **Enter gas bill** (`energy_tariff_assistant.enter_gas_bill`): a bill's dates, heat value, correction factor,
  optional meter reads and next scheduled read. Its days are counted again from the recorder and priced with its
  figures, blocks are applied over the bill's days (as retailers bill basic meters), and the next gas bill period
  starts the day after it. Until the next bill is entered, its days use the last bill's figures.
- **Heating value zone (Victoria):** AEMO's daily zonal heating values, from the library's weekly table, for days
  no entered bill covers. Credit: Australian Energy Market Operator (AEMO).
- **Next scheduled meter read** for electricity (`billing_next_read`) and gas: the date some bills print. The next
  bill period starts the day after it without a manual start.

### Changed
- Active Tariff's device is named **Electricity Tariff** (entity IDs and unique IDs are unchanged). Home Assistant
  shows each entity after its device's name, so names read "Electricity Tariff Grid - Import Price".
- Replacing a plan keeps its fuel: a gas plan entry takes only gas plans, an electricity one only electricity plans.

## v1.3.0 (2026-12-10)

Needs **Home Assistant 2026.11 or newer**. Entries, meters and entity IDs carry over.

### TL;DR
- **The plan library has a folder per fuel**, ready for gas and water: electricity plans are now in
  `plans/AU/Electricity/<state>/<retailer>/`
- **Plans you've added follow the move** quietly: updates are still offered, Confirm links still work

### Changed
- **Library layout:** electricity plans moved from `plans/AU/<state>/<retailer>/` to
  `plans/AU/Electricity/<state>/<retailer>/`, so gas and water plans can sit beside them. A plan added before the
  move is found at its new path by the update check and in **Confirm this plan** / **Share this plan** links.
  Releases up to v1.2.0 can still add plans from the library, but plans they added earlier won't be offered updates
  until you update to this release. Old plan browser links open the plan at its new path.

## v1.2.0 (2026-12-10)

Needs **Home Assistant 2026.11 or newer**. Entries, meters and entity IDs carry over; Active Tariff gains new sensors.

### TL;DR
- **Supply Charge Rate** on Active Tariff: the daily supply charge of the plan in use, and each control load's
- **Shorter plan names** when adding a plan from the library: no repeated state, network or retailer
- **Library updates no longer offer a different plan** after a library file was renamed

### Added
- **Supply Charge Rate** (`sensor.eta_grid_supply_charge_rate`): the daily supply charge of the plan in use, in
  AUD/day, with the plan as `active_plan`. It follows a plan switch like the grid prices. Each control load with a
  sensor gets `sensor.eta_grid_controlled_load_<slot>_supply_charge_rate` (0 when the plan has no fee for it). The
  supply charge totals are unchanged. (#164)

### Changed
- **Library plan picker** shows the short plan name ("SolarMax Residential TOU · COV1117612MRE3 · from 2026-07-01"
  instead of "SolarMax NSW Essential Residential TOU · …"), keeping the customer type and plan ID; the retailer's
  word stays when it's the plan's brand ("Red BCNA"). Plans found by plan ID read the same way. (#167)

### Fixed
- **An update offering a different plan:** the library rename of 2026-12-02 gave some plans' old file names to a
  sibling plan (other controlled loads). An entry pinned to one of those names was offered a "revised" update back to
  its own plan, or, once its plan ended, a switch to the sibling. The update check now spots a file holding another
  plan and follows the rename quietly; a newer version of your plan is still offered. (#166)

### Plan library and plan browser (already live, no update needed)
- The plan library is now **CC BY 4.0** (`plans/LICENSE.md`); the code stays GPL-3.0. (#165)
- Searching the plan browser for a plan name or ID searches every state from the first page. (#163)
- Plans that leave Energy Made Easy for a few days and come back reopen their own file instead of a duplicate; 57
  Red Energy NSW duplicates merged. (#163)
- 105 library files renamed to match their plans' names; files are never renamed onto another plan's old name.
  (#166)
- **1st Energy** (Energy Locals' new name): its ACT plans, listed as "1st Energy (EL Retail Energy)", are now 1st
  Energy, with its other states. (#168)

## v0.2.0b3 (2026-12-02)

Third v0.2 test build (pre-release). Needs **Home Assistant 2026.11 or newer**. Entries, meters and entity IDs
carry over.

### TL;DR
- **Actual row** in the plan comparison: what Active Tariff counted, on whichever plan was in use each day, so a
  switch part-way through a bill shows
- **Complete estimates mean complete:** a plan's ⚠ clears only when every meter counted from the bill's first day
- **Shorter library file names:** no repeated retailer, state or network; plans you've added follow quietly
- **Library updates keep the names you know:** period names, overflow ("then Shoulder") and order stay when a plan
  is re-imported, and the same prices with a later date update the plan in place

### Added
- **Actual row** on the **Plan comparison** card, above the plans: Active Tariff's own figure for this bill and the
  last bill (usage, control loads, supply charges and demand, less feed-in), counted on the plan in use each day.
  After a switch mid-bill it lists the plans and the day each started. Its "vs in use" compares it with the plan in
  use priced over the whole bill. Hide it with the card's `show_actual` option. On **Cheapest Plan** it's the
  `actual` attribute. Switches are recorded from this version on.

### Fixed
- **⚠ on a plan that hadn't counted every day:** a plan counted as complete when *any* of its meters began on the
  bill's first day; now *every* meter must have.
- **Library re-imports renamed a plan's periods** (Energy Made Easy calls CovaU SolarMax's shoulder "Off-Peak" and
  its off-peak "EV Off-Peak") and turned "then Shoulder" past a cap into a repeated rate, so overflow kWh counted
  under the capped period. The library's names, overflow periods and (where it changes nothing) order are kept, and
  the same prices with a later start date update the plan in place instead of starting a new file.
- Plans without a controlled load no longer get "(no controlled load)" in their names.

### Changed
- **Library file names** drop what the name already says (`CovaU-CovaUBasicsResidentialTOUCL1-NSW-…` →
  `CovaU-BasicsResidentialTOUCL1-NSW-…`); a plan ID, when two plans share a name, follows a dash. A plan you've
  added follows its renamed file without an update being offered; a newer version still is.

## v0.2.0b2 (2026-12-02)

Second v0.2 test build (pre-release). Needs **Home Assistant 2026.11 or newer**. Entries, meters and entity IDs
carry over; new sensors appear (bill estimates, Cheapest Plan).

### TL;DR
- **Compare your plans** on your own usage: each plan's bill so far and last bill, the cheapest plan, and a
  **Plan comparison** dashboard card that comes with the integration
- **Backfill from statistics:** the current and last bill periods are filled in from Home Assistant's history, so
  totals and comparisons don't start at zero
- **Schedule a plan switch:** add the new plan ahead of time and Active Tariff moves to it at the date and time you set
- **Quarterly bills:** bill periods and Start bill period now reach back 100 days

### Added
- **Plan comparison:** every plan you've added counts the same readings, in use or not. Each now has **Bill
  Estimate - Total** (this bill so far) and **Bill Estimate - Last Bill**: supply, usage, control loads and demand,
  less feed-in (discounts aren't included), with the parts and a `complete` flag as attributes. **Cheapest Plan**
  on Active Tariff names the cheapest for this bill, with every plan ranked and the saving. To compare a plan
  you're not on, add it: it doesn't become active.
- **Plan comparison card** (Add card → Plan comparison): plans cheapest first with Cheapest and In use badges, the
  saving, a bar per plan, this bill and last bill; plan names stay on one line. Loaded for you, no resource to add.
- **Backfill from statistics:** when Active Tariff is set up, and with the **Backfill from statistics** action, the
  energy sensors' hourly statistics from the last bill's start are counted through every plan: Today and Total,
  supply charges, capped-rate counters and both bill estimates start filled in. Running it again replaces, never
  adds. Demand charges aren't rebuilt (a peak half hour can't be told from hourly figures).
- **Scheduled plan switch:** Active Tariff → Configure → **Switch to plan** and **Switch at**, or the **Schedule plan
  switch** / **Cancel plan switch** actions. The Plan select shows a waiting switch; one missed while Home Assistant
  was off happens when it starts; removing the plan it waits for cancels it with a repair.

### Changed
- Bill periods, daily history and **Start bill period** reach back **100 days** (was 45), for quarterly bills
  (every 91 or 92 days, or meter reads).
- Library: the CovaU SolarMax plan (Essential Energy) now comes from Energy Made Easy like the others (same prices
  and period IDs; names as Energy Made Easy gives them).

## v0.2.0b1 (2026-12-02)

First v0.2 test build (pre-release). Needs **Home Assistant 2026.11 or newer**. Entries and meters carry over; a
few Active Tariff sensors change (see **Changed**): check the Energy dashboard and any cards that use them.

### TL;DR
- **Today, Total and Lifetime** for every total: "Import Cost - Today", "Import Cost - Total" (this bill period so
  far) and "Import Cost - Lifetime"
- **Control loads** (off-peak hot water, pool pumps): price, cost and their own daily supply charge, for up to two
  circuits on their own meters
- **Bill periods** that match your bills: monthly on a day, every so many days (GloBird: 28) or on each meter read,
  with a **Start bill period** action
- Adding your first plan now asks for your **grid energy sensors**, so they aren't missed
- Library plans not sold at your **postcode** aren't offered there; Build a plan lists the retailers selling on your
  distributor

### Added
- **Control loads:** Active Tariff's options take a **Control load 1** and **2** energy sensor. Each plan's control
  loads are matched to them by the number in their name ("Controlled Load 2" uses the second), otherwise in order;
  change it in a plan's options (**Match the plan's control loads to your meters**). With a sensor set, Active
  Tariff adds `sensor.eta_grid_controlled_load_1_price` (with forecasts), its cost and its own supply charge totals,
  and **Supply Charges** (the house's and the control loads' supply charges added up). A control load's daily fee is
  counted only while its sensor is set, apart from the house's supply charge. Every plan shows its control loads'
  prices and daily fees.
- **Bill periods:** monthly on a day (as before), every so many days from one bill's start date, or on each meter
  read. The **Start bill period** action starts one today or on a date up to 45 days back (from the read date on
  your bill); capped rates, demand peaks and the Total sensors are recounted from that day.
- **Today and this bill:** every total now comes as `_today` (since midnight), `_total` (this bill period so far) and
  `_lifetime` (never resets). Each can be calibrated; calibrating Lifetime leaves Today and Total as they are.
- Each plan shows its **daily supply charge** (`sensor.<plan>_supply_charge`, AUD/day).
- Adding the **first plan** asks for the grid import and export (and any control load) energy sensors and your bill
  periods; they can still be changed in Active Tariff's options.
- **Build a plan** asks for the distributor and customer type first, then lists the retailers selling there (from
  Energy Made Easy); you can still type any name.
- Library: plans aren't offered at postcodes their retailer doesn't sell them at, as Energy Made Easy lists them
  (AGL's Smart Saver on Essential Energy isn't sold at 2580, 2582 or 2620).

### Changed
- **`sensor.eta_grid_import_cost_total`** (and every other `_total`) is now **this bill period so far**, resetting
  at each bill start. The never-resetting figure is the new `_lifetime` sensor. Both work in the Energy dashboard;
  pick `…_import_cost_lifetime` and `…_export_compensation_lifetime` there if you want the old behaviour.
- **`sensor.eta_grid_supply_charge`** (the daily rate) moved to each plan (`sensor.<plan>_supply_charge`); Active
  Tariff no longer has it.
- Active Tariff's names drop "Grid -" ("Import Cost - Today", "Supply Charge - Total"), except **Grid - Import
  Price** and **Grid - Export Price**; the plan selector is "Plan" ("Active Tariff Plan"). Entity IDs don't change.
- **Demand Charge** totals appear only when one of your plans has a demand charge.
- Library plan rate names drop "Domestic Time of Use" and a trailing "Charge" ("Peak Charge" → "Peak"), so sibling
  plans share period IDs; existing library plans keep theirs.

## v0.1.0b10 (2026-12-02)

Tenth test build (pre-release). Needs **Home Assistant 2026.11 or newer**. Entity IDs, entries and meters are
unchanged; after updating, **re-pick each library plan** in its options (Replace the plan) so its update check
finds it again (the library's files moved into a folder per retailer).

### TL;DR
- Find a library plan by its **plan ID** from your bill or Energy Made Easy: type it on the library's first step
- **Demand charges** are read much more reliably: units from the retailer's own wording, peaks reset each **bill
  period**, seasonal charges over several month ranges, and "during the Peak period" uses the plan's Peak times
- Retailers' **identical sibling plans** (one per network tariff) are one library plan listing every plan ID;
  siblings that differ are named by their controlled loads ("(CL1 + CL2)") or "(demand)"
- Needs Home Assistant 2026.11; tested on Python 3.14

### Added
- Library: an optional **Plan ID** box on the first step goes straight to the plan (case, spaces and `@EME` don't
  matter). The same ID on more than one distributor, or with a choice of feed-in, gives a short list; when the
  library has only a newer version of the plan (your bill predates its last price change) that's offered, saying
  so. Only one small lookup file is downloaded.
- A plan merged from identical siblings lists all its plan IDs (`plan_ids`); its update check, the plan ID search
  and the plan browser find it by any of them. An entry on a sibling whose file was merged is offered the merged
  plan as its update.

### Changed
- **Minimum Home Assistant 2026.11** (`hacs.json`). Active tariff's entities keep their names; Home Assistant
  2026.10+ shows them after the device name ("Active Tariff Grid - Import Price"), which you can change in Home
  Assistant.
- Demand charges in library plans (from Energy Made Easy): the rate's unit comes from the charge's own name
  ("$/kW/day", "$/kVA/month", "cents per kW") or its size, not the data's period field, which is often wrong (AGL's
  17.07c a day was marked monthly); a peak is measured over your **bill period** unless the plan says calendar
  month or 12 months (set Active tariff's billing day to your bill's); charges over several month ranges ("Nov to
  Mar and Jun to Aug"), with their own times per range, convert instead of being skipped.
- Library plans whose Energy Made Easy data no longer converts (an incomplete $0 demand charge) are no longer
  offered, instead of staying as an incomplete copy; they come back when the data does.
- The plan library keeps each retailer's plans in their own folder.

### Fixed
- 42 library plans with demand tariffs had no demand charge, so their costs were too low: the next imports add
  them (or stop offering the ones with incomplete data).
- `holidays` is capped below 0.110, which needs a newer `python-dateutil` than Home Assistant allows.

## v0.1.0b9 (2026-12-02)

Ninth test build (pre-release). Follows the library's move of its Australian data into `plans/AU/`. Nothing
breaks: entity IDs, names and entries are unchanged.

### TL;DR
- The postcode step reads the library's postcode table from its new place (`plans/AU/postcodes.json`), so it
  goes straight to your distributor again (on b8 it falls back to the state's distributors)
- The plan library no longer has the old single index (`plans/index.json`): b7 and earlier can't open it

### Changed
- The postcode step fetches its country's postcode table (`plans/<country>/postcodes.json`). The library keeps
  Australia's retailer and postcode data in `plans/AU/`, from Energy Made Easy.
- The plan library's single `plans/index.json` is gone (b8 and later read the split index, `plans/index/`).

## v0.1.0b8 (2026-12-02)

Eighth test build (pre-release). Gets ready for a much bigger plan library: Home Assistant now downloads only the
state you're choosing from. Nothing breaks: entity IDs, names and entries are unchanged.

### TL;DR
- The library steps load only your state's plans (both states at a border postcode like 2620), and the update
  entity only its own plan's, instead of the whole library index
- An entry on a plan deleted from the library long after it ended still gets offered its replacement
- Library plans are checked against Energy Made Easy every week ("Matches EME" / "Differs from EME" in the plan
  browser), and prices Energy Made Easy gives in cents instead of dollars are corrected, with a note

### Changed
- The library index is split by state and customer type (`plans/index/`, with a small manifest). Home Assistant
  reads the manifest, then only the part it needs: adding a plan stays quick as the library grows to the full
  Energy Made Easy list (about 22,000 plans). Releases up to b7 still read the old single index, which is kept
  for now.
- The update entity looks for a plan's replacement in its own state's part of the index.
- Plan browser: the list asks for a state or postcode first, then loads only that state ("All states" loads
  them all).

### Added
- If an entry's library plan has been deleted (plans that ended more than 13 months ago are pruned monthly), the
  update entity reads `plans/retired.json` and still offers the plan that replaced it. Your entry keeps working
  either way: it has its own copy of the plan.
- Plan browser: weekly **Matches EME** / **Differs from EME** / **Not on EME** badges, a **Differs from EME**
  filter, and a notice on a plan whose Energy Made Easy copy prices differently.

### Fixed
- A price Energy Made Easy gives in cents where dollars belong is taken as cents, with a note to check it against
  the plan's fact sheet (GEE Smart Value TOU CL1 on Essential Energy had a controlled load rate of $22.748/kWh;
  now $0.22748).

## v0.1.0b7 (2026-12-01)

Seventh test build (pre-release). Fixes the postcode step for postcodes on a state border, and adds Confirm this
plan to Home Assistant. Nothing breaks: entity IDs, names and entries are unchanged.

### TL;DR
- A postcode whose networks are in two states (2620: Essential Energy in NSW, Evoenergy in the ACT) now offers
  both; b6 offered only its own state's network and skipped the choice
- **Confirm this plan matches your bill** in a library plan's Configure menu, as in the plan browser

### Added
- **Confirm this plan matches your bill** (Configure menu of a plan taken from the library): opens the filled-in
  confirmation on GitHub; press Submit there. Once two people have confirmed a plan it shows as Confirmed in the
  plan library. Only the plan's library file and plan ID are in the link; nothing is sent from Home Assistant.

### Fixed
- The postcode step left out a network whose library plans are listed under another state: 2620 (around
  Queanbeyan, including the ACT's Oaks Estate) offered only Essential Energy and went straight to its retailers.
  It now offers Essential Energy and Evoenergy, and the one you pick sets the state.

### Changed
- Plan entries' entity names (prices, capped-rate "Used", demand peak, plan update) come from the integration's
  translations. They read the same as before.

## v0.1.0b6 (2026-12-01)

Sixth test build (pre-release). Adding a plan from the library now starts from your postcode. Nothing breaks:
entity IDs and entries are unchanged.

### TL;DR
- **Your postcode** is the first library step in Australia: it picks your distributor, so you go straight to the
  retailers (or choose between the two networks at a boundary postcode)
- It's pre-filled from your Home zone, from a postcode table built into the integration (ABS Postal Areas), and
  kept on Active Tariff for the next plan you add; it never leaves Home Assistant

### Added
- **Your postcode** step when adding a plan from the library (Australia). It's pre-filled from the postcode you
  gave before, or worked out from your Home zone (only when the Home zone is inside a postcode, or within 10 km of
  one; check it, as near a postcode's edge it can be the neighbour's). The state comes from the postcode and the
  distributor from the library's postcode list (from Energy Made Easy, updated weekly): one distributor goes
  straight to its retailers, a postcode on a network boundary offers just those two, and a postcode whose
  networks have no library plans yet shows the state's distributors. Leave it blank to choose the state and
  distributor yourself. PO box postcodes (1xxx) are refused.
- Active Tariff's options have a **Postcode** field, used by plans you add later. The postcode stays in Home
  Assistant: the library's postcode list is downloaded whole, and diagnostics hide it.
- The integration includes a postcode table built from Australian Bureau of Statistics Postal Areas (CC BY 4.0),
  with simplified outlines so towns near a border (Queanbeyan) get their own postcode.

## v0.1.0b5 (2026-12-01)

Fifth test build (pre-release). Adds demand charges, a way to set totals to match a bill, and plans with a choice of
feed-in. Nothing breaks: entity IDs are unchanged.

### TL;DR
- Demand charges are measured: a peak kW sensor per demand charge per plan, and
  `sensor.eta_grid_demand_charge_total` (peak kW x rate x days; a new peak re-prices the month's earlier days)
- **Set total** (`energy_tariff_assistant.calibrate`) sets a total to match your bill; the Energy dashboard
  doesn't count the jump
- The cost and compensation totals show the kWh and the average rate behind them, and write at most every 30 s
- Plans with a choice of feed-in (Red Energy's "Option A / B") are a plan each; library plans now have their demand
  charges and show their end date

### Added
- **Demand charges**: each plan with a demand charge gets `sensor.<plan>_demand_<charge>_peak` (kW): the highest
  30-minute reading inside the charge's window this month (or billing cycle, or rolling 12 months, as the plan
  says), measured from the grid import sensor. Attributes: when it was, the rate, the days counted and the charge
  so far. Active Tariff gets `sensor.eta_grid_demand_charge_total` ("Grid - Demand Charge - Total") for the plan
  in use: peak kW x rate x days, as Energy Made Easy explains it. A new, higher peak re-prices the earlier days of
  the month, so the total jumps by the difference; each day adds a day's charge at midnight.
- **Set total** action (`energy_tariff_assistant.calibrate`, target one of Active Tariff's totals, `value` in
  dollars): sets the total, e.g. to match a bill, and counting carries on from there. The total's `last_reset`
  moves to that moment, so the Energy dashboard starts a new cycle instead of counting the jump.
- `energy_kwh`, `average_rate` and `source` attributes on `sensor.eta_grid_import_cost_total` and
  `sensor.eta_grid_export_compensation_total`.
- The plan library's demand plans now have their demand charges, converted from Energy Made Easy (window, rate
  with GST, measured per month / bill / 12 months). Plans whose demand charge can't be read reliably are left out
  with the reason.
- Plans that offer a choice of feed-in are one plan per option: "Qantas Red Saver Bundled Demand (FIT Option A)"
  and "(FIT Option B)", each with its own export rates. If you added such a plan before, remove it and add the
  option you're on (it isn't offered as an update).

### Changed
- Active Tariff's totals write their state at most every 30 seconds; every reading is still counted. A meter
  that reports every few seconds no longer fills the history database.
- The library plan list shows a plan's end date when it has one: "Ezi Peak · SLV1213507MRE1 · from 2026-10-22 ·
  ends 2028-06-30".
- Plan names from Energy Made Easy read cleanly: "Qantas Red Saver (Bundled)(Demand)" is now "Qantas Red Saver
  Bundled Demand"; double spaces are gone.
- Plan browser: a Plan type filter (Single rate, Time of use, Demand, Controlled load; tick several), an Ends
  column, a "Measured" column for demand charges, and dates that don't wrap.

### Fixed
- Library plans past the import's per-retailer limit weren't re-checked, so some (Red Energy's bundled demand
  plan) kept old content without their demand charge.
- Red Energy's demand plans had a flat feed-in rate that never applied (it was option A of a choice, merged into
  option B).

## v0.1.0b4 (2026-11-22)

Fourth test build (pre-release). **Breaking:** the per-period meters, supply charge, period and estimated bill
sensors are gone, and entity IDs change. Your entry is migrated (see *Changed*); dashboards using the old
entities need updating.

### TL;DR
- Import several plans and choose the one you're on: `sensor.eta_grid_import_price` and `_export_price` follow it,
  so the Energy dashboard, HAEO, EMHASS and Nimbus never need changing when you switch
- Price sensors publish forecasts in Amber Express's layout (`forecast` and Amber's `forecasts`), and HAEO now
  reads them as steps, not ramps
- Running totals for import cost, export compensation and the daily supply charge, kept across plan switches
- Capped rates tracked with a "used" sensor each; library plan updates under Settings → Updates
- Fixes "unknown fields ['confirmations']" when choosing a plan someone had confirmed

### Added
- **Active Tariff**: created with your first plan. `select.eta_grid_active_tariff_plan` chooses the plan you're on (also
  Configure, or the **Set active plan** action, e.g. from an automation on the day you switch retailer).
  `sensor.eta_grid_import_price` / `sensor.eta_grid_export_price` follow it. It holds the grid import and export
  energy sensors (set once) and the billing day.
- Totals on Active Tariff: `sensor.eta_grid_import_cost_total` and `sensor.eta_grid_export_compensation_total`
  ($, for the Energy dashboard's "entity tracking the total costs": each kWh costed at the real rate when it was
  counted, caps and period changes included), `sensor.eta_grid_supply_charge` and
  `sensor.eta_grid_supply_charge_total` (each day added at midnight).
- Price sensor attributes, laid out as Amber Express publishes them: `start_time` / `end_time` of the current
  period, `forecast` (`{time, value}`: now, every :00 and :30 for 48 hours, plus changes between), `forecasts`
  (Amber Electric's `{start_time, end_time, per_kwh}` in 30-minute slots, so EMHASS templates for Amber work
  unchanged), `plan_id`.
- One `…_<period>_used` sensor per capped rate ("first 50 kWh free"): kWh toward the cap, cap, remaining, reset.
- `update.eta_<plan>_plan`: when the library has newer prices, a new version, or a replacement for a withdrawn
  plan (new `replaced_by` field, set by the importer), it shows what changes; Install replaces the plan in place.
- The plan files other tools read: `energy_tariff_assistant/active/active.json` (the plan in use) and one per
  plan. [docs/using-plans.md](docs/using-plans.md) describes the format for converters (Energy Manager).

### Changed
- One entry per imported plan, named "Retailer - Plan" (*CovaU - SolarMax TOU*), with entity IDs from it
  (`sensor.eta_covau_solarmaxtou_import_price`), fixed when the plan is added: updates and replacing the plan
  keep every name, ID and history. Setup no longer asks for a name or energy sensors.
- Existing entries are migrated: the old meter, period, supply and bill entities are removed, the price sensors
  move to the new entity IDs, and Active Tariff is created with the entry's energy sensors and that plan in use.
- Price forecasts: no 5-minute steps up to the next half hour; after "now" every point is on :00 or :30.
- Plan library: plans that have ended (`effective_to` in the past) aren't offered; each reads "name · plan ID ·
  from date" ("SolarMax Residential TOU · COV1117612MRE3 · from 2026-07-01").
- The library now holds plans converted from Energy Made Easy for NSW, QLD and ACT networks, and Synergy and
  Horizon Power plans for WA. Converted plans say **Needs review** until two people on them confirm them in the
  [plan browser](https://roving-ronin.github.io/energy-tariff-assistant/).

### Removed
- Per-period energy and cost meters, the supply charge today/cycle and estimated bill sensors, the period and next
  period change sensors, and the `calibrate` and `reset_meters` actions. Which of these come back is still to
  be decided.

### Fixed
- Price forecasts in HAEO: the price sensors' `forecast` had no `interpolation_mode`, so HAEO drew straight lines
  between its points and priced the half hour before each period change as a blend (14:30–15:00 at ~0.36 instead
  of Shoulder then Peak). The price sensors now say `interpolation_mode: previous`: each price holds until the
  next point.
- Plan library: choosing a plan someone had confirmed failed with "$: unknown fields ['confirmations']": the
  plan browser's **Confirm this plan** (added after v0.1.0b3) records confirmations in the library's plan files,
  which v0.1.0b3 didn't know. Unknown top-level fields are now reported as a warning and ignored (inside a plan
  they still fail), and the library's own fields aren't copied into your entry.

## v0.1.0b3 (2026-11-20)

Third test build (pre-release).

### TL;DR
- Residential or business: the plan library and Build a plan ask which, Residential by default

### Added
- Plan library: **Customer type** (Residential by default) on the first step; later steps only offer states,
  distributors, retailers and plans for that type. Plans that don't say are shown for both.
- Build a plan: **Customer type** on the details step, saved in the plan (`customer_type`).
- Share this plan and the plan submission form: **Customer type**.
- `plans/index.json` lists each plan's `customer_type`.

## v0.1.0b2 (2026-11-20)

Second test build (pre-release).

### TL;DR
- Build a plan step by step: flat or time-of-use import and feed-in, with caps; saved to your config folder
- Plan library: choose country, state, distributor and retailer, then the plan, newest first
- Share your plan with the plan library from Home Assistant: Configure → Share this plan
- README says not to install yet, while it's under development

### Added
- **Build a plan step by step** (setup, and Configure → Replace the tariff plan): state, distributor (suggested
  per state, or typed), retailer, plan name and ID, start date and daily supply charge; import and feed-in each
  flat or time of use. Time of use: the rate for all other times, then any number of timed periods, each with
  one or more times (every day, weekdays, weekends or chosen days; an end before the start runs past midnight).
  Any rate can have a cap, followed by another period's rate or a rate of its own, resetting each day, month or
  billing cycle. A summary is shown before saving. The plan is validated like any other, saved to
  `energy_tariff_assistant/plans/<Retailer>-<Plan>-<State>-<DNSP>-<YYYYMMDD>.json` in the config folder (an existing
  file gets a `-2`, `-3`... copy, never overwritten), and used for the entry.
- Options flow: **Share this plan with the plan library** opens the GitHub plan submission form with the plan
  filled in (rates, times, retailer, region, DNSP and plan ID; never meter totals, sensor names or usage). Nothing
  is sent from Home Assistant: the user checks the form and submits it from their own account. A plan from the
  library is marked as a correction. A plan too long for a link (over ~7.5 KB) is shown to copy into the form.
- Plan submission form: a **Plan JSON** field.

### Changed
- Plan library: instead of one long list, choose the country (Australia first), state (NSW first), distributor
  and retailer, then the plan, newest first. Only choices with plans in the library are offered.
- README: a warning not to install while the integration is under development.

## v0.1.0b1 (2026-11-20)

First test build (pre-release): please report anything odd with the bug template.

### TL;DR
- First installable release: pick a plan, choose your import/export energy sensors, get prices and per-rate meters
- kWh and $ per period, today and per billing cycle, plus supply charge and an estimated bill
- Energy that spans a period boundary is split by time, and capped rates are split exactly at the cap

### Added
- Config flow: plan from the shared library, a file in the config folder, or pasted JSON; then the grid
  import and export energy sensors (Wh, kWh or MWh) and the billing cycle start day. Options flow to change
  the sensors or billing day, or to replace the plan (meters carry on).
- Sensors: import and export price (with a 2-day forecast attribute in the HAEO/EMHASS format), period in
  force, next period change, daily supply charge.
- Metering: energy and cost (credit for export) per period and in total, today and this billing cycle; supply
  charge accrued; estimated bill (import cost + supply − feed-in credit). Totals survive restarts, and energy
  used while Home Assistant was stopped is counted from the saved baseline.
- Actions: `calibrate` (set a per-period meter to match a bill) and `reset_meters` (start a new day or cycle).
- Diagnostics download with the plan and meter state.
- Engine: `Ledger` (pure Python) for per-period, tier-aware accounting with day, month and billing-cycle
  buckets.
