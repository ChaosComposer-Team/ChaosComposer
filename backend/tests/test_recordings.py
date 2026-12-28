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


def test_blob_service_client_is_cached(monkeypatch):
    import recordings

    recordings._blob_clients.clear()
    monkeypatch.setenv("RECORDINGS_BLOB_ENDPOINT", "https://exampleacct.blob.core.windows.net")
    monkeypatch.setenv("RECORDINGS_BLOB_CONTAINER", "recordings")
    monkeypatch.delenv("WEBSITE_SITE_NAME", raising=False)
    fake_client = Mock()
    with patch.object(recordings, "AzureCliCredential", return_value=Mock()) as cred_cls, \
         patch.object(recordings, "BlobServiceClient", return_value=fake_client) as client_cls:
        recordings.blob_for("K7QX9M", "c1", "a" * 32)
        recordings.blob_for("K7QX9M", "c2", "b" * 32)
        assert cred_cls.call_count == 1
        assert client_cls.call_count == 1
        assert fake_client.get_blob_client.call_count == 2
