"""Drive the running website; every account/order mutation is a browser action.

Requires a live service. SQLite is read only through Ledger.state for assertions.
No reports, model outputs or trades are seeded by this script.
"""

import argparse
import asyncio
import json
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

from jevstock.config import ROOT
from jevstock.data import load_snapshot
from jevstock.trading import Ledger

sys.path.insert(0, str(ROOT / ".cache/browser-python"))


async def main():
    from playwright.async_api import TimeoutError as BrowserTimeout
    from playwright.async_api import async_playwright, expect

    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8501")
    parser.add_argument("--output", type=Path, default=ROOT / "runtime/acceptance/browser")
    parser.add_argument("--case", choices=["synthetic", "saic"], default="synthetic")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(trust_env=False, timeout=5) as client:
        health = (await client.get("http://127.0.0.1:8765/health")).raise_for_status().json()
    assert health["profile"] == "live" and health["fast"] == "LayaRunner" and health["slow"] == "CodexRunner"
    real = args.case == "saic"
    snapshot = load_snapshot(
        ROOT / ("data/local/saic-repurchase-2024.json" if real else "data/demo/snapshot.json")
    )
    args.url += ("&" if "?" in args.url else "?") + "dataset=" + snapshot.id
    symbol_label = "600104 · 上汽集团" if real else "600100 · 虚构样本甲"
    symbol = "600104" if real else "600100"
    start_day, buy_day, settle_day, sell_day = (
        ["2024-06-14", "2024-06-17", "2024-06-18", "2024-06-19"]
        if real
        else ["2026-10-14", "2026-10-15", "2026-10-16", "2026-10-19"]
    )
    buy_limit, sell_limit = ("15.00", "14.00") if real else ("11.00", "10.00")
    expected_freeze, buy_cost, final_cash = (150502, 143101, 9999626) if real else (110501, 101701, 10000547)
    ledger = Ledger(ROOT / "runtime/ledger.sqlite", snapshot)
    existing_runs = {p.stem for p in (ROOT / "runtime/runs").glob("*.json")}
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    question = f"回购验收 {stamp}：整理 {symbol} 的回购计划、进展和完成或终止证据。"
    report = {
        "started_at": datetime.now(UTC).isoformat(),
        "url": args.url,
        "health": health,
        "request": question,
        "case": args.case,
        "steps": [],
        "browser_errors": [],
        "failed_requests": [],
        "passed": False,
    }
    states = {}
    account_id = None

    async with async_playwright() as pw:
        binary = ROOT / ".cache/browser-bin/chrome-headless-shell-linux64/chrome-headless-shell"
        browser = await pw.chromium.launch(
            **({"executable_path": str(binary)} if binary.exists() else {}),
            headless=True,
            chromium_sandbox=True,
            args=["--no-proxy-server"],
            timeout=60000,
        )
        report["browser"] = browser.version
        context = await browser.new_context(viewport={"width": 1440, "height": 1100}, locale="zh-CN")
        await context.tracing.start(screenshots=True, snapshots=True)
        page = await context.new_page()
        page.set_default_timeout(60000)

        def observe(p):
            p.on("pageerror", lambda e: report["browser_errors"].append(str(e)))
            p.on(
                "requestfailed",
                lambda r: report["failed_requests"].append({"url": r.url, "failure": r.failure}),
            )

        observe(page)

        def save():
            (args.output / "report.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            (args.output / "states.json").write_text(
                json.dumps(states, ensure_ascii=False, indent=2), encoding="utf-8"
            )

        def step(name, **details):
            row = {"step": name, "at": datetime.now(UTC).isoformat(), **details}
            report["steps"].append(row)
            save()
            print(json.dumps(row, ensure_ascii=False), flush=True)

        async def shot(name):
            await page.get_by_role("button", name="Stop", exact=True).wait_for(state="hidden", timeout=180000)
            await page.wait_for_load_state("networkidle")
            await page.get_by_role("heading", level=1).scroll_into_view_if_needed()
            await page.screenshot(
                path=str(args.output / f"{name}.png"), full_page=True, animations="disabled"
            )

        async def select(label, text):
            combo = page.get_by_role("combobox", name=label, exact=True)
            option = page.get_by_role("option", name=text, exact=True)
            # A preceding clear can finish after the first key event. Retry the
            # ordinary expand action only; never change the DOM or widget state.
            for attempt in range(3):
                await combo.press("ArrowDown")
                try:
                    await option.wait_for(timeout=3000)
                    break
                except BrowserTimeout:
                    if attempt == 2:
                        raise
            await option.click()
            await page.keyboard.press("Escape")

        async def wait_state(predicate):
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                state = ledger.state(account_id)
                if predicate(state):
                    return state
                await asyncio.sleep(0.25)
            raise AssertionError("Ledger did not reach the expected state after a browser action")

        async def choose_radio(label):
            control = page.get_by_role("radio", name=label, exact=True)
            if not await control.is_checked():
                # React Aria paints the visible radio over its native input.
                # Space uses its normal accessible activation path.
                await control.press("Space")
            await expect(control).to_be_checked()

        async def account_ready():
            await page.get_by_role("button", name="提交模拟委托", exact=True).wait_for()
            if account_id:
                current = ledger.state(account_id)
                counts = {
                    key: sum(o["state"] == key for o in current["orders"])
                    for key in ("open", "filled", "cancelled", "expired")
                }
                summary = f"订单记录：{len(current['orders'])} · 待成交 {counts['open']} · 已成交 {counts['filled']} · 已撤销 {counts['cancelled']} · 已失效 {counts['expired']}"
                await page.get_by_text(summary, exact=True).wait_for()
                await page.get_by_text(
                    f"当前回放日：{current['day']} · 已实现盈亏 ¥{current['realized'] / 100:,.2f}", exact=True
                ).wait_for()
            # First chart import on a WSL mounted filesystem can outlast a
            # widget timeout. Wait for the complete account view, then idle.
            await page.get_by_role("button", name="导出账户与完整账本", exact=True).wait_for(timeout=180000)
            await page.get_by_role("button", name="Stop", exact=True).wait_for(state="hidden", timeout=180000)

        try:
            await page.goto(args.url, wait_until="domcontentloaded")
            form_toggle = page.locator("summary").filter(
                has_text=re.compile("调整条件并运行新研究|开始一次回购研究")
            )
            await form_toggle.wait_for(timeout=180000)
            if not await page.get_by_role("textbox", name="研究需求", exact=True).is_visible():
                await form_toggle.click()
            step("research_form_opened")
            await page.get_by_role("textbox", name="研究需求", exact=True).fill(question)
            multi = page.locator('[data-testid="stMultiSelect"]')
            clear = multi.get_by_role("button", name="Clear all", exact=True)
            if await clear.is_visible():
                await clear.click()
                await expect(multi.locator("[data-tag]")).to_have_count(0)
            await select("研究证券池", symbol_label)
            await multi.get_by_role("button", name="Remove " + symbol_label, exact=True).wait_for()
            await select("历史截止日（当日 15:00）", start_day)
            await shot("01-input")
            await page.get_by_role("button", name="运行回购研究 →", exact=True).click()
            step("new_research_submitted", symbols=[symbol], as_of=start_day)
            await page.get_by_text("研究需求：" + question, exact=True).wait_for(timeout=1200000)
            async with page.expect_download() as download:
                await page.get_by_role("button", name="下载本次研究报告 JSON", exact=True).click()
            await (await download.value).save_as(args.output / "research.json")
            result = json.loads((args.output / "research.json").read_text(encoding="utf-8"))
            assert result["id"] not in existing_runs and result["task"]["request"] == question
            assert result["profile"] == "live" and result["status"] == "completed", result.get("error")
            assert result["model_audit_available"] and any(
                c["stage"] == "slow" for c in result["model_calls"]
            )
            assert {e["status"] for e in result["events"]} == (
                {"进行中", "已完成"} if real else {"进行中", "已终止"}
            )
            report["research_run_id"] = result["id"]
            await shot("02-result")
            step("fresh_live_research_completed", run_id=result["id"], model_calls=len(result["model_calls"]))

            await page.get_by_role("button", name="查看公告原文与核验差异 →", exact=True).click()
            await page.get_by_role("button", name="带入模拟委托 →", exact=True).wait_for()
            if real:
                completed = next(e for e in result["events"] if e["status"] == "已完成")
                await select(
                    "选择计划进展", f"600104 · {completed['plan_id']} → {completed['update_id']} · 已完成"
                )
                await expect(page.get_by_role("link", name="打开公告来源", exact=True)).to_have_count(2)
                await page.get_by_text(re.compile("发布时间：2024-06-13")).wait_for()
                await expect(page.locator("body")).to_contain_text(
                    re.compile(r"2024\s*年\s*6\s*月\s*13\s*日")
                )
            else:
                assert await page.get_by_text("自编演示正文，无真实上市公司来源", exact=True).count() == 2
                assert "A-2026-01" in await page.locator("body").inner_text()
            await shot("03-evidence")
            displayed_event = completed if real else result["events"][0]
            step("evidence_opened", evidence_ids=[e["id"] for e in displayed_event["evidence"]])
            await page.get_by_role("button", name="带入模拟委托 →", exact=True).click()
            await page.get_by_role("textbox", name="账户名称", exact=True).fill("浏览器验收 " + stamp)
            await select("开始日期", start_day)
            await page.get_by_role("button", name="创建账户 · 初始 100,000 元", exact=True).click()
            await account_ready()
            account_id = next(a["id"] for a in ledger.accounts() if a["name"] == "浏览器验收 " + stamp)
            report["account_id"] = account_id
            states["initial"] = ledger.state(account_id)
            await page.get_by_role("textbox", name="限价（元）", exact=True).fill(buy_limit)
            await page.get_by_role("button", name="提交模拟委托", exact=True).click()
            states["reserved"] = await wait_state(lambda s: len(s["orders"]) == 1)
            assert states["reserved"]["frozen_cash"] == expected_freeze
            assert json.loads(states["reserved"]["orders"][0]["research_json"])["run_id"] == result["id"]
            await account_ready()
            acknowledgement = await page.get_by_text(re.compile("^上次提交确认：")).inner_text()
            await page.get_by_role("button", name="提交模拟委托", exact=True).click()
            await page.get_by_text(acknowledgement, exact=True).wait_for(state="hidden")
            await page.get_by_text(re.compile("^上次提交确认：")).wait_for()
            await account_ready()
            assert ledger.state(account_id) == states["reserved"]
            step("duplicate_submission_deduplicated", order_id=states["reserved"]["orders"][0]["id"])
            await page.get_by_role("spinbutton", name="数量（股）", exact=True).fill("100000")
            await page.get_by_role("button", name="提交模拟委托", exact=True).click()
            await page.get_by_text("可用现金不足（包含手续费和已冻结资金）", exact=True).wait_for()
            assert ledger.state(account_id) == states["reserved"]
            await shot("04-cash-rejected")
            step("insufficient_cash_rejected_atomically")
            await page.get_by_role("button", name="撤销所选委托", exact=True).click()
            states["cancelled"] = await wait_state(lambda s: s["orders"][0]["state"] == "cancelled")
            assert states["cancelled"]["frozen_cash"] == 0 and states["cancelled"]["cash"] == 10000000
            await account_ready()
            old_draft = await page.get_by_text(re.compile("^当前委托草稿：")).inner_text()
            await page.get_by_role("button", name="准备另一笔相同委托", exact=True).click()
            await page.get_by_text(old_draft, exact=True).wait_for(state="hidden")
            await account_ready()
            await page.get_by_role("spinbutton", name="数量（股）", exact=True).fill("100")
            await page.get_by_role("button", name="提交模拟委托", exact=True).click()
            await wait_state(lambda s: len(s["orders"]) == 2)
            await account_ready()
            await page.get_by_role("button", name="推进到下一交易日 →", exact=True).click()
            states["bought"] = await wait_state(lambda s: s["day"] == buy_day)
            assert states["bought"]["cash"] == 10000000 - buy_cost
            assert states["bought"]["positions"][0]["qty"] == 100
            assert states["bought"]["positions"][0]["available"] == 0
            await account_ready()
            await shot("05-buy-filled")
            await choose_radio("卖出")
            await page.get_by_role("textbox", name="限价（元）", exact=True).fill(sell_limit)
            await page.get_by_role("button", name="提交模拟委托", exact=True).click()
            await page.get_by_text("可卖持仓不足，检查 T+1 和已冻结数量", exact=True).wait_for()
            assert ledger.state(account_id) == states["bought"]
            await shot("06-tplus1-rejected")
            step("buy_filled_and_tplus1_rejected_atomically", cash_fen=states["bought"]["cash"])
            await page.get_by_role("button", name="推进到下一交易日 →", exact=True).click()
            states["settled"] = await wait_state(lambda s: s["day"] == settle_day)
            await account_ready()
            await page.get_by_role("spinbutton", name="数量（股）", exact=True).fill("200")
            await page.get_by_role("button", name="提交模拟委托", exact=True).click()
            await page.get_by_text("可卖持仓不足，检查 T+1 和已冻结数量", exact=True).wait_for()
            assert ledger.state(account_id) == states["settled"]
            step("insufficient_position_rejected_atomically")
            await page.get_by_role("spinbutton", name="数量（股）", exact=True).fill("100")
            await page.get_by_role("button", name="提交模拟委托", exact=True).click()
            states["sell_reserved"] = await wait_state(lambda s: len(s["orders"]) == 3)
            assert states["sell_reserved"]["positions"][0]["frozen_qty"] == 100
            await account_ready()
            await page.get_by_role("button", name="推进到下一交易日 →", exact=True).click()
            states["sold"] = await wait_state(lambda s: s["day"] == sell_day)
            assert not states["sold"]["positions"] and states["sold"]["frozen_cash"] == 0
            assert states["sold"]["cash"] == final_cash
            await account_ready()
            await shot("07-sell-filled")
            step("sell_filled", cash_fen=states["sold"]["cash"], realized_fen=states["sold"]["realized"])
            saved_url = page.url
            await page.reload(wait_until="domcontentloaded")
            await page.get_by_text("研究需求：" + question, exact=True).wait_for(timeout=120000)
            assert ledger.state(account_id) == states["sold"]
            step("refresh_restored_research_and_account", saved_url=saved_url)
            fresh = await browser.new_context(viewport={"width": 1440, "height": 1100}, locale="zh-CN")
            page = await fresh.new_page()
            page.set_default_timeout(60000)
            observe(page)
            await page.goto(saved_url, wait_until="domcontentloaded")
            await page.get_by_text("研究需求：" + question, exact=True).wait_for(timeout=120000)
            await choose_radio("模拟账户")
            await account_ready()
            await page.get_by_text(
                f"当前回放日：{sell_day} · 已实现盈亏 ¥{(final_cash - 10000000) / 100:,.2f}", exact=True
            ).wait_for()
            assert ledger.state(account_id) == states["sold"]
            async with page.expect_download() as download:
                await page.get_by_role("button", name="导出账户与完整账本", exact=True).click()
            await (await download.value).save_as(args.output / "account.json")
            assert json.loads((args.output / "account.json").read_text()) == states["sold"]
            await shot("08-restored")
            step("new_browser_context_restored_and_exported")
            await fresh.close()
            assert not report["browser_errors"] and not report["failed_requests"]
            report["passed"] = True
        except Exception as exc:
            report["error"] = f"{type(exc).__name__}: {exc}"
            await shot("failure")
            (args.output / "failure-page.txt").write_text(
                await page.locator("body").inner_text(), encoding="utf-8"
            )
            raise
        finally:
            report["finished_at"] = datetime.now(UTC).isoformat()
            save()
            await context.tracing.stop(path=str(args.output / "trace.zip"))
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
