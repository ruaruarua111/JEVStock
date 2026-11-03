"""Review Git's actual deliverable list; never print matching credential values."""

import hashlib
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    listing = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=ROOT
    )
    files = sorted({p for p in listing.decode("utf-8").split("\0") if p})
    secret_file = ROOT / "runtime/local-token"
    local_secret = secret_file.read_bytes().strip() if secret_file.exists() else b""
    findings, manifest = [], []
    for name in files:
        path = ROOT / name
        content = path.read_bytes()
        manifest.append({"path": name, "bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()})
        if path.name in {"auth.json", ".env", "local-token"} or any(
            p in {".venv", ".cache", "models", "runtime"} for p in path.parts
        ):
            findings.append({"path": name, "reason": "excluded_path_present"})
        if len(content) > 10_000_000:
            findings.append({"path": name, "reason": "large_file"})
        if local_secret and local_secret in content:
            findings.append({"path": name, "reason": "local_service_credential"})
        if path.suffix not in {".png", ".jpg", ".zip"} and re.search(
            rb"sk-[A-Za-z0-9_-]{24,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|Bearer [A-Za-z0-9_-]{24,}",
            content,
        ):
            findings.append({"path": name, "reason": "credential_pattern"})
    result = {"passed": not findings, "files": len(files), "findings": findings, "manifest": manifest}
    output = ROOT / "runtime/acceptance/delivery-audit.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "manifest"}, ensure_ascii=False))
    raise SystemExit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
