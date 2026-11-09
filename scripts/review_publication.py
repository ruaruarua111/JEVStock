"""Audit Git deliverables for local paths, secrets and broken Markdown links."""

import argparse
import hashlib
import json
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
TEXT_SUFFIXES = {".py", ".md", ".json", ".toml", ".txt", ".xml", ".sh", ".ps1", ".yml", ".yaml"}
PRIVATE_DIRS = {".venv", ".cache", "models", "runtime", ".codex", ".agents", ".aws", "node_modules"}
SECRET = re.compile(
    rb"sk-[A-Za-z0-9_-]{24,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|Bearer [A-Za-z0-9_-]{24,}"
)
LOCAL_PATH = re.compile(r"/mnt/[a-z]/[^\s\"']+|/(?:home|Users)/[^\s/]+/|(?<![\w/])[A-Za-z]:[/\\]")
MARKDOWN_LINK = re.compile(r"!?\[[^\]\n]*\]\((<[^>]+>|[^\s)]+)(?:\s+\"[^\"]*\")?\)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "runtime/publication-review.json")
    args = parser.parse_args()
    listing = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=ROOT
    )
    names = sorted({name for name in listing.decode("utf-8").split("\0") if name})
    # A tracked deletion is not part of the next working-tree snapshot.
    files = {name: ROOT / name for name in names if (ROOT / name).is_file()}
    deliverables = {path.resolve() for path in files.values()}
    token_path = ROOT / "runtime/local-token"
    local_token = token_path.read_bytes().strip() if token_path.exists() else b""
    findings, manifest = [], []
    link_count = 0
    for name, path in files.items():
        content = path.read_bytes()
        manifest.append({"path": name, "bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()})
        private_name = path.name in {"auth.json", ".env", "local-token"} or (
            path.name.startswith(".env.") and path.name != ".env.example"
        )
        if private_name or PRIVATE_DIRS.intersection(Path(name).parts) or name.startswith("data/local/"):
            findings.append({"path": name, "reason": "private_or_generated_file"})
        if path.suffix in {".pem", ".key", ".p12", ".pfx", ".sqlite", ".duckdb"}:
            findings.append({"path": name, "reason": "credential_or_database_file"})
        if len(content) > 10_000_000:
            findings.append({"path": name, "reason": "large_file"})
        if SECRET.search(content) or (local_token and local_token in content):
            findings.append({"path": name, "reason": "credential_pattern"})
        if path.suffix not in TEXT_SUFFIXES and path.name not in {".gitignore", ".gitattributes"}:
            continue
        text = content.decode("utf-8-sig")
        # Decode archived JSON so escaped Unicode and backslashes cannot hide paths.
        if path.suffix == ".json":
            text = json.dumps(json.loads(text), ensure_ascii=False)
        if LOCAL_PATH.search(text):
            findings.append({"path": name, "reason": "machine_absolute_path"})
        if path.suffix != ".md":
            continue
        for match in MARKDOWN_LINK.finditer(text):
            target = match.group(1).strip("<>")
            parts = urlsplit(target)
            if parts.scheme or parts.netloc or not parts.path:
                continue
            link_count += 1
            resolved = (path.parent / unquote(parts.path)).resolve()
            if not resolved.is_relative_to(ROOT.resolve()):
                findings.append({"path": name, "reason": "link_outside_repository", "target": target})
            elif resolved not in deliverables and not (
                resolved.is_dir() and any(p.is_relative_to(resolved) for p in deliverables)
            ):
                findings.append({"path": name, "reason": "link_missing_from_git", "target": target})
    result = {
        "checked_at": datetime.now(UTC).isoformat(),
        "passed": not findings,
        "files": len(files),
        "relative_links": link_count,
        "total_bytes": sum(row["bytes"] for row in manifest),
        "findings": findings,
        "manifest": manifest,
        "scope": "Current tracked and non-ignored working-tree files; no remote requests or Git history rewrite. Secret patterns are a screening check, not a proof that no secrets exist.",
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "manifest"}, ensure_ascii=False))
    raise SystemExit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
