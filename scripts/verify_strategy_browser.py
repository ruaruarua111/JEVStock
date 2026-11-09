"""Check the persisted real case, then run a new strategy comparison in the browser."""

import asyncio
import json
import re
import sys
from datetime import UTC, datetime

from jevstock.config import ROOT

sys.path.insert(0, str(ROOT / ".cache/browser-python"))


async def main():
    from playwright.async_api import async_playwright, expect

    proof = json.loads((ROOT / "runtime/real-demo/browser-final/report.json").read_text(encoding="utf-8"))
    assert proof["passed"]
    run_id = proof["research_run_id"]
    out = ROOT / "runtime/real-demo/strategy-browser"
    out.mkdir(parents=True, exist_ok=True)
    url = f"http://127.0.0.1:8501/?dataset=saic-repurchase-2024&run={run_id}"
    receipt = {"started_at": datetime.now(UTC).isoformat(), "url": url, "errors": [], "passed": False}
    async with async_playwright() as pw:
        binary = ROOT / ".cache/browser-bin/chrome-headless-shell-linux64/chrome-headless-shell"
        browser = await pw.chromium.launch(
            **({"executable_path": str(binary)} if binary.exists() else {}),
            headless=True,
            chromium_sandbox=True,
            args=["--no-proxy-server"],
        )
        page = await browser.new_page(viewport={"width": 1600, "height": 1200}, locale="zh-CN")
        page.set_default_timeout(180000)
        page.on("pageerror", lambda error: receipt["errors"].append(str(error)))

        async def idle():
            await page.get_by_role("button", name="Stop", exact=True).wait_for(state="hidden")
            await page.wait_for_load_state("networkidle")

        async def shot(name):
            await idle()
            await page.get_by_role("heading", level=1).scroll_into_view_if_needed()
            await page.screenshot(path=str(out / (name + ".png")), full_page=True, animations="disabled")

        async def radio(name):
            await page.get_by_role("radio", name=name, exact=True).press("Space")
            await idle()

        try:
            await page.goto(url, wait_until="domcontentloaded")
            await page.get_by_text("推理服务已连接", exact=True).wait_for()
            await page.get_by_role("button", name="查看公告原文与核验差异 →", exact=True).wait_for()
            await shot("01-research")
            await page.locator("summary").filter(has_text="截至研究日的真实行情").click()
            await shot("02-history")
            await page.get_by_role("button", name="查看公告原文与核验差异 →", exact=True).click()
            await page.get_by_role("combobox", name="选择计划进展", exact=True).press("ArrowDown")
            await page.get_by_role("option", name=re.compile("saic-completion-20240613.*已完成")).click()
            await page.keyboard.press("Escape")
            await page.get_by_text(re.compile("发布时间：2024-06-13")).wait_for()
            await expect(page.get_by_role("link", name="打开公告来源", exact=True)).to_have_count(2)
            receipt["evidence_ids"] = ["saic-plan-20230614", "saic-completion-20240613"]
            await shot("03-completed-evidence")
            await radio("策略实验")
            await page.get_by_role("button", name="运行固定规则与基准对照", exact=True).wait_for()
            await page.get_by_role("button", name="运行固定规则与基准对照", exact=True).click()
            await page.get_by_text("策略实验完成；结果和独立模拟账本已保存。", exact=True).wait_for()
            await idle()
            async with page.expect_download() as download:
                await page.get_by_role("button", name="下载策略实验与完整账本", exact=True).click()
            await (await download.value).save_as(out / "results.json")
            result = json.loads((out / "results.json").read_text(encoding="utf-8"))
            assert result["research_id"] == run_id
            assert result["executed_at"] > receipt["started_at"]
            assert [r["pnl_fen"] for r in result["rows"]] == [-2173, -374, -3872, -4772, 0]
            await shot("04-strategy-results")
            await page.reload(wait_until="domcontentloaded")
            await page.get_by_role("radio", name="策略实验", exact=True).wait_for()
            await radio("策略实验")
            await page.get_by_text(re.compile("已保存实验.*" + run_id[:8])).wait_for()
            await shot("05-strategy-restored")
            receipt.update(
                {
                    "browser": browser.version,
                    "research_id": run_id,
                    "strategy_executed_at": result["executed_at"],
                    "refresh_restored": True,
                    "pnl_fen": [r["pnl_fen"] for r in result["rows"]],
                    "passed": not receipt["errors"],
                }
            )
            assert receipt["passed"]
        except Exception as exc:
            receipt["error"] = f"{type(exc).__name__}: {exc}"
            await page.screenshot(path=str(out / "failure.png"), full_page=True)
            raise
        finally:
            receipt["finished_at"] = datetime.now(UTC).isoformat()
            (out / "report.json").write_text(
                json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            await browser.close()
    print(json.dumps(receipt, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
