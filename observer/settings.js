"use strict";
const sections = {
  model: "推理模型",
  embedding: "嵌入模型",
  search: "网络搜索",
  limits: "资源预算",
};
const adapters = {
  model: { demo: "离线演示", openai: "OpenAI 兼容" },
  embedding: { local: "本地字符索引", openai: "OpenAI 兼容" },
  search: {
    disabled: "关闭",
    bailian: "百炼增强搜索",
    tavily: "Tavily",
    generic: "自定义搜索",
  },
};
const limits = [
  ["daily_usd", "每日费用上限（美元）", 0.000001],
  ["daily_requests", "每日服务请求数"],
  ["requests_per_minute", "每分钟服务请求数"],
  ["searches_per_day", "每日搜索次数", 0],
  ["cycle_seconds", "单轮超时（秒）"],
  ["model_calls", "单轮模型请求数"],
  ["tools", "单轮工具调用数"],
  ["retries", "故障重试次数", 0, 8],
  ["messages", "每轮读取消息数"],
  ["max_db_mb", "数据库软上限（MiB）"],
];
function updateSettingsActions() {
  const save = $("#settings-save");
  if (!save) return;
  const active = s.status === "Running" || s.desired === "Running";
  save.disabled = active || save.form.dataset.busy === "true";
  $("#settings-pause").hidden = !active;
}
function settingsSummary({ values: v }) {
  const display = (key) =>
    v[key].provider === "openai" ? v[key].name : adapters[key][v[key].provider];
  return (
    card(
      "当前生效",
      Object.keys(sections)
        .map(
          (key) =>
            '<div class="cfg-row"><small>' +
            sections[key] +
            "</small><strong>" +
            esc(
              key === "limits"
                ? "$" + v.limits.daily_usd + " / 天"
                : display(key),
            ) +
            "</strong></div>",
        )
        .join(""),
      '<span class="badge">本机</span>',
    ) +
    '<div class="cfg-help"><h3>切换模型</h3><p>选择 OpenAI 兼容，填写服务地址、模型名称、密钥和费率。测试通过后保存即可使用。</p><p>切换保留人格、记忆与 Wiki。保存不会自动启动 Ocean。</p></div>'
  );
}
async function settingsView() {
  let data = await api("settings");
  if (tab !== "settings") return;
  const root = $("#view");
  root.innerHTML =
    '<div id="cfg-tabs" aria-label="设置分类">' +
    Object.entries(sections)
      .map(
        ([key, label]) =>
          '<button data-section="' + key + '">' + label + "</button>",
      )
      .join("") +
    '</div><div class="grid cfg-grid"><div id="cfg-editor"></div><div id="cfg-summary"></div></div>';
  const editor = $("#cfg-editor"),
    summary = $("#cfg-summary");
  let dirty = false;
  function show(section) {
    const values = data.values[section],
      hasKey = data.configured[section] && values.provider !== "bailian",
      isModel = section === "model",
      isSearch = section === "search",
      isLimits = section === "limits";
    const address = isSearch ? "url" : "base_url";
    dirty = false;
    summary.innerHTML = settingsSummary(data);
    document
      .querySelectorAll("#cfg-tabs button")
      .forEach((b) =>
        b.setAttribute("aria-pressed", String(b.dataset.section === section)),
      );
    function field(
      name,
      label,
      type,
      placeholder = "",
      extra = "",
      wide = false,
    ) {
      return (
        '<label class="cfg-field ' +
        (wide ? "cfg-wide" : "") +
        '"><span>' +
        label +
        '</span><input name="' +
        name +
        '" type="' +
        type +
        '" value="' +
        esc(values[name]) +
        '" placeholder="' +
        esc(placeholder) +
        '" ' +
        extra +
        "></label>"
      );
    }
    const num = (name, label, min = 1, max = null) =>
      field(
        name,
        label,
        "number",
        "",
        'required min="' +
          min +
          '" step="' +
          (min === 1 || max || name === "searches_per_day" ? 1 : "any") +
          '" ' +
          (max ? 'max="' + max + '"' : ""),
      );
    const price = (name, label) =>
      field(
        name,
        label,
        "number",
        "按服务商定价填写",
        'min="0" step="any" required',
      );
    function provider() {
      return (
        '<div class="provider">' +
        Object.entries(adapters[section])
          .map(
            ([id, text]) =>
              '<label><input type="radio" name="provider" value="' +
              id +
              '" ' +
              (values.provider === id ? "checked" : "") +
              "><span>" +
              text +
              "</span></label>",
          )
          .join("") +
        "</div>"
      );
    }
    function serviceFields() {
      const addr = field(
        address,
        isSearch ? "搜索端点 URL" : "服务地址 · Base URL",
        "url",
        isSearch ? "https://…/search" : "https://…/v1",
        "required",
        true,
      );
      const model = isSearch
        ? ""
        : field(
            "name",
            "模型名称 · Model ID",
            "text",
            "填写服务商提供的模型 ID",
            'maxlength="200" required',
            true,
          );
      const key = field(
        "api_key",
        "API Key",
        "password",
        hasKey ? "已配置，留空保留原密钥" : "填写密钥，本地无认证服务可留空",
        'autocomplete="new-password" maxlength="4096"',
        true,
      );
      const rates = isSearch
        ? price("per_request", "单次搜索费用（美元）")
        : price("input_per_million", "输入单价") +
          (isModel ? price("output_per_million", "输出单价") : "");
      const advanced = !isModel
        ? ""
        : '<details class="cfg-wide"><summary>高级参数与 Token 上限</summary><div class="cfg-fields">' +
          num("context", "上下文窗口") +
          num("output", "最大输出 Token") +
          '<label class="cfg-field">输出参数<select name="output_field">' +
          ["max_tokens", "max_completion_tokens"]
            .map(
              (k) =>
                "<option " +
                (values.output_field === k ? "selected" : "") +
                ">" +
                k +
                "</option>",
            )
            .join("") +
          '</select></label><label class="cfg-check"><input type="checkbox" name="stream_usage" ' +
          (values.stream_usage ? "checked" : "") +
          "> 请求流式用量统计</label></div></details>";
      return (
        provider() +
        '<p id="cfg-offline"></p>' +
        (hasKey
          ? '<label id="forget-offline" class="cfg-check"><input type="checkbox" name="forget"> 同时清除已保存的密钥</label>'
          : "") +
        '<fieldset class="cfg-fields" id="cfg-online">' +
        addr +
        model +
        key +
        '<div class="cfg-wide key-info"><small id="key-note"></small>' +
        (hasKey
          ? '<label><input name="clear_key" type="checkbox"> 清除密钥</label>'
          : "") +
        "</div>" +
        '<div class="cfg-wide cfg-pricing"><h3>调用费率</h3><small>' +
        (isSearch ? "按次计费" : "美元 / 百万 Token") +
        "，免费服务请填 0。</small></div>" +
        rates +
        advanced +
        '<small class="cfg-wide">测试会发送一条固定请求，可能产生费用，计入当前预算。不会发送个体历史。</small></fieldset>'
      );
    }
    editor.innerHTML =
      '<form id="settings-form" autocomplete="off">' +
      card(
        sections[section],
        (isLimits
          ? '<p>推理、嵌入、搜索和连接测试共享每日预算。每天按 UTC 零点重新计算。</p><div class="cfg-fields">' +
            limits.map((a) => num(...a)).join("") +
            "</div>"
          : serviceFields()) +
          '<p id="settings-pause" hidden>请先在右上角暂停或停止，等待本轮结束再保存。</p><p id="cfg-result" role="status" hidden></p><div class="cfg-buttons"><button type="button" class="link" id="reset-section">撤销修改</button><div class="actions">' +
          (isLimits
            ? ""
            : '<button id="probe" type="submit">测试连接</button>') +
          '<button type="submit" id="settings-save" class="primary">保存并应用</button></div></div>',
      ) +
      "</form>";
    const f = $("#settings-form"),
      els = f.elements,
      result = $("#cfg-result"),
      probe = $("#probe");
    const online = $("#cfg-online");
    function message(text, ok) {
      result.hidden = false;
      result.className = ok ? "ok" : "bad";
      result.textContent = text;
    }
    function flip() {
      if (isLimits) return;
      const offline = ["demo", "disabled", "local"].includes(
        els.provider.value,
      );
      online.hidden = online.disabled = offline;
      probe.hidden = offline;
      if (hasKey) $("#forget-offline").hidden = !offline;
      $("#cfg-offline").hidden = !offline;
      $("#cfg-offline").textContent = {
        model:
          "离线演示只回放固定文字，不调用真实模型。选择「OpenAI 兼容」即可连接模型。",
        embedding:
          "当前使用本地字符相似度检索。启用在线语义检索后，待索引文本和查询将发往嵌入服务。",
        search: "关闭后，Ocean 无法通过搜索服务获取外部信息。",
      }[section];
      if (
        !offline &&
        els.name &&
        ["ocean-demo", "char-v1"].includes(els.name.value)
      )
        els.name.value = "";
      if (isSearch) {
        const bailian = els.provider.value === "bailian";
        if (bailian !== els.url.readOnly) {
          els.url.value = bailian
            ? data.enhanced_search_url
            : values.url === data.enhanced_search_url
              ? ""
              : values.url;
          els.url.readOnly = bailian;
          els.api_key.value = "";
          if (els.clear_key) els.clear_key.checked = false;
        }
        els.api_key.closest("label").hidden = bailian;
        if (els.clear_key) els.clear_key.closest("label").hidden = bailian;
        if (bailian) {
          $("#key-note").textContent =
            "通过 MCP 直连百炼，使用本机 DASHSCOPE_API_KEY 或全局 MCP 配置中的百炼凭据。";
          return;
        }
      }
      const changed =
        els[address].value.trim().replace(/\/+$/, "") !==
        values[address].replace(/\/+$/, "");
      $("#key-note").textContent =
        changed && hasKey
          ? "地址已变更，请重新输入密钥。原密钥不会转发。"
          : "密钥仅存于本机受限文件，保存后不回显。";
    }
    flip();
    updateSettingsActions();
    f.oninput = (e) => {
      dirty = true;
      result.hidden = true;
      if (["provider", address].includes(e.target.name)) flip();
    };
    $("#reset-section").onclick = () => show(section);
    f.onkeydown = (e) => {
      if (e.key === "Enter" && e.target.tagName === "INPUT") e.preventDefault();
    };
    f.onsubmit = async (e) => {
      e.preventDefault();
      if (f.dataset.busy === "true") return;
      const test = e.submitter === probe && probe !== null;
      if (test && probe.hidden) return;
      if (!test && $("#settings-save").disabled) return;
      const v = { ...values };
      if (!isLimits) v.provider = els.provider.value;
      if (isLimits || !online.disabled) {
        for (const k of Object.keys(values)) {
          const el = els.namedItem(k);
          if (!el) continue;
          v[k] =
            el.type === "number"
              ? el.valueAsNumber
              : el.type === "checkbox"
                ? el.checked
                : el.value.trim();
        }
      }
      const payload = { section, values: v, revision: data.revision };
      if (!isLimits && online.disabled && els.forget?.checked)
        payload.clear_key = true;
      if (!isLimits && !online.disabled) {
        payload.api_key = els.api_key.value.trim() || null;
        payload.clear_key = !!els.clear_key?.checked;
      }
      f.dataset.busy = "true";
      f.inert = true;
      $("#cfg-tabs").inert = true;
      updateSettingsActions();
      message(test ? "正在测试连接…" : "正在保存…", true);
      try {
        const res = await api(test ? "settings/test" : "settings", payload);
        if (test) {
          message(res.message + (dirty ? " · 尚未保存本次修改" : ""), true);
          return;
        }
        data = res;
        if (!editor.isConnected) return;
        show(section);
        notice(sections[section] + "设置已生效");
        await refresh();
      } catch (err) {
        message(err.message, false);
      } finally {
        f.dataset.busy = "false";
        f.inert = false;
        if (editor.isConnected) {
          $("#cfg-tabs").inert = false;
          updateSettingsActions();
        }
      }
    };
  }
  $("#cfg-tabs").onclick = (e) => {
    let key = e.target.dataset.section;
    if (!key || e.target.getAttribute("aria-pressed") === "true") return;
    if (!dirty || confirm("当前分类有未保存的修改。放弃修改并切换？"))
      show(key);
  };
  show("model");
}
