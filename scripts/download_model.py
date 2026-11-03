"""Cross-platform download from the pinned official Hub revision, with LFS SHA256 verification."""

import json
import sys
import time
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from jevstock.config import MODEL_REPO, MODEL_REVISION, ROOT


def main():
    folder = ROOT / "models" / "laya-multilingual"
    folder.mkdir(parents=True, exist_ok=True)
    url = f"https://huggingface.co/api/models/{MODEL_REPO}/revision/{MODEL_REVISION}?blobs=true"
    with urlopen(url, timeout=60) as response:
        metadata = json.load(response)
    if metadata["sha"] != MODEL_REVISION:
        raise RuntimeError("Hub revision does not match pinned commit")
    allowed = {
        "config.json",
        "encoder/config.json",
        "rl_agent_config.json",
        "tokenizer/tokenizer.json",
        "tokenizer/tokenizer_config.json",
        "model.safetensors",
        "README.md",
    }
    siblings = {f["rfilename"]: f for f in metadata["siblings"]}
    hashes = {}
    for name in sorted(allowed):
        info = siblings[name]
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        expected = info.get("lfs", {}).get("sha256")

        def digest(path):
            hasher = sha256()
            with path.open("rb") as file:
                for chunk in iter(lambda: file.read(1024 * 1024), b""):
                    hasher.update(chunk)
            return hasher.hexdigest()

        if target.exists() and expected and digest(target) == expected:
            hashes[name] = expected
            print(f"Verified existing {name}", flush=True)
            continue
        partial = target.with_suffix(target.suffix + ".partial")
        for attempt in range(3):
            try:
                with (
                    urlopen(
                        f"https://huggingface.co/{MODEL_REPO}/resolve/{MODEL_REVISION}/{name}", timeout=120
                    ) as response,
                    partial.open("wb") as output,
                ):
                    size, last = 0, time.monotonic()
                    for chunk in iter(lambda: response.read(1024 * 1024), b""):
                        output.write(chunk)
                        size += len(chunk)
                        if time.monotonic() - last >= 10:
                            print(f"{name}: {size / 1024**2:.1f} MiB", flush=True)
                            last = time.monotonic()
                actual = digest(partial)
                if expected and actual != expected:
                    raise RuntimeError(f"LFS SHA256 mismatch for {name}")
                if info.get("size") is not None and partial.stat().st_size != info["size"]:
                    raise RuntimeError(f"size mismatch for {name}")
                partial.replace(target)
                hashes[name] = actual
                print(f"Downloaded and verified {name}", flush=True)
                break
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(2)
    (folder / "jevstock-manifest.json").write_text(
        json.dumps(
            {
                "repo": MODEL_REPO,
                "revision": MODEL_REVISION,
                "license": "Apache-2.0",
                "sha256": hashes,
                "weight_digest_verified_against": "Hugging Face pinned revision LFS SHA256",
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Ready: {folder}", flush=True)


if __name__ == "__main__":
    main()
