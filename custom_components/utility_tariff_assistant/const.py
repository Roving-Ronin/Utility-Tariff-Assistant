"""Constants for Utility Tariff Assistant."""

from __future__ import annotations

DOMAIN = "utility_tariff_assistant"

CONF_PLAN = "plan"
CONF_PLAN_SOURCE = "plan_source"
CONF_SOURCE = "source"
CONF_LIBRARY_FILE = "library_file"
CONF_PLAN_JSON = "plan_json"
CONF_PLAN_PATH = "plan_path"
CONF_IMPORT_SENSOR = "import_sensor"
CONF_EXPORT_SENSOR = "export_sensor"
# Active tariff: the household's controlled-load energy sensors, one per controlled-load meter (slot 1 and 2)
CONF_CL_SENSORS = {1: "controlled_load_1_sensor", 2: "controlled_load_2_sensor"}
# Plan entry: which slot each of the plan's controlled loads is ({load id: 0, 1 or 2}); absent = matched by name
CONF_CL_SLOTS = "controlled_load_slots"
CONF_BILLING_DAY = "billing_day"
CONF_BILLING_MODE = "billing_mode"  # monthly | days | reads (engine.billing); absent = monthly (before modes)
CONF_BILLING_EVERY = "billing_every"
CONF_BILLING_ANCHOR = "billing_anchor"
CONF_BILLING_STARTS = "billing_starts"  # bill periods started by hand (the start_bill_period action)
CONF_BILLING_NEXT_READ = "billing_next_read"  # the next scheduled meter read, if the bill says (a start the day after)
BILLING_MODES = ("monthly", "days", "reads")
CONF_POSTCODE = "postcode"  # Active tariff: the user's postcode, so the library starts at their network. Never leaves HA

# Two kinds of entry: one per imported plan, and one "Active tariff" that points at the plan in use
CONF_KIND = "kind"
KIND_PLAN = "plan"
KIND_ACTIVE = "active"
CONF_SLUG = "slug"  # uta_<retailer>_<plan>: the start of a plan entry's entity IDs, fixed at creation
CONF_ACTIVE_ENTRY = "active_entry"  # Active tariff: the plan entry in use
ACTIVE_UNIQUE_ID = "active_tariff"
ACTIVE_TITLE = "Active Tariff"  # the entry (the group in Settings); its devices are a fuel each
ELECTRICITY_DEVICE = "Electricity Tariff"  # maintainer 2026-12-11 (was "Active Tariff": the entities keep their IDs)
GAS_DEVICE = "Gas Tariff"
GAS_UNIQUE_ID = "active_gas_tariff"  # the Gas Tariff device, and the start of its entities' unique IDs
GAS_SLUG = "uta_gas"
# Active Tariff's gas options: the meter (m³, or an energy sensor), the plan in use, the bill's heat value (MJ/m³)
# and correction factor until a bill's own are entered, and gas's own bill periods (as billing_*)
CONF_GAS_SENSOR = "gas_sensor"
CONF_GAS_ACTIVE_ENTRY = "gas_active_entry"
CONF_GAS_HEATING_VALUE = "gas_heating_value"
CONF_GAS_CORRECTION = "gas_correction"
# Victoria: the AEMO heating value zone whose daily values stand in for days no entered bill covers
CONF_GAS_HEATING_ZONE = "gas_heating_zone"
GAS_BILLING_KEYS = ("gas_billing_mode", "gas_billing_day", "gas_billing_every", "gas_billing_anchor",
                    "gas_billing_starts", "gas_billing_next_read")
SERVICE_ENTER_GAS_BILL = "enter_gas_bill"
SERVICE_RECORD_GAS_READING = "record_gas_meter_reading"
SERVICE_RECORD_WATER_READING = "record_water_meter_reading"
SERVICE_ENTER_WATER_BILL = "enter_water_bill"
SERVICE_READ_WATER_BILL = "read_water_bill"
WATER_DEVICE = "Water Tariff"
WATER_UNIQUE_ID = "active_water_tariff"  # the Water Tariff device, and the start of its entities' unique IDs
WATER_SLUG = "uta_water"
# Active Tariff's water options (water_*, maintainer 2026-12-11): the meter (optional), the plan in use, the home's
# meter size (a plan with `meter_sizes`), sewer connection, optional charges that don't apply, the user's figures for
# charges set by property value, how the notice bills fixed charges, and water's own bill periods (as billing_*)
CONF_WATER_SENSOR = "water_sensor"
CONF_WATER_ACTIVE_ENTRY = "water_active_entry"
CONF_WATER_METER_MM = "water_meter_mm"
CONF_WATER_SEWERED = "water_sewered"
CONF_WATER_SKIP = "water_skip"
CONF_WATER_FIGURES = "water_figures"
CONF_WATER_FIXED_BILLING = "water_fixed_billing"
# What the Water bill totals include (maintainer 2026-12-11): usage always, then the fixed charges by kind. Changing it
# recounts every stored bill and rewrites the totals' recorded statistics (water_statistics.py)
CONF_WATER_BILL_INCLUDES = "water_bill_includes"
WATER_BILL_INCLUDES = {
    "usage": (),
    "access": ("water",),
    "sewerage": ("water", "sewerage"),  # the default
    "all": ("water", "sewerage", "drainage", "other"),
}
DEFAULT_WATER_BILL_INCLUDES = "sewerage"
WATER_BILLING_KEYS = ("water_billing_mode", "water_billing_day", "water_billing_every", "water_billing_anchor",
                      "water_billing_starts", "water_billing_next_read")
ACTIVE_SLUG = "uta_grid"
# The plan files other tools read (Energy Manager): one per plan entry, plus active.json for the plan in use
ACTIVE_PLANS_DIR = "utility_tariff_assistant/active"

SOURCE_LIBRARY = "library"
SOURCE_PASTE = "paste"
SOURCE_FILE = "file"
SOURCE_BUILD = "build"
SOURCES = [SOURCE_LIBRARY, SOURCE_BUILD, SOURCE_PASTE, SOURCE_FILE]

# Where the wizard saves the plans it builds, relative to the config folder
BUILT_PLANS_DIR = "utility_tariff_assistant/plans"

# Plan browser (GitHub Pages): the library with filters, a timeline per plan and validation results.
PLAN_BROWSER_URL = "https://roving-ronin.github.io/Utility-Tariff-Assistant/"
LIBRARY_BASE_URL = (
    "https://raw.githubusercontent.com/Roving-Ronin/Utility-Tariff-Assistant/main/"
)
# The library index, split by country, state and customer type: the manifest lists the parts (plans/index/...).
LIBRARY_MANIFEST = "plans/index/manifest.json"
# Postcode -> distributors -> current plan count (weekly, from Energy Made Easy): facts only, fetched whole, so the
# user's postcode is never sent anywhere
LIBRARY_RETAILERS = "plans/{country}/retailers.json"  # who sells on each distributor (AU: from Energy Made Easy)
LIBRARY_METERS = "plans/meters.json"  # known systems' grid energy sensors, for setup's suggestions
LIBRARY_POSTCODES = "plans/{country}/postcodes.json"  # a country's own table (AU: from Energy Made Easy)
# Plans deleted from the library long after they ended (file -> when it ended, its replacement)
LIBRARY_RETIRED = "plans/retired.json"
# Victoria's daily gas heating values by AEMO zone (scripts/fetch_heating_values.py, weekly)
LIBRARY_HEATING_VALUES = "plans/AU/Gas/heating_values.json"
LIBRARY_PLAN_IDS = "plans/index/ids/{key}.json"  # plan ID -> index entries, one file per key (engine.plan_ids)
# Each fuel's own index and postcode table (2026-12-11): electricity's are the paths above (released versions read
# them); gas has its own (plans/index/gas/, plans/AU/Gas/postcodes.json)
FUEL_ELECTRICITY = "electricity"
FUEL_GAS = "gas"
FUEL_WATER = "water"  # format 3 (v1.5.0): hand-kept plans, one per utility area; no plan IDs
LIBRARY_FUELS = (FUEL_ELECTRICITY, FUEL_GAS, FUEL_WATER)
LIBRARY_MANIFESTS = {FUEL_ELECTRICITY: LIBRARY_MANIFEST, FUEL_GAS: "plans/index/gas/manifest.json",
                     FUEL_WATER: "plans/index/water/manifest.json"}
LIBRARY_PLAN_IDS_BY_FUEL = {FUEL_ELECTRICITY: LIBRARY_PLAN_IDS, FUEL_GAS: "plans/index/gas/ids/{key}.json"}
LIBRARY_POSTCODES_BY_FUEL = {FUEL_ELECTRICITY: LIBRARY_POSTCODES, FUEL_GAS: "plans/{country}/Gas/postcodes.json",
                             FUEL_WATER: "plans/{country}/Water/postcodes.json"}
# Postcode points from ABS Postal Areas (CC BY 4.0), shipped with the integration: Home zone -> suggested postcode
POSTCODE_POINTS_FILE = "data/postcodes.json"

STREAM_IMPORT = "import"
STREAM_EXPORT = "export"

FORECAST_DAYS = 2
STORAGE_VERSION = 1
SAVE_DELAY = 30

SERVICE_SET_ACTIVE_PLAN = "set_active_plan"
SERVICE_CALIBRATE = "calibrate"
SERVICE_START_BILL_PERIOD = "start_bill_period"
SERVICE_SCHEDULE_PLAN_SWITCH = "schedule_plan_switch"
SERVICE_BACKFILL = "backfill"
CARD_URL = "/utility_tariff_assistant/uta-plan-comparison-card.js"  # the plan comparison card, served and loaded
CARD_FILE = "frontend/uta-plan-comparison-card.js"
DATA_BACKFILL = "backfill"  # Active tariff's data: backfill from statistics once it's set up (cleared when done)
SERVICE_CANCEL_PLAN_SWITCH = "cancel_plan_switch"
# Active tariff: a switch to another plan entry at a set time (ISO, UTC); both absent = none
CONF_SWITCH_TO = "switch_to"
CONF_SWITCH_AT = "switch_at"
ATTR_VALUE = "value"
ATTR_CONFIG_ENTRY = "config_entry"

ENERGY_UNIT_FACTORS = {"Wh": 0.001, "kWh": 1.0, "MWh": 1000.0, "GWh": 1_000_000.0}


def signal_active() -> str:
    """Dispatcher signal fired when Active tariff's figures or the plan in use change."""
    return f"{DOMAIN}_active_update"


def signal_gas() -> str:
    """Dispatcher signal fired when the Gas Tariff's counts, bills or plan in use change."""
    return f"{DOMAIN}_gas_update"


def signal_water() -> str:
    """Dispatcher signal fired when the Water Tariff's counts or plan in use change."""
    return f"{DOMAIN}_water_update"


def signal_update(entry_id: str) -> str:
    """Dispatcher signal fired when an entry's figures change."""
    return f"{DOMAIN}_{entry_id}_update"
