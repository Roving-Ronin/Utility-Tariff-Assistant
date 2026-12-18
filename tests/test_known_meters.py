"""plans/meters.json: the known systems setup suggests grid sensors from (read by meters.py in Home Assistant)."""

import json
from pathlib import Path
import re

TABLE = json.loads((Path(__file__).resolve().parent.parent / "plans" / "meters.json").read_text(encoding="utf-8"))


def test_known_meters_file_is_well_formed():
    assert TABLE["format"] == "uta_known_meters" and TABLE["version"] == 1
    names = [s["name"] for s in TABLE["systems"]]
    assert len(names) == len(set(names))
    for system in TABLE["systems"]:
        assert system["platform"] and system["source"].startswith("https://")
        for key in ("import", "export"):
            re.compile(system[key])  # a valid pattern
            assert not re.fullmatch(system[key], ""), f"{system['name']} {key} matches an empty unique ID"
