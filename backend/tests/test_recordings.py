from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from recordings import valid_audio, validate_recording_refs, MAX_BYTES


def test_audio_upload_limits():
    assert valid_audio("audio/webm", b"\x1a\x45\xdf\xa3data")
    assert not valid_audio("text/html", b"<html>")
    assert not valid_audio("audio/webm", b"<html>")
    assert not valid_audio("audio/webm", b"\x1a\x45\xdf\xa3" + b"x" * MAX_BYTES)


def test_recording_refs_must_be_uploaded_by_player_or_inherited():
    inherited = "a" * 32
    own = "b" * 32
    repo = Mock()
    repo.get_chain.return_value = {"versions": [{"pattern": {"recordings": [inherited]}}]}
    blob = Mock()
    blob.get_blob_properties.return_value = SimpleNamespace(metadata={"player": "player", "round": "2"})
    with patch("recordings.blob_for", return_value=blob) as lookup:
        validate_recording_refs("ROOM", "chain", "player", 2, [inherited, own], repo)
        lookup.assert_called_once_with("ROOM", "chain", own)
        blob.get_blob_properties.return_value.metadata["player"] = "other"
        with pytest.raises(ValueError, match="does not belong"):
            validate_recording_refs("ROOM", "chain", "player", 2, [own], repo)
