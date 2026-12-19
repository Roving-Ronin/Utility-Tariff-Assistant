"""Utility Tariff Assistant's engine.

The pricing maths is the Utility Tariff Engine package (PyPI `utility-tariff-engine`, MIT), shared with
Utility Bill Assistant so both price plans the same way. Its modules are registered here under their old names
(`engine.resolver`, `.engine.meter`...), so the integration, the scripts and the tests keep their imports, and a
module patched here is the package's own.

What stays in Utility Tariff Assistant is the plan library's tooling: `importers`, `library_paths`, `postcodes`,
`plan_ids`, `plan_names`. Pure Python: no Home Assistant imports.
"""

import sys

import utility_tariff_engine
from utility_tariff_engine import (
    billing,
    demand,
    forecast,
    gas,
    loads,
    meter,
    model,
    plan_types,
    resolver,
    validate,
    water,
)

#: The package's modules, under this package's name
SHARED = {
    "billing": billing,
    "demand": demand,
    "forecast": forecast,
    "gas": gas,
    "loads": loads,
    "meter": meter,
    "model": model,
    "plan_types": plan_types,
    "resolver": resolver,
    "validate": validate,
    "water": water,
}
for _name, _module in SHARED.items():
    sys.modules[f"{__name__}.{_name}"] = _module

from utility_tariff_engine import (  # noqa: E402  (after the modules are registered)
    BUCKETS,
    FORMAT,
    LOAD_SLOTS,
    SCHEMA_PATH,
    VERSION,
    BillingCycle,
    Bucket,
    DemandCharge,
    DemandMeter,
    Ledger,
    Period,
    Plan,
    RateResult,
    Resolver,
    Stream,
    Tier,
    ValidationResult,
    Window,
    build_forecast,
    build_intervals,
    bucket_start,
    default_slots,
    load_plan,
    load_slots,
    validate_plan,
)

#: The package version in use (diagnostics)
ENGINE_VERSION = utility_tariff_engine.__version__

__all__ = [
    "BillingCycle",
    "LOAD_SLOTS",
    "default_slots",
    "load_slots",
    "FORMAT",
    "VERSION",
    "Plan",
    "Period",
    "Stream",
    "Tier",
    "Window",
    "DemandCharge",
    "DemandMeter",
    "load_plan",
    "RateResult",
    "Resolver",
    "build_forecast",
    "build_intervals",
    "BUCKETS",
    "Bucket",
    "Ledger",
    "bucket_start",
    "ValidationResult",
    "validate_plan",
    "SCHEMA_PATH",
    "ENGINE_VERSION",
    *SHARED,
]
