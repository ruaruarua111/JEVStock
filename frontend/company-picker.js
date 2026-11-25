import { t, node, input, button, badge, notice } from "./ui.js";

export function companyPicker(initial, companies, api) {
  const root = node("section", "company-picker");
  const query = input(
    t("搜索公司名称或证券代码", "Find a company by name or code"),
    "company_query",
    "",
    {
      placeholder: t(
        "例如：上汽、药明、伊利，或 600104",
        "Company name, pinyin or 600104",
      ),
      autocomplete: "off",
    },
  );
  const results = node("div", "company-results");
  results.setAttribute("role", "listbox");
  results.setAttribute(
    "aria-label",
    t("公司搜索结果", "Company search results"),
  );
  results.hidden = true;
  const codes = input(
    t(
      "证券代码（支持直接编辑，下方核对名称）",
      "Symbols (editable; verify names below)",
    ),
    "symbols",
    initial,
    { required: true },
  );
  const chips = node("div", "company-chips");
  const known = new Map(companies.map((c) => [c.symbol, c.name]));
  const resolving = new Set();
  function draw() {
    chips.replaceChildren();
    for (const code of [
      ...new Set(
        codes
          .querySelector("input")
          .value.split(",")
          .map((s) => s.trim())
          .filter(Boolean),
      ),
    ]) {
      if (!known.has(code) && /^60\d{4}$/.test(code) && !resolving.has(code)) {
        resolving.add(code);
        api(`/securities?q=${code}`)
          .then((data) => {
            const match = data.items.find((c) => c.symbol === code);
            if (match) known.set(code, match.name);
            if (root.isConnected) draw();
          })
          .catch(() => {});
      }
      const chip = button(
        `${known.get(code) || t("待核对名称", "Name to verify")} · ${code} ×`,
        () => {
          codes.querySelector("input").value = codes
            .querySelector("input")
            .value.split(",")
            .map((s) => s.trim())
            .filter((s) => s !== code)
            .join(",");
          codes
            .querySelector("input")
            .dispatchEvent(new Event("change", { bubbles: true }));
        },
        "company-chip",
      );
      chip.setAttribute(
        "aria-label",
        t(
          `移除 ${known.get(code) || code}`,
          `Remove ${known.get(code) || code}`,
        ),
      );
      chips.append(chip);
    }
  }
  let timer,
    version = 0;
  const search = query.querySelector("input");
  search.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      results.querySelector("button:not(:disabled)")?.click();
    }
    if (event.key === "ArrowDown") {
      event.preventDefault();
      results.querySelector("button:not(:disabled)")?.focus();
    }
    if (event.key === "Escape") results.hidden = true;
  });
  search.addEventListener("input", () => {
    clearTimeout(timer);
    const term = search.value.trim(),
      current = ++version;
    results.hidden = !term;
    results.replaceChildren();
    if (!term) return;
    results.append(
      node(
        "p",
        "hint",
        t("正在查询官方公司目录…", "Searching the official company directory…"),
      ),
    );
    timer = setTimeout(async () => {
      try {
        const data = await api(`/securities?q=${encodeURIComponent(term)}`);
        if (current !== version || !root.isConnected) return;
        results.replaceChildren();
        for (const company of data.items) {
          known.set(company.symbol, company.name);
          const item = button(
            "",
            () => {
              const field = codes.querySelector("input");
              field.value = [
                ...new Set([
                  ...field.value
                    .split(",")
                    .map((s) => s.trim())
                    .filter(Boolean),
                  company.symbol,
                ]),
              ].join(",");
              field.dispatchEvent(new Event("change", { bubbles: true }));
              search.value = "";
              results.hidden = true;
              ++version;
            },
            "company-option",
          );
          item.setAttribute("role", "option");
          item.disabled = !company.supported;
          item.append(
            node("strong", "", `${company.name} · ${company.symbol}`),
            badge(
              company.supported
                ? t("沪市普通主板 A 股", "Shanghai main-board A share")
                : t("暂不支持此市场", "Market not supported"),
              company.supported ? "good" : "warn",
            ),
          );
          results.append(item);
        }
        if (!data.items.length)
          results.append(
            notice(
              t(
                "未找到对应 A 股公司。本轮支持沪市普通主板；腾讯等港股不在当前采集范围。",
                "No matching A-share company. Collection supports Shanghai main-board A shares; Hong Kong stocks are outside the current scope.",
              ),
            ),
          );
        if (data.stale)
          results.append(
            node(
              "p",
              "hint",
              t(
                "联网刷新失败，显示最近保存的公司目录。",
                "Refresh failed; showing the saved company directory.",
              ),
            ),
          );
      } catch (error) {
        if (current === version && root.isConnected)
          results.replaceChildren(notice(error.message, "error"));
      }
    }, 300);
  });
  codes.querySelector("input").addEventListener("change", draw);
  draw();
  root.append(
    query,
    results,
    codes,
    node("strong", "field-label", t("已选公司", "Selected companies")),
    chips,
  );
  return root;
}
