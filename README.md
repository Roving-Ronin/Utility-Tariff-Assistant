<p align="center"><img src="images/banner.png" alt="Utility Tariff Assistant: Electricity, Gas &amp; Water Tariffs for Australia by Roving-Ronin" width="100%"></p>

[![Marketplace][marketplace-badge]][marketplace-url]
[![release][release-badge]][release-url]
[![downloads][downloads-badge]][release-url]
[![stars][repo-stars-badge]][repo-url]
[![license][license-badge]][license-url]
[![installs][installs-badge]][installs-url]

[![maintained][maintained-badge]][commits-url]
[![activity][activity-badge]][commits-url]
[![Validate][validate-badge]][validate-url]
[![Tests][tests-badge]][tests-url]
[![Buy Me a Coffee][bmac-badge]][bmac-url]

___

A Home Assistant custom integration for Australian **electricity, gas and water** tariff plans (formerly Energy
Tariff Assistant). Pick the plans you're on (or considering) from the shared plan library, updated every week from
Energy Made Easy, where every retailer publishes its plans: your Home zone finds your postcode, and from it your
electricity distributor, gas network and water provider, so you're only offered the plans sold where you live. Or
build a plan from your bill, or paste one. Choose the one you're on and get **price sensors with forecasts** that the
Energy dashboard, EMHASS, HAEO, Nimbus and any other energy manager read directly:

- `sensor.uta_grid_import_price` and `sensor.uta_grid_export_price`: the electricity price now and for the next 3 days
  (1 to 7, your choice), for the plan you're on. **Switch plans and these keep their names and history**, so nothing
  that reads them needs changing.
- Gas and water price sensors the same way, with the daily supply and fixed charges, and the block or step your bill
  has reached.
- **Capped rates** ("first 50 kWh free", "first 10 kWh at 15c"), gas blocks and water steps tracked against your
  meters, so the price changes when the cap is used. Controlled loads have their own prices; demand charges are in
  the plans, for Utility Bill Assistant to apply to your usage.
- Each imported plan's own price sensors, and **library updates** under Settings → Updates.

It replaces the usual pile of `input_number` rates, time helpers, a template price sensor with a hand-written
forecast, and the automations that switch them at every period boundary. It provides the tariffs, nothing more:
what you've used, spent and saved, and which plan would be cheapest, is
[Utility Bill Assistant](https://github.com/Roving-Ronin/Utility-Bill-Assistant)'s, which reads these plans.

<p align="center">
  <a href="https://roving-ronin.github.io/Utility-Tariff-Assistant/"><img src="https://img.shields.io/badge/Browse%20the%20plans-Plan%20browser-0b7285?style=for-the-badge&logo=googlechrome&logoColor=white" alt="Browse the plans in the plan browser"></a>
</p>

> [!TIP]
> **Find your plan in the [plan browser][plan-browser] first.** Every electricity, gas and water plan in the library,
> searchable by postcode and retailer, with each plan's times on a 24-hour timeline, its rates, and whether it's been
> checked against Energy Made Easy or confirmed by people on it. Spot a wrong price? **Report a problem** on the
> plan's page; on the plan yourself? **Confirm this plan**.

## Installation

Utility Tariff Assistant isn't in the default list yet, so add it as a custom repository first.

### Marketplace (Home Assistant 2026.11 and newer)

[![Open this repository in the Marketplace][marketplace-button]][marketplace-url]

Or add it manually:

1. Go to **Settings → Marketplace**, open the ⋮ menu and choose **Custom repositories**
2. Add `https://github.com/Roving-Ronin/Utility-Tariff-Assistant` as an **Integration**
3. Search for **Utility Tariff Assistant** and click **Download**
4. Restart Home Assistant, then go to **Settings → Devices & services → Add integration → Utility Tariff Assistant**

### HACS (Home Assistant 2026.10 and older)

[![Open this repository in HACS][hacs-button]][hacs-url]

Or add it manually:

1. Open **HACS**, open the ⋮ menu and choose **Custom repositories**
2. Add `https://github.com/Roving-Ronin/Utility-Tariff-Assistant` as an **Integration**
3. Search for **Utility Tariff Assistant** and click **Download**
4. Restart Home Assistant, then go to **Settings → Devices & services → Add integration → Utility Tariff Assistant**

Needs Home Assistant 2026.11 or newer.

## Setup

1. **Add a plan:** Settings → Devices & services → Add integration → **Utility Tariff Assistant**, then choose
   where the plan comes from:
   - **Shared plan library:** find your plan in the **[plan browser][plan-browser]** first (the wizard links to it too). Then narrow it down
     step by step (fuel, customer type and country, your postcode, retailer) and pick the plan, newest first.
     **Gas** plans go to the Gas Tariff (see *Gas Tariff* below); at a postcode in two gas pricing zones (Goulburn
     2580: Jemena Capital Region and Country) each retailer's plans come from one zone, so there's no network to
     choose. **Water** plans go to the Water Tariff (see *Water Tariff* below): one plan per utility area, found by
     postcode, with no plan IDs. The
     postcode is pre-filled from your Home zone (check it: near a postcode's edge it can be the neighbour's) and
     picks your distributor (DNSP); at a postcode with two networks you choose between them, and a blank postcode
     lets you choose the state and distributor yourself. The postcode is kept on Active Tariff (change it in its
     options) and never leaves Home Assistant: the library's postcode list is downloaded whole. Plans that have
     ended aren't offered, nor plans the retailer doesn't sell at your postcode (as Energy Made Easy lists them). **Know your plan ID?** Type it on the first step (it's on your bill and Energy Made
     Easy, e.g. `COV1117612MRE3`) to go straight to the plan: if the same ID is on more than one distributor you
     choose yours, and if the library only has a newer version of it (your bill is older than the plan's last
     price change) you're offered that. Internet is needed only during setup; the plan is stored with
     the entry.
   - **Build a plan step by step:** enter it from your bill or the plan's fact sheet (BPID): state, distributor
     and customer type first (the retailers selling there are then listed, from Energy Made Easy; you can type
     another), then retailer, plan name, start date and daily supply charge; then import and feed-in, each one
     rate all the time or time of use, with caps if the plan has them ("first 50 kWh a day free, then
     Shoulder"). You check a summary before saving. The plan is kept in the entry, like any other, and can be shared with
     the library afterwards (**Configure → Share this plan**).
   - **Paste plan JSON** or a **plan file in my config folder** (see *Plan format* below).

   The plan is added as **"Retailer - Plan"** (e.g. *CovaU - SolarMax TOU*: customer type, state and network are
   left out, since you know them). Rename it in Home Assistant if you like.
2. **Active Tariff** is created with your first plan, with that plan in use: adding the first plan asks for your
   **grid import and export energy sensors** (and any control load's), changeable later in its options (**Configure**): (Wh, kWh, MWh or GWh; `total` or `total_increasing`, the same ones
   the Energy dashboard uses; they're suggested from your Energy dashboard, else from a known system:
   Sigenergy Local Modbus, sigenergy2mqtt or Energy Manager, listed in
   [`plans/meters.json`](plans/meters.json), where a PR can add yours) and when your **bill periods** start: monthly on a day (most retailers), every so
   many days (GloBird: every 28, from one bill's start date; quarterly bills: every 91 or 92), or on each meter
   read (CovaU, Red Energy; quarterly reads too). For meter reads, or a read a day or two off the usual date, run
   the **Start bill period** action (today, or the read date on your bill, up to 100 days back: the days since are
   counted again). If your bill prints a **Next Scheduled Meter Read Date**, enter it as the **Next scheduled meter read**: the
   next bill period starts the day after it by itself. Caps that reset each bill follow these periods. They're set once: every plan
   counts the same readings toward its own caps.
   When Active Tariff is set up it **backfills the bill period so far** from Home Assistant's long-term statistics
   of those sensors, so capped-rate counters (and the price a cap decides) don't start at zero. Run **Backfill from
   statistics** (`utility_tariff_assistant.backfill`) after changing the sensors or the bill dates: it counts the
   bill period again (up to 100 days), replacing what was counted for it. Statistics are hourly, so an hour that
   crosses a :30 boundary is shared half and half.
3. **Add more plans** the same way (a plan you're switching to, or comparing). They're added alongside; the plan
   in use only changes when you choose another.

## Using the price sensors

**Point everything at Active Tariff's sensors, never at a single plan's.** They follow the plan you're on: when you
change plan (a new retailer, a seasonal plan, a new contract), choose it in the **Plan** select and the Energy
dashboard, EMHASS, HAEO and everything else carry on with the new prices. There's no re-pointing sensors, and the
history carries on under the same names.

| | Electricity | Gas | Water |
| --- | --- | --- | --- |
| Buying (import) | `sensor.uta_grid_import_price` ($/kWh) | `sensor.uta_gas_import_price_m3` ($/m³), or `sensor.uta_gas_import_price_mj` ($/MJ) | `sensor.uta_water_import_price` ($/m³ = $/kL) |
| Selling (feed-in) | `sensor.uta_grid_export_price` ($/kWh) | | |
| Daily charges | `sensor.uta_grid_supply_charge_rate` ($/day) | `sensor.uta_gas_supply_charge_rate` ($/day) | `sensor.uta_water_fixed_charges_rate` ($/day) |
| Plan in use | `select.uta_grid_active_tariff_plan` | `select.uta_gas_active_tariff_plan` | `select.uta_water_active_tariff_plan` |

**Energy dashboard** (Settings → Dashboards → Energy), for each source choose **Use an entity with current price**:

- **Grid consumption:** `sensor.uta_grid_import_price`
- **Return to grid:** `sensor.uta_grid_export_price`
- **Gas consumption:** `sensor.uta_gas_import_price_m3` for a gas meter in m³, `sensor.uta_gas_import_price_mj` for
  one in MJ
- **Water consumption:** `sensor.uta_water_import_price`

**EMHASS, HAEO, Nimbus and other energy managers:** the electricity price sensors carry a price forecast for the
next 3 days (1 to 7: Active Tariff → Configure → **Price forecast**), laid out as Amber Express publishes it, so
tools built for Amber read it as is. See *Price sensor attributes* below for the layout and an EMHASS example.

**More than one plan?** Add every plan you want side by side (the one you're on, one you're thinking of moving to,
the plan you'd be on without solar and a battery): only the one chosen in the **Plan** select is in use. Each
imported plan also has its own price sensors (`sensor.<plan>_import_price`...), which keep pricing that plan
whether or not you're on it. Use those for comparing, not for the Energy dashboard or a battery optimiser, or
you'll keep pricing a plan after you've left it. Which of them would be cheapest on your own usage is
[Utility Bill Assistant](https://github.com/Roving-Ronin/Utility-Bill-Assistant)'s to work out.

## What you get

### Active Tariff: the plan you're on

| Entity | What it is |
| --- | --- |
| `select.uta_grid_active_tariff_plan` | The plan you're on, from your imported plans ("Plan") |
| `sensor.uta_grid_import_price` | Price now, `AUD/kWh`, with forecasts (below). **Energy dashboard:** Grid consumption → *Use an entity with current price*. **HAEO, Nimbus:** the import price sensor |
| `sensor.uta_grid_export_price` | Feed-in price now (positive: what you're paid), with forecasts |
| `sensor.uta_grid_supply_charge_rate` | The plan in use's daily supply charge ($/day), following it like the grid prices (attribute `active_plan`) |
| `sensor.uta_grid_controlled_load_1_price` | Only with a control load 1 energy sensor set: the plan in use's control-load price now, with forecasts (same for `_2`) |
| `sensor.uta_grid_controlled_load_1_supply_charge_rate` | The plan in use's daily fee for that control load ($/day; 0 when it has none) |

Each plan shows its own rates: `sensor.<plan>_supply_charge` (AUD/day) and, for its control loads,
`sensor.<plan>_controlled_load_1_price` / `_supply_charge`.

**Price sensor attributes** (laid out as [Amber Express](https://github.com/hass-energy/amber-express) publishes
them, so tools built for it work):

| Attribute | |
| --- | --- |
| `start_time`, `end_time` | When the current period started and when it next changes |
| `period`, `period_name`, `tier`, `charged_as` | e.g. `free`, `Free`, `0`; `charged_as` is the period whose rate applies once a cap is used |
| `active_plan`, `source_entity`, `retailer`, `plan`, `plan_id` | Which plan the price comes from |
| `interpolation_mode` | `previous`: each price holds until the next point (HAEO needs this) |
| `forecast` | `[{time, value}]`: now, then every :00 and :30 for the forecast length, plus any change in between. Read by Nimbus and HAEO |
| `forecasts` | `[{start_time, end_time, per_kwh}]` in fixed 30-minute slots for the forecast length: Amber Electric's layout. Read by HAEO, and by EMHASS templates written for Amber |

The forecasts aren't recorded in history. For EMHASS, for example:

```yaml
"load_cost_forecast": {{ (state_attr('sensor.uta_grid_import_price', 'forecasts') | map(attribute='per_kwh') | list)[:48] }}
"prod_price_forecast": {{ (state_attr('sensor.uta_grid_export_price', 'forecasts') | map(attribute='per_kwh') | list)[:48] }}
```

`[:48]` is the next 24 hours (48 half-hour slots); use `[:96]` or `[:144]` for 48 or 72.

**Forecast length:** Active Tariff → Configure → **Price forecast**, 1 to 7 days (default 3 days, 72 hours). It sets
how far ahead the grid price sensors and the plan in use's own price sensors go. Your other plans' price sensors
forecast a day ahead, enough to point an optimiser at one for a what-if run. A longer forecast makes the sensors'
attributes bigger (about 25-30 KB each at 7 days); they're never recorded, but they're sent to the frontend and to
anything listening for state changes, every half hour.

**Switching plans:** choose another in `select.uta_grid_active_tariff_plan`, in Active Tariff → Configure, or with the
**Set active plan** action (`utility_tariff_assistant.set_active_plan`, by plan entry or device), e.g. from an
automation on the day you change retailer. From that moment the grid sensors follow the new plan; their names,
history carry on. If you remove the plan in use, Active Tariff shows *No active plan* (and a
repair) until you choose one: it never picks another on its own.

**Switching later:** add the new plan ahead of time, then in Active Tariff → Configure choose **Switch to plan** and
**Switch at** (or use the **Schedule plan switch** action, `utility_tariff_assistant.schedule_plan_switch`, with a
plan and a time). The select shows the waiting switch (`scheduled_plan`, `scheduled_at`); if Home Assistant is off
at that moment it switches when it starts. **Cancel plan switch** cancels it, and removing the plan it's waiting
for cancels it with a repair.

### Plan comparison

Comparing plans on your own usage (this bill, the last, with and without solar and the battery) is
[Utility Bill Assistant](https://github.com/Roving-Ronin/Utility-Bill-Assistant)'s: **add each plan you want to
compare here** (it doesn't become active), and Utility Bill Assistant prices every one of them.

### Gas Tariff

Adding your first gas plan asks for your **gas meter** (optional: a running total in m³, or an energy sensor in MJ or kWh), a
heat value and correction factor (from your bill; typical figures are filled in) and when your gas bill periods
start (meter reads by default: most gas meters are read every two or three months). Active Tariff then has a
second device, **Gas Tariff**, beside **Electricity Tariff** (an electricity-only setup has just the one, and a
gas-only setup no Electricity Tariff); its settings open on a choice of Electricity or Gas.

| Entity | What it is |
| --- | --- |
| `select.uta_gas_active_tariff_plan` | The gas plan you're on |
| `sensor.uta_gas_import_price_mj` / `_m3` | The next MJ's price (the block this bill has reached), and the same per m³ |
| `sensor.uta_gas_supply_charge_rate` | The plan in use's daily supply charge |
| `sensor.uta_gas_current_step` | Diagnostic: the block this bill has reached (the one the next MJ is priced in), with where it ends so far and the MJ left before the next. Only for plans with more than one block |
| `sensor.uta_gas_heating_value` / `_correction_factor` | Diagnostic: the heat value (MJ/m³) and correction factor turning m³ into MJ today, and where each came from (Victorian zone, your setting or typical). They belong to your gas network and your meter, not a plan, so every gas plan uses them |

Each gas plan has its own `sensor.<plan>_import_price_mj` / `_m3`, `_supply_charge` and library updates. Gas usage,
bills and costs are Utility Bill Assistant's.

**How gas is priced:** retailers price gas in MJ, and most plans' blocks are per day ("the first 20.7 MJ a day at
5.1c"). Basic gas meters aren't read daily, so a bill applies a block as its daily limit times the bill's days,
however the gas was used; the price sensors show the next MJ's price the same way, from the gas meter's count this bill
(MJ = m³ x heat value x correction factor, from the gas settings). Without a gas meter sensor, the first block's price.

**Victoria:** AEMO publishes each heating value zone's figure every day. Choose your **Heating value zone** in the
gas settings (zones are named by place: Ballarat, Geelong, Healesville...) and those figures are used, updated weekly
without any action from you.

### Water Tariff

Adding your first water plan asks how its charges apply to your home: your **water meter** (optional: a running total
in L, kL or m³), your **meter size** when the plan prices sizes (most houses have 20 mm), whether you're **connected
to sewer**, any charges only some homes pay (a stormwater area), your own figure for charges set by property value
(SA Water, Water Corporation, Melbourne's Parks charge), and when your water bill
periods start (meter reads by default: most are quarterly). Active Tariff then has a **Water Tariff** device.

| Entity | What it is |
| --- | --- |
| `select.uta_water_active_tariff_plan` | The water plan you're on |
| `sensor.uta_water_import_price` | The next kL's price (the step this bill has reached; sewerage usage included on sewer), per m³ (= kL) |
| `sensor.uta_water_fixed_charges_rate` | Your fixed charges a day (water access, sewerage, others), each in its attributes |
| `sensor.uta_water_meter_size` | Diagnostic: the meter size (mm) your plan is priced on. Only for plans priced by meter size |
| `sensor.uta_water_step_1_allowance` | Diagnostic: the water the cheaper first step covers for your meter size (Goulburn: 800 L a day on 20 mm), how often it resets and the steps' prices. A daily allowance is applied over the bill (800 L x the bill's days), so it also shows the allowance so far this bill and the water used against it. Its name says how often it resets: Step 1 Allowance (Daily), (Quarterly) or (Yearly). Only for plans with steps |
| `sensor.uta_water_current_step` | Diagnostic: the step this bill has reached (the one the next kL is priced in), with where it ends so far and the litres left before the next. Only for plans with steps |

Each water plan has its own `sensor.<plan>_import_price` and `_fixed_charges` and library updates. Water usage,
bills and costs are Utility Bill Assistant's.

**How water is priced:** usage steps "per day" are the daily limit times the bill's days (Goulburn: 0.8 kL a day for
a 20 mm meter, then the higher price), as a quarterly read is billed; quarterly and yearly steps likewise (yearly
from 1 July). Only charges on the **water notice** count: a council that puts water access or sewerage on its rates
notice (Queanbeyan-Palerang, Yass Valley) has those left out of the plan. Without a water meter sensor, the first
step's price.

**Report this area's water prices** (a water plan's settings) builds a pre-filled link to the plan library's water
request form from the plan's own prices. It never sends your postcode anywhere: you add it on GitHub.

**Already have your water or gas meter in the Energy dashboard?** Setup suggests it, so the Water or Gas Tariff counts
the same meter. Keep it in the Energy dashboard and set its cost to "Use an entity with current price":
`sensor.uta_water_import_price` for water, `sensor.uta_gas_import_price_m3` for an m³ gas meter (`_mj` for MJ).

### Each imported plan

With a plan named *CovaU - SolarMax TOU*:

| Entity | What it is |
| --- | --- |
| `sensor.uta_covau_solarmaxtou_import_price` / `_export_price` | This plan's prices and forecasts (same attributes as above), whether or not it's the plan in use: handy for comparing |
| `sensor.uta_covau_solarmaxtou_import_free_used` | One per capped rate: kWh counted toward the cap since it last reset. Attributes `cap_kwh`, `remaining_kwh`, `resets`, `over_cap_rate_from`, `rate_now` |
| `update.uta_covau_solarmaxtou_plan` | Library plans only: on when the library has newer prices or a new version of this plan. It shows what changes (e.g. *Import Peak: 0.45331 → 0.4621*); **Install** replaces the plan in place |

Entity IDs come from the plan when you add it and never change after: installing an update, or replacing the plan
(**Configure → Replace the tariff plan**), keeps every name, ID and history.

### Plans in other tools

Utility Tariff Assistant writes nothing to your config folder: each plan is kept in its entry, and other data in
Home Assistant's own storage. Other tools read prices from the price sensors (with their forecasts), or plans from
the shared library; see [docs/using-plans.md](docs/using-plans.md).

## What the numbers mean (and don't)

**Prices are the plan's; what counts toward a cap is measured in Home Assistant.** The capped-rate sensors come from
your own energy sensors, on Home Assistant's clock, and won't match the retailer's meter to the kWh. Costs and bills
are Utility Bill Assistant's.

How energy is shared between periods: the energy between two readings is taken as used evenly over the time
between them. When a period boundary (or midnight) falls in between, the energy is split in proportion to the
time either side, and each part is priced at its own rate. (The Energy dashboard's price-entity method prices
each reading at the price when it arrives.) If Home Assistant was stopped, the energy used meanwhile is spread over
the time it was down.

Caps are split exactly: with "first 50 kWh/day free from 11:00 to 14:00, then shoulder", the 50th kWh is free and
the 51st is charged at shoulder, both counted toward the *Free* cap. The price sensor changes to the shoulder rate
as soon as the cap is used up. Without grid energy sensors, a capped rate is assumed to last its whole window.

A drop of under 1% in a source reading is ignored as sensor jitter; a bigger drop is taken as the meter
resetting to zero.

**Control loads** (off-peak hot water, pool pumps: a circuit on its own meter): set **Control load 1** (and
**2**) energy sensors in Active Tariff's options. Each plan's control loads are matched to them by the number in
their name ("Controlled Load 2" uses the second), otherwise in order; if a plan's only load says CL2 but yours is
on the first sensor, change it in that plan's options (**Match the plan's control loads to your meters**).

**Demand charges** (plans that charge for your highest half hour in a window, e.g. weekdays 5pm-8pm) aren't a
price per kWh, so no sensor here shows them: Utility Bill Assistant includes them when it prices a plan on your usage.

## Plan format in brief

A plan is one JSON file (`"format": "ha_tariff_plan"`, `"version": 1`). Rates include GST, per kWh, in dollars.
Each of `import`, `export` and any `controlled_load` has a list of periods; one period is the `default` and covers
any time no other window claims.

```json
{ "id": "free", "name": "Free",
  "windows": [{ "days": "all", "start": "11:00", "end": "14:00" }],
  "tiers": [{ "up_to_kwh": 50, "rate": 0.0 }, { "use_period": "shoulder" }],
  "tier_reset": "day" }
```

- **Windows**: `days` is `all`, `weekdays`, `weekends` or a list like `["mon","tue"]`. `start` is inclusive,
  `end` exclusive. An end before the start wraps past midnight, matched by calendar day: "weekdays 22:00-07:00"
  covers Monday 00:00-07:00 but not Saturday 00:00-07:00. Use `"all_day": true` rather than `00:00`-`00:00`.
- **Tiers** express caps and stepped rates. The last tier always says what happens after the cap (`rate`, which
  can be 0, or `use_period`). `tier_reset` is `day`, `month` or `bill` (your billing cycle).
- **Holidays**: `"holidays": {"treat_as": "sunday"}` treats public holidays (from `python-holidays`, by state)
  as Sundays.
- **Seasons**, **demand charges** and **controlled load** are supported in the format; see
  [`tariff-plan.schema.json`](https://github.com/Roving-Ronin/Utility-Tariff-Engine/blob/main/src/utility_tariff_engine/schema/tariff-plan.schema.json) (in the Utility Tariff Engine).

See [`plans/AU/Electricity/NSW/CovaU/CovaU-SolarMaxTOU-NSW-EssentialEnergy-20260701.json`](plans/AU/Electricity/NSW/CovaU/CovaU-SolarMaxTOU-NSW-EssentialEnergy-20260701.json)
for a complete example.

## Adding a plan to the library

The [plan browser][plan-browser] shows every library plan with its times on a 24-hour timeline, its rates and
caps, and anything the validator found. If you're on a plan, check it against your bill: **Confirm this plan**
opens a filled-in GitHub issue (just press Submit), and once two people on the plan have confirmed it, it shows as **Confirmed**; **Report a problem**
opens a correction with the plan filled in, and the plan goes back to **Needs review** until it's fixed.
Every week each library plan is also checked against Energy Made Easy: **Matches EME** means Energy Made Easy's
copy prices the same (it can still be wrong, so it isn't the same as Confirmed), **Differs from EME** means it
doesn't (tick **Differs from EME** to list them). Its **Coverage** page shows which distributors have no library
plans yet.

**From Home Assistant:** Settings → Devices & services → Utility Tariff Assistant → **Configure** → **Share this
plan with the plan library**. It opens the plan form for its fuel ([electricity][plan-form] or [gas][gas-form]) on
GitHub with the plan filled in
(rates, times, retailer and region only; nothing about your home, meters or usage). Nothing is sent from Home
Assistant: you check the form and submit it from your own GitHub account. A plan too long for a link is shown
for you to copy and paste into the form. For a plan you took from the library, **Confirm this plan matches your
bill** in the same menu opens the filled-in confirmation (just press Submit), as the plan browser's does.

Don't want to write JSON? Each fuel has its own form: [electricity][plan-form] and [gas][gas-form] (your plan's
details, with a link to its BPID, Energy Made Easy page or the retailer's price list), and [water][water-form] (a link
to your council's or water utility's published fees and charges is all that's needed). Each takes corrections too,
which the plan browser's **Report a problem** fills in.

Or, as a pull request:

1. Write the plan file.
2. Put it at `plans/<country>/<Fuel>/<region>/<Retailer>/<Retailer>-<PlanSlug>-<Region>-<DNSP>-<YYYYMMDD>.json`.
3. Run `python scripts/validate_plans.py` and `python scripts/build_index.py`.
4. Open a pull request. The Plans workflow re-runs both checks.

## Development

```
pip install -r requirements_test.txt
python -m pytest
```

| Path | What it is |
| --- | --- |
| `custom_components/utility_tariff_assistant/engine/` | Rate engine and metering: plan model, resolver, forecast, validator, ledger. No Home Assistant imports, so the plan scripts and CI use it directly. |
| `custom_components/utility_tariff_assistant/` | The integration: config flow, runtime (state tracking, timers, storage), sensors. |
| `plans/` | Shared plan library, plus the generated index (`plans/index/`, one file per state and customer type, and `plans/index/ids/` to look plans up by plan ID). |
| `scripts/` | `validate_plans.py`, `build_index.py`, `fetch_eme_retailers.py` (see *Retailer coverage*). |
| `tests/` | Engine tests (run with just `holidays`, `jsonschema`, `pytest`). |
| `tests_ha/` | Integration tests with `pytest-homeassistant-custom-component`. |

### Retailer coverage

`plans/AU/retailers.json` lists which retailers sell electricity in which distributor (DNSP) areas and states, with
plan counts. The **Retailer coverage** workflow rebuilds it weekly with `scripts/fetch_eme_retailers.py` from the
AER's [Energy Product Reference Data](https://www.aer.gov.au/energy-product-reference-data) (Energy Made Easy,
Consumer Data Right; Victorian plans come from DEECA), and commits it when it changes. Only derived facts are
stored: retailer, distributor, state and counts, no plan text or prices. WA and the NT aren't in that data.

### Importing plans from Energy Made Easy

Each state's import also runs **weekly** on its own night (Residential, time of use, 3 plans per retailer, merged
when its checks pass): every plan already in the library is re-checked, so prices stay current without the library
growing. **Actions → Import Electricity Plans - NSW** (or QLD, VIC, SA, ACT, TAS) **→ Run workflow** converts current Energy Made Easy
plans for that state's distributors (all of them unless you remove some), customer type (Residential or Business;
each run is titled e.g. "Import Electricity Plans - NSW Residential") and pricing, validates them and opens a pull
request adding the ones that pass, each marked `needs_review: true`. Run again later, it also keeps the library
current: new prices or a new version of a plan get a new file (the previous one ends the day before, and the
plan's period names are kept so meters carry on), and plans no longer on Energy Made Easy are ended rather than
deleted. Reviewed and hand-made plans are never changed; any differences are listed in the pull request.
It needs **Settings → Actions → General → Allow GitHub Actions to create and approve pull requests**. The run
checks the import itself (plan validation, index, plan browser, tests) and merges its pull request when they pass;
untick **Merge the pull request once the checks pass** to review it first (GitHub then asks you to **Approve and run
workflows** before the pull request's own checks run).

### Synergy plans (WA)

WA isn't on Energy Made Easy. `scripts/fetch_synergy_plans.py` reads the price tables on Synergy's four plan pages
(Home Plan A1, Midday Saver, EV Add On, Home Business Plan K1) and the DEBS feed-in schedule. Every rate label and
stated time is checked against what the plan expects; anything unexpected stops it with the reason and changes
nothing.

synergy.net.au refuses GitHub's servers, so it isn't scheduled. Run it from a home connection when prices change
(normally 1 July; the Horizon Power workflow opens an issue when WA's tariffs change):

```bash
pip install -r requirements_test.txt pypdf
python scripts/fetch_synergy_plans.py                    # fetch from Synergy's site and write the plans
python scripts/fetch_synergy_plans.py --from ~/synergy   # or: pages saved from a browser
```

For `--from`, save each of the four plan pages with your browser's **Save page as… → Webpage, single file
(.mhtml)**, plus the DEBS pricing schedule PDF, into one folder. Then open a pull request with the new plan files.

### Horizon Power plans (regional WA)

The **Import Electricity Plans - WA - Horizon Power** workflow runs weekly on Horizon Power's pricing page. Prices are the WA
Government's uniform tariffs, but feed-in depends on the town, so each of the 37 towns gets an **A2 Residential**
plan with DEBS (solar up to 5 kW) and one with **Buyback Bonus** (over 5 kW, Community Wave members, summer and
winter rates), plus one **K2 Combined Use** plan (no feed-in). REBS (closed) and the other tariffs are left out.
When prices change it checks the update (plan validation, index, plan browser, tests) and merges its own pull request.
A2 and K2 are the same government tariffs as Synergy's A1 and K1, so when they change the workflow opens one issue
asking for the Synergy plans to be updated.

### Plan browser

The [plan browser][plan-browser] is a static page in `site/` (plain HTML, CSS and JavaScript). The **Plan browser**
workflow builds it with `scripts/build_site.py` (the page, the library plans, their validation results and the
retailer coverage) and publishes it to GitHub Pages whenever `plans/`, `site/` or the scripts change on `main`.
To try it locally: `python scripts/build_site.py --out /tmp/site && python -m http.server -d /tmp/site`.

### Releasing

Merge a PR titled with its version (e.g. `v0.2.0: demand charges`) and with a `## v0.2.0 (YYYY-MM-DD)` section in
`CHANGELOG.md`: the Auto Release workflow publishes the release, writes the version into `manifest.json`, attaches
`utility_tariff_assistant.zip` and commits the version back to `main`. **`[skip release]`** in the PR title, or on a line of
its own in the description, merges without releasing (a sentence that only mentions it doesn't count).

## Licence

The code is GPL-3.0. See `LICENSE`.

The **plan library** (`plans/`, and the plan browser's data built from it) is
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/): use it anywhere, commercial use included, with credit
(*"Plan data: Utility Tariff Assistant plan library, CC BY 4.0"* and a link to this repository). It covers the
library's own work (the plan files, conversions, notes and tables); the prices themselves are the retailers'.
Plan submissions and corrections are accepted under the same licence. See [`plans/LICENSE.md`](plans/LICENSE.md).

Data from others:
- Plans converted from Energy Made Easy come from the AER's Energy Product Reference Data (Consumer Data Right),
  which the retailers supply.
- WA plans come from Synergy's and Horizon Power's published prices and the WA Government's DEBS schedule.
- The postcode table (`custom_components/utility_tariff_assistant/data/postcodes.json`) is based on
  Australian Bureau of Statistics data: ASGS Postal Areas, licensed under
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Postal Areas are the ABS's approximation of postcodes.
- Victoria's gas heating values (`plans/AU/Gas/heating_values.json`) come from AEMO's INT139a Daily Zonal Heating
  Value report (NEMWeb), used under [AEMO's copyright permissions](https://aemo.com.au/privacy-and-legal-notices/copyright-permissions):
  source, Australian Energy Market Operator (AEMO).
- Water plans (`plans/AU/Water/`) come from each water utility's own published household prices (its price list or
  the regulator's determination, named in each plan's `source` and notes).
- The water postcode and council tables (`plans/AU/Water/postcodes.json`, `councils.json`) are based on Australian Bureau of Statistics data: the ASGS
  Edition 3 allocation files (Mesh Blocks 2021, Postal Areas 2021, Local Government Areas 2025), licensed under
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), joined with each utility's supply area.

<!-- Badges -->
[bmac-badge]: https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-FFDD00?style=flat-square&logo=buymeacoffee&logoColor=black
[marketplace-badge]: https://img.shields.io/badge/Marketplace%20-%20Custom-orange?style=flat-square
[release-badge]: https://img.shields.io/github/v/release/Roving-Ronin/Utility-Tariff-Assistant?style=flat-square&color=blue&label=Release
[downloads-badge]: https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2FRoving-Ronin%2FUtility-Tariff-Assistant%2Fbadges%2Fdownloads.json&style=flat-square&label=Downloads
[installs-badge]: https://img.shields.io/badge/dynamic/json?color=41BDF5&logo=home-assistant&label=integration%20usage&suffix=%20installs&cacheSeconds=15600&url=https://analytics.home-assistant.io/custom_integrations.json&query=$.utility_tariff_assistant.total&style=flat-square
[maintained-badge]: https://img.shields.io/badge/Maintained-yes-brightgreen?style=flat-square
[activity-badge]: https://img.shields.io/github/commit-activity/y/Roving-Ronin/Utility-Tariff-Assistant?style=flat-square&label=Commit%20Activity
[license-badge]: https://img.shields.io/github/license/Roving-Ronin/Utility-Tariff-Assistant?style=flat-square&label=License
[repo-stars-badge]: https://img.shields.io/github/stars/Roving-Ronin/Utility-Tariff-Assistant?style=flat-square&logo=github&label=Repo%20Stars
[validate-badge]: https://img.shields.io/github/actions/workflow/status/Roving-Ronin/Utility-Tariff-Assistant/validate.yaml?branch=main&label=Validate&style=flat-square
[tests-badge]: https://img.shields.io/github/actions/workflow/status/Roving-Ronin/Utility-Tariff-Assistant/tests.yaml?branch=main&label=Tests&style=flat-square

<!-- Buttons -->
[marketplace-button]: https://my.home-assistant.io/badges/marketplace_repository.svg
[marketplace-url]: https://my.home-assistant.io/redirect/marketplace_repository/?owner=Roving-Ronin&repository=Utility-Tariff-Assistant&category=integration
[hacs-button]: https://my.home-assistant.io/badges/hacs_repository.svg
[hacs-url]: https://my.home-assistant.io/redirect/hacs_repository/?owner=Roving-Ronin&repository=Utility-Tariff-Assistant&category=integration

<!-- Links -->
[repo-url]: https://github.com/Roving-Ronin/Utility-Tariff-Assistant
[release-url]: https://github.com/Roving-Ronin/Utility-Tariff-Assistant/releases
[installs-url]: https://analytics.home-assistant.io/custom_integrations.json
[commits-url]: https://github.com/Roving-Ronin/Utility-Tariff-Assistant/commits/main
[validate-url]: https://github.com/Roving-Ronin/Utility-Tariff-Assistant/actions/workflows/validate.yaml
[tests-url]: https://github.com/Roving-Ronin/Utility-Tariff-Assistant/actions/workflows/tests.yaml
[license-url]: https://github.com/Roving-Ronin/Utility-Tariff-Assistant/blob/main/LICENSE
[plan-form]: https://github.com/Roving-Ronin/Utility-Tariff-Assistant/issues/new?template=plan_submission.yml
[gas-form]: https://github.com/Roving-Ronin/Utility-Tariff-Assistant/issues/new?template=gas_plan.yml
[water-form]: https://github.com/Roving-Ronin/Utility-Tariff-Assistant/issues/new?template=water_rates.yml
[plan-browser]: https://roving-ronin.github.io/Utility-Tariff-Assistant/
[bmac-url]: https://www.buymeacoffee.com/rovingronin
