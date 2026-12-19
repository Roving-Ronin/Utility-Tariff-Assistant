"""The engine is the Utility Tariff Engine package, pinned in one place and seen under the old names."""

from __future__ import annotations

import importlib
import json
import re

from conftest import REPO_ROOT

import engine
import utility_tariff_engine

MANIFEST = REPO_ROOT / "custom_components" / "utility_tariff_assistant" / "manifest.json"
PIN = re.compile(r"^utility-tariff-engine==(\S+)", re.MULTILINE)


def test_manifest_and_requirements_pin_the_same_version():
    """Home Assistant installs the manifest's pin; CI and the scripts requirements_engine.txt's (Dependabot bumps
    that one: the manifest has to follow in the same PR)."""
    pinned = PIN.search((REPO_ROOT / "requirements_engine.txt").read_text()).group(1)
    manifest = [r for r in json.loads(MANIFEST.read_text())["requirements"] if r.startswith("utility-tariff-engine")]
    assert manifest == [f"utility-tariff-engine=={pinned}"]


def test_the_package_in_use_is_the_pinned_one():
    pinned = PIN.search((REPO_ROOT / "requirements_engine.txt").read_text()).group(1)
    assert utility_tariff_engine.__version__ in (pinned, "0.0.0")  # 0.0.0: installed from a checkout


def test_shared_modules_are_the_package_s_own():
    for name in engine.SHARED:
        assert importlib.import_module(f"engine.{name}") is importlib.import_module(f"utility_tariff_engine.{name}")
    from engine.resolver import Resolver

    assert Resolver is utility_tariff_engine.Resolver


def test_library_tooling_stays_here():
    for name in ("importers.cdr", "importers.energy_manager", "library_paths", "postcodes", "plan_ids", "plan_names"):
        module = importlib.import_module(f"engine.{name}")
        assert module.__name__.startswith("engine.")
