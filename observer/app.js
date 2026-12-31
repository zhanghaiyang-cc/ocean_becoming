"use strict";
const $ = (q) => document.querySelector(q),
  esc = (s) =>
    String(s ?? "").replace(/[<>&"']/g, (c) => "&#" + c.charCodeAt(0) + ";"),
  pretty = (x) => esc(JSON.stringify(x, null, 2)),
  time = (t) =>
    t ? new Date(t).toLocaleString("zh-CN", { hour12: false }) : "—";
const input = (name, placeholder, type = "text") =>
  '<input name="' +
  name +
  '" type="' +
  type +
  '" placeholder="' +
  placeholder +
  '">';
const button = (type, label, id = "") =>
  '<button type="button" class="link" data-act="' +
  type +
  '" data-id="' +
  esc(id) +
  '">' +
  esc(label) +
  "</button>";
const card = (title, html, extra = "") =>
  '<section class="card"><div class="row"><h3>' +
  title +
  "</h3>" +
  extra +
  '</div><div class="pad">' +
  html +
  "</div></section>";
const empty = (t) => '<div class="empty">' + t + "</div>";
let s,
  events = [],
  stream,
  tab,
  paused = false,
  toastTimer,
  timer,
  identities = [],
  updateSerial = 0;
function notice(t) {
  $("#toast").textContent = t;
  $("#toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($("#toast").hidden = true), 4500);
}
async function api(url, body, headers = {}, method) {
  const r = await fetch("/api/" + url, {
    method: method || (body ? "POST" : "GET"),
    headers: { "Content-Type": "application/json", "X-Ocean": "1", ...headers },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (r.status === 401) {
    stream?.close();
    clearInterval(timer);
    $("#shell").hidden = true;
    $("#login").hidden = false;
  }
  const v = await r.json();
  if (!r.ok) throw Error(v.detail || "请求失败");
  return v;
}
window.addEventListener("unhandledrejection", (e) => notice(e.reason.message));
function draw(c) {
  if (!c || c.offsetWidth === 0) return;
  let w = c.offsetWidth,
    h = c.offsetHeight,
    d = Math.min(devicePixelRatio, 2);
  c.width = w * d;
  c.height = h * d;
  let g = c.getContext("2d");
  g.scale(d, d);
  for (let j = 0; j < 60; j++) {
    let f = j / 59;
    g.beginPath();
    for (let x = 0; x <= w + 2; x += 2) {
      let u = x / w,
        amp = Math.pow(u, 1.35),
        y =
          h *
          (0.81 +
            f * 0.29 -
            0.27 * u +
            amp *
              (0.27 * Math.sin(9 * u + f * 2.8) +
                0.14 * Math.cos(u * 18 - f * 2.4)) +
            0.04 * Math.cos(7 * u + f * 4));
      g.lineTo(x, y);
    }
    let gradient = g.createLinearGradient(0, 0, w, 0);
    gradient.addColorStop(0, "#62dfdb00");
    gradient.addColorStop(0.38, "#62dfdb30");
    gradient.addColorStop(1, "#78f8deab");
    g.strokeStyle = gradient;
    g.lineWidth = 0.8;
    g.stroke();
  }
}
const ro = new ResizeObserver((entries) =>
  entries.forEach((e) => draw(e.target)),
);
ro.observe($("canvas"));
const tabs = [
  ["run", "运行总览", "M2 12h5l3-9 4 18 3-9h5"],
  [
    "memory",
    "长期记忆",
    "M4 6a8 3 0 1 0 16 0 8 3 0 1 0-16 0M4 6v12a8 3 0 0 0 16 0V6M4 12a8 3 0 0 0 16 0",
  ],
  ["wiki", "认知百科", "M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1v14"],
  [
    "identity",
    "人格演化",
    "M12 13a5 5 0 1 0 0-10 5 5 0 1 0 0 10M4 21a8 6 0 0 1 16 0",
  ],
  ["messages", "交流记录", "M3 4h18v13H9l-6 4zM7 9h10M7 13h6"],
  [
    "settings",
    "模型设置",
    "M12 3l9 5v9l-9 5-9-5V8zM3 8l9 5 9-5M12 13v9M7.5 5.5l9 5",
  ],
  ["control", "运行控制", "M4 7h8m4 0h4M4 17h4m4 0h8M12 5h4v4h-4zM8 15h4v4H8z"],
];
$("nav").innerHTML = tabs
  .map(
    ([k, t, d]) =>
      '<button data-tab="' +
      k +
      '"><svg viewBox="0 0 24 24"><path d="' +
      d +
      '"/></svg>' +
      t +
      (k === "messages"
        ? '<span id="mail-badge" class="mail-badge" hidden>新消息</span>'
        : "") +
      "</button>",
  )
  .join("");
$("nav").onclick = (e) => {
  let b = e.target.closest("button");
  if (b) location.hash = b.dataset.tab;
};
window.onhashchange = () => {
  if (s) route();
};
const states = {
  Stopped: "已停止",
  Paused: "已暂停",
  Running: "运行中",
  Error: "运行异常",
};
const phases = {
  idle: "待机",
  index: "建立索引",
  context: "准备上下文",
  tools: "工具调用",
  model: "模型输出",
  commit: "提交检查点",
  rate_limit: "等待额度",
  backoff: "异常退避",
};
async function refresh() {
  s = await api("runtime");
  updateMailBadge();
  $('nav button[data-tab="settings"]').hidden = s.role !== "admin";
  if (tab === "settings") updateSettingsActions();
  $("#mode").textContent = s.provider === "demo" ? "离线演示" : s.model;
  $("#state").textContent =
    s.desired !== s.status ? "正在结束本轮" : states[s.status];
  $("#state").className = s.status;
  $("#error").hidden = !s.error;
  $("#error").textContent = s.error;
  const btn = (a, t, cls = "") =>
    '<button data-action="' + a + '" class="' + cls + '">' + t + "</button>";
  let ctrl =
    s.role !== "admin"
      ? "只读"
      : s.desired !== s.status
        ? btn("stop", "停止")
        : s.status === "Running"
          ? btn("pause", "暂停") + btn("stop", "停止")
          : s.status === "Paused"
            ? btn("resume", "继续运行", "primary") + btn("stop", "停止")
            : btn("start", "启动运行", "primary");
  if ($("#controls").innerHTML !== ctrl) $("#controls").innerHTML = ctrl;
  if (tab === "run") metrics();
}
$("#controls").onclick = async (e) => {
  if (e.target.dataset.action) {
    await api("runtime/" + e.target.dataset.action, {});
    await refresh();
    if (tab === "control") route();
  }
};
function metrics() {
  if (!$("#numbers")) return;
  const u = s.usage,
    t = Math.floor(s.uptime),
    clock = [Math.floor(t / 3600), Math.floor(t / 60) % 60, t % 60]
      .map((v) => String(v).padStart(2, "0"))
      .join(":");
  $("#numbers").innerHTML = [
    ["当前轮次", "#" + (s.cycle || "—")],
    ["累计运行", clock],
    ["执行阶段", phases[s.phase]],
    ["人格版本", "V" + s.version],
  ]
    .map(([k, v]) => "<div><small>" + k + "</small><b>" + v + "</b></div>")
    .join("");
  $("#stats").innerHTML = [
    ["累计激活", s.count],
    ["模型与服务调用", u.calls],
    ["Token 用量", u.tokens],
    ["已结费用", "$" + u.cost.toFixed(4)],
    ["长期记忆", s.memories],
    ["Wiki 页面", s.wiki],
    ["网络搜索", u.searches],
    ["预留 / 待核对", "$" + u.reserved.toFixed(4)],
  ]
    .map(
      ([k, v]) =>
        "<div><small>" + k + "</small><strong>" + v + "</strong></div>",
    )
    .join("");
  $("#model").textContent = s.model;
}
const labels = {
  "cycle.started": "新一轮激活",
  "cycle.committed": "检查点已提交",
  "cycle.aborted": "本轮已撤销",
  "cycle.retry": "准备重试",
  "model.started": "开始生成",
  "model.output": "公开输出",
  "text.delta": "流式输出",
  "reasoning.summary": "公开推理摘要",
  "tool.started": "请求调用工具",
  "tool.completed": "工具结果",
  "message.received": "收到消息",
  "message.read": "已读取消息",
  "message.sent": "Ocean 已发信",
  "search.results": "搜索结果",
  "memory.recalled": "记忆召回",
  "runtime.running": "开始运行",
  "runtime.stopped": "运行停止",
  "runtime.paused": "暂停运行",
  "restore.completed": "已恢复历史状态",
  "cycle.interrupted": "本轮意外中断",
};
function feed() {
  let box = $("#feed");
  if (!box || paused) return;
  const open = new Set(
    [...box.querySelectorAll("details[open]")].map((d) => d.id),
  );
  let rows = [];
  for (let r of events) {
    if (r.kind === "text.delta" && rows.at(-1)?.kind === r.kind)
      rows.at(-1).payload += r.payload;
    else if (r.kind === "model.output" && rows.at(-1)?.kind === "text.delta")
      rows[rows.length - 1] = r;
    else rows.push({ ...r });
  }
  box.innerHTML =
    rows
      .reverse()
      .slice(0, 70)
      .map((r) => {
        let p = r.payload,
          txt =
            typeof p === "string"
              ? p
              : p.error ||
                p.content ||
                p.tool ||
                p.function?.name ||
                p.model ||
                "";
        if (r.kind === "cycle.committed")
          txt =
            "C" +
            p.head +
            " · " +
            p.seconds +
            " 秒 · 保存 " +
            p.saved +
            " 条记忆";
        if (r.kind === "message.sent")
          txt = "收件人 · " + p.recipient_id;
        if (r.kind === "memory.recalled")
          txt = "召回 " + p.ids.length + " 条长期记忆";
        return (
          '<div class="event"><time>' +
          time(r.time).split(" ").pop() +
          '</time><i class="dot ' +
          (/model.output|committed|text.delta/.test(r.kind) ? "live" : "") +
          '"></i><div><strong>' +
          esc(labels[r.kind] || r.kind) +
          "</strong><small>" +
          (r.cycle ? button("cycle", "#" + r.cycle, r.cycle) : "") +
          "</small><p>" +
          esc(txt) +
          "</p>" +
          (typeof p === "object"
            ? '<details id="ev' +
              r.seq +
              '" ' +
              (open.has("ev" + r.seq) ? "open" : "") +
              "><summary>详情</summary><pre>" +
              pretty(p) +
              "</pre></details>"
            : "") +
          "</div></div>"
        );
      })
      .join("") || empty("启动后，每一轮的事件将在这里出现。");
}
function home() {
  paused = false;
  $("#view").innerHTML =
    '<section class="hero"><canvas></canvas><div class="overline">AUTONOMOUS INDIVIDUAL　/　01</div><h1>Ocean</h1><div class="row" id="numbers"></div></section><div class="grid"><section class="card"><div class="row"><h3>实时事件流</h3><button class="link" id="freeze">暂停滚动</button></div><div class="pad" id="feed"></div></section><div>' +
    card(
      "运行统计",
      '<div class="metric" id="stats"></div>',
      '<small id="model"></small>',
    ) +
    card(
      "当前自我定义",
      '<div class="entry" id="self"></div>',
      button("goto", "查看历史 →", "identity"),
    ) +
    "</div></div>";
  ro.observe($(".hero canvas"));
  metrics();
  feed();
  $("#freeze").onclick = (e) => {
    paused = !paused;
    e.target.textContent = paused ? "恢复滚动" : "暂停滚动";
    feed();
  };
  api("identity").then((p) => {
    if ($("#self")) $("#self").textContent = p.body;
  });
}
function modal(html) {
  $("#details article").innerHTML = html;
  $("#details").showModal();
  $("#details").scrollTop = 0;
}
const refs = (arr) =>
  (arr || [])
    .map((r) => button(r.kind, r.kind + " · " + r.id.slice(0, 8), r.id))
    .join("　");
function markdown(r, aliases) {
  if (!r.rendered) return esc(r.body || r.markdown);
  const box = document.createElement("div");
  box.innerHTML = r.rendered;
  const it = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
  const nodes = [];
  while (it.nextNode()) nodes.push(it.currentNode);
  for (const n of nodes) {
    if (n.parentElement.closest("code,pre")) continue;
    const rx = /\[\[([^\[\]\n]+)\]\]/g;
    let last = 0;
    const fragment = document.createDocumentFragment();
    for (const match of n.data.matchAll(rx)) {
      const title = match[1];
      if (!Object.hasOwn(aliases, title)) continue;
      fragment.append(n.data.slice(last, match.index));
      const el = document.createElement("button");
      el.className = "link";
      el.dataset.act = "wiki";
      el.dataset.id = aliases[title];
      el.textContent = title;
      fragment.append(el);
      last = match.index + match[0].length;
    }
    if (last) {
      fragment.append(n.data.slice(last));
      n.replaceWith(fragment);
    }
  }
  return box.innerHTML;
}
function diffView(text) {
  return (
    "<pre>" +
    text
      .split("\n")
      .map(
        (l) =>
          '<span class="' +
          (l[0] === "+" ? "added" : l[0] === "-" ? "removed" : "") +
          '">' +
          esc(l) +
          "</span>",
      )
      .join("\n") +
    "</pre>"
  );
}
function historyView(kind, rows, pages = []) {
  let isWiki = kind === "wiki",
    id = (r) => (isWiki ? r.revision : r.version);
  let opts = rows
    .map(
      (r, i) =>
        '<option value="' +
        esc(id(r)) +
        '">V' +
        (isWiki ? rows.length - i : r.version) +
        " · " +
        time(r.created) +
        (r.visible === null ? " · 归档" : "") +
        "</option>",
    )
    .join("");
  return (
    '<div class="toolbar"><select id="version">' +
    opts +
    '</select><span>对比</span><select id="prior">' +
    opts +
    '</select></div><div id="revision"></div>'
  );
}
async function versions(kind, rows, pages = [], archive = false) {
  let wiki = kind === "wiki",
    a = $("#prior"),
    b = $("#version");
  const aliases = wiki ? await api("wiki-links?archive=" + archive) : {};
  a.selectedIndex = Math.min(1, rows.length - 1);
  async function show() {
    let r = rows[b.selectedIndex],
      path = wiki ? "wiki/" + r.page_id : "identity";
    let d = await api(
      path +
        "/diff?a=" +
        a.value +
        "&b=" +
        b.value +
        (wiki ? "&archive=" + archive : ""),
    );
    if (!$("#revision")) return;
    $("#revision").innerHTML =
      '<div class="row"><h3>' +
      esc(wiki ? r.title : "Self Prompt · V" + r.version) +
      "</h3>" +
      (r.cycle ? button("cycle", "轮次 #" + r.cycle, r.cycle) : "") +
      "</div><p>" +
      esc(r.reason || "") +
      " " +
      esc(r.actor || "") +
      '</p><div class="md">' +
      markdown(r, aliases) +
      "</div>" +
      refs(r.refs) +
      (r.redirect_to
        ? button("wiki", "已合并，前往新页面", r.redirect_to)
        : "") +
      "<hr><h3>版本差异</h3>" +
      diffView(d.diff || "内容一致");
  }
  a.onchange = b.onchange = show;
  await show();
}
async function memoryView() {
  $("#view").innerHTML =
    '<form id="filter" class="toolbar">' +
    input(
      "query",
      s.embedding === "local" ? "文本与字符相似检索" : "语义检索",
    ) +
    input("source", "来源") +
    '<select name="type"><option value="">全部类型</option><option>observation</option><option>external</option><option>inference</option><option>reflection</option></select><select name="scope"><option value="selected">长期记忆</option><option value="raw">原始经历</option></select>' +
    input("from", "", "date") +
    input("to", "", "date") +
    '<label><input type="checkbox" name="archive" value="true">含归档</label><button class="primary">检索</button></form><div id="results"></div>';
  let next = 0;
  async function read(offset) {
    let q = new URLSearchParams(new FormData($("#filter")));
    if (!q.get("type")) q.delete("type");
    if (q.get("to")) q.set("to", q.get("to") + "T23:59:59.999Z");
    q.set("cursor", offset);
    q.set("limit", 15);
    let data = await api("memories?" + q);
    next = data.next;
    if (!$("#results")) return;
    $("#results").innerHTML =
      card(
        "记忆浏览器",
        data.items
          .map(
            (m) =>
              '<div class="entry"><small>' +
              time(m.created) +
              " · " +
              esc(m.type) +
              " · " +
              esc(m.source) +
              "</small>" +
              esc(m.text) +
              '<div class="row">' +
              button("cycle", "轮次 #" + m.cycle, m.cycle) +
              button("memory", "来源和召回记录 →", m.id) +
              "</div></div>",
          )
          .join("") || empty("没有符合条件的记忆。"),
      ) +
      '<div class="row"><button id="prev" ' +
      (!offset ? "disabled" : "") +
      '>上一页</button><button id="next" ' +
      (!next ? "disabled" : "") +
      ">下一页</button></div>";
    $("#next").onclick = () => read(next);
    $("#prev").onclick = () => read(Math.max(0, offset - 15));
  }
  $("#filter").onsubmit = (e) => {
    e.preventDefault();
    read(0);
  };
  await read(0);
}
async function wikiView(id) {
  $("#view").innerHTML =
    '<div class="toolbar"><input id="word" placeholder="搜索页面标题或正文"><label><input type="checkbox" id="archive"> 含归档</label></div><div class="grid"><div id="page"></div><div id="directory"></div></div>';
  async function load(pid) {
    const archive = $("#archive").checked,
      pages = await api("wiki?archive=" + archive);
    if (!$("#directory")) return;
    function list() {
      let q = $("#word").value.toLowerCase();
      $("#directory").innerHTML = card(
        "页面目录",
        '<div class="stack">' +
          pages
            .filter((w) => (w.title + w.markdown).toLowerCase().includes(q))
            .map((w) => button("page", w.title, w.page_id))
            .join("") +
          "</div>",
      );
    }
    $("#word").oninput = list;
    list();
    let target = pid || pages[0]?.page_id;
    if (!target) {
      $("#page").innerHTML = card(
        "认知百科",
        empty("Ocean 还没有创建 Wiki 页面。"),
      );
      return;
    }
    let rows = await api("wiki/" + target + "/versions?archive=" + archive);
    if (!rows.length) {
      $("#page").innerHTML = empty("当前路径不可见，可查看归档。");
      return;
    }
    $("#page").innerHTML = card("页面与历史", historyView("wiki", rows));
    await versions("wiki", rows, pages, archive);
  }
  $("#directory").onclick = (e) => {
    if (e.target.dataset.act === "page") load(e.target.dataset.id);
  };
  $("#archive").onchange = () => load(id);
  await load(id);
}
// Keep the read marker local to this browser, role and Ocean instance.
let seenCycle = 0;
function updateMailBadge(displayed = 0) {
  const key = "ocean.mail." + s.individual + "." + s.role;
  try {
    seenCycle = Math.max(seenCycle, Number(localStorage.getItem(key)) || 0);
    if (displayed > seenCycle) {
      seenCycle = displayed;
      localStorage.setItem(key, String(displayed));
    }
  } catch {
    seenCycle = Math.max(seenCycle, displayed);
  }
  $("#mail-badge").hidden = !(s.last_sent_cycle > seenCycle);
}
document.addEventListener("visibilitychange", () => {
  if (tab === "messages" && !document.hidden) window.updateMessages?.();
});
function messageRow(m) {
  const outgoing = m.direction === "out";
  const label = outgoing
    ? { proactive: "主动发信", reply: "回复", standalone: "独立消息" }[m.kind] || "已发布"
    : !m.processed ? "待处理" : m.replied ? "已回复" : "已处理未回复";
  const who = identities.find((i) => i.id === m.sender)?.name || m.sender;
  const sender = outgoing ? "Ocean → " + who : who + " → Ocean";
  const cycle = m.processed ? " · " + button("cycle", "#" + m.processed, m.processed) : "";
  return `<div class="entry mail${outgoing ? " outgoing" : ""}">
    <small><span class="mail-label">${label}</span>${esc(sender)} · ${time(m.time)}${cycle}</small><div>${esc(m.content)}</div></div>`;
}
async function messages() {
  let offset = 0, serial = 0;
  $("#view").innerHTML =
    (identities.length
      ? card(
          "发送消息",
          '<form id="send"><select name="sender_id">' +
            identities
              .map(
                (i) =>
                  '<option value="' +
                  esc(i.id) +
                  '">' +
                  esc(i.name) +
                  " · " +
                  esc(i.id) +
                  "</option>",
              )
              .join("") +
            '</select><textarea required maxlength="4000" name="content" placeholder="写给 Ocean，消息将在下一轮被读取。"></textarea><button class="primary">发送消息</button></form>',
        )
      : "") +
    card(
      "交流记录",
      '<p class="mail-hint">即使没有新来信，Ocean 也可以主动联系你。消息按最新时间排列。</p><div id="thread"></div><div class="row"><button id="back">上一页</button><button id="more">下一页</button></div>',
    );
  const thread = $("#thread");
  async function update() {
    const request = ++serial;
    const rows = await api("messages?cursor=" + offset);
    if (request !== serial || thread !== $("#thread")) return;
    thread.innerHTML = rows.map(messageRow).join("") || empty("还没有交流记录。");
    if (!offset && !document.hidden) {
      const latest = rows.find((m) => m.direction === "out");
      if (latest) updateMailBadge(latest.processed);
    }
    $("#back").disabled = !offset;
    $("#more").disabled = rows.length < 50;
  }
  $("#back").onclick = () => {
    offset -= 50;
    update();
  };
  $("#more").onclick = () => {
    offset += 50;
    update();
  };
  if ($("#send"))
    $("#send").onsubmit = async (e) => {
      e.preventDefault();
      let form = e.target;
      let btn = form.querySelector("button");
      btn.disabled = true;
      try {
        await api("messages", Object.fromEntries(new FormData(form)), {
          "Idempotency-Key": crypto.randomUUID(),
        });
        form.elements.content.value = "";
        offset = 0;
        await update();
      } finally {
        btn.disabled = false;
      }
    };
  window.updateMessages = update;
  await update();
}
async function control() {
  let prompts = await api("identity/versions");
  const lim = s.limits,
    u = s.today;
  const rows = [
    [
      "今日费用（含预留）",
      "$" + (u.cost + u.reserved).toFixed(5) + " / $" + lim.daily_usd,
    ],
    ["今日请求", u.calls + " / " + lim.daily_requests],
    ["今日搜索", u.searches + " / " + lim.searches_per_day],
    ["每分钟上限", lim.requests_per_minute],
    ["单轮超时", lim.cycle_seconds + " 秒"],
    ["单轮工具上限", lim.tools],
    ["单轮模型调用", lim.model_calls],
    ["嵌入服务", s.embedding],
    ["搜索服务", s.search],
    ["本地容量上限", lim.max_db_mb + " MB"],
  ];
  const panel =
    '<form class="stack" id="restore"><label>恢复范围<select name="mode"><option value="prompt_only">仅恢复人格</option><option value="full">完整状态回退</option></select></label><label>目标版本<select name="target"></select></label><button type="button" id="older" hidden>加载更早检查点</button><label>恢复原因<textarea required name="reason" maxlength="180"></textarea></label><p>保留实际费用、已发消息和完整审计。恢复后由开发者手动启动。</p><button class="primary">预览影响</button></form>';
  $("#view").innerHTML =
    '<div class="grid">' +
    card(
      "恢复历史状态",
      s.role !== "admin"
        ? "仅开发者可恢复"
        : !["Stopped", "Paused"].includes(s.status)
          ? "请先暂停或停止运行，等待本轮结束。"
          : panel,
    ) +
    card(
      "运行预算 · UTC",
      rows
        .map(
          ([k, v]) =>
            '<div class="row entry"><span>' +
            k +
            "</span><b>" +
            esc(v) +
            "</b></div>",
        )
        .join(""),
    ) +
    "</div>" +
    card(
      "个体记录",
      "<p>个体 ID　" +
        s.individual +
        "</p><p>首次启动　" +
        time(s.started) +
        "</p><p>当前检查点　C" +
        s.head +
        "</p>",
    );
  let form = $("#restore");
  if (!form) return;
  let before = 0;
  async function choices(append = false) {
    let full = form.elements.mode.value === "full";
    if (!append) {
      form.elements.target.innerHTML = "";
      before = 0;
    }
    let rows = full ? await api("checkpoints?before=" + before) : prompts;
    for (let r of rows)
      form.elements.target.add(
        new Option(
          (full ? "C" + r.id + " · V" + r.prompt : "V" + r.version) +
            " · " +
            time(r.created) +
            (r.visible === null ? " · 归档" : ""),
          full ? r.id : r.version,
        ),
      );
    before = rows.at(-1)?.id || 0;
    $("#older").hidden = !full || rows.length < 100;
  }
  form.elements.mode.onchange = () => choices();
  $("#older").onclick = () => choices(true);
  await choices();
  form.onsubmit = async (e) => {
    e.preventDefault();
    let p = {
      mode: form.elements.mode.value,
      expected_head: s.head,
      reason: form.elements.reason.value,
    };
    p[p.mode === "full" ? "checkpoint_id" : "prompt_version"] = Number(
      form.elements.target.value,
    );
    let r = await api("restores/preview", p);
    modal(
      "<h2>确认恢复至 V" +
        r.source_version +
        " 的人格</h2><p>当前 C" +
        r.before +
        " · 恢复基础 C" +
        r.parent +
        "</p><p>将隐藏 " +
        r.hidden +
        " 条记忆，影响 " +
        r.pages +
        " 个页面，保留 " +
        r.pending +
        " 条待处理消息。</p><pre>" +
        esc(p.reason) +
        '</pre><button id="confirm" class="primary">确认恢复</button>',
    );
    const key = crypto.randomUUID();
    $("#confirm").onclick = async () => {
      await api("restores", p, {
        "Idempotency-Key": key,
        "X-Preview": r.preview,
      });
      $("#details").close();
      notice("已恢复，当前未运行");
      await refresh();
      route();
    };
  };
}
async function route() {
  $("#details").close();
  const [key, id] = location.hash.slice(1).split("/");
  const item =
    tabs.find(
      (x) => x[0] === key && (key !== "settings" || s.role === "admin"),
    ) || tabs[0];
  tab = item[0];
  $("#title").textContent = item[1];
  document
    .querySelectorAll("nav button")
    .forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  if (window.matchMedia("(max-width:1000px)").matches) {
    $("nav button.active")?.scrollIntoView({
      block: "nearest",
      inline: "center",
    });
  }
  window.updateMessages = null;
  $("#view").innerHTML = "";
  if (tab === "run") home();
  if (tab === "settings") await settingsView();
  if (tab === "memory") await memoryView();
  if (tab === "messages") await messages();
  if (tab === "control") await control();
  if (tab === "wiki") await wikiView(id);
  if (tab === "identity") {
    let rows = await api("identity/versions");
    if (tab !== "identity") return;
    $("#view").innerHTML = card(
      "自我定义与历史",
      historyView("identity", rows),
    );
    $("#view").insertAdjacentHTML(
      "beforeend",
      card(
        "演化时间线",
        '<div class="toolbar"><input id="facet" placeholder="筛选改动文字，如兴趣、性格、目标、价值观"></div><div id="timeline"></div>',
      ),
    );
    const timeline = () => {
      let list = "";
      rows.forEach((row, i) => {
        const prev = rows[i + 1]?.body || "";
        const delta = [
          ...row.body.split("\n").filter((x) => !prev.split("\n").includes(x)),
          ...prev.split("\n").filter((x) => !row.body.split("\n").includes(x)),
        ];
        if (
          ![row.reason, ...delta]
            .join(" ")
            .toLowerCase()
            .includes($("#facet").value.toLowerCase())
        )
          return;
        list +=
          '<div class="entry"><small>' +
          time(row.created) +
          " · " +
          esc(row.actor) +
          (row.visible === null ? " · 归档" : "") +
          "</small>" +
          button("version", "V" + row.version + "　" + row.reason, i) +
          "</div>";
      });
      $("#timeline").innerHTML = list || empty("没有匹配的变更。");
    };
    $("#facet").oninput = timeline;
    timeline();
    $("#timeline").onclick = (e) => {
      if (e.target.dataset.act !== "version") return;
      const i = Number(e.target.dataset.id);
      $("#version").selectedIndex = i;
      $("#prior").selectedIndex = Math.min(rows.length - 1, i + 1);
      $("#version").onchange();
      window.scrollTo(0, 0);
    };
    await versions("identity", rows);
  }
}
document.addEventListener("click", async (e) => {
  let { act, id } = e.target.dataset;
  if (act === "cycle") {
    let row = await api("cycles/" + id);
    while (row.events.length % 200 === 0 && row.events.length) {
      const more = await api(
        "cycles/" + id + "?after=" + row.events.at(-1).seq,
      );
      if (!more.events.length) break;
      row.events.push(...more.events);
    }
    modal("<h2>轮次 #" + esc(id) + "</h2><pre>" + pretty(row) + "</pre>");
  }
  if (act === "goto") location.hash = id;
  if (act === "wiki") {
    let hash = "#wiki/" + id;
    if (location.hash === hash) route();
    else location.hash = hash;
  }
  if (act === "memory") {
    let m = await api("memories/" + id),
      r = await api("memories/" + id + "/recalls");
    modal(
      "<h2>记忆原文</h2><pre>" +
        esc(m.text) +
        "</pre>" +
        button("cycle", "轮次 #" + m.cycle, m.cycle) +
        "　" +
        refs(m.refs) +
        "<h3>召回记录</h3><pre>" +
        pretty(r) +
        "</pre>",
    );
  }
  if (act === "message") location.hash = "messages";
  if (act === "event") {
    let r =
      events.find((r) => r.seq === +id) ||
      (await api("history?before=" + (Number(id) + 1))).at(-1);
    modal("<h2>原始事件</h2><pre>" + pretty(r) + "</pre>");
  }
});
async function boot() {
  await refresh();
  $("#login").hidden = true;
  $("#shell").hidden = false;
  [identities, events] = await Promise.all([api("identities"), api("history")]);
  await route();
  stream = new EventSource("/api/events?after=" + (events.at(-1)?.seq || 0));
  stream.onopen = () => {
    $("#conn").textContent = "事件流已连接";
    $("#conn").style.color = "var(--teal)";
  };
  stream.onerror = () => {
    $("#conn").textContent = "正在重新连接";
    $("#conn").style.color = "#b54933";
  };
  stream.onmessage = (e) => {
    const r = JSON.parse(e.data);
    if (r.kind === "message.sent" && r.cycle > seenCycle) {
      if (tab !== "messages" && !document.hidden)
        notice("Ocean 发来了新消息，可在「交流记录」查看。");
    }
    if (r.kind === "cycle.started") {
      s.cycle = r.cycle;
      s.count = Math.max(s.count, r.cycle);
      s.phase = "context";
      if (tab === "run") metrics();
    }
    if (r.kind === "model.started") {
      s.phase = "model";
      if (tab === "run") metrics();
    }
    if (r.kind === "cycle.committed" || r.kind === "restore.completed") {
      if (r.payload.version !== s.version && tab === "run") {
        api("identity").then((p) => {
          if ($("#self")) $("#self").textContent = p.body;
        });
      }
      refresh();
    }
    events.push(r);
    if (events.length > 300) events.shift();
    if (!updateSerial)
      updateSerial = requestAnimationFrame(() => {
        feed();
        updateSerial = 0;
      });
    if (
      tab === "messages" &&
      (r.kind === "message.received" ||
        (r.kind === "cycle.committed" && (r.payload.sent || r.payload.received)))
    )
      window.updateMessages?.();
    if (
      tab === "control" &&
      r.kind === "cycle.committed" &&
      s.desired === "Paused"
    )
      refresh().then(route);
  };
  timer = setInterval(refresh, 1800);
}
$("#auth").onsubmit = async (e) => {
  e.preventDefault();
  await api(
    "session",
    {},
    { Authorization: "Bearer " + $("#auth input").value.trim() },
  );
  $("#auth input").value = "";
  await boot();
};
$("#logout").onclick = async () => {
  await api("session", null, {}, "DELETE");
  location.reload();
};
boot().catch((e) => {
  if (!$("#login").hidden) return;
  notice(e.message);
});
