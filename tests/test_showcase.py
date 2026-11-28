"""Offline media checks; run without the research-model conftest when editing the showcase."""

import hashlib
import json
from pathlib import Path

import pytest

from scripts.showcase import audio


@pytest.fixture
def narration(tmp_path):
    path = tmp_path / "intro.wav"
    path.write_bytes(audio.wav_bytes(bytes(audio.SAMPLE_RATE * 2)))
    audio.write_json(
        path.with_suffix(".json"),
        {"provider": "DeepSeek", "voice": "stella", "text": "Reviewed text.", "native_speed": True},
    )
    return path


def forbid_external_access(*args, **kwargs):
    pytest.fail("A cached operation tried to read credentials or create a network client")


def test_truncated_wav_is_rejected(narration):
    narration.write_bytes(narration.read_bytes()[:-2])
    with pytest.raises(audio.AudioError, match="Truncated WAV"):
        audio.validate_wav(narration)
    assert audio.cached_narration(narration, "Reviewed text.") is None


def test_deepseek_streaming_header_uses_actual_pcm_duration(narration):
    payload = bytearray(narration.read_bytes())
    payload[4:8] = b"\xff" * 4
    payload[40:44] = b"\xff" * 4
    narration.write_bytes(payload)
    with pytest.raises(audio.AudioError, match="Truncated WAV"):
        audio.validate_wav(narration)
    pcm, duration = audio.validate_wav(narration, allow_streaming=True)
    assert len(pcm) == audio.SAMPLE_RATE * 2
    assert duration == 1.0


@pytest.mark.parametrize("change", ["text", "voice", "wav"])
def test_narration_cache_rejects_changed_inputs(narration, change):
    metadata = audio.cached_narration(narration, "Reviewed text.")
    assert metadata["wav_sha256"] == audio.sha256(narration.read_bytes())
    expected_text = "Reviewed text."
    if change == "text":
        expected_text = "A revised script."
    elif change == "voice":
        metadata["voice"] = "another-voice"
        audio.write_json(narration.with_suffix(".json"), metadata)
    else:
        narration.write_bytes(audio.wav_bytes(b"\x01\x00" * audio.SAMPLE_RATE))
    assert audio.cached_narration(narration, expected_text) is None


def test_matching_cache_needs_no_key_or_network(narration, monkeypatch):
    monkeypatch.setattr(audio, "load_api_key", forbid_external_access)
    monkeypatch.setattr(audio.httpx, "Client", forbid_external_access)
    metadata = audio.cached_narration(narration, "Reviewed text.")
    assert metadata["duration"] == 1.0
    pcm, _ = audio.validate_wav(narration)
    cache = narration.with_name("intro-asr.json")
    audio.write_json(
        cache,
        {"schema_version": 1, "audio_sha256": audio.sha256(audio.wav_bytes(pcm)), "text": "Reviewed text."},
    )
    api = audio.DeepSeekAPI()
    assert audio.transcribe(api, pcm, cache) == "Reviewed text."
    assert api._client is None
    api.close()


@pytest.mark.parametrize("cache_kind", ["legacy", "changed_audio"])
def test_asr_does_not_reuse_unbound_or_changed_audio(narration, cache_kind, monkeypatch):
    monkeypatch.setattr(audio, "load_api_key", forbid_external_access)
    monkeypatch.setattr(audio.httpx, "Client", forbid_external_access)
    pcm, _ = audio.validate_wav(narration)
    cache = narration.with_name("intro-asr.json")
    value = {"text": "An obsolete transcript."}
    if cache_kind == "changed_audio":
        value.update(schema_version=1, audio_sha256=audio.sha256(audio.wav_bytes(pcm)))
        pcm = b"\x01\x00" * audio.SAMPLE_RATE
    audio.write_json(cache, value)
    api = audio.DeepSeekAPI(offline=True)
    with pytest.raises(audio.AudioError, match="Offline cache miss"):
        audio.transcribe(api, pcm, cache)
    assert api._client is None


@pytest.mark.parametrize("change", ["missing_hash", "changed_wav", "changed_text"])
def test_renderer_rejects_stale_alignment(tmp_path, monkeypatch, change):
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    from scripts.showcase import render

    scene = {"id": "intro", "lines": ["First.", "Second.", "Third."]}
    path = tmp_path / "deepseek-audio/stella/intro.wav"
    path.parent.mkdir(parents=True)
    path.write_bytes(audio.wav_bytes(bytes(audio.SAMPLE_RATE * 2)))
    record = {
        "id": "intro",
        "audio_sha256": audio.sha256(path.read_bytes()),
        "text": "".join(scene["lines"]),
    }
    if change == "missing_hash":
        del record["audio_sha256"]
    elif change == "changed_wav":
        path.write_bytes(audio.wav_bytes(b"\x01\x00" * audio.SAMPLE_RATE))
    else:
        record["text"] = "An earlier script."
    audio.write_json(tmp_path / "deepseek-stella-alignment.json", [record])
    monkeypatch.setattr(render, "OUT", tmp_path)
    monkeypatch.setattr(render, "STORY", [scene])
    monkeypatch.setattr(render.subprocess, "check_output", forbid_external_access)
    with pytest.raises(ValueError, match="Story changed" if change == "changed_text" else "Stale alignment"):
        render.prepare_deepseek()


def test_subtitle_times_read_bom_and_milliseconds(tmp_path):
    pytest.importorskip("numpy")
    from scripts.showcase.verify import subtitle_times

    path = tmp_path / "showcase.srt"
    path.write_text(
        "1\n00:00:00,350 --> 00:00:05,125\n第一句\n\n2\n01:02:03,004 --> 01:02:04,999\n第二句\n",
        encoding="utf-8-sig",
    )
    assert subtitle_times(path) == [(0.350, 5.125), (3723.004, 3724.999)]


def test_subtitle_times_reject_missing_intervals(tmp_path):
    pytest.importorskip("numpy")
    from scripts.showcase.verify import subtitle_times

    path: Path = tmp_path / "showcase.srt"
    path.write_text("A file without timed captions.", encoding="utf-8")
    with pytest.raises(ValueError, match="No subtitle entries"):
        subtitle_times(path)


@pytest.mark.parametrize("source_state", ["missing", "modified"])
def test_manifest_checks_recorded_revision_after_source_cleanup(tmp_path, monkeypatch, source_state):
    pytest.importorskip("numpy")
    from scripts.showcase import verify

    original = b"Original project documentation.\n"
    revision = "a" * 40
    if source_state == "modified":
        (tmp_path / "AGENTS.md").write_text("Local guidance.\n", encoding="utf-8")
    manifest = {
        "files": {},
        "sources": [{"path": "AGENTS.md", "sha256": hashlib.sha256(original).hexdigest()}],
        "source_commit": revision,
        "narration": {"voice_id": "stella"},
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(verify, "ROOT", tmp_path)

    def read_recorded_source(command, *, cwd):
        assert command == ["git", "show", f"{revision}:AGENTS.md"]
        assert cwd == tmp_path
        return original

    monkeypatch.setattr(verify.subprocess, "check_output", read_recorded_source)
    assert verify.verify_manifest(path) == manifest

    monkeypatch.setattr(
        verify.subprocess, "check_output", lambda *args, **kwargs: b"Wrong revision contents."
    )
    with pytest.raises(ValueError, match="Recorded source hash differs"):
        verify.verify_manifest(path)
