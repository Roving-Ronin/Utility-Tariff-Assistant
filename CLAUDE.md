# CLAUDE.md

Guidance for Claude Code when working in this repository. This file holds the rules and traps;
the README explains features to users.

**Start of a session: read `CLAUDE-TODO.md`.** It holds planned and waiting work, the design agreed for each,
the facts already checked and what was decided against and why. Update it as items move (dated status lines);
remove an item once it's released.

## Project

Utility Tariff Assistant (UTA) is a Home Assistant custom integration (`custom_components/utility_tariff_assistant`)
for Australian electricity, gas and water tariff plans. **Renamed from Energy Tariff Assistant** (ETA; maintainer
2026-12-15, before launch): repo `Roving-Ronin/energy-tariff-assistant` → `Roving-Ronin/Utility-Tariff-Assistant` (GitHub
redirects git, the API and raw files from the old name; **never create a repo with the old name**, which would end the
redirects), domain `energy_tariff_assistant` → `utility_tariff_assistant`, entity IDs `eta_` → `uta_`, the card
`uta-plan-comparison-card`; unique IDs unchanged; no migration (nobody else had installed it). The data files' format
markers moved too (`uta_postcodes`, `uta_retailers`, `uta_retired_plans`, `uta_known_meters`, `uta_heating_values`,
`uta_postcode_points`, `uta_councils`, `uta_eme_checks`; maintainer 2026-12-16); the integration's readers
(`plan_source`, `engine.postcodes.OLD_FORMATS`) still accept the `eta_` names, for a file a scheduled job wrote with the
old code around the switch: drop them once every library file says `uta_`. `ha_tariff_plan` (the plan format) is
unchanged. Releases restart at **v2.0.0b1** (pre-releases until launch, **v2.0.0** the first stable, 2026-12-28; ETA's v1.x
were set to pre-releases, its CHANGELOG sections kept under "Earlier releases"); versions in these notes before v2 are ETA's.
Imported plans become price sensors with forecasts (Energy dashboard,
HAEO, EMHASS, Nimbus), "Active tariff" points stable grid sensors at the plan in use, with capped-rate tracking
and running cost, compensation and supply charge totals. Plans are JSON files (`"format": "ha_tariff_plan"`, v1) from the
shared library in `plans/` (published as
`https://raw.githubusercontent.com/Roving-Ronin/Utility-Tariff-Assistant/main/plans/index/manifest.json`), a file in the
user's config folder, or pasted text. Licence: **GPL-3.0** (decided 2026-11-20; keep it). The plan library (`plans/`,
the plan browser's data) is **CC BY 4.0** (`plans/LICENSE.md`, maintainer 2026-12-10): it covers the library's own
work, not the retailers' prices (EME's CC BY excludes third-party content); submissions come in under it.

## The split between Utility Tariff Assistant and Utility Bill Assistant (decided: Option 1)
**Maintainer 2026-12-19** (what was asked for from the start; this section wins over older notes here or in CLAUDE-TODO):
- **Utility Tariff Assistant (UTA, GPL-3.0) provides the tariffs, nothing more**: the plan library and plan browser,
  plan entries, price sensors with forecasts (for the Energy dashboard, EMHASS, HAEO, Nimbus, or any other integration),
  the plan in use and scheduled plan switches. Someone wanting only prices installs UTA alone.
- **Utility Bill Assistant (UBA, MIT) tracks everything actually used and paid**: counting electricity, gas and water
  (meter sensors, readings by hand, bills entered), bill periods, bill totals and estimates, **plan comparison (which
  plan is cheaper, what switching saves)**, payments, solar and battery savings and paybacks, and the link to
  BatteryLedger.
- **One pricing engine, shared and MIT**: the pure pricing maths (tiers, gas blocks, water steps, demand charges, bill
  periods) moves out of UTA into its own package, used by both integrations, so UBA prices plans exactly as UTA's
  price sensors do: **Utility Tariff Engine** (repo `Roving-Ronin/Utility-Tariff-Engine`, PyPI `utility-tariff-engine`,
  import `utility_tariff_engine`; maintainer 2026-12-19), installed by each integration's `manifest.json` `requirements`.
- **The one exception for UTA**: a price that depends on usage so far (a tier or block reached, a demand peak) needs that
  usage, so UTA keeps the least counting its price sensors need to show the right next price, and no costs, totals,
  bills or comparisons.
- **Where things stand** (2026-12-20): all five stages done. The engine is shared (stage 1, UTE v0.1.0b1), UTA uses
  it (stage 2, UTA v2.0.0b7), UBA counts gas and water itself (stage 3, UBA v0.1.0b8) and compares plans (stage 4, UBA
  v0.1.0b11), and **UTA has dropped what moved** (stage 5, UTA v2.0.0b11): no costs, totals, bill estimates, Cheapest
  Plan, comparison card, bill or reading actions or Meter Reading numbers; it counts only what a price needs (the tier,
  block or step reached). No migration (maintainer 2026-12-20: the only user). **New billing, counting or
  comparison features go in UBA, not UTA.**

## Commands

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
python -m pytest -q                      # tests/ (engine) + tests_ha/ (real in-process Home Assistant, no network)
pip install ruff && ruff check .        # lint incl. security rules (ruff.toml); Tests workflow runs it
pip install zizmor actionlint-py && zizmor . && actionlint   # workflow security + syntax; Security workflow runs both
python scripts/validate_plans.py && python scripts/build_index.py --check   # plan library; Plans workflow runs both
python scripts/build_site.py --out /tmp/site && python -m http.server -d /tmp/site   # plan browser, locally
python scripts/import_eme_plans.py --dnsp Ausgrid --dry-run   # convert EME plans (needs internet; the Import Electricity Plans - <state> workflows run it)
python scripts/fetch_synergy_plans.py --dry-run   # Synergy (WA) plans (home connection + pypdf; GitHub is refused)
python scripts/fetch_synergy_plans.py --from DIR  # ...or from saved .mhtml pages + the DEBS PDF
python scripts/fetch_horizon_plans.py --dry-run   # Horizon Power (regional WA) plans (needs internet; weekly workflow)
python scripts/fetch_heating_values.py --check    # Victoria's gas heating values from AEMO (NEMWeb; weekly workflow)
```

**Minimum Home Assistant** (`hacs.json`, README): 2026.11.0 (maintainer 2026-12-02). Workflows run Python 3.14
(HA 2026.3+ needs it), so the tests use the HA version `pytest-homeassistant-custom-component` pins (2026.10.4 as
of 2026-12-02, a release behind the minimum until it catches up). Raise the minimum, never lower it below that pin.
`holidays` has **no upper limit** in the manifest (2026-12-20: Home Assistant 2026.12.3 ships 0.111, 2026.11 had 0.107;
hassfest refuses a requirement that excludes Home Assistant's own, and the one Home Assistant has meets ours). The test
requirements keep `<0.110` while CI's pinned Home Assistant has a botocore wanting python-dateutil below 3 (0.110+
needs 4); Dependabot ignores it there.

CI on every push and PR: Tests (Ruff, pytest), Pull Requests (compile, strings = en.json, engine has no HA
imports, manifest), Security (zizmor, actionlint, CodeQL; also weekly), Plans (when plans/site/engine/scripts
change; also builds the plan browser), hassfest and the HACS validator. Plan browser publishes to GitHub Pages on
main.

Tests in `tests_ha/` run against a real test Home Assistant (pytest-homeassistant-custom-component), never a
`MagicMock` hass: a mock accepts calls real HA rejects. The library is mocked with `aioclient_mock`; tests never
touch the network. `tests/` runs with only `holidays`, `jsonschema` and `pytest` (the root `conftest.py` loads
the HA plugin only if it's installed). Time-dependent tests use `freezer` and `Australia/Sydney`.

## Module map

| File | Role |
|---|---|
| `engine/model.py` | (Utility Tariff Engine) Plan dataclasses and `load_plan`. Pure |
| `engine/validate.py` | (Utility Tariff Engine) Plan validation (errors block, warnings report). Runs without third-party packages. Pure |
| `engine/resolver.py` | (Utility Tariff Engine) **Moment → period and rate**, tiers (`used_kwh`), holidays, plan versions, `boundaries`, `next_change`. Pure |
| `engine/forecast.py` | (Utility Tariff Engine) `build_forecast` (`{time, value}`: now, every :00/:30, changes) and `build_intervals` (Amber's `{start_time, end_time, per_kwh}`, 30-min slots). Pure |
| `engine/demand.py` | (Utility Tariff Engine) **`DemandMeter`: demand charges**: 30-min intervals on the local clock, peak per month / bill / rolling 12 months, charge = peak x rate x days (re-prices earlier days on a new peak), locked per period. Pure |
| `engine/meter.py` | (Utility Tariff Engine) **`Ledger`: all per-period kWh and cost maths**, day/month/cycle buckets, boundary split, tier split. Pure, unit-tested directly. Never re-implement this elsewhere |
| `engine/loads.py` | (Utility Tariff Engine) Controlled loads → the household's two controlled-load meters (`default_slots`: the number in the id or name, else order; `load_slots`: with the entry's override). Pure |
| `engine/billing.py` | (Utility Tariff Engine) `BillingCycle`: when bill periods start (monthly on a day, every N days, meter reads; starts by hand). Pure |
| `engine/plan_ids.py` | Plan IDs: `clean_plan_id` (case, spaces, @EME), `plan_id_key` (the lookup file), `plan_family` / `plan_version`. Pure |
| `engine/plan_types.py` | (Utility Tariff Engine) Plan types (Single Rate, Time of Use, Demand, Controlled Load, EV Plan: see "Plan types" below): `plan_types`, `is_ev_plan` and `types_match`, for the index, the plan browser's filter and the library's Plan type step. Pure |
| `engine/plan_names.py` | `short_plan_name`: the plan's name without state, network, a repeated retailer name and (for entry titles and entity slugs, not file names) the customer type. Pure. The library pickers' labels use it too
(`wizard.picker_name`, maintainer 2026-12-10: customer type kept; the retailer's word kept when it's the plan's brand, 'Red BCNA') |
| `engine/library_paths.py` | Where a plan lives: `plans/<CC>/<Fuel>/<region>/<Retailer>/` (`FUEL_FOLDERS`, `fuel_folder`, `PLAN_PATH`); `current_path` maps the layout before the fuel folders. Shared by the scripts, Home Assistant (update check, Confirm and share links) and the plan browser's `currentPath`. Pure |
| `engine/postcodes.py` | Point → postcode (`find`: inside a simplified outline (v2; a box when it collapsed or v1), nearest representative point among those; `inside` False = a guess) and `state_of`. Pure |
| `engine/importers/` | Converters from other formats: `cdr.py` (Energy Made Easy / CDR plan detail; also the shared CDR distributor → DNSP/state map). Pure |
| `SCHEMA_PATH` (Utility Tariff Engine) | The plan format's JSON Schema, in the package (`engine.SCHEMA_PATH`), for editors and CI; `validate.py` adds the cross-field rules |
| `plan_source.py` | Library fetch (index manifest and parts, plans, postcode table), file read, paste parse; `check_plan` (validate + build resolver + prewarm holidays) |
| `wizard.py` | Build-a-plan answers → plan dict (`assemble_plan`), file names, review summary; library filtering (country → state → DNSP → retailer → plan, newest first). Pure |
| `share.py` | Pre-filled GitHub plan submission link (plan only, never meter data; the electricity or gas form). Pure apart from `const` |
| `runtime.py` | Per plan entry: prices, forecasts, period window, capped periods; counts Active tariff's grid sensors in its ledgers (caps), timers, `.storage` |
| `active.py` | Active tariff: the plan in use, scheduled switches, bill periods (`billing`). No totals (stage 5), no files |
| `sensor.py` | Entities only: plan price sensors and capped-rate `_used` sensors; Active tariff's grid prices and supply charge rates (`_remove_unmade` drops what an entry no longer makes) |
| `select.py` | `select.uta_grid_active_tariff_plan` |
| `update.py` / `updates.py` | Library updates for a plan entry (update entity; matching and change notes, pure) |
| `config_flow.py` | Add a plan (source → entry titled "Retailer - Plan"); `async_step_import` creates Active tariff; options: plan entries (replace the plan, share), Active tariff (`active`: plan in use, grid sensors, billing day, postcode). Plan sources: library (filtered steps; AU starts with `library_postcode`; or a plan ID: `library_plan_id`), build step by step (`build_*` steps, one set per stream), paste, file |
| `backfill.py` | Backfill from the recorder's statistics: hourly (then 5-minute) `change` per energy sensor from the last bill's start, replayed through every plan's ledgers (`TariffRuntime.async_replay`, `Ledger.replay`/`rebase`), so tier positions are right after setup |
| `gas_runtime.py` | **Gas**: `GasRuntime` (the Gas Tariff on Active Tariff: the meter counted per local day in its own unit for the block this bill has reached, the heating value (options, Victorian zone), gas bill periods, the plan in use) and `GasPlanRuntime` (a gas plan entry: its price of the next MJ) |
| `gas_sensor.py` | Gas entities: the Gas Tariff device's and each gas plan's |
| `water_runtime.py` / `water_sensor.py` | **Water**: `WaterRuntime` (the Water Tariff on Active Tariff: kL per day for the step reached, water bill periods, the home's settings) and `WaterPlanRuntime` (a water plan entry); their entities |
| `water_bills.py` | **Water requests**: `figures` / `plan_figures` (a plan's prices in the water request form's shape) and `request_link` (the plan browser's `water_rates.yml`, no postcode, `data` dropped past `MAX_URL_LENGTH`), for the water plan's Report step. Pure |
| `engine/water.py` | (Utility Tariff Engine) Water plans' charges: fixed per day (meter size, sewer, user figures), usage split into water and sewerage. Pure |
| `engine/gas.py` | (Utility Tariff Engine) Gas maths: m³ → MJ, $/m³, blocks priced over a bill (water's steps too, `year` with `Part.already`) (`bill_parts`, `price_part`, `marginal_rate`, `scale_to_reads`). Pure |
| `diagnostics.py` | Plan, options and ledger state |

## Rules

### Engine
- **The pricing modules are the Utility Tariff Engine package** (PyPI `utility-tariff-engine`, MIT, repo
  `Roving-Ronin/Utility-Tariff-Engine`; Option 1 stage 2, maintainer 2026-12-19): `engine/__init__.py` registers the
  package's modules under their old names (`engine.resolver`, `.engine.meter`...: `SHARED`), so imports didn't change
  and a module patched here is the package's own. **Change the maths there** (its PR, release), then bump the pin here.
  The pin is `requirements_engine.txt` (CI, the scripts' workflows, `requirements_test.txt`) and `manifest.json`'s
  `requirements` (what Home Assistant installs): `test_engine_package` checks they match, so a Dependabot bump of
  the first fails until the manifest follows in the same PR. **Utility Bill Assistant must pin the same version** (maintainer
  2026-12-19: UTA on 0.1.0b1 and UBA on 0.2.0b1 broke UBA v0.1.0b8's start, Home Assistant loading one copy of the
  package for both): bump the engine in both repos together, and release them together. Only the library's tooling stays here: `importers/`,
  `library_paths`, `postcodes`, `plan_ids`, `plan_names`. The engine's tests are in its repo; `tests/test_library_plans.py`
  checks the library against it (the schema, a gas plan's blocks).
- **`engine/` never imports Home Assistant** (the Pull Requests workflow checks). The scripts and CI use it directly.
- All matching is in the plan's local wall-clock time; step through time in UTC (adding minutes to a zone-aware
  local time is wall-clock arithmetic and breaks across DST).
- Tier `used_kwh` is counted by the **window** period (the free window's kWh includes what overflowed to shoulder).

### Home Assistant
- **No file I/O on the event loop.** `validate_plan`, `Resolver(...)` (ZoneInfo) and holiday calendars read
  from disk: run them via `hass.async_add_executor_job` (`check_plan`, `prewarm_holidays`).
  `test_plan_loads_off_event_loop` checks the thread directly, because HA's blocking-call detector doesn't fire in
  the test harness.
- **Never re-read an unchanged source value at a timer tick.** It moves the ledger's baseline and puts the next
  increase entirely in the new period instead of splitting it by time. Ticks only roll buckets.
- `dt_util` for times, never `datetime.now()`. Readings are timed by `state.last_updated`.
- Source units: Wh, kWh, MWh (`ENERGY_UNIT_FACTORS`); anything else is rejected with a warning.

### Plans and entries
- **Two kinds of entry** (`data.kind`): `plan` (one per imported plan) and `active` (Active tariff, unique id
  `active_tariff`, created by the first plan entry through `async_step_import`). The grid energy sensors and
  billing day live on Active tariff; every plan entry counts them in its own ledgers, so each plan's caps are right
  whether or not it's in use. Changing them reloads the plan entries; changing the plan in use doesn't.
- **Controlled loads** (v0.2, maintainer 2026-12-02): Active tariff has two slots, `controlled_load_1_sensor` /
  `_2_sensor` (`CONF_CL_SENSORS`). Plans name loads every which way, so each plan entry matches its loads to slots
  (`engine.loads`; override in its options, `controlled_load_slots` {load id: 0/1/2}, step `controlled_load`); only
  loads every plan version has (`runtime.plan_loads`). The runtime meters a load under its own stream id from its
  slot's sensor (`runtime.loads` slot → load id). Plan entries: `sensor.<slug>_controlled_load_<slot>_price` for each
  matched load. Active tariff, only for slots with a sensor (setting or clearing one reloads it):
  `…_controlled_load_<slot>_price`, `_cost_*` (counted like import cost, seen per slot) and
  `_supply_charge_*`: the load's own daily fee, **kept apart from the house's supply charge** and counted only
  with its sensor (plans list CL rates for households without the circuit). No `_used` sensors for loads yet.
- **Bill periods** (2026-12-02, `engine/billing.py` `BillingCycle`, from Active tariff's options): `billing_mode`
  `monthly` (on `billing_day`; absent = monthly, so entries from before modes need no migration), `days` (every
  `billing_every` days from `billing_anchor`: GloBird's 28) or `reads` (only when started by hand; nothing started
  yet = calendar months); `billing_starts` (the **Start bill period** action, `start_bill_period`: today or a date
  up to `HISTORY_DAYS` = 100 back, a quarter's bill (maintainer 2026-12-02: quarterly billing), last 6 kept) win over the schedule from that day. Ledgers' `cycle` bucket and
  bill-period demand meters use it; a start before today is **recounted**: ledgers keep the last 100 days
  (`history`), bill-period demand meters keep their highest readings per day (restored per day from older saves).
  Any billing option changing reloads the plan entries (`current_settings`).
- **Next scheduled meter read** (maintainer 2026-12-11; `billing_next_read`, gas `gas_billing_next_read`): a date some bills print (CovaU's "Next Scheduled Meter Read Date"). `BillingCycle.
  from_options` takes the day after it as a start, so the period rolls by itself and the current one has a known end;
  it's never written into `billing_starts` (a new date leaves nothing behind). UBA reads it too (v0.1.0b2), as the
  same day-after start.
- **Scheduled plan switch** (maintainer 2026-12-02): Active tariff's `switch_to` (plan entry id) + `switch_at` (ISO
  UTC) options, set in its options form or by `schedule_plan_switch` / `cancel_plan_switch`; `ActiveRuntime`
  arms a timer (`async_schedule_switch`, re-armed on every options change), switches through `async_set_active`
  and clears both; a time passed while HA was off switches at start. Removing the target plan clears it and
  raises the `scheduled_plan_missing` repair. The select shows it (`scheduled_plan`, `scheduled_at`). Built in,
  so no blueprint is needed (the action covers automations).
- Active tariff follows the plan in use (`async_follow`): called from its own start and from the end of the plan
  entry's setup (state `SETUP_IN_PROGRESS` counts: entries set up concurrently). Removing the plan in use leaves
  no plan and a repair (`no_active_plan`); it never switches on its own.
- **Option 1 stage 5** (maintainer 2026-12-20): no costs, totals, bill estimates, Cheapest Plan, demand meters,
  comparison card, bill or reading actions or Meter Reading numbers here: Utility Bill Assistant's. Counting is only
  what a price needs (electricity's ledgers for caps, gas's meter for the block, water's for the step). No migration
  (the only user): Active Tariff's and each entry's sensor setup drop what they no longer make; stores keep old keys.
- **Backfill** (maintainer 2026-12-02, `backfill.py`): the `backfill` action (response: from, days, kWh per sensor,
  sensors with no statistics) and once at Active tariff's creation (`data.backfill`, cleared when it runs; no
  recorder or no sensors = nothing, quietly). From the last bill's start (at most `HISTORY_DAYS`): each sensor's hourly
  statistics `change` (recorder converts to kWh), then 5-minute rows past the last hour; each row is shared over
  its own stretch (`Ledger.replay`), so a :30 boundary splits an hour evenly. Every plan entry's ledger for that
  stream is replaced and rebased on the live sensor. A sensor without statistics keeps its ledger. Runs again replace,
  never add.
- The first plan (no Active tariff yet) asks for the energy sensors and bill periods (config step `meters`,
  `meters_schema`), carried in its options to `async_step_import`, so they aren't missed. That step shows only the
  control-load pickers the plan's loads match (`plan_load_slots`; none for a plan without; maintainer 2026-12-09);
  Active tariff's options always show both, since other plans may have them. **Its grid sensors are suggested**
  (`meters.py`, maintainer 2026-12-09): the Energy dashboard's grid import / export first (`energy` manager data,
  `flow_from` / `flow_to`), else the first known system in the library's hand-kept `plans/meters.json` (platform +
  a unique ID pattern matched in full, so renamed entities still match; each with its source): Sigenergy Local Modbus
  (`sigen`, `…_plant_accumulated_grid_import_energy`, shown as Total Imported Energy), sigenergy2mqtt (`mqtt`,
  `sigen_<n>_grid_sensor_lifetime_import_energy`), Energy Manager (`integration`, `imported_energy_total`: its Integral
  helpers, any inverter). Only running energy totals qualify (device class energy, state class total / increasing,
  a unit in `ENERGY_UNIT_FACTORS`, which now has GWh). The step says where they came from (`{found}`). Tests serve
  the file through `tests_ha/conftest.KNOWN_METERS` (never the network).
- **Gas Tariff** (maintainer 2026-12-11; `gas_runtime.py`, `gas_sensor.py`): one Active Tariff entry, **a device per
  fuel**: "Electricity Tariff" (identifiers `active_tariff`) and "Gas Tariff" (`active_gas_tariff`; made only once gas
  is used: `gas_sensor` or `gas_active_entry` in Active Tariff's options). Gas entities are named with their device
  (`has_entity_name`, translated): "Import Price (MJ)" on the device page, "Gas Tariff Import Price (MJ)" elsewhere.
  Entity IDs: `sensor.uta_gas_import_price_mj` / `_m3`, `…_supply_charge_rate`, `select.uta_gas_active_tariff_plan`,
  and **diagnostic** `…_heating_value` (MJ/m³) / `…_correction_factor` (maintainer 2026-12-20: the network's and the
  home's figures, not a plan's; `GasFactorSensor`, today's `factors` with `factors_source`: zone / setting / typical)
  and `…_current_step` (`GasStepSensor`, the engine's `gas.step_reached` via `GasPlanRuntime.step_now`, the same as
  the price; **made only when the plan in use has blocks**, `has_blocks`, read from its pinned copy at setup);
  unique IDs `active_gas_tariff_<key>`. Gas plan entries: `{entry_id}_import_price` (`sensor.<slug>_import_price_mj`),
  `_import_price_m3`, `_supply_charge`, `update.<slug>_plan`. Options (`gas_*`): `gas_sensor` (m³, or an energy sensor
  in MJ/kWh), `gas_active_entry`, `gas_heating_value`, `gas_correction`, `gas_heating_zone`, `gas_billing_*` (gas's own
  bill periods, meter reads by default). Changing any `gas_*` option reloads Active Tariff. The settings open on a menu
  (Electricity / Gas) once gas is used; the first gas plan asks for the meter (config step `gas_meter`). `plan_entries`
  is electricity only; `gas_plan_entries` gas. The meter is counted per local day **in its own unit** (`{domain}.gas`
  store; `HISTORY_DAYS` kept), converted to MJ with each day's heat value and correction (`GasRuntime.factors`: the
  Victorian zone's AEMO value, the latest within `ZONE_STALE_DAYS` = 10, else the options', else typical 38.5 / 1.0);
  the price sensors show the next MJ's price (`engine.gas.bill_parts`: the block this bill has reached, limits x the
  bill's days). Without a meter sensor, the first block's price. A gas-only Active Tariff gets no `no_active_plan`
  repair and **no Electricity Tariff device** (`ActiveRuntime.electricity`). **Gas in the library steps**: the library
  step asks **Fuel** (not when replacing a plan: `_fixed_fuel`; a pasted or file plan of the other fuel aborts
  `wrong_fuel`); each fuel reads its own index, plan ID lookup and postcode table (`const.LIBRARY_MANIFESTS`,
  `LIBRARY_PLAN_IDS_BY_FUEL`, `LIBRARY_POSTCODES_BY_FUEL`); a gas postcode in two pricing zones of one state skips the
  distributor step (`wizard.one_zone`, as the plan browser's `zoneFilter`). Gas plan entries get the update entity
  (`GAS_PLAN_PLATFORMS`). **Victorian heating value zone**: `gas_heating_zone` (the gas forms list the table's household
  zones, `heating_zone_options`, only when the table could be read), fetched at start and each midnight
  (`async_load_zone`), kept in the gas store (120 days). Tests serve the table through `tests_ha/conftest.HEATING_ZONES`.
- **Water Tariff** (maintainer 2026-12-11, v1.5.0; `water_runtime.py`, `water_sensor.py`): a third device on Active
  Tariff, "Water Tariff" (`active_water_tariff`; made once a water plan or `water_active_entry` is set), as gas's.
  Options (`water_*`, `const.CONF_WATER_*`): `water_sensor` (optional: L, kL, m³, gal...; `VOLUME_TO_KL`),
  `water_active_entry`, `water_meter_mm` (a plan with `meter_sizes`; else none), `water_sewered`, `water_skip` (optional
  charges that don't apply), `water_figures` (property-value charges: the user's figure in the charge's unit),
  `water_billing_*` (reads by default). The form is the plan's (`water_schema`: sizes, sewer only with sewerage, optional
  charges, up to three property-value fields `water_figure_1..3`); config step `water_meter` after the first water
  plan, options step `water`. Any `water_*` change reloads Active Tariff. Counting: kL per local day in its own store
  (`{domain}.water`, `KEEP_DAYS` 400 for yearly steps from 1 July), for the price of the next kL
  (`engine.water.usage_rate`, step limits x days); without a meter, the first step's. Only `billed_on: water_bill`
  charges count toward the fixed charges rate. Entities `sensor.uta_water_import_price` (currency/m³),
  `…_fixed_charges_rate`, `select.uta_water_active_tariff_plan`, and **diagnostic** (no state class, so no long-term
  statistics; maintainer 2026-12-20) `…_meter_size` (mm, the `home_settings` size), `…_step_1_allowance` (L, the
  first step for the size from the engine's `water.usage_blocks`, `resets`, rates; a daily step adds
  `allowance_this_bill` / `used_this_bill`: per day x the bill's days, as bills apply it; named "Step 1 Allowance
  (Daily / Quarterly / Yearly)" by translation key `water_step_1_allowance_<reset>`, the entity ID fixed) and
  `…_current_step` (`water.usage_step` via `WaterRuntime.step_now`, the same as the price). **Made only when they apply
  to the plan in use** (`water_sensor.plan_in_use`, its pinned copy at setup; maintainer 2026-12-20: not made rather
  than unavailable): Meter Size for a plan priced by size, the other two for a plan with steps; choosing another plan
  reloads Active Tariff and its sensor setup removes what it no longer makes; a water plan entry `sensor.<slug>_import_price`,
  `_fixed_charges`, `update.<slug>_plan` (water has no plan IDs: `updates.candidates` matches utility, area and plan
  name). `plan_entries` (electricity) leaves water out. Water plan entries have no Share (water requests instead):
  **Report** (options step `report`): `request_link` from the plan's own prices. **The postcode never goes in a link**
  (`CONF_POSTCODE` stays in Home Assistant): the user types it on GitHub. The request workflow's
  `water_request.clean_figures` must accept what `figures` makes (a test runs it).
  **Meters from the Energy dashboard** (maintainer 2026-12-11; `meters.async_dashboard_meter`): the water and gas forms
  (config and options) suggest the dashboard's Water / Gas consumption source when no meter is set (an entity in a
  unit we read; external statistics aren't), `{found}` says so, and the meter's help says to price it there with our
  price sensor rather than add our usage sensor too (double counting).
- The chosen plan is **copied into the entry's options** (pinned). Library changes never reach an entry silently;
  the user replaces the plan in the options flow.
- Ledgers are keyed by period `id`. Keep ids stable across plan versions (`peak`, `shoulder`, `offpeak`...):
  a renamed id starts a new meter and new entities.
- **Released clients read the live library.** A new top-level field is only reported (a warning) by
  `validate_plan`, so older releases still load plans that gain one; the schema (CI) still rejects unknown
  fields. Anything that changes how prices are read bumps the plan format `version` instead (older releases
  refuse it). Library-only fields (`confirmations`, `problems`) are dropped when a plan is pinned
  (`LIBRARY_ONLY_FIELDS`).
- Changing what an entry stores = bump `VERSION` in `config_flow.py` + `async_migrate_entry` + a test with an
  old-format entry. Changing the ledger's storage format = bump `STORAGE_VERSION` with a migration.

### Entities
- Entity IDs come from the entry, never the plan's content: plan entries `sensor.<slug>_import_price` /
  `_export_price`, `sensor.<slug>_<stream>_<period>_used`, `sensor.<slug>_demand_<charge>_peak`, `update.<slug>_plan`, where `slug` (`data.slug`,
  `wizard.entity_slug`: `uta_covau_solarmaxtou`) is fixed at creation. Active tariff: `sensor.uta_grid_import_price`
  / `_export_price`, `…_import_cost_*`, `…_export_compensation_*`, `…_supply_charge_*`, `…_demand_charge_*`, `…_supply_charges_*` (* = `today`, `total` = this bill, `lifetime`),
  `…_controlled_load_<slot>_price` / `_cost_*` / `_supply_charge_*`,
  `select.uta_grid_active_tariff_plan`. Unique IDs `{entry_id}_{stream}_price`, `{entry_id}_{stream}_{period}_used`, `{entry_id}_demand_{charge}_peak`,
  `{entry_id}_plan_update`, `active_tariff_<key>`. **Renaming a key breaks users' dashboards and history**: avoid
  it, or migrate the registry entry (`_remove_retired_entities` drops what a version no longer makes and moves
  old price entity IDs).
- Price sensors carry Amber Express's layout: `start_time`/`end_time`, `interpolation_mode: previous` (HAEO
  interpolates linearly without it), `forecast` `{time, value}` (Nimbus; HAEO's own reader) and `forecasts`
  `{start_time, end_time, per_kwh}` (HAEO's Amber reader, which it tries first; EMHASS templates). Both unrecorded.
  Never add `detailedForecast` (Nimbus would read it as Amber Express). Price sensors have no device class
  (monetary allows only `total`); totals are `monetary` + `total`.
  **Forecast length** (maintainer 2026-12-24): the plan in use's price sensors (and the grid sensors, which show its
  copy) go Active tariff's `forecast_days` ahead (`CONF_FORECAST_DAYS`, a drop-down of 1-7 days in its options, stored
  as a number; absent = `FORECAST_DAYS` = 3, no migration), every other plan `FORECAST_DAYS_OTHER` = 1 day (only the
  plan in use feeds the optimisers; a day keeps a what-if run working). `TariffRuntime.forecast_days()` reads it at
  each rebuild; `ActiveRuntime.async_follow` (every switch and options change) calls each plan's
  `async_check_horizon`, so neither a switch nor the option reloads the plan entries.
- Version 1 entries (own sensors, meters) migrate to 2 (`async_migrate_entry`): kind + slug; Active tariff, when
  created, takes their energy sensors.

### Read by Utility Bill Assistant
Utility Bill Assistant (`Roving-Ronin/Utility-Bill-Assistant`, MIT; maintainer 2026-12-10) reads these at runtime
(its `sources.py` and `Runtime.cycle`; never our code). **Renaming, removing or changing the meaning of any of them
breaks UBA**: make the UBA change too (a linked PR there) and note it in both repos' CLAUDE-TODO. Its CLAUDE.md keeps
the same list; keep them matching. Since the rename (2026-12-15) UBA reads the domain `utility_tariff_assistant` only
(UBA v0.1.0b5, with UTA v2.0.0b1).
- **Entities, by unique ID** (`sensor` unless said; domain `utility_tariff_assistant`; never by entity ID):
  - Active Tariff: `active_tariff_import_price`, `active_tariff_export_price`, the supply charge rate
    `active_tariff_supply_charge_rate` (UTA has no supply charge totals since v2.0.0b11, Option 1 stage 5: UBA's
    `UTA_SUPPLY_KEYS` still tries `_supply_charges_lifetime` / `_supply_charge_lifetime` first, for an older UTA);
    `select` `active_tariff_active_plan` (its state: the plan in use's title, for the comparison's "in use").
    Not read since UBA v0.1.0b11 (gone from UTA in v2.0.0b11): `active_tariff_cheapest_plan`, the plan entries'
    `{entry_id}_bill_estimate_total` / `_last_bill`.
  - Each plan entry: `{entry_id}_import_price`, `{entry_id}_supply_charge`.
  - **Gas and water**: none read (UBA counts and prices them itself since v0.1.0b8); UTA keeps only their prices.
- **Devices**: the Active Tariff entry's devices by identifier (domain `utility_tariff_assistant`): `active_tariff`
  (Electricity Tariff), `active_gas_tariff` (Gas Tariff), `active_water_tariff` (Water Tariff). UBA's Electricity, Gas
  and Water devices link to them ("connected via", by device id: `via_device_id`; UBA's `sources.uta_device`, looked up
  among UTA's entries' own devices) when they're there.
- **Actions**: none (UTA has no bill or reading actions since v2.0.0b11).
- **Attributes**: none (checked 2026-12-24: UBA prices past use from the price sensors' statistics, never their
  `forecast` / `forecasts`).
- **Config entries**: `data.kind` (`plan` / `active`), plan entries' titles, `data.slug` (UBA's per-plan entity IDs,
  stage 4) and their **pinned plan** (`options.plan`: every electricity and gas plan priced in UBA for the comparison,
  UBA v0.1.0b11) with its `fuel` (`options.plan.fuel`: gas (UTA v1.4.0) and water (v1.5.0) plan entries share
  electricity's unique ID patterns but price per MJ or kL, so UBA's `sources.uta_plans` keeps electricity only, UBA #4;
  absent = electricity); Active Tariff's options `billing_mode`, `billing_day`, `billing_every`, `billing_anchor`,
  `billing_starts`, `billing_next_read` (UBA's bill periods are UTA's; the next read is a start the day after it, never
  in `billing_starts`: UBA v0.1.0b2). **Gas and water** (UBA v0.1.0b8): a gas or water plan entry's **pinned plan**
  (`options.plan`, the whole plan: UBA prices it with the Utility Tariff Engine, `sources.uta_pinned_plan`) for the
  plan in use the user picks among them (`sources.uta_fuel_plans`); Active Tariff's `gas_*` / `water_*` options
  **pre-fill** UBA's own gas and water settings, once, while they're empty (`gas_active_entry`, `gas_sensor`,
  `gas_heating_value`, `gas_correction`, `gas_heating_zone`, `gas_billing_mode` / `_day` / `_every` / `_anchor`;
  `water_active_entry`, `water_sensor`, `water_meter_mm`, `water_sewered`, `water_skip`, `water_figures`,
  `water_billing_*`; UTA dropped `water_bill_includes` and `water_fixed_billing` in v2.0.0b11, an older entry may still
  hold them), and `gas_billing_starts` / `_next_read`, `water_billing_starts` / `_next_read` seed its bill periods.
- **Stores**: `.storage/utility_tariff_assistant.gas` and `.water` are read **once**, the first time UBA counts that
  utility, to carry over the days counted (`utilities.Tracker._seed_from_uta`). Since UTA v2.0.0b11 they hold only
  `days`, `unit`, `last_reading`, `sensor` (and gas's `zone`, `zone_values`); an older store also has the bills,
  readings and totals UBA v0.1.0b8 carried over. Reading a store without them must keep working.
- **Meanings**: prices in the currency per kWh (GST included), gas per MJ (and per m³), water per kL (GST-free); the
  supply rate per day (water's fixed charges too).
- Adding entities, attributes or options is safe.

### Converting CDR (Energy Made Easy) plans
- CDR prices are **ex GST**: `cdr.with_gst` adds 10%. Our plans hold what the bill shows, GST included (a
  business claiming GST back is its own accounting). **Feed-in** (decided 2026-11-21): households aren't paid GST,
  so residential and unstated plans use the published rate; business plans add GST, as paid to GST-registered
  businesses, with a note for those who aren't registered (unstated plans get a note too).
- Time zone (decided 2026-11-21): the plan's stated `timeZone` wins (AEST → `Australia/Brisbane`, so fixed-AEST
  windows stay right through daylight saving; LOCAL → the state's zone). **Absent uses the network's clock**, not
  the standard's AEST default: NSW, VIC and SA networks follow local time, Evoenergy and TasNetworks stay on AEST
  (`AEST_NETWORKS`). Absent, or a stated zone that disagrees with the network (Covau SolarMax on Essential Energy
  says AEST), adds a review note: retailers can apply their own rule, so neither side is assumed wrong. A retailer
  known to bill on its own clock overrides its data (`RETAILER_CLOCKS`, with the source: CovaU bills on local time,
  maintainer 2026-11-21, though its EME data says AEST).
- **Feed-in is spread over several entries** (CDS standards-maintenance #520): every retailer (non-PREMIUM)
  entry is read, not just the first. Entries for the same times and months combine: a capped block (one rate with
  `volume`) + one uncapped entry → tiers, reset from the capped entry's period; P1Y with "per day"/"/day" in its
  text → per day, with a note (1st Energy). Entry dates under a year that split the year (Red Energy: Nov-Mar, Apr-Oct)
  are seasons (must match usage seasons, or become the plan's if usage has none); one date range on every entry
  (Sumo: Apr-Dec) is when the rates apply, used all year with a note. Same rate and times in every season → one period. A cap with nothing
  after it, or entries that don't pair up, is skipped with a reason. Covau SolarMax combined matches the library.
- **Feed-in times the data leaves out pay nothing** (2026-12-05, `_leaves_gaps` / `_default_unpaid`): when the
  windows don't cover every minute of every day (in every season), a $0 entry becomes the default, else a $0
  "No feed-in" default is added, with a note. Before, the entry covering the most time became the default and
  filled the gap with a paid rate. GloBird publishes FOUR4FREE / EASYEV feed-in as 16:00-22:59 (10c first 30 kWh,
  then 6c) and 0c "for all other time" with only a 23:00-23:59 window, so 00:00-16:00 was paid at 10c/6c (28
  library plans, found from Energy Manager's catalogue). Checked on the 422 plans with a time-varying feed-in still
  listed: only GloBird's change.
- CDR window ends are inclusive (14:59, 23:59): they become 15:00, 24:00.
- **Feed-in options** (decided 2026-11-22): some plans offer a choice of feed-in, labelled in each retailer entry's
  description ("OPTION A: Red Energy FIT…", "OPTION B: Surplus FiT (First 7.5 kWh/day)…"). Each option is **its own
  plan**: name + " (FIT Option A)", `feed_in_option: "A"`, same plan ID, rates named from the description ("Surplus
  FiT", "Smart FiT"). Identity is plan ID + DNSP + option everywhere (importer matching, the library's same-plan
  check, update candidates; the file slug and entity slug keep the option when cut short). Some entries labelled
  and some not, or only one option: skipped. A library file from before options were told apart becomes option A.
- **Demand charges** (`_demand_charges`, surveyed 2026-11-21 with a one-off demand-charge survey, since
  removed (in git history: `scripts/check_demand_charges.py`): 40 plans, 67 charges): they sit in `demandCharges` tariff periods **and** in `demandCharges` lists beside
  usage rates; read both. The data is loose: times are often `00:00`-`00:00` with the window only in the description
  (Red Energy: "between 5pm and 8pm Mon to Fri"), `measurementPeriod` says DAY where the text says "calendar month",
  `measureUnit` says KWH. So: the data's times, else the text's, else the plan's one Peak usage period's when the
  text says "Peak period" (AGL: "Maximum Demand during Peak period in the month"; `_peak_period_windows`), else all
  day (data and text disagreeing skips). **Units** (`_demand_rate`, CDR conversion check 2026-12-02: `chargePeriod`
  can't be trusted): a unit in the name or text wins ("($/kW/day)", "$/kVA/month", "(cents per kW pr day)"); else
  under $1 is per day and $1 or more per month (AGL's 0.1707 "MONTH" is 17.07c/day: x 365/12 = $5.19, Essential's
  network monthly price; Momentum 5.1925 "$/kVA/month"). A cents label counts only for amounts of 1 or more
  (Alinta's "(c/kW/day)" 0.0551 is dollars; GEE's 9.24 is cents); a daily figure too large but believable / 100 is
  cents entered as dollars (note). Monthly rates stay `per_kw_per_month` (the engine spreads them over the
  period's days). `over` (maintainer 2026-12-02): 12 months / 365 days rolling, **calendar month only when the text
  says "calendar month"**, else the **bill period** ("in the month", MONTH, nothing said; note to set Active
  tariff's billing day). Seasons from the tariff period's dates or the month ranges in the name or text, several
  allowed ("November to March and June to August"): a window per range (with its own times when the text gives them
  per range: "Jun - Aug, ... 17:00 - 21:00; Nov - Mar, ... 14:00 - 20:00"), one plan season per run of months
  (`_runs`), made into plan seasons when usage has none; text months wider than the tariff period's (a Nov - Mar
  period, "November to March and June to August") win, with a note. The same charge in every season (UE) is one
  charge (one measure); the same name at two prices is named by season. kVA counts as kW (note). Skipped with a
  reason: $0 (incomplete data: Kogan, Powershop, Red standing offers), amounts unbelievable either way (0.000919),
  yearly figures, "greater of" rules, text months that contradict the tariff period (Alinta), a maximum demand.
  Charge = peak kW x rate x days (EME's wording).
- **Cents entered as dollars** (maintainer 2026-12-01; `CENTS_LIMITS`, `_fix_cents`): EME sometimes gives a price in
  cents (GEE Smart Value TOU CL1 on Essential Energy: CL 20.68 ex GST, its sibling plans 0.2068). A per-kWh rate
  above $2 (with GST) or a daily supply charge above $20 is taken ÷100 when that lands in 5c-$1.50/kWh or
  20c-$10/day, with a note ("…taken as 22.748c/kWh (cents entered as dollars); check it against the BPID"); else
  the plan is skipped. The plan stays `needs_review`. The thresholds are reviewed yearly (CLAUDE-TODO).
- **Yearly limits given as daily** (maintainer 2026-12-24; `DAILY_LIMIT_MAX` = 1,000 kWh, `_fix_yearly_limits`): EME
  sometimes gives a yearly limit with `period` P1D (CovaU SolarMax VIC's feed-in, 10,950 kWh "a day" = 30 x 365, the 30
  kWh its NSW SolarMax gives; Sumo Sunrise Plus VIC, 3,650 = 10 x 365). A daily limit of 1,000 kWh or more that is a
  multiple of 365 is taken per day (÷365), with a note; one that isn't (AGL Residential Solar Savers' 3,900 / 4,600 /
  4,900) is kept with a note to check it. Business daily blocks (about 330 kWh: a yearly network block per day) are
  under the line and left alone. The 49 library files were fixed in place (2026-12-24); reviewed and hand-made plans
  (Synergy K1, Horizon K2's 1,650 kWh) are never changed.
- **Where a plan is sold** (2026-12-02): the CDR detail's `geography.includedPostcodes` (AGL's Smart Saver on
  Essential Energy leaves out 2580, 2582, 2620). The importer stores `excluded_postcodes`: the plan's distributor's
  postcodes in `plans/AU/postcodes.json` that the list leaves out (`excluded_postcodes()`; none when there's no list).
  A change counts as an update; siblings merge only with the same exclusions. It's in the index entries and the plan
  browser's data; library-only (dropped when pinned, `LIBRARY_ONLY_FIELDS`).
- Never guess: anything the plan format can't express exactly (FLEXIBLE/QUOTA pricing, banded supply, seasons not on
  month boundaries, per-year steps, differing supply charges) is skipped with a reason in `Conversion.skipped`;
  parts left out of a converted plan go in its `notes`. Converted plans are `needs_review: true`.
- Period ids come from the plan's own rate names (`free`, `peak`), so meters and entity ids read naturally.
  `rate_name` drops the network and tariff words retailers put first ("Ausgrid Solar Sharer Peak" → "Peak",
  "TOU Rate Solar FiT" → "Solar FiT", "Domestic Time of Use Peak" → "Peak") and a trailing "Charge" after a
  time-of-use name ("Peak Charge" → "Peak"; "Battery Charge" stays), so siblings share ids; library plans keep
  theirs (`keep_ids`). Season labels read "Peak (Nov – Mar)".
  One feed-in period for all times is always **Feed-in** (`feed_in`, `name_feed_in`; the retailer's name goes in the
  notes); TOU feed-in keeps its names. `source.url` is the plan's EME page (`plan_page`:
  `energymadeeasy.gov.au/plan?id=<plan ID>`); the plan browser shows the source as "Energy Made Easy", linked.
  EME lists each season's rates separately: the same name and price in several seasons is **one period** with
  each season's windows (Amber Solar Sharer: 10 CDR rates → peak, off_peak, free_period). Seasons take the plan's
  names when they tell them apart, else their months (`nov_mar`; also when the names have digits: "Season 1 (1 Nov
  to 31 Mar)"). The same name at different prices by season (high/low season peak) is named **by its seasons,
  never its price** (`peak_nov_mar`, "Peak (Nov – Mar)"): ids key the meters and prices change every year. Several CDR distributor names for one network
  ("Essential Energy", "... Far West") give one plan; retailer names are trimmed ("GEE Energy ") and a retailer
  trading under a new name gets it (`cdr.RETAILER_NAMES` / `retailer_name`, used by the converter, the coverage table and
  the "No longer on EME" lookup; maintainer 2026-12-10: "1st Energy (EL Retail Energy)" and "Energy Locals Retail" are
  1st Energy, Energy Locals' new name; Energy Locals Urban is still its own brand). Plan names
  (`plan_name`, maintainer 2026-11-22): runs of spaces collapse, and Red Energy's bracketed plan-type words lose their
  brackets but stay ("Qantas Red Saver (Bundled)(Demand)" → "Qantas Red Saver Bundled Demand", so it still differs
  from "Qantas Red Saver Demand"), and separating dashes are spaced, one at a time (maintainer 2027-01-01: ENGIE's
  "NSW- -ENGIE - Perks Elec" -> "NSW - ENGIE - Perks Elec"; `space_dashes`: a dash between letters is a hyphen and
  stays, unless it joins a state or the retailer's own name, "SA-ENGIE-Perks" -> "SA - ENGIE - Perks"; ENGIE's
  underscores are spaces between letters, "ENGIE_GreenPower_Elec", else dashes, "NSW_ ENGIE"; the library's names fixed
  in place, 523 files renamed as `short_plan_name` now drops the state and retailer before them).
  The importer updates a plan in place when only its name changed.

- **Gas plans** (maintainer 2026-12-10; `convert(..., fuel="gas")`, `import_eme_plans.py --fuel gas`, workflow **Import
  Gas Plans**: `--state` takes every gas network in a state, `ALL` every one; **weekly** (maintainer 2026-12-11),
  every state in one run on Mondays, the night no electricity import runs, Residential 01:13 UTC and Business 05:13
  UTC, well before the EME check (15:13 UTC, same concurrency group: scheduled runs start hours late and a late one
  can cancel a queued one); settings in `import_schedule.json`'s `gas` part (`import_settings.py`, `FUEL`); by hand,
  one state or ALL. Gas network tariffs change yearly (1 July; Victoria 1 January), offers any time): the same CDR feed lists them
  (`fuelType` GAS; DUAL's `gasContract` too), surveyed 2026-12-10: 2,335 current plans, 19 retailers, all single
  rate, one daily supply, priced per MJ with no `measureUnit` (read as MJ, though the standard's default is KWH).
  They're **version 2** (`fuel: gas`, `unit: MJ`, tiers `up_to_mj`, usage only: no export, controlled loads or
  demand; `engine.model.FUELS`), so releases that only know electricity refuse them; electricity stays version 1.
  Blocks: per day (P1D, most), month (P1M, GloBird), **per two months (P2M, Victoria's two-monthly reads) = per bill
  period** (note: set Active tariff's bill periods to the reads), per year skipped as for electricity (Origin, mostly
  single-rate there anyway); a block at the same rate as the next is dropped (Jemena's 3.366c to 2,745 MJ, to 13,710
  MJ, then 3.366c). Usage is one period called **Usage** a season (Victoria's winter "Peak", Jun-Sep / May-Oct).
  Networks by **exact** name (`cdr.GAS_DISTRIBUTORS`, state from each network's postcodes; keyword matching would put
  "Jemena Coastal Network" on Jemena's Victorian electricity network), Energy Made Easy's names less "(gas)". The
  cents check has its own gas range (`CENTS_LIMITS["gas_rate"]`). Gas plans live in `plans/AU/Gas/<state>/<Retailer>/`
  and their own index, `plans/index/gas/` (manifest, parts, plan ID lookup; released versions read only
  `plans/index/manifest.json`). `excluded_postcodes` from the gas postcode table (`plans/AU/Gas/postcodes.json`, below).
  The plan browser shows them (**Gas** in its fuel choice). The weekly EME check, pruning and renaming take every
  fuel (`_common.every_plan_file`; 2026-12-11: the check converts each plan with its own fuel, and for gas compares
  the rate just past each block's limit too, `check_cdr_conversion._limits`; ACT's 23 gas plans all matched). In
  Home Assistant: "Gas Tariff" above.

- **Postcode** (`library_postcode`, Australia only): suggested from Active tariff's `postcode`, else the Home zone
  (`plan_source.async_guess_postcode`: the shipped ABS table, read in the executor and not kept, ~1.7 MB; only
  inside an outline or within 10 km, and only when HA's country is unset or AU). Distributors come from the
  library's `plans/<country>/postcodes.json` (`plans/AU/postcodes.json`; fetched whole: the postcode is never sent) that the library has plans for,
  each with the state its plans are listed under (`postcode_networks`; 2620 has Essential Energy NSW and
  Evoenergy ACT): one goes straight to the retailers (only plans without the postcode in `excluded_postcodes`, `wizard.sold_at`; none left aborts `library_none_at_postcode`), two (a boundary) are the only choice and the one picked sets
  the state, none (WA, or none of those networks in the library yet) gives the first digit's state's (`state_of`). Blank goes to the state
  step. Kept on Active tariff (an optional option, no migration: absent = none); the first plan carries it in
  its own options for `async_step_import`. Diagnostics redact it.
- **Plan types** (UTE `plan_types`, UTE v0.6.0 / UTA v2.0.0b16; one list for the index, the plan browser's filter and
  the library's Plan type step), title case (maintainer 2026-12-23: Single Rate, Time of Use, Demand, Controlled Load,
  EV Plan; they were "Single rate", "Time of use", "Controlled load" before). Electricity only (gas and water have
  none); a plan can be several, listed in that order:
  - **Single Rate / Time of Use**: one import period, or more than one.
  - **Demand**: the plan has demand charges. **Controlled Load**: it has controlled loads.
  - **EV Plan** (maintainer 2026-12-23): **found by the plan's name, nothing else**, because Energy Made Easy has no
    field for it (checked 2026-12-23: the CDR plan detail's eligibility types, pricing models and controlled-load
    types name no electric vehicles; retailers say it only in the plan's name and description). `is_ev_plan(name)`:
    "EV" as its own capitals, not inside a longer capitalised word (`(?<![A-Z])EV|EV(?![A-Z])`: "The EV Plan" (OVO),
    "EVMax" (CovaU), "EASYEV" (GloBird), "EV Flex Charge" (ENGIE), "EV Add On" (Synergy), but not "LEVEL"), or
    "electric vehicle" in any case. Only the `plan` field is read: the whole file or its notes caught CovaU SolarMax
    (an "EV" elsewhere in its text). 108 index entries on 2026-12-23 (ENGIE 42, OVO 41, GloBird 14, CovaU 10,
    Synergy 1). A plan with a cheap overnight rate that isn't sold as an EV plan isn't one: a price-based "cheap
    overnight" type was offered and not chosen (maintainer 2026-12-23). A retailer naming EV plans another way
    (no "EV", no "electric vehicle") needs the pattern widened, with its tests (UTE `tests/test_plan_types.py`).
  - Filtering (`types_match`): a price shape ticked (both = either, none = either), Demand and Controlled Load
    **exactly as ticked** (unticked = only plans without them), **EV Plan only when ticked** (unticked = EV Plans list
    with the rest: a plan sold for EVs suits anyone else as well).
  - The names are values in the index that released versions read: renaming one breaks the Plan type step of
    versions with the old names until they update (b15 after the title-case change), so release the rename with the
    engine pin. The plan browser takes a link's `type=` in any case (`planType`), so links made before still work.
- **Plan type step** (`library_plan_type`, maintainer 2026-12-18): after the retailer, tick boxes (`SelectSelectorMode.LIST`,
  "Select the type of electricity plan"): Single Rate, Time of Use, Demand (includes), Controlled Load (includes), EV
  Plan (as above);
  only the types the retailer's plans have, skipped when they're all one kind (and for gas and water). Rule
  (`engine.plan_types.types_match`; maintainer 2026-12-18, v2.0.0b3): one of the price shapes ticked (both = either,
  none = either), and Demand and Controlled Load **exactly as ticked** (Time of Use alone = Time of Use plans without
  demand or controlled load); nothing ticked = every plan. Stricter than the plan browser's filter (`typesMatch`, where
  unticked extras still list). Index entries carry `plan_types` (electricity, `build_index`, the same
  `engine.plan_types.plan_types` as `build_site`). Nothing left re-shows it (`library_no_plan_type`).

### Building plans
- Wizard output goes through `check_plan` like any other plan; the wizard never writes a plan the validator rejects.
- **Nothing is written to the config folder** (maintainer 2026-12-20, v2.0.0b13): a built plan is pinned in its entry
  like any other (source `build`, no path), and the plan files for other tools (`active/`) are gone. Settings live in
  config entries, runtime data in `Store`. The only file read there is a plan the user names (source `file`).
  `test_no_files_in_the_config_folder` checks it.
- `build_network` (distributor, customer type) comes before `build_details`, whose retailer list is the retailers
  selling there (`plan_source.async_fetch_retailers`: `plans/<CC>/retailers.json`; `wizard.retailers_on`), typing
  allowed; none listed (WA, NT, no table) is a text box.
- Step ids are per stream (`build_import_period`, `build_export_period`...) so each has its own strings; the
  methods delegate to shared helpers. Keep both streams' strings in step when wording changes.

### Sharing plans
- **Share this plan** only builds a link; Home Assistant never sends anything to GitHub and holds no token.
- **Confirm this plan** (options menu, library plans only: `share.build_confirm_link` needs `plan_source.library_file`)
  builds the same fully filled `plan_confirmation.yml` link as the plan browser: library file and plan ID only.
- Only the plan goes in the link. Never add meter totals, sensor or entity IDs, entry IDs or anything else
  install-specific. The form's field ids (`plan_submission.yml`) and the link's query keys must match; the issue
  validator's `TEMPLATES` lists the form's headings.
- **A form per fuel** (maintainer 2026-12-27): `plan_submission.yml` is electricity's ("Electricity plan: add or
  correct"; its file name kept, as released versions and links name it), `gas_plan.yml` gas's (the same field ids,
  `[Gas]` titles; `dnsp` labelled "Gas network or pricing zone", `rates` "Gas rates"), `water_rates.yml` water's
  ("Water prices: add or correct", with `kind` and `library-plan` for corrections and its **Price list** link the
  main ask), `plan_confirmation.yml` all three. `share.py` and the plan browser's `reportLink` / `withdrawnLink` pick
  the form by the plan's `fuel` (water's Report a problem: `waterReportLink`). Plan feedback reads a correction's file
  from Source (electricity, gas) or Library plan (water), and its labels ("New or correction?", "Source", "Plan ID and
  effective date", the kind options) must stay on the forms. `tests/test_issue_forms.py` checks every form parses,
  the validator's `TEMPLATES` (three copies, kept identical) has each form's headings, and those labels.
  Descriptions with ": " in them must be quoted or folded (`>-`): GitHub refuses the form otherwise (water's did,
  2026-12-27).
  **Networks are drop-downs** (maintainer 2026-12-28): the electricity and gas forms' `dnsp` options are written by
  `scripts/build_issue_forms.py` below its marker line: every network in the postcode tables (Energy Made Easy's, now)
  and in the index manifests (the library's: Western Power, Horizon Power), alphabetically, then "Not listed". Each is
  the name exactly as plans carry it, so a link's `dnsp=` still selects it. The weekly Retailer coverage run writes
  them with the tables (and commits the forms); the Plans workflow's `--check` only warns, since an import can add a
  network to the index between those runs. Never edit the generated lines by hand.
  **Discussions** (maintainer 2026-12-28): sections Electricity / Gas / Water with a Q&A and an open category each,
  plus Announcements, General, Ideas, Plan library and plan browser, Show and tell. Forms in
  `.github/DISCUSSION_TEMPLATE/` are named after the category's **slug** (GitHub's, from the name when created:
  `electricity-q-a`, `gas-q-a`, `water-q-a`, `ideas`, `show-and-tell`; an emoji in a category's name puts a dash
  first, so emoji go in its emoji setting); a renamed category whose slug changes needs its form renamed too. The three Q&A forms' network drop-downs come from the same
  script (water's from `plans/AU/Water/utilities.json`), written with the issue forms each week. Networks aren't
  categories: GitHub allows 25 categories and one level of sections.

### UI text
- Wording goes in `strings.json`; copy it to `translations/en.json` (the Pull Requests workflow checks they
  match). Description placeholders carry data only.
- Plan entries' entity names are translated (`entity.sensor.*` / `entity.update.plan`, `translation_key` with
  `translation_placeholders` for the period and charge names). Active tariff's entities and the select keep
  `_attr_name` ("Grid - Import Price" and "Grid - Export Price" keep "Grid -", the names picked in the Energy dashboard;
  the rest go without it, "Import Cost - Today", "Control Load 1 Price", the select "Plan"; "Control Load", not
  "Controlled Load", to save space; maintainer 2026-12-02). Home Assistant 2026.10+ shows every device entity after its device name
  ("Active Tariff Grid - Import Price"), and users can change that display: accepted (maintainer 2026-12-02).
  Tests check the registry's `original_name` (`own_name`), not `friendly_name`. Entity IDs are set explicitly, so
  HA's "entity ID format for new entities" setting doesn't change them.

## Plan library
- Path: `plans/<country>/<Fuel>/<region>/<Retailer>/<Retailer>-<PlanSlug>-<Region>-<DNSP>-<YYYYMMDD>.json`; regenerate the index
  with `scripts/build_index.py` in the same commit. **`<PlanSlug>` is the plan's name without the retailer, state or network** (the file name
  has them already; customer type kept: `CovaU-BasicsResidentialTOUCL1-NSW-EssentialEnergy-20260701.json`; a second plan
  with the same name adds its plan ID after a dash, `…TOUCL1-COV1118748SRE1-NSW-…`; maintainer 2026-12-02; `import_eme_plans.file_slug`, `engine.plan_names`). Existing files were moved by `scripts/rename_plans.py`
  (EME plans only, never `keep_plans.json`): each old path is in `plans/retired.json` as `renamed` + `replaced_by`, which
  the update entity follows **without offering an update** (a newer version still is) and `plan_feedback.py` follows
  for old Confirm links. **A file name is never handed to another plan** (maintainer 2026-12-10): a name in use or in
  `retired.json` is skipped (the plan ID form, else the file stays), since one path in `retired.json` must mean one
  plan. The 2026-12-02 run broke that (55 siblings took each other's names), so the update entity also treats a
  library file holding another plan family (`updates.same_family`) as moved and follows `retired.json`. The import
  workflow runs `rename_plans.py` after each import (a sibling label like "(CL1)" changes a plan's name in place),
  with the count in the PR; 105 files moved on 2026-12-10. **A folder per fuel** (maintainer 2026-12-10, before gas and water): electricity plans moved from
  `plans/AU/<state>/<Retailer>/` to `plans/AU/Electricity/<state>/<Retailer>/` (10,950 files; `checks.json`,
  `retired.json`, `keep_plans.json` and plans' `replaced_by` rewritten). There are no `retired.json` entries for the
  move: `engine.library_paths.current_path` maps an old path wherever one can still arrive (entries pinned before the
  move, Confirm links from older releases, `plan_feedback.py`, plan browser links). Releases up to v1.2.0 still read the
  index and add plans; plans they had added before the move get no update offers until they update. The country tables
  (`plans/AU/retailers.json`, `postcodes.json`) stayed put: released versions fetch them by path. **The index is split** (2026-12-01):
  `plans/index/<CC>-<REGION>-<customer>.json` per country, state and customer type (plans that don't say are in
  both) and `plans/index/manifest.json` (`parts`: file, plan count, `ongoing`, `last_end`, `dnsps`), so HA loads
  only the state it needs (`async_fetch_manifest` / `async_fetch_index_part`; the update entity reads the plan's
  own part). **Plan ID lookup** (2026-12-02): `plans/index/ids/<KEY>.json`, plan ID -> its index entries, one file
  per `engine.plan_ids.plan_id_key` (first three letters or digits: `COV`, `AGL`), written and `--check`ed with the
  index; HA's library step takes an optional plan ID (`_async_find_plan_id`, `wizard.find_plan_id`): one match goes
  straight to the plan, several (distributors, feed-in options) to `library_plan_id`, only newer versions of its
  family (`plan_family`: the bill is older than the plan's last change) to `library_plan_id_newer`, none is an
  error; a key with no file (404) is "not found". `plans/index.json` (everything in one file) was retired after v0.1.0b8 (maintainer 2026-12-02: the
  only tester); releases up to b7 can't open the library any more. `--check` compares the manifest and every part.
- Rates include GST, per kWh, in dollars. `needs_review: true` until checked against EME / the BPID.
- **Fair use notes** (maintainer 2026-12-23: "where ever a Fair Use Policy applies, UTA should include a note / link
  to it"): a retailer's fair use policy that limits free (or cheap) usage **without a price** isn't in Energy Made
  Easy's data (checked 2026-12-23: OVO's Free 4 record names only its plan page and general terms; of the free-period
  plans' records read, only Solar Sharer offers mention a cap, and that one is priced), so `plans/AU/fair_use.json`
  (hand-kept, `uta_fair_use`) lists them: retailer, a plan-name pattern, `free_period_only` (a $0 import period), the
  policy's link, what it says (one sentence, no full stop: `scripts/fair_use.py` finds its own note by that) and when
  it was checked. **Only the retailer's own published policy counts**, never guides or comparison sites. A cap with a
  price (Solar Sharer's 24 kWh reasonable use charge, GloBird's and CovaU's 50 kWh) is a tier in the plan, not a
  fair use note; a 24 kWh figure that only ends the plan (OVO: "routinely in excess of 24kWh per day"; usage above it
  is still $0) must never become a tier. `fair_use.apply` puts one note, "Fair use (<retailer>'s policy, <url>): ...",
  in a plan's notes (replacing an older one, removing one that no longer applies); the importer applies it to every
  plan it converts, `python scripts/fair_use.py --write` brings the library's files up to date (notes only, so
  reviewed plans too) and `--check` runs in the Plans workflow. The plan browser makes `https://` links in notes
  clickable (`linked`, text nodes only). First entries: OVO (Free 4 / Free 3 / EV Plan, 41 plans), Powershop (EV Day:
  none in the library yet).
- Never commit anything from energy-manager-tariffs (no licence). Its one-off importer (it seeded the library) was
  removed 2026-12-23 (maintainer: UTA sources from Energy Made Easy; Energy Manager v2 reads UTA's library, not the
  other way round), with the tests that cloned that repo on every run.
- Files directly in `plans/` (`checks.json`, `retired.json`: any country, keyed by plan path), a country's own data
  in its folder (`plans/AU/retailers.json`, `plans/AU/postcodes.json`: from Energy Made Easy) and `plans/index/` are generated
  data; plans are only read from `plans/<CC>/<Fuel>/<region>/<Retailer>/` (`_common.plan_files`: an upper-case country
  folder, one fuel at a time, `Electricity` by default). **A folder per retailer** (maintainer 2026-12-02): GitHub's web view lists at most 1,000 files a folder,
  and NSW passed that; the folder is the file name's retailer slug (`plan_relpath`, `filename_problems` checks it).
- `plans/AU/retailers.json` is written by the weekly Retailer coverage workflow (`scripts/fetch_eme_retailers.py`) from
  the AER's Energy Product Reference Data: CDR Get Generic Plans, `x-v: 1`, no auth, page-size up to 1000,
  `fuelType=ALL&effective=ALL` (dual-fuel plans sell electricity too; gas-only plans are dropped), one call per
  **path**. Brands are trimmed (the data has `amber ` with a space), plans deduped by `planId`, and a retailer
  under several paths is merged into one entry (`cdr_paths`, `cdr_brands`). Several brands share a path (`energy-locals`: Energy Locals, ARCLINE, Cooperative, RAA;
  `ovo-energy`: OVO, MYOB, OVO for CTM; `radian`: Radian, iO; `future-x`: Future X, Sunswitch), so plans are split
  by each plan's `brand`. Brands come from the ACCC CDR Register, with `scripts/eme_brands.json` (the AER's
  January 2026 list) as fallback. Store derived facts only (retailer, DNSP, state, counts), never plan text or
  prices. Unknown distributor names show as `unmapped_distributors`: add them to `DISTRIBUTORS` (in
  `engine/importers/cdr.py`, shared with the converter). The Register's brand summary has no `productBaseUri`, so
  paths come from `scripts/eme_brands.json`; Register brands missing from it show as `register_brands_not_in_list`.
  Empty paths are real (checked 2026-11-20: 38 of 39 report `totalRecords: 0` on EME itself, e.g. Localvolts,
  whose prices follow the market and publish no fixed plans; `perpetual` has gas only).
- **Postcodes**: `plans/AU/postcodes.json` (postcode → distributor → current plan count) is
  written by the weekly Retailer coverage workflow (`fetch_eme_retailers.postcode_index`: postcodes from
  single-distributor plans; a multi-distributor plan only adds postcodes no single one lists; kept as is when a
  brand couldn't be read). `custom_components/.../data/postcodes.json` (a representative point, box and ~200 m
  outline per postcode, v2: boxes alone put Queanbeyan in Fyshwick ACT)
  is built by hand by the **Postcode Points (ABS)** workflow (`scripts/build_postcode_points.py`, pyshp + shapely
  in the workflow only) from ABS ASGS Postal Areas, **CC BY 4.0: keep the attribution** (README, the file's
  `licence`). Never Australia Post's files (non-commercial reference only), G-NAF or community CSVs of unclear origin.
- **Water plans** (maintainer 2026-12-11; format **version 3**: `fuel: water`, `unit: kL`, steps `up_to_kl`, usage only,
  GST-free). `supply_charge` = the water access charge as published (`per_day` / `per_quarter` / `per_year`; `days` for
  a quarter of a set length, Sydney Water's 92; `billed_on` `water_bill` (the default:
  charges are taken as on the water notice unless the utility says otherwise) / `rates_notice`). **Charges a council
  puts on its rates notice are left out** (maintainer 2026-12-11: the library covers the water bill only; Yass Valley's
  and QPRC's access charges, so their plans are usage plus what the water notice carries); `charges` (other fixed charges:
  `kind` sewerage / drainage / other, `optional` for some homes only (a stormwater area), `property_value` = the rate
  is the minimum and the user enters theirs (SA Water sewerage, the Parks charge)); for homes on sewer either
  `sewered_import` (a usage price in place of `import`: Melbourne's combined water and sewer steps) or `sewerage_usage`
  (on the water used x `discharge_factor`, steps allowed: Unitywater's 90% capped at 0.74 kL a day); `meter_sizes`
  (`sizes`: per mm the access charge, per-charge prices and its own steps, as the price list prints them; the default
  size's = `supply_charge.rate`). `tier_reset` `day` (averaged over the bill), **`quarter`** or **`year`** (water only).
  `engine/water.py` (pure): `fixed_charges` (per day, by meter size and sewer, user figures, skips), `usage_cost` (water
  and sewerage split), `meter_sizes`; `load_plan` makes the access charge daily. **One plan per utility area** (on and
  off sewer in the one plan). No feed: **hand-kept** in `plans/AU/Water/utilities.json` (each utility's supply areas,
  price list and plans' charges; never another site's data), written by `scripts/build_water_plans.py` (`--check` in
  Plans), updated each August (CLAUDE-TODO, Yearly). **Water Price Lists** (workflow, `scripts/check_water_prices.py`;
  maintainer 2026-12-11): monthly (the 7th, Sydney) fingerprints each utility's `source.url` and each NSW council's
  `fees_page` (a document's bytes; a page's set of linked documents, since pages change every visit) into
  `plans/AU/Water/price_checks.json` (committed to main) and opens or adds to one issue for changes, links naming next
  year ("2027-28") and sites that stopped answering; a site seen first is only recorded; fetched addresses go in the
  issue as plain text only. Early July (`--yearly`): an issue listing utilities still on last year's prices, plus the
  Water Postcodes rerun. It never reads or changes prices. `retailer` is the utility, `dnsp` the supply area (unique names:
  "GWW Central"). Water index `plans/index/water/`. **Water postcodes** (by-hand workflow **Water Postcodes (ABS)**, committing straight to main and rebuilding the plan
  browser, maintainer 2026-12-24: a bot-opened PR waits for approval; it stops if `plans/AU/Water/` changed during the run;
  `scripts/build_water_postcodes.py`): the ABS Mesh Block allocation files (MB -> postal area 2021, LGA 2025, category,
  GCCSA; **CC BY 4.0: keep the attribution**) joined with the areas: `postcodes.json` (an area holding at least
  `SHARE_MIN` = 10% of a postcode's residential Mesh Blocks) and `councils.json` (postcode -> council areas and shares,
  for requests). **NSW water providers** (`plans/AU/Water/providers.json`, hand-kept, 2026-12-11): every NSW council (Local
  Government NSW's list), its ABS council area, website, fees-and-charges page and usual water supplier (Sydney Water,
  Hunter Water, a county council, Essential Water, else the council), so a postcode with no plan still names its
  provider (plan browser, water requests). Plan browser: the Water choice (Utility, Supply area; no plan IDs, types or EME check), usage cards
  (on and off sewer), Fixed charges (with the notice each is on), By meter size, a water Coverage page, and **Tell us
  your water provider** for a postcode with none. **Water requests** (form `water_rates.yml`, `[Water] <postcode>`;
  workflow `water-requests.yaml`, `scripts/water_request.py`): issue text read only in github-script, checked values
  to a file; replies with the council and supply area; Home Assistant's figures (a JSON block, read from the user's
  bill on their own Home Assistant: never the bill) confirm the library's plan (`plan_feedback.py confirm`), flag it
  (`problem`, with the differences) or, for an area the library lacks, open a PR drafting a `utilities.json` entry
  (**never merged on its own**). The form asks for figures, not bills: attachments are public at once and can't be
  redacted afterwards, so the workflow asks for any to be removed. HA: the Water Tariff (v1.5.0, above).
- **Gas heating values** (maintainer 2026-12-11; workflow **Gas Heating Values (AEMO)**, weekly Sundays 23:37 UTC,
  commits to main like Retailer coverage; `scripts/fetch_heating_values.py`, `--from FILE` for a saved report):
  AEMO's INT139a Daily Zonal Heating Value (NEMWeb `Reports/Current/VicGas/`, the file found in the folder listing:
  `int139a_v4_daily_zonal_heating_1.csv` on 2026-12-11; ~9:30 AEST, a day in arrears, the last 90 gas days;
  `heating_value` is GJ/1000 m³ = MJ/m³) → `plans/AU/Gas/heating_values.json` (`states.VIC.zones`: zone number ->
  name without "VIC ", `household`, values by date), merged with the file's own days, 120 kept. 146 zones, named by
  place; plant zones (compressor stations, GPG, heater fuel gas, On Site, Qenos, Iluka, city gate: `NOT_HOUSEHOLD`) are
  kept but `household: false`, so HA doesn't offer them. INT188 maps transmission meters only (no households). A
  changed layout or a value outside 30-45 MJ/m³ fails the run and writes nothing. **AEMO's copyright permissions**
  allow any use with attribution to AEMO as the author: keep the file's `source` and the README credit. Other states
  have no published daily values: the last bill's figures stand in there.
- **Gas coverage and postcodes** (2026-12-10): the same weekly run (one listing per path, `fuelType=ALL`; gas and
  dual-fuel plans, `fuel_of`) writes `plans/AU/Gas/retailers.json` and `plans/AU/Gas/postcodes.json`, gas networks by
  `GAS_DISTRIBUTORS`' exact names (`mapper_for`: electricity never reads a name the gas map knows, so a dual-fuel
  plan's "Jemena Coastal Network" isn't Jemena's Victorian electricity network). Gas listings are looser: a network
  with under a tenth of a postcode's top network's plans is dropped there (`GAS_STRAY_SHARE`; two Alinta Jemena
  Country plans list Sydney's postcodes). Boundary postcodes keep both (2580: Jemena Country, Jemena - Capital Region).
  The gas importer reads it for `excluded_postcodes`. **Gas "networks" are EME's pricing zones**, keyed by the
  zone's own name (maintainer 2026-12-11): one owner can have several (Jemena: Coastal, Country, Capital Region;
  AGN: 6 in NSW, 3 in QLD, 5 in SA; Evoenergy: ACT, Queanbeyan, Shoalhaven). Jemena - Capital Region is a retail
  pricing zone inside Jemena's Country Network (the same pipes) for the towns around the ACT; EME lists Goulburn
  2580, Yass 2582, Boorowa 2586 and Young 2594 under both it and Country (retailers without a Capital Region price use
  Country's), so both stay in the table. **The plan browser shows a retailer in only one zone there** (`zoneFilter`, gas only;
  maintainer 2026-12-11: Goulburn is Capital Region): a retailer with plans in both is shown in the smaller one (by
  postcodes covered: CovaU, EnergyAustralia, ENGIE, Origin list Goulburn on multi-zone plans that can't say whose it
  is); one with plans in one zone only keeps them (Red Energy lists Goulburn on its Country plans alone, single-zone).
  Gas plans imported before the gas postcode table had no `excluded_postcodes` (AGL, Alinta, Sumo Country plans show at
  2580 until the next gas import sets them). Electricity boundaries are real (2620), so not there. **The data decides, not lists
  from elsewhere**: EME lists Marulan 2579 under Country only, and in Victoria has one name per distributor
  (Australian Gas Networks, AusNet Services (gas), Multinet), not the regional and "Adjoining" zones some sources
  give; checked 2026-12-11 against all 27 names in the gas data. Canberra, Queanbeyan and Bungendore are Evoenergy,
  Nowra (2540, 2541) Evoenergy Shoalhaven.
- **Plan browser** (`site/`, GitHub Pages, `https://roving-ronin.github.io/Utility-Tariff-Assistant/`): plain
  HTML/CSS/JS, no framework or build tools. `scripts/build_site.py` copies it with the library plans,
  `data/library/<CC>-<REGION>.json` (index fields + `validate_plans.check_files` errors and warnings, so the page
  never re-validates; one per state, listed with counts and distributors in `data/library.json`, v2: the page loads
  only the states shown, `ensureParts`; the list asks for a state or postcode first, "All states" loads them all,
  the plan page loads its own state, Coverage loads every state), `data/coverage.json` (a slim `plans/AU/retailers.json`) and `data/postcodes.json` (`plans/AU/postcodes.json`
  for the list's **Postcode** box, `postcode=` in the URL: its distributors filter, across states (2620: Essential
  Energy NSW, Evoenergy ACT); none known (WA) filters by the first digit's state, `postcodeState`, mirroring
  `engine/postcodes.state_of`); a State chosen with a postcode narrows it (2620 + ACT: Evoenergy) and keeps the
  postcode, while a new postcode clears the state (maintainer 2026-12-11). Plan files are contributor text: the page
  builds the DOM with text nodes only (`h()`), never `innerHTML`, and links only `http(s)` source URLs. Its
  timeline mirrors `Window.segments`/`covers` and `Resolver._period` (first non-default match wins): change them
  together. Its **Report a problem** link uses the same form field ids as `share.py`. The list leaves out a Retailer, State, Distributor or Customer column whose value is the same on every row
  shown (`SAME_HIDDEN`; maintainer 2027-01-01: the filters already say it). **Rate columns** (maintainer 2027-01-01, as
  Energy Manager's list): once the rows are one state and one network or one retailer (gas: one state), the list adds
  Peak / Shoulder / Off-peak / Free / Other / Feed-in paid / Best feed-in / Supply /day (gas: Step 1, Supply /day), in
  cents, sortable, a column no row has left out; Checked goes and Ends moves under Effective so the row fits 1,664px.
  Effective (and Ends) come after Plan ID and the rates, beside Status (maintainer 2027-01-01).
  `scripts/rate_summary.py` works them out at build time into each entry's `rates` (by period name: off-peak /
  overnight, shoulder, peak, else Other, never guessed; a single rate under Peak, `single`; Free = import periods at
  $0; seasons as [lowest, highest]; first steps); the page does no pricing. The list's **Confirmed plans only** box shows plans with `needs_review: false`; its **Plan type** filter (between Retailer and Search; a drop-down of tick boxes, `type=Time of Use,Demand` in the URL) uses `plan_types` that `build_site.plan_types` derives into `data/library.json` (the same `plan_types`: see "Plan types"; a plan can be several). Ticked types must all be there, except Single Rate + Time of Use, which means either (unticked EV Plan, Demand and Controlled Load still list there). It's a `div`, not a `label` (a click on the summary would tick the first box). Import and Export (selling) share a row, controlled loads the next
  (two per row). Rates show in dollars under "Rate ($/kWh)"; the period id is a hover title only; seasons show as month ranges ("Nov – Mar") from
  `seasons`. The library's same-plan check (`validate_plans`) treats different plan IDs as different plans
  (EME gives a retailer's variants one name). Only the library goes on
  the site: never raw CDR data or unchecked conversions.
  **Fuels** (maintainer 2026-12-10): an **Electricity | Gas | Water** choice above the list and Coverage (`fuelPicker`,
  `fuel=gas` in the URL, none = electricity; Water from 2026-12-11). Each manifest part
  has its `fuel`; gas parts are `data/library/gas/<CC>-<REGION>.json` (electricity kept its paths), gas tables
  `data/gas/coverage.json` and `data/gas/postcodes.json`, loaded the first time a fuel is shown (`fuelTables`). Each
  fuel is checked on its own. The plan page takes the fuel from the path (`plans/AU/Gas/...`). Gas: no
  Plan type filter (`plan_types` is empty for gas), "Gas network" for Distributor, and a **Usage** card, no
  timeline: a row per block (Period / Usage / Rate ($/MJ) / When; maintainer 2026-12-10), a single rate called
  **General usage** (EME has no one name: Summer, Peak, Single Rate Tariff Period, Usage...) with its season's months
  under When, and how per-day blocks apply over a bill on basic meters. Rows are **Step 1, Step 2...** (as retailers'
  price lists say; maintainer 2026-12-11), seasonal plans with their months on every row; a step chart was tried and
  removed (maintainer 2026-12-11).
  **Fuel colours and icons** (maintainer 2026-12-11): amber / bolt for electricity, red / flame for gas, blue / drop
  for water (gas red and water blue from 2026-12-11) (our own drawings in `FUELS`); `showFuel` sets `body[data-fuel]`, which colours the header's line,
  and the selected fuel. **No retailer logos** (their trademarks; not linked from their sites either), and
  initials badges were tried and turned down (maintainer 2026-12-11).
- **Import plans** (workflows `Import Electricity Plans - NSW`/`QLD`/`VIC`/`SA`/`ACT`/`TAS`, **weekly**: one state a night,
  Tue-Sun, Residential at 15:13 UTC and Business at 19:13 UTC (the customer type comes from `github.event.schedule`),
  auto-merged. **What a scheduled run imports is in `scripts/import_schedule.json`** (pricing and per-retailer limit
  per customer type, `null` = not on schedule; read by `scripts/import_settings.py`, `scheduled: true`): the staged
  rollout to the full import (maintainer 2026-12-02): stage 1 Residential 10 per retailer, all pricing; stage 2
  Residential all + Business 5; stage 3 both all. Move a stage with a PR editing that file) and by hand, each a small caller with its
  state's distributors pre-filled and a Residential/Business choice, run titled "Import Electricity Plans - NSW Residential";
  the work is in the shared `import-plans.yaml` (`workflow_call`, one import at a time); `scripts/import_eme_plans.py`): converts Energy Made Easy plans for chosen
  DNSPs, customer type and pricing, validates them, opens a PR with the summary and, by default (`auto_merge`, maintainer 2026-11-22), runs the PR's checks itself (plan validation, index, plan browser build, pytest) and merges it, then starts the Pages workflow by name (`scripts/open_pull_request.sh`, shared with Horizon Power and Prune Plans: REST calls with retries, the PR looked up again before each so it's opened and merged once; the branch is `import/eme-<run>-<attempt>` so a re-run gets its own; 2026-12-15, after VIC Business's 2026-12-11 import was lost to one 504 from `gh pr create`): checks on a bot-opened PR wait for "Approve and run workflows", so GitHub's auto-merge can't be used. **EME lists only current plans
  and keeps no history** (checked 2026-11-21: 17,657 plans, none ended or future, one version per family), so
  changes are found by comparing each run with the library, in three phases (convert everything listed for those
  DNSPs, library plans included; reconcile; write). Family = plan ID without its version (`COV1117612MRE3` →
  `COV1117612MRE`, `family()`; Victorian `@VEC` IDs have no version). Same ID + same pricing: nothing. Same ID,
  new content: updated in place, or a new file when its effective date is later. New version of a family: new
  file. A library plan no longer listed: ended (`effective_to` = run date, note `NOT_LISTED`), never deleted; none are
  ended if any list couldn't be read. **A plan we ended that comes back is reopened in its own file**
  (`reopenable`: `NOT_LISTED` or `UNCONVERTIBLE` in its notes; kept in `library_plans` after its end; maintainer
  2026-12-10: Red Energy's NSW plans left for 4 days and came back as 57 duplicate files, merged into the originals
  with the copies in `retired.json` as renamed). A new version doesn't extend such a plan's end date. **A plan
  still listed after its own end date isn't written again** (`ended_twin`: an ended library file with the same plan
  ID, DNSP, feed-in option, start date and prices is the plan, reported as already in the library; 2026-12-23:
  plans ending 2026-12-15 stayed listed for days and came back as 194 copies under their plan-ID names, merged into
  the short-name originals with the copies in `retired.json` as renamed, as on 2026-12-10). A new ID with the same retailer, name, DNSP and customer type as one that went: its
  replacement. New files end the old one the day before and **keep its period ids and names** (`keep_ids`: same
  name, else same times; tier `use_period` follows; a rate past a cap that is still the old overflow period's rate
  becomes that `use_period` again; the old period order when it changes no period at any time), so meters carry on
  and the library's names stay (maintainer 2026-12-02: EME calls CovaU SolarMax's shoulder "Off-Peak"). The same
  prices with a later date, or only a new name, update the file in place (its start date and confirmations kept),
  never a new file. **Reviewed plans** (`needs_review: false`) **and
  plans not made by the importer** (source not `EME`: the Synergy and Horizon Power plans, anything submitted by hand) are never changed: their
  differences are listed in the PR. `--per-retailer` counts library plans too (a re-run with the same limit adds nothing). Library plans are re-checked whatever `--pricing` asks for (a tou run updates the library's single-rate plans too). **Wanted plans** (`scripts/wanted_plans.json`,
  the maintainer's list of plans people use, taken from the energy-manager-tariffs file names: names only, no
  content) always come in for the DNSPs asked for, past the limit and whatever the pricing, up to 3 newest per entry
  (`WANTED_PER_ENTRY`; "Smart Saver" has many offers). Matched by words: the retailer starts the CDR brand, every word
  of the plan name is in the EME name. Ones not found are listed in the PR. **Wholesale-linked plans are skipped** (`WHOLESALE`: "estimate",
  "wholesale", "spot price", "variable prices" in the name or description; EME shows only the retailer's estimate,
  e.g. GloBird WHOLESAVE, Flow Power Variable Prices, Ezi Market): as fixed rates they'd price meters wrongly.
  **Wholesale retailers** (`WHOLESALE_RETAILERS`: Amber, Flow Power, Localvolts; maintainer 2026-11-21) keep only
  their standing offers (plan ID with `S`, e.g. `AMB1127895SRE1`: DMO and Solar Sharer, fixed prices); their market
  offers show a guide price (Flow Power's TOU "estimates" have one price in every period). EziPower and GloBird
  also sell fixed plans, so only their named wholesale plans go. HA's library steps and the plan
  browser offer only plans that haven't ended (`wizard.current`). The repo needs "Allow GitHub Actions to create
  and approve pull requests"; checks on a PR the bot opens need **Approve and run workflows** (GitHub, since
  2026-06; not settable for the bot). Retailer names come from the CDR `brandName`.
- **Synergy plans (WA)** (by-hand workflow **Import Electricity Plans - WA - Synergy**, `scripts/fetch_synergy_plans.py`): WA isn't on EME. **synergy.net.au
  answers GitHub's runners with HTTP 403 whatever the headers** (a one-off Fetch check workflow, 2026-11-21, since removed: `scripts/check_fetch.py` in git
  history), so it isn't scheduled:
  run it from home, or `--from <folder>` with the plan pages saved as `.mhtml` (their URL is inside) and the DEBS
  PDF (name contains "debs"); a missing saved page stops the run. Horizon's weekly run is the alarm: A2/K2 =
  A1/K1, and a mismatch with the library's current Synergy plans opens one issue ("WA tariffs changed: update
  the Synergy plans", only if none is open). Reads **only the
  "Item / Price inc. GST" tables** on Synergy's four plan pages (descriptions are ignored: K1's text disagrees with
  its table) and the stated times ("Peak (3pm to 9pm)"), against fixed per-plan label → period maps (`PLANS`).
  Feed-in: DEBS schedule PDF, the **Residential customers** table only, GST-free (2026-07-01: 10c 3pm-9pm, 2c
  otherwise); K1 isn't eligible (feed-in 0). Any missing/new label, changed time or unparsable number fails the run
  and writes nothing (every plan is read before any is written). A new effective date adds a file and sets the old
  one's `effective_to`; period ids never change. A1 is cross-checked against the WA Government page (warning only).
  Western Power, `Australia/Perth`.
- **Horizon Power plans (WA)** (weekly workflow **Import Electricity Plans - WA - Horizon Power**, checks and merges its own PR like the
  imports and shares their `import-plans` concurrency group, `scripts/fetch_horizon_plans.py`, reuses the Synergy reader and
  `place_plan`): one pricing page. A2/K2 (= Synergy A1/K1 prices), DEBS and Buyback Bonus **per town** (37): per
  town an `A2 Residential (<town>)` (DEBS, peak 3pm-9pm) and `A2 Residential Buyback Bonus (<town>)` plan, plus
  `K2 Combined Use` (no feed-in, as K1). Buyback Bonus always has the four seasonal ids (`peak_nov_mar`,
  `peak_apr_oct`, `off_peak_nov_mar`, `off_peak_apr_oct`) even when a town's seasons match, so ids never change.
  Labels contain spans and info icons: lines split without `span`, non-ASCII dropped. REBS ignored (closed).
- **Plan feedback** (`plan-feedback.yaml`, `scripts/plan_feedback.py`): the plan browser's **Confirm this plan**
  opens a fully pre-filled issue (`plan_confirmation.yml`, title `[Confirm] …`); on opening, the workflow adds the
  author to the plan's `confirmations` (`date`, `by`, `issue`; once per account); at **2 people**
  (`CONFIRMATIONS_NEEDED`, maintainer 2026-11-21) it sets `needs_review: false` (badge **Confirmed** / **Confirmed by N**;
  before that "1 of 2 confirmations"), commits to main, runs the Pages workflow by name (a workflow-token push
  starts no workflows) and closes the issue. A **Report a problem** correction naming a library file sets
  `needs_review: true` again, adds it to `problems` and notes it; confirmations are kept, but only those after the latest
  problem count (`current_confirmations`). Issue text is read only in github-script;
  only a path matching `plans/<CC>/<Fuel>/<REGION>/<Retailer>/<name>.json` (`engine.library_paths.PLAN_PATH`; an older
  link without `<Fuel>` is mapped) that exists, the login and the issue number go further.
  Confirmed plans count as reviewed, so the importer never changes them. **No longer available on Energy Made
  Easy** (maintainer 2026-12-04; the form's fourth option, the plan page's **No longer on EME** button): the plan IDs
  (or the library file in Source) go to `plan_feedback.py withdrawn`, which reads the retailer's current list on the
  CDR feed and ends (`effective_to` today, a note naming the issue; never deletes) each plan none of whose ID
  families is listed, whatever its review status, as the weekly import would; the index is rebuilt in the same
  commit. The issue is **closed either way** (still listed: "not planned", no flag for the maintainer); it stays
  open only when the feed couldn't be read. Plans not from EME (Synergy, Horizon, hand-made) can't be checked.
- **Sibling plans** (2026-12-02, `consolidate` in the importer): retailers publish one plan ID per network tariff
  and/or controlled-load combination, often under one name; the CDR feed doesn't say which network tariff (CovaU
  COV1118750SRE1 / COV1118747SRE1: identical records). Siblings (same retailer, name, DNSP, customer type, feed-in
  option and dates, `SIBLING_KEYS`) with identical pricing (`PRICING_KEYS`) become **one plan**: `plan_id` the
  lowest ID, `plan_ids` all of them (`plan_id` first; `validate_plan` checks it; `engine.plan_ids.plan_ids_of`
  everywhere: importer matching, the index and plan ID lookup, update candidates, the weekly check, the same-plan
  check, the plan browser). A library file it now covers is **retired** (`prune_plans.record_retired`: deleted,
  `plans/retired.json` with the merged file as `replaced_by`, so pinned entries are offered it). Siblings left are
  named by what differs: controlled loads ("(CL1 + CL2)", "(CL2)"; the one without keeps its plain name, maintainer
  2026-12-02) and "demand". A change of
  `plan_ids` counts as an update. Labels by network tariff ("interval meter") would need EME's site API: not done.
- **Plans whose data stops converting** (2026-12-02): a library plan still listed on EME whose detail no longer
  converts (a $0 demand charge; something new the converter can't read) is **ended** that day with
  `UNCONVERTIBLE` and the reason in its notes (`report.unconvertible`), so an incomplete copy isn't offered; such
  plans stay in the importer's library (`library_plans`), and when the data converts again the file is updated in
  place and offered again. Reviewed and hand-made plans are only listed. `compare_plans` compares demand charges
  too (rate, unit, `over`, windows), so the weekly check shows a library copy missing one as Differs from EME.
- **Pruning** (workflow **Prune Plans**, monthly on the 2nd, `import-plans` concurrency group, opens and merges its
  own PR like the imports; `scripts/prune_plans.py`, maintainer 2026-12-02): plans that ended more than 13 months
  ago (`RETENTION_MONTHS`) are deleted **whatever their review status**; files on `scripts/keep_plans.json` stay
  (the tests' reference plans: a test checks every real library file the tests read is on it). Each deleted file
  goes in `plans/retired.json` (`ended`, `replaced_by` followed to a plan still there), and its `checks.json` entry
  goes. HA entries keep their own copy; the update entity reads `retired.json` when its library file is gone
  (`async_fetch_retired`), so a replacement is still offered.
- **Weekly check against Energy Made Easy** (workflow **Check Plans - Energy Made Easy**, Mondays 15:13 UTC, in the
  `import-plans` concurrency group; `scripts/check_eme_plans.py`): **one job per state** (`--region X --results
  file`, two at a time; ~1 s a plan, so the whole library in one job would pass the 6-hour limit), then one job
  merges them (`--merge`) and commits. A state with no library plans looks nothing up. Every current library
  plan with a plan ID outside WA is looked up (each path's list once, each plan ID's detail once), converted as the
  importer does and priced against the library copy (`check_cdr_conversion.compare_plans`). Results go in
  `plans/checks.json`, facts only (`status` matches / differs / not_listed / not_converted, `checked`,
  `differences`), committed to main, then the Pages workflow is started by name. "Not listed" only when every list
  was read; a plan whose detail couldn't be read keeps its last result. It changes no plan: the imports update
  importer-made plans, and reviewed or hand-made plans that differ are the maintainer's. The plan browser shows
  **Matches EME** / **Differs from EME** / **Not on EME** badges (`build_site` adds `eme_check` to each entry), a
  **Differs from EME** filter (`differs=1`) and a notice on the plan page. Matching EME isn't confirmed.
- **CDR conversion check** (manual workflow, `scripts/check_cdr_conversion.py`): real plan details are an uploaded
  artifact only, never committed. Tests use hand-written or trimmed samples.

## Releases and changelog
- **A PR titled `vX.Y.Z: …` releases `vX.Y.Z` when it's merged** (Auto Release), with its CHANGELOG section as the
  notes. Never put a version at the start of a PR that isn't a release. `[skip release]` in a PR's title, or on a line of its own in the
  description, stops it releasing. **Don't write the marker in a release PR's description** at all, not even to
  explain it (say "the skip marker" instead): v0.1.0b2's merge was skipped that way (2026-11-20) before the
  own-line rule. To release after a skip: Actions → Auto Release → Run workflow with the version.
- Release writes the version into `manifest.json`, attaches `utility_tariff_assistant.zip` and commits the version
  back. Don't edit the manifest version by hand (set by hand once, to 2.0.0b1, at the rename: pre-releases don't
  write it back). The downloads badge (`download-badge.yaml`) counts stable releases from v2.0.0 on only (maintainer
  2026-12-15: real installs, not test downloads).
- `CHANGELOG.md`: every release opens with a `### TL;DR`, rewritten as a whole when entries are added. Head a
  release's section `## vX.Y.Z (YYYY-MM-DD)` with the date it's prepared.

## Workflow security
- Never put `${{ ... }}` expressions inside `run:` scripts: pass them through `env:` and use `"$VAR"`.
  Issue titles, bodies and comments are attacker-controlled; read them only in `github-script` or via `env:`.
- `permissions: {}` (or `contents: read`) at workflow level; grant each job only what it needs.
- `actions/checkout` with `persist-credentials: false`, unless the job pushes with git.
- Actions are pinned by tag (`.github/zizmor.yml`), kept current by Dependabot.

## Repo conventions
- Issue templates use GitHub's default labels (`bug`, `enhancement`, `question`) plus `plan` for plan
  submissions; the issue validator's `TEMPLATES` must list every template's headings, or its issues get closed.
- Never commit or push without the maintainer's explicit approval.
