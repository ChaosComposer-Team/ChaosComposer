from unittest.mock import Mock

import pytest

from starter_composition import StarterResult, generate_starter

def test_original_starter_becomes_valid_editable_pattern():
    ai = Mock()
    ai.generate_structured.return_value = StarterResult(tempo=100, tracks=[
        {"instrument": "piano", "hits": [], "notes": [{"pitch": 60, "start": 0, "duration": 2}]},
        {"instrument": "kick", "hits": [0, 4], "notes": []},
    ])
    pattern = generate_starter("Dreamy", ai)
    assert pattern.schema_version == "2.0"
    assert pattern.tracks[0].steps[0]
    assert pattern.tracks[1].steps[4]
    assert ai.generate_structured.call_args.args[0] == "Dreamy"

def test_starter_rejects_out_of_bar_hits():
    ai = Mock()
    ai.generate_structured.return_value = StarterResult(tempo=100, tracks=[
        {"instrument": "kick", "hits": [16], "notes": []},
    ])
    with pytest.raises(ValueError):
        generate_starter("Dreamy", ai)
