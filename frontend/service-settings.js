import { t, node, input, select, checkbox, button, notice, busy, agentName } from "./ui.js";

export async function renderModelSettings(host, ctx) {
  host._abort?.abort();
  const lifecycle = new AbortController();
  host._abort = lifecycle;
  host.replaceChildren(
    node("p", "hint", t("读取本机模型配置…", "Loading local model settings…")),
  );
  try {
    const [config, health] = await Promise.all([
      ctx.api("/model-settings", { fresh: true }),
      ctx.api("/health", { fresh: true }),
    ]);
    host.replaceChildren(
      node("h2", "", t("模型连接与凭据", "Model connections and credentials")),
    );
    host.append(
      notice(
        t(
          "密钥仅加密保存在本机，页面只显示是否已配置。保存后立即生效；测试会发送一个最小请求，使用对应账户额度。",
          "Keys are encrypted locally; only configuration status is shown. Saving takes effect immediately. A test sends a minimal request using the provider account.",
        ),
      ),
    );
    const statusByProvider = new Map();
    for (const provider of ["deepseek", "codex"]) {
      const value = config.providers[provider],
        form = node("form", "provider-form"),
        title = node("div", "section-heading");
      title.append(
        node("h3", "", provider === "deepseek" ? "DeepSeek Flash" : "Codex"),
        node(
          "span",
          "badge",
          value.key_configured
            ? t("凭据已保存 ••••••••", "Key saved ••••••••")
            : provider === "codex" && value.mode === "login"
              ? t("本机 CLI 登录", "Local CLI login")
              : t("未配置密钥", "No key saved"),
        ),
      );
      form.append(title);
      if (value.key_source === "environment")
        form.append(
          notice(
            t(
              "当前密钥来自环境变量，优先于表单保存的值。要改用本地保存的密钥，请先移除对应环境变量并重启服务。",
              "An environment variable overrides the saved key. Remove it and restart services to use a locally saved key.",
            ),
            "warning",
          ),
        );
      const apiMode =
        provider === "codex"
          ? checkbox(
              t(
                "使用 OpenAI API（不勾选则使用本机 Codex CLI 登录）",
                "Use OpenAI API (unchecked: local Codex CLI login)",
              ),
              "api_mode",
              value.mode === "api",
            )
          : null;
      if (apiMode) form.append(apiMode);
      const fields = node("div", "grid");
      const model = input(t("模型 ID", "Model ID"), "model", value.model, {
        required: true,
      });
      const timeout = input(
        t("单批等待上限（秒）", "Batch timeout (s)"),
        "timeout",
        value.timeout_seconds,
        { type: "number", min: "10", max: "270", required: true },
      );
      fields.append(model, timeout);
      const key = input(
        t(
          "API 密钥（留空保留已保存密钥）",
          "API key (blank keeps the saved key)",
        ),
        "api_key",
        "",
        {
          type: "password",
          autocomplete: "new-password",
          placeholder: value.key_configured
            ? "••••••••"
            : t("输入你的 API 密钥", "Enter your API key"),
        },
      );
      const modeHint = node("p", "hint"),
        status = node("div", "provider-test-status");
      status.setAttribute("aria-live", "polite");
      statusByProvider.set(provider, {
        node: status,
        revision: value.revision,
      });
      const updateMode = () => {
        const usingAPI =
          provider === "deepseek" || apiMode.querySelector("input").checked;
        key.hidden = !usingAPI;
        modeHint.textContent = usingAPI
          ? t(
              "使用官方 API。模型 ID 必须是你的 API 账户有权调用的型号；密钥不会显示在网页或结果中。",
              "Uses the official API. Choose a model available to your API account. Keys are never displayed in results.",
            )
          : t(
              "调用已安装且已登录的 Codex CLI，不修改全局登录。深度研究使用 high；连接测试使用 low 和更短超时。",
              "Uses the installed, logged-in Codex CLI without changing global login. Deep review uses high; the connection test uses low and a shorter timeout.",
            );
      };
      apiMode?.querySelector("input").addEventListener("change", updateMode);
      updateMode();
      const actions = node("div", "actions");
      const save = button(t("保存配置", "Save settings"));
      save.type = "submit";
      save.className = "primary";
      const test = button(
        t("发送请求测试连接", "Test with a real request"),
        () =>
          busy(
            test,
            async () => {
              await ctx.runJob(`/model-tests/${provider}`, {});
              status.replaceChildren(
                notice(
                  t(
                    "已提交连接测试，侧栏显示进度。完成后这里会显示响应或具体错误。",
                    "Test submitted. Progress is in the sidebar; the response or error appears here.",
                  ),
                ),
              );
            },
            form,
          ),
      );
      actions.append(save, test);
      form.addEventListener("input", () => {
        test.disabled = true;
        status.replaceChildren(
          notice(
            t(
              "配置已改动，请先保存，再测试已保存的连接。",
              "Settings changed. Save first, then test the saved connection.",
            ),
          ),
        );
      });
      form.append(
        fields,
        key,
        modeHint,
        actions,
        node(
          "p",
          "meta",
          t(
            `本地配置：${value.storage} · 凭据来源：${value.key_source}`,
            `Local settings: ${value.storage} · Key source: ${value.key_source}`,
          ),
        ),
        status,
      );
      form.addEventListener("submit", (e) => {
        e.preventDefault();
        busy(
          save,
          async () => {
            const values = new FormData(form);
            await ctx.post(`/model-settings/${provider}`, {
              mode:
                provider === "deepseek" ||
                apiMode.querySelector("input").checked
                  ? "api"
                  : "login",
              model: values.get("model"),
              timeout_seconds: Number(values.get("timeout")),
              api_key: values.get("api_key") || null,
            });
            key.querySelector("input").value = "";
            ctx.toast(
              t(
                "配置已加密保存；请发送请求测试连接。",
                "Settings saved encrypted. Run a connection test.",
              ),
            );
            await renderModelSettings(host, ctx);
            ctx.health();
          },
          form,
        );
      });
      host.append(form);
    }
    if (config.agent_pool) {
      const pool = config.agent_pool,
        form = node("form", "provider-form agent-pool-form"),
        status = node("div", "provider-test-status"),
        fields = node("div", "grid");
      status.setAttribute("aria-live", "polite");
      statusByProvider.set("gpt_astra", { node: status, revision: pool.revision });
      form.append(
        node("h3", "", t("自动级联模型池", "Automatic cascade agent pool")),
        notice(t(
          "Laya 负责快速初判；DeepSeek（中档）和 GPT Astra max（慢档）是互斥的核验选择。只启用所需服务，再设置首选。配置完整不代表已连通，请发送请求测试。",
          "Laya provides fast initial decisions. DeepSeek (medium) and GPT Astra max (slow) are alternative reviewers. Enable the reviewers you want and choose a preference. Configured does not mean connected; test with a request.",
        )),
      );
      for (const id of ["deepseek", "gpt_astra"]) {
        const agent = health.models?.providers?.auto?.agents?.[id];
        form.append(
          checkbox(t(`启用 ${agentName(id)}`, `Enable ${agentName(id)}`), `enable_${id}`, pool.priority.includes(id)),
          node("p", "hint", agent
            ? `${agentName(agent)} · ${agent.configured ? t("已配置（连接待测试）", "Configured (connection needs testing)") : t("未就绪", "Not ready")} · ${agent.model || "—"}${agent.reasoning_effort ? ` / ${agent.reasoning_effort}` : ""}${agent.reason ? ` · ${agent.reason}` : ""}`
            : t("模型服务未返回此核验器的状态。", "No reviewer status from the model service.")),
        );
      }
      fields.append(
        select(t("首选核验服务", "Preferred reviewer"), "preferred", [
          ["deepseek", agentName("deepseek")], ["gpt_astra", agentName("gpt_astra")],
        ], pool.priority[0] || "deepseek"),
        input(t("自动慢核验模型 ID", "Automatic slow reviewer model ID"), "astra_model", pool.gpt_astra.model, { required: true }),
        select(t("自动慢核验推理档位", "Automatic slow reviewer reasoning effort"), "astra_effort", ["low", "medium", "high", "xhigh", "max"].map((effort) => [effort, effort]), pool.gpt_astra.reasoning_effort),
      );
      form.append(
        fields,
        checkbox(t("首选不可用时切换到下一个已启用服务", "Switch to the next enabled reviewer if unavailable"), "fallback", pool.fallback_on_unavailable),
        node("p", "hint", t(
          "GPT Astra 复用上方 Codex 的认证方式和等待上限，但模型与推理档位独立保存；不改变原有 Codex high 深度入口。未启用任何核验器时，自动级联不可用。",
          "GPT Astra shares Codex authentication and timeout above, but saves its own model and reasoning effort. The existing Codex high route is unchanged. Automatic cascade is unavailable with no enabled reviewers.",
        )),
      );
      const save = button(t("保存模型池", "Save agent pool"));
      save.type = "submit";
      save.className = "primary";
      const test = button(t("测试 GPT Astra 已保存档位", "Test saved GPT Astra effort"), () => busy(test, async () => {
        await ctx.runJob("/model-tests/gpt_astra", {});
        status.replaceChildren(notice(t("已提交实际档位测试；此测试与上方 Codex low 连接测试分开。", "Submitted a test at the saved effort, separate from the Codex low connection test above.")));
      }, form));
      const actions = node("div", "actions");
      actions.append(save, test);
      form.append(actions, status);
      form.addEventListener("input", () => {
        test.disabled = true;
        status.replaceChildren(notice(t("配置已改动，请先保存模型池再测试。", "Settings changed. Save the pool before testing.")));
      });
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        busy(save, async () => {
          const values = new FormData(form),
            preferred = values.get("preferred"),
            priority = [preferred, ...["deepseek", "gpt_astra"].filter((id) => id !== preferred)]
              .filter((id) => values.has(`enable_${id}`));
          await ctx.post("/model-agent-settings", {
            priority,
            fallback_on_unavailable: values.has("fallback"),
            gpt_astra: { model: values.get("astra_model"), reasoning_effort: values.get("astra_effort") },
          });
          ctx.toast(t("模型池已保存；运行中的研究保留其原配置。", "Agent pool saved; existing runs retain their configuration."));
          await renderModelSettings(host, ctx);
          ctx.health();
        }, form);
      });
      host.append(form);
    }
    function showTest(job) {
      const target = statusByProvider.get(job.inputs?.provider);
      if (!target || job.inputs.settings_revision !== target.revision) return;
      const result = job.result;
      target.node.replaceChildren(
        job.status === "succeeded"
          ? notice(
              t(
                `测试通过 · ${result.model} · ${(result.elapsed_ms / 1000).toFixed(1)} 秒 · ${job.finished_at.slice(11, 19)}`,
                `Test passed · ${result.model} · ${(result.elapsed_ms / 1000).toFixed(1)} s · ${job.finished_at.slice(11, 19)}`,
              ),
              "success",
            )
          : notice(
              job.error?.replace(/^[A-Za-z][\w.]*: /, "") ||
                t("测试未完成", "Test did not complete"),
              "error",
            ),
      );
    }
    window.addEventListener("jev-model-test", (e) => showTest(e.detail), {
      signal: lifecycle.signal,
    });
    const jobs = (await ctx.api("/jobs", { fresh: true })).jobs;
    for (const provider of statusByProvider.keys()) {
      const last = jobs.find(
        (j) =>
          j.kind === "model_test" &&
          j.provider === provider &&
          j.settings_revision === statusByProvider.get(provider).revision &&
          ["succeeded", "failed", "cancelled"].includes(j.status),
      );
      if (last) showTest(await ctx.api(`/jobs/${last.id}`, { fresh: true }));
    }
  } catch (error) {
    host.replaceChildren(notice(error.message, "error"));
  }
}
