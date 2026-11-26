from __future__ import annotations

import argparse
import json
import os
import platform
import secrets
import subprocess
import sys
from dataclasses import replace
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
    web = sub.add_parser("web", help="启动异步 HTML 网页，不加载模型")
    web.add_argument("--port", type=int, default=8501)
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
    api = sub.add_parser("api", help="启动独立业务接口，模型服务仍使用 serve 命令")
    api.add_argument("--port", type=int, default=8000)
    api.add_argument(
        "--profile", choices=["fixture", "live"], default=os.environ.get("JEVSTOCK_PROFILE", "fixture")
    )
    datasets = sub.add_parser("datasets", help="通过业务 API 列出资料与内容版本")
    datasets.add_argument("--full", action="store_true", help="展开全部交易日与能力字段")
    jobs = sub.add_parser("job", help="读取或等待后台任务")
    jobs.add_argument("id")
    jobs.add_argument("--wait", action="store_true")
    jobs.add_argument("--cancel", action="store_true", help="取消排队或正在运行的任务")
    collect = sub.add_parser("collect", help="按证券池与日期定向联网获取资料")
    collect.add_argument("--symbols", required=True)
    collect.add_argument("--start", type=date.fromisoformat, required=True)
    collect.add_argument("--end", type=date.fromisoformat, required=True)
    collect.add_argument("--lookback-days", type=int, default=400)
    collect.add_argument("--warmup-sessions", type=int, default=21)
    collect.add_argument("--wait", action="store_true")
    collect.add_argument("--output", type=Path)
    for name in ("decide", "backtest"):
        operation = sub.add_parser(
            name, help="通过业务 API 生成建议" if name == "decide" else "逐日策略历史对照"
        )
        operation.add_argument("--dataset", required=True, help="datasets 返回的内容 SHA256 或唯一资料 ID")
        operation.add_argument("--symbols", help="逗号分隔证券代码，省略时读取资料公司池")
        operation.add_argument("--cash", default="100000.00")
        operation.add_argument("--params", type=Path, help="可选策略参数 JSON")
        operation.add_argument("--risk-budget", type=float, help="日波动预算比例，例如 0.001 表示 0.1%%")
        operation.add_argument(
            "--price-only", action="store_true", help="明确不使用公告条件，也不调用研究模型"
        )
        operation.add_argument("--output", type=Path)
        operation.add_argument(
            "--ai-review",
            action="store_true",
            help="可选 DeepSeek 入场复核；不修改规则数量与风控，回测增加独立 AI 对照组",
        )
        if name == "decide":
            operation.add_argument("--as-of", type=date.fromisoformat, required=True)
            operation.add_argument("--research-id")
            operation.add_argument("--account")
        else:
            operation.add_argument("--start", type=date.fromisoformat, required=True)
            operation.add_argument("--end", type=date.fromisoformat, required=True)
            operation.add_argument("--wait", action="store_true")
            operation.add_argument("--research-from", help="明确沿用同资料上一次回测的研究，不重新调用模型")
            operation.add_argument(
                "--research-provider",
                choices=["codex", "codex_deep", "deepseek", "auto"],
                default="codex",
            )
            operation.add_argument("--research-inference", choices=["cascade", "direct"], default="cascade")
    validate = sub.add_parser("validate")
    validate.add_argument("snapshot", type=Path)
    decisions = sub.add_parser("audit-decisions", help="评测真实公告的方案归属决策")
    decisions.add_argument("--study", choices=STUDY_DESCRIPTIONS, default=STUDY_ID)
    decisions.add_argument("--as-of", type=date.fromisoformat, help="已登记的截止日，默认使用最晚日期")
    decisions.add_argument("--output", type=Path)
    research = sub.add_parser("research")
    research.add_argument("--profile", choices=["fixture", "live"], help="显式指定模式，优先于本终端环境变量")
    research_source = research.add_mutually_exclusive_group(required=True)
    research_source.add_argument("--snapshot", type=Path, help="兼容入口：直接研究本地文件，不经过业务队列")
    research_source.add_argument("--dataset", help="推荐：通过业务 API 的统一队列研究资料")
    research.add_argument("--as-of", type=date.fromisoformat, required=True)
    research.add_argument("--symbols", help="省略时使用所选快照中的公司")
    research.add_argument("--request", default="整理所选公司的回购计划及其最新进展，并列出证据")
    research.add_argument("--mode", choices=["fast", "slow", "cascade", "full"], default="full")
    research.add_argument(
        "--provider",
        choices=["codex", "codex_deep", "deepseek", "auto"],
        default="codex",
        help="codex 保留原配置；codex_deep 使用 high；deepseek 使用 Flash；auto 使用已启用核验池",
    )
    research.add_argument("--wait", action="store_true", help="等待 API 后台任务完成")
    research.add_argument(
        "--inference",
        choices=["cascade", "direct"],
        default="cascade",
        help="direct 由 JEVDB 直接调用核验器，仍保留 full 键筛选",
    )
    research.add_argument("--output", type=Path, help="保存 API 研究结果")
    benchmark = sub.add_parser("benchmark")
    benchmark.add_argument("--snapshot", type=Path, required=True)
    benchmark.add_argument("--as-of", type=date.fromisoformat, required=True)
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
    if args.command in {"datasets", "job", "collect", "decide", "backtest"} or (
        args.command == "research" and args.dataset
    ):
        import uuid

        from .api_client import APIClient

        client = APIClient(settings())
        if args.command == "research" and args.profile and client.get("/health")["profile"] != args.profile:
            parser.error("业务 API 的模式与 --profile 不同，请先重启为同一模式")

        def waiting(row):
            current = row.get("model_activity", {}).get("current") or {}
            print(
                json.dumps(
                    {k: row[k] for k in ("id", "status", "stage", "processed", "total")}
                    | {k: current[k] for k in ("provider", "phase", "items", "retry_count") if k in current}
                ),
                file=sys.stderr,
            )

        if args.command == "datasets":
            result = client.get("/datasets")
            if not args.full:
                result["datasets"] = [
                    {
                        "id": row["id"],
                        "key": row["key"],
                        "kind": row["kind"],
                        "companies": row["companies"],
                        "first_session": row["sessions"][0],
                        "last_session": row["sessions"][-1],
                        "announcements": row["announcement_count"],
                        "price_rows": row["bar_counts"],
                        "unreviewed_bars": row["unreviewed_bars"],
                        "warnings": row["warnings"],
                    }
                    for row in result["datasets"]
                ]
        elif args.command == "job":
            if args.wait and args.cancel:
                parser.error("--wait 不与 --cancel 同用")
            result = (
                client.post(f"/jobs/{args.id}/cancel", {})
                if args.cancel
                else client.wait(args.id, waiting)
                if args.wait
                else client.get(f"/jobs/{args.id}")
            )
        elif args.command == "collect":
            result = client.post(
                "/collections",
                {
                    "symbols": args.symbols.split(","),
                    "start": str(args.start),
                    "end": str(args.end),
                    "lookback_days": args.lookback_days,
                    "warmup_sessions": args.warmup_sessions,
                    "request_key": uuid.uuid4().hex,
                },
            )
            if args.wait:
                result = client.wait(result["id"], waiting)
        elif args.command == "research":
            info = client.get(f"/datasets/{args.dataset}")["summary"]
            result = client.post(
                "/research-runs",
                {
                    "dataset_key": info["key"],
                    "symbols": args.symbols.split(",")
                    if args.symbols
                    else [c["symbol"] for c in info["companies"]],
                    "as_of": str(args.as_of),
                    "mode": args.mode,
                    "provider": args.provider,
                    "inference": args.inference,
                    "request": args.request,
                    "request_key": uuid.uuid4().hex,
                },
            )
            if args.wait:
                result = client.wait(result["id"], waiting)
                if result["status"] == "succeeded":
                    result = result["result"]
        else:
            info = client.get(f"/datasets/{args.dataset}")["summary"]
            payload = {
                "dataset_key": info["key"],
                "symbols": args.symbols.split(",")
                if args.symbols
                else [c["symbol"] for c in info["companies"]],
                "cash": args.cash,
            }
            if args.params:
                payload["params"] = json.loads(args.params.read_text(encoding="utf-8"))
            if args.risk_budget is not None:
                payload["params"] = payload.get("params") or client.get("/health")["strategy"]
                payload["params"]["daily_risk_budget"] = args.risk_budget
            if args.command == "decide":
                if args.ai_review and args.price_only:
                    parser.error("--ai-review 需要公告，不与 --price-only 同用")
                payload.update(
                    as_of=str(args.as_of),
                    research_id=args.research_id,
                    account_id=args.account,
                    use_events=not args.price_only,
                    ai_review="deepseek" if args.ai_review else "none",
                )
                if args.ai_review:
                    payload["request_key"] = uuid.uuid4().hex
                    result = client.post("/decision-jobs", payload)
                    result = client.wait(result["id"], waiting)
                    if result["status"] == "succeeded":
                        result = result["result"]
                else:
                    result = client.post("/decision-runs", payload)
            else:
                if args.price_only and args.research_from:
                    parser.error("--price-only 不与 --research-from 同用")
                if args.ai_review and args.price_only:
                    parser.error("--ai-review 需要公告，不与 --price-only 同用")
                payload.update(
                    start=str(args.start),
                    end=str(args.end),
                    with_events=not args.price_only,
                    research_from=args.research_from,
                    ai_review=args.ai_review,
                    research_provider=args.research_provider,
                    research_inference=args.research_inference,
                    request_key=uuid.uuid4().hex,
                )
                result = client.post("/backtests", payload)
                if args.wait:
                    result = client.wait(result["id"], waiting)
                    if result["status"] == "succeeded":
                        result = client.get(f"/backtests/{result['result']['backtest_id']}")
        output = json.dumps(result, ensure_ascii=False, indent=2)
        if getattr(args, "output", None):
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(output, encoding="utf-8")
            printed = {
                "output": str(args.output),
                "id": result.get("id") or result.get("research_id"),
                "status": result.get("status", "completed"),
            }
            if result.get("research_id"):
                printed["research_id"] = result["research_id"]
            if "groups" in result:
                printed["groups"] = [
                    {k: group[k] for k in ("group", "pnl_fen", "filled_orders")} for group in result["groups"]
                ]
                printed["decision_differences"] = len(result["differences"])
                printed["new_model_calls"] = result.get("new_model_calls")
                printed["elapsed_ms"] = result.get("elapsed_ms")
            print(json.dumps(printed, ensure_ascii=False, indent=2))
        else:
            print(output)
        if result.get("status") in {"failed", "interrupted", "cancelled"}:
            raise SystemExit(1)
    elif args.command == "doctor":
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
    elif args.command == "web":
        import uvicorn

        from .web import create_web_app

        init_token()
        uvicorn.run(create_web_app(settings()), host="127.0.0.1", port=args.port)
    elif args.command == "api":
        import uvicorn

        from .api import create_business_app

        os.environ["JEVSTOCK_PROFILE"] = args.profile
        uvicorn.run(create_business_app(settings(), init_token()), host="127.0.0.1", port=args.port)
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

        if args.profile:
            os.environ["JEVSTOCK_PROFILE"] = args.profile
        snapshot = load_snapshot(args.snapshot)
        symbols = (
            args.symbols.split(",") if args.symbols else [company.symbol for company in snapshot.companies]
        )
        task = compile_task(args.request, symbols, args.as_of, snapshot)
        result = ResearchEngine(
            replace(settings(), slow_provider=args.provider, inference_path=args.inference)
        ).run(snapshot, task, args.mode)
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
    from .api_client import APIError

    try:
        main()
    except (APIError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from None
