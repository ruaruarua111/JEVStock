from __future__ import annotations

import argparse
import json
import os
import platform
import secrets
import subprocess
import sys
from datetime import date
from hashlib import sha256
from pathlib import Path

from .config import MODEL_REPO, MODEL_REVISION, ROOT, codex_options, settings
from .data import demo_snapshot, load_snapshot, write_snapshot
from .evaluation_data import STUDY_DESCRIPTIONS, STUDY_ID, build_labels, load_study, prepare_study


def init_token() -> str:
    path = ROOT / "runtime" / "local-token"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as file:
            file.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    return path.read_text(encoding="utf-8").strip()


def download_model():
    folder = ROOT / "models" / "laya-multilingual"
    manifest_path = folder / "jevstock-manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if (
            manifest.get("revision") == MODEL_REVISION
            and manifest.get("repo") == MODEL_REPO
            and all((folder / name).exists() for name in manifest["sha256"])
        ):
            digest = sha256()
            with (folder / "model.safetensors").open("rb") as file:
                for chunk in iter(lambda: file.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() == manifest["sha256"]["model.safetensors"]:
                print("固定版本的本地权重已经存在且 SHA256 校验通过，无需联网下载")
                return
    os.environ.setdefault("HF_HOME", str(ROOT / ".cache" / "huggingface"))
    from huggingface_hub import snapshot_download

    snapshot_download(
        MODEL_REPO,
        revision=MODEL_REVISION,
        local_dir=folder,
        allow_patterns=["*.json", "*.safetensors", "README.md"],
        max_workers=3,
    )
    hashes = {}
    for path in sorted(folder.rglob("*")):
        if path.is_file() and ".cache" not in path.parts and path.name != "jevstock-manifest.json":
            digest = sha256()
            with path.open("rb") as file:
                for chunk in iter(lambda: file.read(1024 * 1024), b""):
                    digest.update(chunk)
            hashes[str(path.relative_to(folder))] = digest.hexdigest()
    (folder / "jevstock-manifest.json").write_text(
        json.dumps(
            {"repo": MODEL_REPO, "revision": MODEL_REVISION, "license": "Apache-2.0", "sha256": hashes},
            indent=2,
        ),
        encoding="utf-8",
    )
    print(json.dumps({"downloaded": str(folder), "revision": MODEL_REVISION, "files": len(hashes)}))


def doctor():
    from .models import discover_codex

    report = {"python": sys.version.split()[0], "platform": platform.platform(), "root": str(ROOT)}
    try:
        import jevdb

        con = jevdb.connect()
        report["duckdb"] = con.sql("SELECT version()").fetchone()[0]
        con.execute("SELECT * FROM jevdb_stats()")
        report["jevdb_native"] = "ok"
        con.close()
    except Exception as exc:  # noqa: BLE001 -- diagnostics must report native loader failures too
        report["jevdb_native"] = type(exc).__name__ + ": " + str(exc)[:200]
    exe = discover_codex()
    report["codex_binary"] = exe
    report["project_codex"] = codex_options()
    if exe:
        try:
            process = subprocess.run(
                [exe, "login", "status"], capture_output=True, text=True, timeout=20, check=False
            )
            text = process.stdout + process.stderr
            report["codex_login"] = (
                "ChatGPT" if process.returncode == 0 and "ChatGPT" in text else "not_verified"
            )
        except (OSError, subprocess.TimeoutExpired):
            report["codex_login"] = "unavailable"
    report["laya_downloaded"] = (ROOT / "models" / "laya-multilingual" / "jevstock-manifest.json").exists()
    print(json.dumps(report, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description="JEVDB 回购研究与模拟交易")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor")
    sub.add_parser("stop")
    sub.add_parser("download-model")
    sub.add_parser("init-demo")
    evaluation = sub.add_parser("prepare-evaluation", help="准备真实公告和配对标注")
    evaluation.add_argument("--study", choices=STUDY_DESCRIPTIONS, default=STUDY_ID, help="选择公告数据集")
    evaluation.add_argument("--refresh", action="store_true", help="重新下载与核对已登记的 PDF")
    screening = sub.add_parser("audit-evaluation", help="运行真实公告的 JEVDB 筛选评测")
    screening.add_argument("--study", choices=STUDY_DESCRIPTIONS, default=STUDY_ID, help="选择公告数据集")
    screen_modes = screening.add_mutually_exclusive_group()
    screen_modes.add_argument("--replay", action="store_true", help="对照从正文识别方案的回放规则")
    screen_modes.add_argument("--all-cutoffs", action="store_true", help="对照所有已登记截至日的两种筛选")
    screening.add_argument("--as-of", type=date.fromisoformat, help="选择已登记的截至日，默认使用最晚日期")
    screening.add_argument("--output", type=Path)
    serve = sub.add_parser("serve")
    serve.add_argument("--profile", choices=["fixture", "live"], default="fixture")
    serve.add_argument("--port", type=int, default=8765)
    validate = sub.add_parser("validate")
    validate.add_argument("snapshot", type=Path)
    decisions = sub.add_parser("audit-decisions", help="评测真实公告的方案归属决策")
    decisions.add_argument("--study", choices=STUDY_DESCRIPTIONS, default=STUDY_ID)
    decisions.add_argument("--as-of", type=date.fromisoformat, help="已登记的截止日，默认使用最晚日期")
    decisions.add_argument("--output", type=Path)
    research = sub.add_parser("research")
    research.add_argument("--snapshot", type=Path, default=ROOT / "data" / "demo" / "snapshot.json")
    research.add_argument("--as-of", type=date.fromisoformat, default=date(2026, 10, 14))
    research.add_argument("--symbols", default="600100,600101,600102")
    research.add_argument("--request", default="整理所选公司的回购计划及其最新进展，并列出证据")
    research.add_argument("--mode", choices=["fast", "slow", "cascade", "full"], default="full")
    benchmark = sub.add_parser("benchmark")
    benchmark.add_argument("--snapshot", type=Path, default=ROOT / "data" / "demo" / "snapshot.json")
    benchmark.add_argument("--as-of", type=date.fromisoformat, default=date(2026, 10, 15))
    benchmark.add_argument("--repeats", type=int, default=2)
    benchmark.add_argument("--labels", type=Path)
    benchmark.add_argument("--output", type=Path)
    calibrate = sub.add_parser("calibrate")
    calibrate.add_argument("--observations", type=Path, required=True)
    calibrate.add_argument("--output", type=Path, required=True)
    probabilities = sub.add_parser("probabilities")
    probabilities.add_argument("--snapshot", type=Path, required=True)
    probabilities.add_argument("--as-of", type=date.fromisoformat, required=True)
    probabilities.add_argument("--output", type=Path, required=True)
    csv_import = sub.add_parser("import-csv")
    for option in ["manifest", "announcements", "bars", "output"]:
        csv_import.add_argument("--" + option, type=Path, required=True)
    announcement = sub.add_parser("fetch-announcement")
    announcement.add_argument("--url", required=True)
    announcement.add_argument("--metadata", required=True, type=Path)
    announcement.add_argument("--output", required=True, type=Path)
    quotes = sub.add_parser("fetch-quotes")
    quotes.add_argument("--symbol", required=True)
    quotes.add_argument("--start", required=True, type=date.fromisoformat)
    quotes.add_argument("--end", required=True, type=date.fromisoformat)
    quotes.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "doctor":
        doctor()
    elif args.command == "stop":
        from .lifecycle import stop_services

        print(json.dumps({"stopped_project_services": stop_services()}))
    elif args.command == "download-model":
        download_model()
    elif args.command == "init-demo":
        init_token()
        write_snapshot(demo_snapshot(), ROOT / "data" / "demo" / "snapshot.json")
        print("已生成明确标注为合成数据的演示快照")
    elif args.command == "prepare-evaluation":
        result = prepare_study(ROOT, study_id=args.study, refresh=args.refresh)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "audit-evaluation":
        from .evaluation_timeline import audit_screening_timeline
        from .pruning_evaluation import audit_pruning
        from .repurchase_replay import audit_source_replay

        if args.all_cutoffs and args.as_of is not None:
            screening.error("--all-cutoffs 与 --as-of 只能选一个")
        manifest, snapshot = load_study(ROOT, args.study)
        if args.all_cutoffs:
            report = audit_screening_timeline(manifest, snapshot)
        else:
            as_of = args.as_of or manifest.cutoffs[-1]
            labels = build_labels(manifest, snapshot, as_of)
            audit = audit_source_replay if args.replay else audit_pruning
            report = audit(snapshot, as_of, labels)
        output = json.dumps(report, ensure_ascii=False, indent=2)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(output, encoding="utf-8")
        print(output)
    elif args.command == "serve":
        import uvicorn

        from .server import create_app

        uvicorn.run(
            create_app(args.profile, init_token()), host="127.0.0.1", port=args.port, access_log=False
        )
    elif args.command == "validate":
        snapshot = load_snapshot(args.snapshot)
        print(
            json.dumps({"valid": True, "id": snapshot.id, "kind": snapshot.kind, "sha256": snapshot.digest})
        )
    elif args.command == "audit-decisions":
        from .decision_audit import audit_decisions

        manifest, snapshot = load_study(ROOT, args.study)
        as_of = args.as_of or manifest.cutoffs[-1]
        labels = build_labels(manifest, snapshot, as_of)
        report = json.dumps(audit_decisions(snapshot, as_of, labels), ensure_ascii=False, indent=2)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(report, encoding="utf-8")
        print(report)
    elif args.command == "research":
        from .research import ResearchEngine, compile_task

        snapshot = load_snapshot(args.snapshot)
        task = compile_task(args.request, args.symbols.split(","), args.as_of, snapshot)
        result = ResearchEngine(settings()).run(snapshot, task, args.mode)
        print(
            json.dumps(
                {
                    "run": result["id"],
                    "status": result["status"],
                    "events": len(result["events"]),
                    "error": result.get("error"),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        if result["status"] == "failed":
            raise SystemExit(1)
    elif args.command == "benchmark":
        from .experiments import benchmark

        result = benchmark(load_snapshot(args.snapshot), settings(), args.as_of, args.repeats, args.labels)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if any(r["status"] == "failed" for r in result["results"]):
            raise SystemExit(1)
    elif args.command == "import-csv":
        from .ingest import import_csv

        snapshot = import_csv(args.manifest, args.announcements, args.bars, args.output)
        print(f"已验证 {snapshot.id}: {snapshot.digest}")
    elif args.command == "calibrate":
        from .experiments import calibrate_file

        print(json.dumps(calibrate_file(args.observations, args.output), ensure_ascii=False, indent=2))
    elif args.command == "probabilities":
        from .experiments import collect_probabilities

        print(
            json.dumps(
                collect_probabilities(load_snapshot(args.snapshot), settings(), args.as_of, args.output),
                ensure_ascii=False,
                indent=2,
            )
        )
    elif args.command == "fetch-announcement":
        from .ingest import fetch_announcement

        result = fetch_announcement(
            args.url, json.loads(args.metadata.read_text(encoding="utf-8")), ROOT / "data" / "local" / "raw"
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        print(f"公告提取状态：{result.extraction}")
    elif args.command == "fetch-quotes":
        from .ingest import fetch_akshare_bars

        print(f"已暂存 {fetch_akshare_bars(args.symbol, args.start, args.end, args.output)} 条待核验行情")


if __name__ == "__main__":
    main()
