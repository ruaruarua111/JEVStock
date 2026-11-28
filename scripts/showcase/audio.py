"""Synthesize the stella showcase narration and align its reviewed script.

The two commands send only the selected narration text or generated speech to
DeepSeek. ASR supplies timing clues; its transcript is not a factual verdict and
must not replace the reviewed subtitle text.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
import uuid
import wave
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
VOICE = "stella"
SAMPLE_RATE = 24_000
MAX_AUDIO_BYTES = 100 * 1024 * 1024
RETRY_STATUSES = {429, 503, 504}
TTS_URL = "https://api.deepseek.com/v1/tools/tts"
ASR_URL = "https://api.deepseek.com/v1/tools/asr"


class AudioError(RuntimeError):
    """A sanitized operation error that is safe to show at the command line."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.partial")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def read_story(path: Path) -> list[dict[str, Any]]:
    story = read_json(path)
    if not isinstance(story, list) or not story:
        raise AudioError("The storyboard must be a nonempty JSON array.")
    identifiers: set[str] = set()
    for scene in story:
        if not isinstance(scene, dict):
            raise AudioError("Each storyboard scene must be an object.")
        identifier = scene.get("id")
        lines = scene.get("lines")
        if not isinstance(identifier, str) or not re.fullmatch(r"[a-z][a-z0-9_-]*", identifier):
            raise AudioError("Scene IDs must use lowercase letters, digits, underscores or hyphens.")
        if identifier in identifiers:
            raise AudioError(f"Duplicate scene ID: {identifier}")
        identifiers.add(identifier)
        if (
            not isinstance(lines, list)
            or len(lines) != 3
            or any(not isinstance(x, str) or not x.strip() for x in lines)
        ):
            raise AudioError(f"Scene {identifier} must contain three nonempty narration lines.")
    return story


def spoken(text: str) -> str:
    """Clarify product names without changing the reviewed on-screen script."""
    return text.replace("JEVStock", "J E V Stock").replace("JEVDB", "J E V D B").replace("Laya", "拉雅")


def load_api_key() -> str:
    # This function is called only for an actual network request, never for cache checks.
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key:
        sys.path.insert(0, str(ROOT / "src"))
        try:
            from jevstock.provider_settings import ProviderSettings

            key = ProviderSettings().options("deepseek").get("api_key", "")
        except (ImportError, OSError, ValueError) as exc:
            raise AudioError("Cannot read the project's encrypted DeepSeek configuration.") from exc
    if not key:
        raise AudioError("Configure DeepSeek in the project settings or set DEEPSEEK_API_KEY.")
    if any(character.isspace() for character in key):
        raise AudioError("The configured DeepSeek key contains whitespace.")
    return key


class DeepSeekAPI:
    """Lazily open a client; offline and cached operations never read credentials."""

    def __init__(self, offline: bool = False):
        self.offline = offline
        self._client: httpx.Client | None = None

    @property
    def client(self) -> httpx.Client:
        if self.offline:
            raise AudioError(
                "Offline cache miss; run the explicit synth or align command with network access."
            )
        if self._client is None:
            self._client = httpx.Client(
                headers={"Authorization": f"Bearer {load_api_key()}"},
                trust_env=False,
                follow_redirects=False,
                timeout=httpx.Timeout(150, connect=20),
            )
        return self._client

    def close(self) -> None:
        if self._client is not None:
            self._client.close()


def validate_wav(path: Path, *, allow_streaming: bool = False) -> tuple[bytes, float]:
    """Validate PCM framing and duration, including DeepSeek's streaming WAV output."""
    if not path.is_file() or path.stat().st_size > MAX_AUDIO_BYTES:
        raise AudioError(f"Missing or oversized WAV: {path.name}")
    payload = path.read_bytes()
    try:
        with wave.open(io.BytesIO(payload), "rb") as source:
            if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, SAMPLE_RATE):
                raise AudioError(f"Expected 24 kHz, 16-bit mono PCM: {path.name}")
            declared_frames = source.getnframes()
            pcm = source.readframes(declared_frames)
    except (wave.Error, EOFError) as exc:
        raise AudioError(f"Invalid WAV: {path.name}") from exc
    if len(pcm) % 2 or not pcm:
        raise AudioError(f"Incomplete PCM frame in {path.name}")
    streaming_header = payload[:8] == b"RIFF\xff\xff\xff\xff" and payload[36:44] == b"data\xff\xff\xff\xff"
    if len(pcm) != declared_frames * 2 and not (allow_streaming and streaming_header):
        raise AudioError(f"Truncated WAV: {path.name}")
    duration = len(pcm) / (SAMPLE_RATE * 2)
    if not 1 <= duration <= 120:
        raise AudioError(f"Each narration paragraph must be between 1 and 120 seconds: {path.name}")
    return pcm, duration


def wav_bytes(pcm: bytes) -> bytes:
    stream = io.BytesIO()
    with wave.open(stream, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(SAMPLE_RATE)
        target.writeframes(pcm)
    return stream.getvalue()


def cached_narration(path: Path, text: str) -> dict[str, Any] | None:
    metadata = read_json(path.with_suffix(".json"))
    if not isinstance(metadata, dict):
        return None
    if (
        metadata.get("provider") != "DeepSeek"
        or metadata.get("voice") != VOICE
        or metadata.get("text") != text
        or not metadata.get("native_speed")
    ):
        return None
    try:
        _, duration = validate_wav(path, allow_streaming=True)
    except AudioError:
        return None
    audio_hash = sha256(path.read_bytes())
    if metadata.get("wav_sha256") not in (None, audio_hash):
        return None
    # Migrate only matching legacy TTS metadata with a valid WAV; ASR has no such exception.
    metadata.update(schema_version=1, provider="DeepSeek", duration=duration, wav_sha256=audio_hash)
    write_json(path.with_suffix(".json"), metadata)
    return metadata


def synthesize(api: DeepSeekAPI, text: str, path: Path) -> dict[str, Any]:
    billing_characters = sum(2 if "\u4e00" <= char <= "\u9fff" else 1 for char in text)
    payload = {"text": text, "voice_id": VOICE, "format": "wav", "filter_markdown": False}
    if billing_characters > 10_000 or len(json.dumps(payload).encode("utf-8")) > 65_536:
        raise AudioError(f"Narration exceeds the TTS request limit: {path.stem}")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.partial")
    try:
        for attempt in range(3):
            try:
                with api.client.stream("POST", TTS_URL, json=payload) as response:
                    if response.status_code != 200:
                        if response.status_code in RETRY_STATUSES and attempt < 2:
                            time.sleep(2 + attempt * 2)
                            continue
                        raise AudioError(f"DeepSeek TTS returned HTTP {response.status_code}.")
                    if response.headers.get("content-type", "").split(";")[0] != "audio/wav":
                        raise AudioError("DeepSeek TTS did not return a WAV response.")
                    written = 0
                    with temporary.open("wb") as target:
                        for chunk in response.iter_bytes():
                            written += len(chunk)
                            if written > MAX_AUDIO_BYTES:
                                raise AudioError("DeepSeek TTS response exceeded the audio size limit.")
                            target.write(chunk)
                    expected = response.headers.get("content-length")
                    if expected is not None and (not expected.isdecimal() or int(expected) != written):
                        raise AudioError("DeepSeek TTS response ended before its declared content length.")
                # A clean HTTP completion is required before accepting a streaming WAV header.
                pcm, duration = validate_wav(temporary, allow_streaming=True)
                temporary.write_bytes(wav_bytes(pcm))
                metadata = {
                    "schema_version": 1,
                    "provider": "DeepSeek",
                    "voice": VOICE,
                    "text": text,
                    "native_speed": True,
                    "duration": duration,
                    "wav_sha256": sha256(temporary.read_bytes()),
                }
                temporary.replace(path)
                write_json(path.with_suffix(".json"), metadata)
                return metadata
            except httpx.HTTPError as exc:
                if attempt == 2:
                    raise AudioError(f"DeepSeek TTS connection failed ({type(exc).__name__}).") from None
                time.sleep(2 + attempt * 2)
        raise AudioError("DeepSeek TTS exhausted its retries.")
    finally:
        temporary.unlink(missing_ok=True)


def transcribe(api: DeepSeekAPI, pcm: bytes, cache: Path) -> str:
    payload = wav_bytes(pcm)
    if len(payload) > 8 * 1024 * 1024 or len(pcm) > 120 * SAMPLE_RATE * 2:
        raise AudioError("ASR input exceeds 8 MiB or 120 seconds.")
    audio_hash = sha256(payload)
    cached = read_json(cache)
    if (
        isinstance(cached, dict)
        and cached.get("schema_version") == 1
        and cached.get("audio_sha256") == audio_hash
        and isinstance(cached.get("text"), str)
        and cached["text"].strip()
    ):
        return cached["text"]
    for attempt in range(3):
        try:
            response = api.client.post(ASR_URL, files={"file": ("speech.wav", payload, "audio/wav")})
            if response.status_code != 200:
                if response.status_code in RETRY_STATUSES and attempt < 2:
                    time.sleep(2 + attempt * 2)
                    continue
                raise AudioError(f"DeepSeek ASR returned HTTP {response.status_code}.")
            try:
                result = response.json()
            except ValueError as exc:
                raise AudioError("DeepSeek ASR returned invalid JSON.") from exc
            if (
                not isinstance(result, dict)
                or not isinstance(result.get("text"), str)
                or not result["text"].strip()
            ):
                raise AudioError("DeepSeek ASR returned no transcript.")
            write_json(
                cache,
                {
                    "schema_version": 1,
                    "provider": "DeepSeek ASR",
                    "audio_sha256": audio_hash,
                    "text": result["text"],
                    "duration_ms": result.get("duration_ms"),
                },
            )
            return result["text"]
        except httpx.HTTPError as exc:
            if attempt == 2:
                raise AudioError(f"DeepSeek ASR connection failed ({type(exc).__name__}).") from None
            time.sleep(2 + attempt * 2)
    raise AudioError("DeepSeek ASR exhausted its retries.")


def timing_text(text: str) -> str:
    # Numerals are normalized only to find pauses, not to establish factual correctness.
    text = re.sub(r"[零〇一二两三四五六七八九十百千万亿点\d.]+", "#", text.lower())
    return re.sub(r"[^a-z\u4e00-\u9fff#]", "", text)


def find_pauses(path: Path, ffmpeg: str) -> list[dict[str, float]]:
    try:
        result = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-i",
                str(path),
                "-af",
                "silencedetect=noise=-35dB:d=0.18",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            check=False,
            text=True,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AudioError("Cannot run FFmpeg silence detection; check --ffmpeg.") from exc
    if result.returncode:
        raise AudioError(f"FFmpeg could not decode narration: {path.name}")
    pauses: list[dict[str, float]] = []
    start = None
    for line in result.stderr.splitlines():
        match = re.search(r"silence_start: ([0-9.]+)", line)
        if match:
            start = float(match.group(1))
        match = re.search(r"silence_end: ([0-9.]+)", line)
        if match and start is not None:
            end = float(match.group(1))
            pauses.append({"start": start, "end": end, "mid": (start + end) / 2})
            start = None
    return pauses


def align_scene(api: DeepSeekAPI, scene: dict[str, Any], folder: Path, ffmpeg: str) -> dict[str, Any]:
    identifier = scene["id"]
    path = folder / f"{identifier}.wav"
    text = "".join(spoken(line) for line in scene["lines"])
    if cached_narration(path, text) is None:
        raise AudioError(f"Missing or mismatched narration for {identifier}; run synth first.")
    pcm, duration = validate_wav(path, allow_streaming=True)
    pauses = find_pauses(path, ffmpeg)
    transcript = transcribe(api, pcm, folder / f"{identifier}-asr.json")
    total = sum(len(timing_text(line)) for line in scene["lines"])
    if not total:
        raise AudioError(f"Cannot align a scene with no recognizable characters: {identifier}")
    cuts: list[dict[str, Any]] = []
    trials = []
    for index in range(2):
        target = "".join(scene["lines"][: index + 1])
        expected = duration * len(timing_text(target)) / total
        candidates = sorted(
            [
                pause
                for pause in pauses
                if 1 < pause["mid"] < duration - 1 and (not cuts or pause["mid"] > cuts[-1]["mid"] + 1)
            ],
            key=lambda pause: abs(pause["mid"] - expected),
        )
        best = None
        for pause in candidates[:5]:
            prefix_pcm = pcm[: round(pause["mid"] * SAMPLE_RATE) * 2]
            cache = folder / f"{identifier}-prefix-{pause['mid']:.3f}.json"
            prefix = transcribe(api, prefix_pcm, cache)
            similarity = SequenceMatcher(None, timing_text(target), timing_text(prefix)).ratio()
            candidate = {**pause, "similarity": similarity, "transcript": prefix, "target": target}
            trials.append(candidate)
            if best is None or similarity > best["similarity"]:
                best = candidate
            if similarity >= 0.97:
                break
        if best is None or best["similarity"] < 0.78:
            raise AudioError(f"Sentence boundary needs manual review: {identifier}, line {index + 1}.")
        cuts.append(best)
    return {
        "id": identifier,
        "voice": VOICE,
        "audio_sha256": sha256(path.read_bytes()),
        "text": text,
        "text_sha256": sha256(text.encode("utf-8")),
        "duration": duration,
        "cuts": cuts,
        "transcript": transcript,
        "trials": trials,
        "review_note": "ASR and normalized similarity locate sentence pauses; review factual numbers separately.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("synth", "align"))
    parser.add_argument("--story", type=Path, default=ROOT / "docs/demo/showcase/storyboard.json")
    parser.add_argument("--workspace", type=Path, default=ROOT / "runtime/showcase-video")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument(
        "--offline", action="store_true", help="Require validated caches; never read a key or connect."
    )
    args = parser.parse_args()
    api = DeepSeekAPI(offline=args.offline)
    try:
        story = read_story(args.story)
        folder = args.workspace / "deepseek-audio" / VOICE
        folder.mkdir(parents=True, exist_ok=True)
        reports = []
        for scene in story:
            if args.command == "synth":
                text = "".join(spoken(line) for line in scene["lines"])
                path = folder / f"{scene['id']}.wav"
                cached = cached_narration(path, text)
                metadata = cached or synthesize(api, text, path)
                print(f"{'Reused' if cached else 'Synthesized'} {scene['id']}: {metadata['duration']:.2f}s")
            else:
                report = align_scene(api, scene, folder, args.ffmpeg)
                reports.append(report)
                print(f"Aligned {scene['id']}: {[round(cut['mid'], 3) for cut in report['cuts']]}")
        if args.command == "align":
            # Publish the report only when every selected paragraph has succeeded.
            write_json(args.workspace / "deepseek-stella-alignment.json", reports)
        return 0
    except (AudioError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        api.close()


if __name__ == "__main__":
    raise SystemExit(main())
