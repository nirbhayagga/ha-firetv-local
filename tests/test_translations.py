"""The strings and the English translation are the same file in two places."""

import json
from pathlib import Path

INTEGRATION = Path(__file__).parent.parent / "custom_components" / "firetv_local"


def test_english_translation_matches_strings() -> None:
    strings = json.loads((INTEGRATION / "strings.json").read_text())
    english = json.loads((INTEGRATION / "translations" / "en.json").read_text())
    assert english == strings


def test_every_entity_translation_has_an_icon() -> None:
    strings = json.loads((INTEGRATION / "strings.json").read_text())
    icons = json.loads((INTEGRATION / "icons.json").read_text())
    for platform, entities in strings["entity"].items():
        for key in entities:
            assert key in icons["entity"].get(platform, {}), f"{platform}.{key} has no icon"
