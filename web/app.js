const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const nf = new Intl.NumberFormat("zh-CN");
const money = value => "£" + Number(value || 0).toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const compactMoney = value => "£" + Number(value || 0).toLocaleString("zh-CN", { notation: "compact", maximumFractionDigits: 1 });
const pct = value => value == null ? "—" : (Number(value) * 100).toFixed(1) + "%";

const state = {
  sessionId: "web-" + Math.random().toString(36).slice(2, 10),
  busy: false,
  evaluation: null,
  health: null,
};

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, char => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;"
  })[char]);
}

function inlineMarkdown(text) {
  return escapeHtml(text)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/`(.+?)`/g, "<code>$1</code>");
}

function renderMarkdown(markdown) {
  const lines = String(markdown || "").split("\n");
  const html = [];
  let index = 0;
  while (index < lines.length) {
    const line = lines[index].trim();
    if (!line) { index++; continue; }
    if (line.startsWith("|") && lines[index + 1]?.match(/^\s*\|?[\s:|-]+\|?\s*$/)) {
      const headers = line.split("|").slice(1, -1).map(cell => cell.trim());
      const separatorIndex = index + 1;
      const body = [];
      index += 2;
      while (index < lines.length && lines[index].trim().startsWith("|")) {
        body.push(lines[index].trim().split("|").slice(1, -1).map(cell => cell.trim()));
        index++;
      }
      html.push(`<table><thead><tr>${headers.map(h => `<th>${inlineMarkdown(h)}</th>`).join("")}</tr></thead><tbody>${body.map(row => `<tr>${row.map(c => `<td>${inlineMarkdown(c)}</td>`).join("")}</tr>`).join("")}</tbody></table>`);
      continue;
    }
    if (line.startsWith("# ")) { html.push(`<h1>${inlineMarkdown(line.slice(2))}</h1>`); index++; continue; }
    if (line.startsWith("## ")) { html.push(`<h2>${inlineMarkdown(line.slice(3))}</h2>`); index++; continue; }
    if (line.startsWith("### ")) { html.push(`<h3>${inlineMarkdown(line.slice(4))}</h3>`); index++; continue; }
    if (line.startsWith("> ")) { html.push(`<blockquote>${inlineMarkdown(line.slice(2))}</blockquote>`); index++; continue; }
    if (/^\d+\.\s/.test(line)) {
      const items = [];
      while (index < lines.length && /^\d+\.\s/.test(lines[index].trim())) {
        items.push(`<li>${inlineMarkdown(lines[index].trim().replace(/^\d+\.\s/, ""))}</li>`); index++;
      }
      html.push(`<ol>${items.join("")}</ol>`); continue;
    }
    if (/^[-*]\s/.test(line)) {
      const items = [];
      while (index < lines.length && /^[-*]\s/.test(lines[index].trim())) {
        items.push(`<li>${inlineMarkdown(lines[index].trim().slice(2))}</li>`); index++;
      }
      html.push(`<ul>${items.join("")}</ul>`); continue;
    }
    const paragraph = [];
    while (index < lines.length && lines[index].trim() && !/^(#|>|[-*]\s|\d+\.\s|\|)/.test(lines[index].trim())) {
      paragraph.push(inlineMarkdown(lines[index].trim())); index++;
    }
    if (paragraph.length) html.push(`<p>${paragraph.join("<br>")}</p>`); else index++;
  }
  return html.join("");
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(payload.detail) ? payload.detail.map(x => x.msg).join("；") : payload.detail;
    throw new Error(detail || `请求失败（HTTP ${response.status}）`);
  }
  return payload;
}

function toast(message) {
  const element = $("#toast");
  element.textContent = message;
  element.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => element.classList.remove("show"), 2600);
}

async function loadHealth() {
  try {
    const health = await api("/api/health");
    state.health = health;
    $("#health-dot").classList.add("ok");
    $("#health-label").textContent = "分析服务在线";
    $("#compute-mode").textContent = health.agent.llm_configured ? "LLM + 只读 SQL" : "本地 SQL · 规则规划";
    $("#model-pill").textContent = health.agent.llm_configured ? "LLM + Grounded tools" : "Local grounded agent";
    const meta = health.database.meta;
    $("#date-range").textContent = `${meta.date_min.slice(0, 10)} — ${meta.date_max.slice(0, 10)}`;
    $("#kb-count").textContent = $(".knowledge-card") ? $$(".knowledge-card").length + " 份文档" : "5 份文档";
  } catch (error) {
    $("#health-dot").classList.add("error");
    $("#health-label").textContent = "分析服务不可用";
    $("#compute-mode").textContent = "连接失败";
    toast(error.message);
  }
}

async function loadOverview() {
  try {
    const data = await api("/api/overview");
    const k = data.kpis;
    const cards = [
      ["全周期净销售额", money(k.net_sales_gbp), "有效销售 · GBP", "£"],
      ["有效订单", nf.format(k.orders), `${data.meta.valid_sales_rows} 行有效明细`, "#"],
      ["可识别客户", nf.format(k.identifiable_customers), "CustomerID 非空去重", "人"],
      ["平均客单价", money(k.avg_order_value_gbp), "净销售额 ÷ 有效订单", "均"],
      ["取消金额率", pct(k.cancellation_rate), `取消金额 ${compactMoney(k.cancellation_value_gbp)}`, "↘"],
    ];
    $("#kpi-grid").innerHTML = cards.map(([label, value, note, icon]) => `
      <article class="kpi-card"><div class="kpi-label"><span>${escapeHtml(icon)}</span>${escapeHtml(label)}</div><div class="kpi-value">${escapeHtml(value)}</div><div class="kpi-note">${escapeHtml(note)}</div></article>`).join("");
    renderTrendChart(data.trend.rows);
    renderBars("#country-chart", data.countries.rows.map(row => ({ label: row.label, share: row.share, value: row.value })));
    renderBars("#rfm-chart", data.rfm.segments.map((row, i) => ({ label: row.segment, share: row.monetary_share, value: row.monetary, orange: i > 0 })), true);
    const passed = data.quality_checks.filter(row => row.passed).length;
    const total = data.quality_checks.length;
    $("#quality-chip").textContent = `${passed} / ${total} 通过`;
    $("#quality-chip").style.background = passed === total ? "var(--green-soft)" : "var(--orange-soft)";
    $("#quality-list").innerHTML = data.quality_checks.map(row => `<div class="quality-item"><span class="check">${row.passed ? "✓" : "!"}</span><div><strong>${escapeHtml(row.name)}</strong><small>${escapeHtml(row.details)}</small></div></div>`).join("");
  } catch (error) {
    toast("经营总览加载失败：" + error.message);
  }
}

function renderTrendChart(rows) {
  if (!rows.length) return;
  const width = 980, height = 200, left = 46, right = 18, top = 15, bottom = 30;
  const values = rows.map(row => Number(row.value));
  const max = Math.max(...values) * 1.1 || 1;
  const innerW = width - left - right, innerH = height - top - bottom;
  const points = values.map((value, i) => ({
    x: left + (rows.length === 1 ? innerW / 2 : innerW * i / (rows.length - 1)),
    y: top + innerH * (1 - value / max),
    value, label: rows[i].label,
  }));
  const line = points.map((point, i) => `${i ? "L" : "M"}${point.x.toFixed(1)},${point.y.toFixed(1)}`).join(" ");
  const area = `${line} L${points.at(-1).x.toFixed(1)},${top + innerH} L${points[0].x.toFixed(1)},${top + innerH} Z`;
  const grid = [0, .25, .5, .75, 1].map(ratio => {
    const y = top + innerH * (1 - ratio);
    return `<line class="chart-grid-line" x1="${left}" x2="${width - right}" y1="${y}" y2="${y}"/><text class="chart-axis-label" x="${left - 7}" y="${y + 3}" text-anchor="end">${compactMoney(max * ratio)}</text>`;
  }).join("");
  const dots = points.map(point => `<g><circle class="chart-dot" cx="${point.x}" cy="${point.y}" r="4"><title>${escapeHtml(point.label)}：${money(point.value)}</title></circle><text class="chart-axis-label" x="${point.x}" y="${height - 7}" text-anchor="middle">${escapeHtml(point.label.slice(2))}</text></g>`).join("");
  $("#trend-chart").innerHTML = `<svg viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" role="img" aria-label="月度净销售额折线图"><defs><linearGradient id="areaGradient" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0f6b5c" stop-opacity=".22"/><stop offset="1" stop-color="#0f6b5c" stop-opacity=".01"/></linearGradient></defs>${grid}<path class="chart-area" d="${area}"/><path class="chart-line" d="${line}"/>${dots}</svg>`;
}

function renderBars(selector, rows, orangeAfterFirst = false) {
  const max = Math.max(...rows.map(row => row.share), 0.0001);
  $(selector).innerHTML = rows.map((row, index) => `
    <div class="bar-row"><span class="bar-label" title="${escapeHtml(row.label)}">${escapeHtml(row.label)}</span><div class="bar-track"><div class="bar-fill ${orangeAfterFirst && index ? "orange" : ""}" style="width:${Math.max(2, row.share / max * 100).toFixed(1)}%"></div></div><span class="bar-value">${pct(row.share)}</span></div>`).join("");
}

function welcomeMessage() {
  return `
    <div class="message assistant">
      <span class="msg-avatar">AI</span>
      <div><div class="bubble">
        <p><strong>你好，我是经营分析助理。</strong></p>
        <p>我会先确认指标口径，再调用只读 SQL 工具计算，最后用中文解释结果。你可以直接问销售额、国家/商品排行、取消订单、RFM 客群，或让我生成经营报告。</p>
        <p>直接说“<strong>再看 11 月</strong>”或“<strong>去掉取消订单</strong>”，我也会继承上一轮的时间和筛选条件。</p>
      </div>
      <div class="msg-meta"><span class="meta-chip good">知识库已加载</span><span class="meta-chip">只读 SQLite</span><span class="meta-chip">GBP</span></div></div>
    </div>`;
}

function appendMessage(role, content, reply = null) {
  const wrapper = document.createElement("div");
  wrapper.className = `message ${role}`;
  if (role === "user") {
    wrapper.innerHTML = `<span class="msg-avatar">你</span><div class="bubble">${inlineMarkdown(content).replace(/\n/g, "<br>")}</div>`;
  } else {
    const citations = (reply.citations || []).map(c => `<span class="cite-chip" title="${escapeHtml(c.source)} · ${escapeHtml(c.anchor)}">${escapeHtml(c.title)}</span>`).join("");
    const meta = [
      reply.mode === "grounded" ? `<span class="meta-chip good">工具已执行</span>` : "",
      reply.planner?.source === "llm"
        ? `<span class="meta-chip good">LLM 规划 ${Math.round((reply.planner.confidence || 0) * 100)}%</span>`
        : "",
      `<span class="meta-chip">${Number(reply.latency_ms || 0).toFixed(0)} ms</span>`,
      reply.llm?.used ? `<span class="meta-chip good">${escapeHtml(reply.llm.model || "LLM")}</span>` : `<span class="meta-chip">本地可靠模式</span>`,
    ].join("");
    const follow = (reply.suggestions || []).map(text => `<button type="button" data-followup="${escapeHtml(text)}">${escapeHtml(text)}</button>`).join("");
    wrapper.innerHTML = `<span class="msg-avatar">AI</span><div style="min-width:0"><div class="bubble">${renderMarkdown(content)}${citations ? `<div class="cite-row">${citations}</div>` : ""}</div><div class="msg-meta">${meta}</div>${follow ? `<div class="follow-ups">${follow}</div>` : ""}</div>`;
  }
  $("#messages").appendChild(wrapper);
  $("#messages").scrollTop = $("#messages").scrollHeight;
  return wrapper;
}

function showTyping() {
  const wrapper = document.createElement("div");
  wrapper.className = "message assistant"; wrapper.id = "typing-message";
  wrapper.innerHTML = `<span class="msg-avatar">AI</span><div class="bubble"><div class="typing"><i></i><i></i><i></i></div></div>`;
  $("#messages").appendChild(wrapper);
  $("#messages").scrollTop = $("#messages").scrollHeight;
}

async function sendMessage(text) {
  const message = String(text || "").trim();
  if (!message || state.busy) return;
  state.busy = true;
  $("#send-btn").disabled = true;
  $("#chat-input").value = "";
  $("#chat-input").style.height = "auto";
  appendMessage("user", message);
  showTyping();
  try {
    const reply = await api("/api/chat", { method: "POST", body: JSON.stringify({ message, session_id: state.sessionId }) });
    $("#typing-message")?.remove();
    appendMessage("assistant", reply.answer, reply);
    updateContext(reply.session, reply);
  } catch (error) {
    $("#typing-message")?.remove();
    appendMessage("assistant", `当前无法完成分析：${escapeHtml(error.message)}`);
  } finally {
    state.busy = false;
    $("#send-btn").disabled = false;
    $("#chat-input").focus();
  }
}

function updateContext(session, reply) {
  $("#turn-count").textContent = `第 ${session.turn_count || 0} 轮`;
  if (!session.current_intent) return;
  $("#context-empty").hidden = true;
  const grid = $("#context-grid");
  grid.hidden = false;
  const metricLabels = { net_sales_gbp: "净销售额", adjusted_sales_gbp: "含取消单调整后销售额", cancellation_value_gbp: "取消金额", rfm_segmentation: "RFM 客群", operating_report: "经营报告" };
  const groupLabels = { country: "按国家/地区", product: "按商品", month: "按月", day: "按天", segment: "按客群", total: "总计", report: "综合报告" };
  const period = session.start_date ? `${session.start_date.slice(2)} → ${session.end_date.slice(2)}` : "不适用";
  const items = [
    ["指标", metricLabels[session.current_metric] || session.current_metric || "—"],
    ["时间范围", period],
    ["分组", groupLabels[session.group_by] || session.group_by || "—"],
    ["国家/主体", session.country || "全部市场", true],
    ["取消订单", session.current_intent === "rfm" || session.current_intent === "report" ? (session.current_intent === "report" ? "排除" : "不适用") : (session.exclude_cancellations ? "已排除" : "已计入冲减")],
    ["最近主体", session.last_subject || "—"],
  ];
  grid.innerHTML = items.map(([label, value, wide]) => `<div class="ctx-item ${wide ? "wide" : ""}"><span>${escapeHtml(label)}</span><strong title="${escapeHtml(value)}">${escapeHtml(value)}</strong></div>`).join("");
  renderTrace(reply);
}

function renderTrace(reply) {
  const box = $("#trace-box");
  if (!reply.trace?.length) {
    box.className = "trace-empty";
    box.textContent = reply.mode === "knowledge" || reply.mode === "refusal" ? "本轮未调用数据工具：问题由知识库口径直接回答。" : "本轮未调用工具。";
    return;
  }
  box.className = "";
  box.innerHTML = reply.trace.map(trace => `<div class="trace-item"><span class="trace-icon ${trace.status === "error" ? "error" : ""}">${trace.status === "error" ? "!" : "✓"}</span><div><strong>${escapeHtml(trace.name)}</strong><small>${escapeHtml(JSON.stringify(trace.arguments))} · ${Number(trace.duration_ms).toFixed(1)} ms${trace.error ? " · " + escapeHtml(trace.error) : ""}</small></div></div>`).join("") + `<div class="trace-total"><span>总延迟</span><strong>${Number(reply.latency_ms).toFixed(1)} ms</strong></div>`;
}

async function resetChat() {
  await api("/api/chat/reset", { method: "POST", body: JSON.stringify({ session_id: state.sessionId }) }).catch(() => {});
  state.sessionId = "web-" + Math.random().toString(36).slice(2, 10);
  $("#messages").innerHTML = welcomeMessage();
  $("#context-empty").hidden = false;
  $("#context-grid").hidden = true;
  $("#turn-count").textContent = "第 0 轮";
  $("#trace-box").className = "trace-empty";
  $("#trace-box").textContent = "发送问题后，可在这里看到调用了哪些工具、耗时以及是否成功。";
  toast("已开启新会话，上下文已清空");
}

function switchView(view) {
  $$(".nav-item").forEach(button => button.classList.toggle("active", button.dataset.view === view));
  $$(".view").forEach(section => section.classList.toggle("active", section.id === `view-${view}`));
  const headings = {
    dashboard: ["RETAIL INTELLIGENCE / 经营分析", "今天，经营情况怎么样？"],
    evaluation: ["EVALUATION / 效果评测", "用固定考卷证明可靠性"],
    knowledge: ["KNOWLEDGE BASE / 数据口径", "每个数字，都有章可循"],
  };
  $("#view-eyebrow").textContent = headings[view][0];
  $("#view-title").textContent = headings[view][1];
  window.scrollTo({ top: 0, behavior: "smooth" });
}

async function loadEvaluation() {
  try {
    const data = await api("/api/evaluation");
    state.evaluation = data;
    if (!data.available) {
      $("#eval-date").textContent = "尚未运行";
      $("#eval-count").textContent = "运行评测脚本后显示真实结果";
      $("#variant-grid").innerHTML = `<div class="panel" style="grid-column:1/-1;padding:24px;color:#6d7a74">还没有评测结果。请在项目目录运行 <code>python scripts/run_evaluation.py</code>。</div>`;
      return;
    }
    $("#eval-date").textContent = String(data.generated_at).slice(0, 10);
    $("#eval-count").textContent = `${data.question_count} 道固定题 · ${data.dataset_note}`;
    $("#variant-grid").innerHTML = data.variants.map(variant => {
      const m = variant.metrics;
      return `<article class="variant-card ${variant.recommended ? "active" : ""}">
        <span class="tag">${escapeHtml(variant.tag)}</span><h3>${escapeHtml(variant.name)}</h3><p>${escapeHtml(variant.description)}</p>
        <div class="variant-metric"><strong>${pct(m.answer_accuracy)}</strong><span>综合答对率</span></div>
        <div class="mini-track"><i style="width:${Math.max(0, m.answer_accuracy * 100).toFixed(1)}%"></i></div>
        <div class="variant-detail"><span>意图 <b>${pct(m.intent_accuracy)}</b></span><span>工具 <b>${m.tool_selection_accuracy == null ? "不适用" : pct(m.tool_selection_accuracy)}</b></span><span>数值 <b>${m.numeric_accuracy == null ? "不适用" : pct(m.numeric_accuracy)}</b></span><span>口径 <b>${m.grounding_accuracy == null ? "不适用" : pct(m.grounding_accuracy)}</b></span><span>多轮 <b>${pct(m.multi_turn_accuracy)}</b></span><span>拒答 <b>${pct(m.refusal_accuracy)}</b></span><span>P50 <b>${Number(m.p50_ms).toFixed(0)} ms</b></span><span>P95 <b>${Number(m.p95_ms).toFixed(0)} ms</b></span></div>
      </article>`;
    }).join("");
    const categories = [...new Set(data.cases.map(item => item.category))];
    $("#eval-filter").innerHTML = `<option value="all">全部类别（${data.cases.length}）</option>` + categories.map(category => `<option value="${escapeHtml(category)}">${escapeHtml(category)}</option>`).join("");
    renderEvalRows("all");
  } catch (error) { toast("评测结果加载失败：" + error.message); }
}

function renderEvalRows(category) {
  const cases = state.evaluation.cases.filter(item => category === "all" || item.category === category);
  $("#eval-table tbody").innerHTML = cases.map(item => `<tr><td><strong>${escapeHtml(item.id)}</strong></td><td>${escapeHtml(item.category)}${item.follow_up ? `<br><span class="pass">多轮</span>` : ""}</td><td>${escapeHtml(item.question)}</td><td>${item.expected_tool ? `<span class="tool-code">${escapeHtml(item.expected_tool)}</span>` : "—"}</td><td>${item.actual_tools?.length ? item.actual_tools.map(tool => `<span class="tool-code">${escapeHtml(tool)}</span>`).join(" ") : "—"}</td><td><span class="${item.passed ? "pass" : "fail"}">${item.passed ? "通过" : "未通过"}</span><br><small>数值 ${item.numeric_ok ? "✓" : "—"} · 口径 ${item.grounding_ok ? "✓" : "—"}</small></td><td>${Number(item.latency_ms).toFixed(0)} ms</td></tr>`).join("");
}

async function loadKnowledge() {
  try {
    const data = await api("/api/knowledge");
    $("#knowledge-grid").innerHTML = data.documents.map(doc => `<article class="panel knowledge-card"><header><div><h3>${escapeHtml(doc.title)}</h3><small>${escapeHtml(doc.filename)}</small></div><span>${doc.sections} 个口径段落</span></header><div class="knowledge-body">${renderMarkdown(doc.content)}</div></article>`).join("");
  } catch (error) { toast("知识库加载失败：" + error.message); }
}

function bindEvents() {
  $("#chat-form").addEventListener("submit", event => { event.preventDefault(); sendMessage($("#chat-input").value); });
  $("#chat-input").addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); sendMessage($("#chat-input").value); }
  });
  $("#chat-input").addEventListener("input", event => {
    event.target.style.height = "auto"; event.target.style.height = Math.min(event.target.scrollHeight, 105) + "px";
  });
  $("#quick-prompts").addEventListener("click", event => {
    const button = event.target.closest("[data-prompt]"); if (button) sendMessage(button.dataset.prompt);
  });
  $("#messages").addEventListener("click", event => {
    const button = event.target.closest("[data-followup]"); if (button) sendMessage(button.dataset.followup);
  });
  $("#reset-chat").addEventListener("click", resetChat);
  $$(".nav-item").forEach(button => button.addEventListener("click", () => switchView(button.dataset.view)));
  $("#eval-filter").addEventListener("change", event => renderEvalRows(event.target.value));
}

async function init() {
  $("#messages").innerHTML = welcomeMessage();
  bindEvents();
  await Promise.all([loadHealth(), loadOverview(), loadEvaluation(), loadKnowledge()]);
}
init();

