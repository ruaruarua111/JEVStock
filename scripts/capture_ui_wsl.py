"""Screenshot the running port in Chromium, including browser errors and navigation."""

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".cache/browser-python"))


async def main():
    from playwright.async_api import TimeoutError as PlaywrightTimeoutError
    from playwright.async_api import async_playwright

    output = ROOT / "runtime/browser-check"
    output.mkdir(parents=True, exist_ok=True)
    binary = ROOT / ".cache/browser-bin/chrome-headless-shell-linux64/chrome-headless-shell"
    for executable in [binary, ROOT / ".cache/browser-python/playwright/driver/node"]:
        if executable.exists():
            executable.chmod(executable.stat().st_mode | 0o100)
    errors, failed_requests = [], []
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            **({"executable_path": str(binary)} if binary.exists() else {}),
            headless=True,
            chromium_sandbox=True,
            args=["--no-proxy-server"],
            timeout=45000,
        )
        page = await browser.new_page(viewport={"width": 1440, "height": 1120}, locale="zh-CN")
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on(
            "requestfailed",
            lambda request: failed_requests.append({"url": request.url, "failure": request.failure}),
        )
        await page.goto("http://127.0.0.1:8501", wait_until="domcontentloaded", timeout=30000)
        print("Chromium opened the actual port 8501", flush=True)
        ready = True
        try:
            await page.get_by_text("公告对应证据", exact=True).wait_for(timeout=120000)
            await page.get_by_role("button", name="查看公告原文与核验差异 →", exact=True).wait_for(
                timeout=120000
            )
            await page.locator('[data-testid="stDataFrame"]').first.wait_for(timeout=60000)
            await page.wait_for_load_state("networkidle", timeout=60000)
        except PlaywrightTimeoutError:
            ready = False
        page_text = await page.locator("body").inner_text()
        await page.screenshot(path=str(output / "port-8501.png"), full_page=True, animations="disabled")
        print("Saved actual browser screenshot", flush=True)
        evidence_ready = False
        if ready:
            await page.get_by_role("button", name="查看公告原文与核验差异 →", exact=True).click()
            await page.get_by_role("heading", name="每条判断，都能回到原文。").wait_for(timeout=30000)
            await page.get_by_role("button", name="带入模拟委托 →", exact=True).wait_for(timeout=30000)
            await page.wait_for_load_state("networkidle", timeout=60000)
            await page.screenshot(path=str(output / "evidence.png"), full_page=True, animations="disabled")
            evidence_ready = True
        report = {
            "url": "http://127.0.0.1:8501",
            "browser": browser.version,
            "has_research_result": ready,
            "evidence_navigation": evidence_ready,
            "page_text": page_text,
            "browser_errors": errors,
            "failed_requests": failed_requests,
            "screenshot": "runtime/browser-check/port-8501.png",
        }
        (output / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
        await browser.close()
        if not ready or errors:
            raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
