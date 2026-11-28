"""Check showcase media, subtitle timing and the published source manifest."""

import argparse
import hashlib
import json
import re
import subprocess
from itertools import pairwise
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
DELIVERY = ROOT / "docs/demo/showcase"


def run(command: list[str]) -> bytes:
    result = subprocess.run(command, capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace"))
    return result.stdout


def subtitle_times(path: Path) -> list[tuple[float, float]]:
    def seconds(value: str) -> float:
        hours, minutes, rest = value.split(":")
        return int(hours) * 3600 + int(minutes) * 60 + float(rest.replace(",", "."))

    pairs = re.findall(
        r"([0-9]{2}:[0-9]{2}:[0-9]{2},[0-9]{3}) --> ([0-9]{2}:[0-9]{2}:[0-9]{2},[0-9]{3})",
        path.read_text(encoding="utf-8-sig"),
    )
    if not pairs:
        raise ValueError("No subtitle entries found")
    return [(seconds(start), seconds(end)) for start, end in pairs]


def verify_manifest(path: Path) -> dict:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    for item in manifest["files"].values():
        data = (ROOT / item["path"]).read_bytes()
        if len(data) != item["bytes"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError(f"Delivery hash differs: {item['path']}")
    for item in manifest["sources"]:
        source = ROOT / item["path"]
        data = source.read_bytes() if source.is_file() else None
        if data is not None and source.suffix in {".md", ".json"}:
            data = data.replace(b"\r\n", b"\n")
        if data is None or hashlib.sha256(data).hexdigest() != item["sha256"]:
            # Docs may be edited or removed after publication. Check the recorded
            # revision so a fresh clone can still verify the video's original source.
            revision = manifest.get("source_commit", "")
            if not re.fullmatch(r"[0-9a-f]{40}", revision):
                raise ValueError(f"Source hash differs: {item['path']}")
            data = subprocess.check_output(["git", "show", f"{revision}:{item['path']}"], cwd=ROOT)
            if hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise ValueError(f"Recorded source hash differs: {item['path']}")
    if manifest["narration"]["voice_id"] != "stella":
        raise ValueError("This delivery must use the reviewed stella female voice")
    return manifest


def inspect(video: Path, subtitle: Path, ffmpeg: str, ffprobe: str) -> dict:
    probe = json.loads(
        run([ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(video)])
    )
    visual = next(s for s in probe["streams"] if s["codec_type"] == "video")
    audio = next(s for s in probe["streams"] if s["codec_type"] == "audio")
    if (visual["width"], visual["height"], visual["codec_name"], visual["pix_fmt"]) != (
        1920,
        1080,
        "h264",
        "yuv420p",
    ) or audio["codec_name"] != "aac":
        raise ValueError("Expected 1080p H.264/yuv420p video with AAC narration")
    duration = float(visual["duration"])
    delta = abs(duration - float(audio["duration"]))
    if delta > 0.1:
        raise ValueError("Audio/video durations differ by more than 100 ms")
    decoded = subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(video), "-f", "null", "-"], capture_output=True, check=False
    )
    if decoded.returncode or decoded.stderr:
        raise ValueError("Full video decode failed: " + decoded.stderr.decode("utf-8", errors="replace"))
    times = subtitle_times(subtitle)
    if len(times) != 33 or any(not 0 <= start < end <= duration for start, end in times):
        raise ValueError("Expected 33 valid subtitle intervals within the video")
    if any(previous[1] > current[0] for previous, current in pairwise(times)):
        raise ValueError("Subtitles overlap")
    pcm = run(
        [ffmpeg, "-v", "error", "-i", str(video), "-vn", "-ar", "24000", "-ac", "1", "-f", "s16le", "pipe:1"]
    )
    samples = np.frombuffer(pcm, dtype="<i2").astype(float)
    peak = float(np.max(np.abs(samples)))
    rms = float(np.sqrt(np.mean(samples * samples)))
    if peak >= 32760 or rms < 300:
        raise ValueError("Narration is clipped or unexpectedly quiet")
    return {
        "duration_seconds": duration,
        "resolution": [visual["width"], visual["height"]],
        "fps": visual["r_frame_rate"],
        "video_codec": visual["codec_name"],
        "audio_codec": audio["codec_name"],
        "frames": int(visual["nb_frames"]),
        "audio_video_delta_seconds": delta,
        "complete_decode": "passed",
        "subtitles": len(times),
        "subtitle_timing": "passed",
        "narration_peak_dbfs": round(20 * np.log10(peak / 32768), 2),
        "narration_rms_dbfs": round(20 * np.log10(rms / 32768), 2),
        "clipped_samples": 0,
        "video_sha256": hashlib.sha256(video.read_bytes()).hexdigest(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--video", type=Path, default=DELIVERY / "showcase.mp4")
    parser.add_argument("--subtitle", type=Path)
    parser.add_argument("--manifest", type=Path, help="Also verify published file/source hashes")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    parser.add_argument("--output", type=Path, default=ROOT / "runtime/showcase-video/verification.json")
    parser.add_argument("--frames", action="store_true", help="Extract 12 frames for visual review")
    args = parser.parse_args()
    subtitle = args.subtitle or args.video.with_suffix(".srt")
    result = inspect(args.video, subtitle, args.ffmpeg, args.ffprobe)
    if args.manifest:
        verify_manifest(args.manifest)
        result["manifest_hashes"] = "passed"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.frames:
        folder = args.output.parent / "verification-frames"
        folder.mkdir(exist_ok=True)
        for index in range(12):
            time = result["duration_seconds"] * (index + 0.5) / 12
            run(
                [
                    args.ffmpeg,
                    "-v",
                    "error",
                    "-y",
                    "-ss",
                    str(time),
                    "-i",
                    str(args.video),
                    "-frames:v",
                    "1",
                    str(folder / f"{index:02d}.png"),
                ]
            )
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
