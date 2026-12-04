import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";
import { z } from "zod";

const ToggleAuxPaneSchema = z.object({ isError: z.boolean().optional() }).passthrough();

const GROUP_THEME = {
  "1": { name: "蓝", css: "var(--g1)", bg: "var(--g1-bg)" },
  "2": { name: "青", css: "var(--g2)", bg: "var(--g2-bg)" },
  "3": { name: "绿", css: "var(--g3)", bg: "var(--g3-bg)" },
  "4": { name: "黄", css: "var(--g4)", bg: "var(--g4-bg)" },
  "5": { name: "橙", css: "var(--g5)", bg: "var(--g5-bg)" },
  "6": { name: "粉", css: "var(--g6)", bg: "var(--g6-bg)" },
  "7": { name: "紫", css: "var(--g7)", bg: "var(--g7-bg)" },
  "8": { name: "红", css: "var(--g8)", bg: "var(--g8-bg)" },
};

const ICON = {
  focus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/></svg>',
  fold: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="4 14 10 14 10 20"/><polyline points="20 10 14 10 14 4"/><line x1="14" y1="10" x2="21" y2="3"/><line x1="3" y1="21" x2="10" y2="14"/></svg>',
  close: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>',
  copy: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>',
  plus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>',
  send: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>',
  spark: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l1.9 5.8L20 11l-6.1 2.2L12 19l-1.9-5.8L4 11l6.1-2.2z"/></svg>',
  download: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>',
  term: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="4 17 10 11 4 5"/><line x1="12" y1="19" x2="20" y2="19"/></svg>',
  check: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>',
  folder: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>',
};

const state = {
  tab: "groups",
  dash: null,
  busy: false,
  selectedJobId: null,
  initService: "gemini",
  dispatchSlots: {
    "1": { enabled: true, service: "gemini", subtask: "" },
    "2": { enabled: true, service: "chatgpt", subtask: "" },
    "3": { enabled: false, service: "gemini", subtask: "" },
    "4": { enabled: false, service: "chatgpt", subtask: "" },
    "5": { enabled: false, service: "gemini", subtask: "" },
    "6": { enabled: false, service: "chatgpt", subtask: "" },
    "7": { enabled: false, service: "grok", subtask: "" },
    "8": { enabled: false, service: "chatgpt", subtask: "" },
  },
  dispatchQuestion: "",
  dispatchContextFiles: "",
  dispatchIncludeDiff: false,
  dispatchConcise: true,
  dispatchCollect: true,
  dispatchCollapse: true,
  replyViewer: null,
  verifyCmd: "swift test",
  verifyTarget: "",
  canMessageHost: false,
};

const app = new App({ name: "Web Handoff", version: "1.3.1" }, {});

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function groupVars(num) {
  const t = GROUP_THEME[String(num)] || GROUP_THEME["1"];
  return `--gc:${t.css};--gc-bg:${t.bg};`;
}

let toastTimer = null;
function toast(msg) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 3000);
}

function copyText(text, okMsg) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(() => toast(okMsg)).catch(() => fallbackCopy(text, okMsg));
  } else {
    fallbackCopy(text, okMsg);
  }
}

function fallbackCopy(text, okMsg) {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  try { document.execCommand("copy"); toast(okMsg); } catch (_) { toast("请手动复制路径"); }
  ta.remove();
}

function renderDiffCode(text) {
  const lines = String(text || "").split("\n");
  const isDiff = lines.some((l) => l.startsWith("--- ")) && lines.some((l) => l.startsWith("+++ "));
  if (!isDiff) return esc(text);
  return lines
    .map((line) => {
      if (line.startsWith("+") && !line.startsWith("+++")) return `<span class="diff-add">${esc(line)}</span>`;
      if (line.startsWith("-") && !line.startsWith("---")) return `<span class="diff-del">${esc(line)}</span>`;
      if (line.startsWith("@@")) return `<span class="diff-hunk">${esc(line)}</span>`;
      return esc(line);
    })
    .join("\n");
}

function renderSimpleMarkdown(md) {
  const parts = String(md || "").split(/(```[\s\S]*?```)/g);
  return parts
    .map((part) => {
      if (part.startsWith("```") && part.endsWith("```")) {
        const inner = part.slice(3, -3);
        const nl = inner.indexOf("\n");
        const code = nl >= 0 ? inner.slice(nl + 1) : inner;
        return `<pre class="code-pre">${renderDiffCode(code.replace(/\n$/, ""))}</pre>`;
      }
      return part
        .split(/\n{2,}/)
        .map((blk) => {
          const t = blk.trim();
          if (!t) return "";
          if (/^#{1,3}\s/.test(t)) {
            const level = t.match(/^#+/)[0].length;
            return `<h${level}>${formatInline(t.replace(/^#+\s*/, ""))}</h${level}>`;
          }
          return `<p>${formatInline(t).replace(/\n/g, "<br/>")}</p>`;
        })
        .join("");
    })
    .join("");
}

function formatInline(text) {
  return esc(text)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
}

async function callTool(name, args = {}) {
  state.busy = true;
  render();
  try {
    const res = await app.callServerTool({ name, arguments: args });
    return res && res.structuredContent ? res.structuredContent : res;
  } catch (err) {
    toast("操作失败: " + (err && err.message ? err.message : String(err)));
    return null;
  } finally {
    state.busy = false;
    render();
  }
}

async function refreshDashboard(repoPath, jobId) {
  const args = {};
  if (repoPath !== undefined) args.repo_path = repoPath;
  else if (state.dash && state.dash.selected_repo) args.repo_path = state.dash.selected_repo;
  if (jobId) args.job_id = jobId;
  const data = await callTool("app_get_dashboard", args);
  if (data && data.chrome) applyDashboardData(data);
}

function applyDashboardData(data) {
  if (!data) return;
  state.dash = data;
  if (data.initial_tab && !state._tabUserPicked) state.tab = data.initial_tab;
  if (data.focus_job_id) {
    state.selectedJobId = data.focus_job_id;
  } else if (data.jobs && data.jobs.length && !data.jobs.some((j) => j.job_id === state.selectedJobId)) {
    state.selectedJobId = data.jobs[0].job_id;
  }
  render();
}

function statusPill(status) {
  const map = {
    sent: ["info", "已派单"],
    collected: ["ok", "已回收"],
    generating: ["warn", "生成中"],
    uncertain: ["err", "待核对"],
    "not-sent": ["muted", "未发送"],
    pending: ["muted", "待派单"],
    claimed: ["warn", "发送中"],
  };
  const [cls, label] = map[status] || ["muted", status || "空闲"];
  return `<span class="pill ${cls}">${esc(label)}</span>`;
}

function renderHeaderAndBanner() {
  const pill = document.getElementById("connPill");
  const banner = document.getElementById("setupBanner");
  const navMeta = document.getElementById("navMeta");
  const chrome = state.dash && state.dash.chrome;

  if (!chrome) {
    pill.className = "pill muted";
    pill.innerHTML = '<span class="pulse-dot"></span>初始化中';
    banner.innerHTML = "";
    navMeta.innerHTML = "";
    return;
  }

  const repoName = state.dash.selected_repo ? state.dash.selected_repo.split("/").filter(Boolean).pop() : "";
  navMeta.innerHTML = repoName
    ? `<span class="pill muted">${ICON.folder} ${esc(repoName)}</span>`
    : "";

  if (chrome.connected) {
    const activeCount = Object.values(chrome.groups || {}).filter((g) => g.exists).length;
    pill.className = "pill ok";
    pill.innerHTML = `<span class="pulse-dot"></span>后台已连 · ${activeCount}/8 组`;
    banner.innerHTML = "";
  } else {
    pill.className = "pill warn";
    pill.innerHTML = `<span class="pulse-dot"></span>待加载 Chrome 扩展`;
    const extDir = state.dash.extension_dir || "";
    banner.innerHTML = `
      <section class="setup-card">
        <div class="setup-head">
          <div class="setup-title">启用 Chrome 纯后台 1–8 分组通道（仅需一次）</div>
          <div class="row">
            <button class="btn sm" id="btnRegisterHost" ${state.busy ? "disabled" : ""}>注册本地宿主</button>
            <button class="btn sm primary" id="btnRecheckConn" ${state.busy ? "disabled" : ""}>检测连接</button>
          </div>
        </div>
        <div class="setup-steps">
          <div class="setup-step">
            <span class="step-dot ${chrome.manifest_installed ? "done" : ""}">${chrome.manifest_installed ? ICON.check : "1"}</span>
            <div><strong>本机宿主清单</strong><br/>${chrome.manifest_installed ? "已自动注册完成" : "点击右上角注册本地宿主"}</div>
          </div>
          <div class="setup-step">
            <span class="step-dot">2</span>
            <div><strong>打开 chrome://extensions</strong><br/>右上角开启「开发者模式」→ 点「加载已解压的扩展程序」</div>
          </div>
          <div class="setup-step">
            <span class="step-dot">3</span>
            <div><strong>选中下方扩展目录</strong><br/>加载后点「检测连接」即自动切入零抢焦点模式</div>
          </div>
        </div>
        <div class="path-bar">
          <code title="${esc(extDir)}">${esc(extDir)}</code>
          <button class="btn xs" id="btnCopyExtPath">${ICON.copy} 复制路径</button>
        </div>
      </section>
    `;
    document.getElementById("btnCopyExtPath").onclick = () => copyText(extDir, "扩展目录路径已复制，在文件选择框按 ⌘⇧G 粘贴即可");
    document.getElementById("btnRegisterHost").onclick = async () => {
      const res = await callTool("app_chrome_setup");
      toast(res && res.ok ? "Chrome Native Messaging 宿主已注册" : (res && res.error) || "注册失败");
      await refreshDashboard();
    };
    document.getElementById("btnRecheckConn").onclick = () => refreshDashboard();
  }

  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === state.tab);
  });
}

function renderGroupsTab(root) {
  const chrome = (state.dash && state.dash.chrome) || {};
  const connected = Boolean(chrome.connected);
  const groups = chrome.groups || {};
  let activeCount = 0;
  let totalTabs = 0;
  for (let i = 1; i <= 8; i++) {
    const g = groups[String(i)];
    if (g && g.exists) {
      activeCount++;
      totalTabs += g.tab_count || 0;
    }
  }

  let cards = "";
  for (let i = 1; i <= 8; i++) {
    const key = String(i);
    const g = groups[key] || { group: key, exists: false, collapsed: false, tab_count: 0, tabs: [] };
    const badgeHtml = g.last_task && g.last_task.status
      ? statusPill(g.last_task.status)
      : g.exists
      ? `<span class="pill muted">${g.collapsed ? "已折叠" : "已展开"} · ${g.tab_count} 页</span>`
      : `<span class="pill muted">未创建</span>`;

    const bodyHtml = g.tabs && g.tabs.length
      ? g.tabs
          .slice(0, 2)
          .map((t) => {
            const svc = t.service ? `<span class="svc-tag svc-${esc(t.service)}">${esc(t.service)}</span>` : "";
            return `<div class="tab-line" title="${esc(t.url)}">${svc}<span>${esc(t.title || t.url)}</span></div>`;
          })
          .join("")
      : `<div class="empty-hint">${g.exists ? "分组内暂无标签页" : "派单或点击建组后自动在后台创建"}</div>`;

    cards += `
      <article class="group-card ${g.exists ? "" : "is-empty"}" style="${groupVars(key)}">
        <div class="group-head">
          <div class="row">
            <span class="num-badge">${key}</span>
            <span class="group-name">${key} 号分组</span>
          </div>
          ${badgeHtml}
        </div>
        <div class="group-body">${bodyHtml}</div>
        <div class="group-foot">
          <button class="btn xs" data-g-focus="${key}" ${!connected || !g.exists || state.busy ? "disabled" : ""}>${ICON.focus} 切入</button>
          <button class="btn xs" data-g-collapse="${key}" ${!connected || !g.exists || state.busy ? "disabled" : ""}>${ICON.fold} 折叠</button>
          <button class="btn xs danger" data-g-close="${key}" ${!connected || !g.exists || state.busy ? "disabled" : ""}>${ICON.close} 关闭</button>
        </div>
      </article>
    `;
  }

  root.innerHTML = `
    <section class="metrics">
      <div class="metric-box">
        <div class="metric-k">活跃编号分组</div>
        <div class="metric-v">${activeCount} <span style="font-size:13px;color:var(--text-3);font-weight:600;">/ 8</span></div>
      </div>
      <div class="metric-box">
        <div class="metric-k">分组内后台会话</div>
        <div class="metric-v">${totalTabs} <span style="font-size:13px;color:var(--text-3);font-weight:600;">个标签页</span></div>
      </div>
      <div class="metric-box">
        <div class="metric-k">运行模式</div>
        <div class="metric-v" style="font-size:15px;padding-top:4px;">${connected ? "纯后台零抢焦点" : "等待加载扩展"}</div>
      </div>
    </section>

    <div class="toolbar">
      <div class="row">
        <select id="selInitService">
          <option value="gemini" ${state.initService === "gemini" ? "selected" : ""}>新建初始站点 · Gemini</option>
          <option value="chatgpt" ${state.initService === "chatgpt" ? "selected" : ""}>新建初始站点 · ChatGPT</option>
          <option value="grok" ${state.initService === "grok" ? "selected" : ""}>新建初始站点 · Grok</option>
        </select>
        <button class="btn primary sm" id="btnInit4" ${!connected || state.busy ? "disabled" : ""}>${ICON.plus} 后台建 1–4 组</button>
        <button class="btn sm" id="btnInit8" ${!connected || state.busy ? "disabled" : ""}>${ICON.plus} 后台建 1–8 组</button>
      </div>
      <button class="btn sm" id="btnCollapseAll" ${!connected || state.busy ? "disabled" : ""}>${ICON.fold} 全部折叠</button>
    </div>

    <div class="groups-grid">${cards}</div>
  `;

  document.getElementById("selInitService").onchange = (e) => { state.initService = e.target.value; };
  document.getElementById("btnInit4").onclick = async () => {
    const res = await callTool("app_groups_action", { op: "init", groups: "1-4", service: state.initService });
    toast(res && res.ok ? "已在后台创建并折叠 1–4 号分组" : (res && res.error) || "建组失败");
    await refreshDashboard();
  };
  document.getElementById("btnInit8").onclick = async () => {
    const res = await callTool("app_groups_action", { op: "init", groups: "1-8", service: state.initService });
    toast(res && res.ok ? "已在后台创建并折叠 1–8 号分组" : (res && res.error) || "建组失败");
    await refreshDashboard();
  };
  document.getElementById("btnCollapseAll").onclick = async () => {
    const res = await callTool("app_groups_action", { op: "collapse_all" });
    toast(res && res.ok ? "已折叠全部编号分组" : (res && res.error) || "折叠失败");
    await refreshDashboard();
  };
  root.querySelectorAll("[data-g-focus]").forEach((btn) => {
    btn.onclick = async () => {
      const g = btn.dataset.gFocus;
      await callTool("app_groups_action", { op: "focus", group: g });
      toast(`已切入 Chrome ${g} 号分组`);
      await refreshDashboard();
    };
  });
  root.querySelectorAll("[data-g-collapse]").forEach((btn) => {
    btn.onclick = async () => {
      const g = btn.dataset.gCollapse;
      await callTool("app_groups_action", { op: "collapse", group: g });
      toast(`已折叠 ${g} 号分组`);
      await refreshDashboard();
    };
  });
  root.querySelectorAll("[data-g-close]").forEach((btn) => {
    btn.onclick = async () => {
      const g = btn.dataset.gClose;
      await callTool("app_groups_action", { op: "close", group: g });
      toast(`已关闭 ${g} 号分组`);
      await refreshDashboard();
    };
  });
}

function renderDispatchTab(root) {
  const dash = state.dash || {};
  const repoVal = dash.selected_repo || "";
  const defaults = dash.defaults || [];

  let chipsHtml = "";
  let activeRowsHtml = "";
  for (let i = 1; i <= 8; i++) {
    const k = String(i);
    const s = state.dispatchSlots[k];
    chipsHtml += `
      <button class="slot-chip ${s.enabled ? "on" : ""}" style="${groupVars(k)}" data-toggle-slot="${k}">
        <span class="chip-dot"></span>${k} 号 · ${esc(s.service.toUpperCase())}
      </button>
    `;
    if (s.enabled) {
      activeRowsHtml += `
        <div class="active-slot-card" style="${groupVars(k)}">
          <div class="row">
            <span class="num-badge">${k}</span>
            <strong>${k} 号分组</strong>
          </div>
          <div class="svc-seg">
            ${["gemini", "chatgpt", "grok"]
              .map(
                (svc) =>
                  `<button class="svc-opt ${s.service === svc ? "on" : ""}" data-set-svc="${k}:${svc}">${svc === "chatgpt" ? "GPT" : svc === "gemini" ? "Gemini" : "Grok"}</button>`
              )
              .join("")}
          </div>
          <input type="text" data-slot-sub="${k}" value="${esc(s.subtask)}" placeholder="留空复用总问题；填写则只派给 ${k} 号分组独立子任务" />
        </div>
      `;
    }
  }

  const recentOptions = (dash.recent_repos || []).map((r) => `<option value="${esc(r)}">${esc(r)}</option>`).join("");

  root.innerHTML = `
    <section class="card">
      <div class="card-head">
        <h3>项目仓库与任务描述</h3>
        <span class="pill muted">默认目标: ${defaults.length ? esc(defaults.join(", ")) : "未设置"}</span>
      </div>
      <div class="field">
        <div class="field-label"><span>本地 Git 仓库路径</span><span style="font-weight:400;color:var(--text-3);">账本与候选补丁存放在 .git/ios-handoff/</span></div>
        <div class="row">
          <input type="text" id="inpRepo" value="${esc(repoVal)}" placeholder="/Users/.../your-git-project" style="flex:1;" />
          <button class="btn sm" id="btnLoadRepo" ${state.busy ? "disabled" : ""}>切换仓库</button>
        </div>
        ${recentOptions ? `<div style="margin-top:6px;"><select id="selRecentRepo"><option value="">快速切换最近仓库…</option>${recentOptions}</select></div>` : ""}
      </div>
      <div class="field">
        <div class="field-label"><span>总问题 / 开发目标</span></div>
        <textarea id="txtQuestion" rows="3" placeholder="例如：审查 ImageCache.swift 的并发竞态，1 号查根因，2 号生成可直接 git apply 的修复 diff">${esc(state.dispatchQuestion)}</textarea>
      </div>
      <div class="field">
        <div class="field-label"><span>本地代码切片路径（可选，零 Antigravity 额度本地读取，支持行号如 <code>Sources/ImageCache.swift:1-60</code>）</span></div>
        <input type="text" id="inpContextFiles" value="${esc(state.dispatchContextFiles)}" placeholder="多个路径用逗号分隔，例如：Sources/ImageCache.swift:1-80, Tests/verify_cache.swift" />
      </div>
      <div class="field">
        <div class="field-label"><span>点击选择参与本次任务的 1–8 号分组（按需展开独立子任务）</span></div>
        <div class="chip-bar">${chipsHtml}</div>
        <div class="active-slots">${activeRowsHtml || '<div class="empty-hint">请至少点击上方一个分组芯片（1–8）</div>'}</div>
      </div>
      <div class="toolbar" style="margin:12px 0 0;padding-top:12px;border-top:1px solid var(--border);">
        <div class="row">
          <label class="toggle"><input type="checkbox" id="chkCollect" ${state.dispatchCollect ? "checked" : ""} /> 并发自动回收</label>
          <label class="toggle"><input type="checkbox" id="chkCollapse" ${state.dispatchCollapse ? "checked" : ""} /> 保持折叠</label>
          <label class="toggle"><input type="checkbox" id="chkConcise" ${state.dispatchConcise ? "checked" : ""} /> 精简省额契约</label>
          <label class="toggle"><input type="checkbox" id="chkGitDiff" ${state.dispatchIncludeDiff ? "checked" : ""} /> 附带 git diff</label>
        </div>
        <div class="row">
          <button class="btn sm" id="btnSaveDefaults" ${state.busy ? "disabled" : ""}>存为默认</button>
          ${state.canMessageHost ? `<button class="btn sm" id="btnAskAgent" ${state.busy ? "disabled" : ""}>${ICON.spark} 让 Antigravity 拆题</button>` : ""}
          <button class="btn primary sm" id="btnRunDispatch" ${state.busy ? "disabled" : ""}>${ICON.send} 后台静默派单</button>
        </div>
      </div>
    </section>
  `;

  document.getElementById("btnLoadRepo").onclick = async () => {
    const p = document.getElementById("inpRepo").value.trim();
    if (p) { await refreshDashboard(p); toast("已切换仓库"); }
  };
  const selRecent = document.getElementById("selRecentRepo");
  if (selRecent) selRecent.onchange = async (e) => { if (e.target.value) await refreshDashboard(e.target.value); };
  document.getElementById("txtQuestion").oninput = (e) => { state.dispatchQuestion = e.target.value; };
  document.getElementById("inpContextFiles").oninput = (e) => { state.dispatchContextFiles = e.target.value; };
  document.getElementById("chkCollect").onchange = (e) => { state.dispatchCollect = e.target.checked; };
  document.getElementById("chkCollapse").onchange = (e) => { state.dispatchCollapse = e.target.checked; };
  document.getElementById("chkConcise").onchange = (e) => { state.dispatchConcise = e.target.checked; };
  document.getElementById("chkGitDiff").onchange = (e) => { state.dispatchIncludeDiff = e.target.checked; };

  root.querySelectorAll("[data-toggle-slot]").forEach((btn) => {
    btn.onclick = () => {
      const k = btn.dataset.toggleSlot;
      state.dispatchSlots[k].enabled = !state.dispatchSlots[k].enabled;
      render();
    };
  });
  root.querySelectorAll("[data-set-svc]").forEach((btn) => {
    btn.onclick = () => {
      const [k, svc] = btn.dataset.setSvc.split(":");
      state.dispatchSlots[k].service = svc;
      render();
    };
  });
  root.querySelectorAll("[data-slot-sub]").forEach((inp) => {
    inp.oninput = (e) => { state.dispatchSlots[inp.dataset.slotSub].subtask = e.target.value; };
  });

  function selectedTargetsAndSubtasks() {
    const targets = [];
    const subtasks = {};
    for (let i = 1; i <= 8; i++) {
      const k = String(i);
      const s = state.dispatchSlots[k];
      if (!s.enabled) continue;
      const t = `chrome/${k}/${s.service}`;
      targets.push(t);
      if (s.subtask.trim()) subtasks[t] = { question: s.subtask.trim() };
    }
    return { targets, subtasks };
  }

  document.getElementById("btnSaveDefaults").onclick = async () => {
    const { targets } = selectedTargetsAndSubtasks();
    if (!targets.length) { toast("请先选中至少一个分组"); return; }
    const res = await callTool("app_save_defaults", { targets });
    toast(res && res.ok ? `已保存 ${targets.length} 个默认后台分组` : (res && res.error) || "保存失败");
    await refreshDashboard();
  };

  const askBtn = document.getElementById("btnAskAgent");
  if (askBtn) {
    askBtn.onclick = async () => {
      const q = document.getElementById("txtQuestion").value.trim();
      const { targets } = selectedTargetsAndSubtasks();
      if (!q) { toast("请先输入总问题或任务目标"); return; }
      try {
        await app.sendMessage({
          role: "user",
          content: [{ type: "text", text: `/web-handoff 请把以下任务拆分到 ${targets.join("、") || "chrome/1/gemini、chrome/2/chatgpt"} 后台分组执行并回收验证：${q}` }],
        });
        toast("已交由 Antigravity 对话拆题执行");
      } catch (err) {
        toast("发送失败: " + err.message);
      }
    };
  }

  document.getElementById("btnRunDispatch").onclick = async () => {
    const repo = document.getElementById("inpRepo").value.trim();
    const q = document.getElementById("txtQuestion").value.trim();
    const { targets, subtasks } = selectedTargetsAndSubtasks();
    if (!repo) { toast("请填写本地 Git 仓库路径"); return; }
    if (!targets.length) { toast("请至少选择一个 1–8 号分组"); return; }
    if (!q && !Object.keys(subtasks).length) { toast("请填写总问题或独立子任务"); return; }

    let finalSubtasks = null;
    if (Object.keys(subtasks).length > 0) {
      finalSubtasks = {};
      for (const t of targets) finalSubtasks[t] = subtasks[t] || { question: q };
    }
    const sharedFiles = state.dispatchContextFiles.split(/[,，\n]+/).map((s) => s.trim()).filter(Boolean);
    toast(`正在并发静默派单到 ${targets.length} 个后台分组…`);
    const res = await callTool("app_dispatch", {
      repo_path: repo,
      question: q,
      targets,
      subtasks: finalSubtasks || undefined,
      shared_context_files: sharedFiles.length ? sharedFiles : undefined,
      include_git_diff: state.dispatchIncludeDiff,
      concise: state.dispatchConcise,
      collect: state.dispatchCollect,
      wait: 150,
      expand_groups: !state.dispatchCollapse,
    });
    if (res && res.result && res.result.job_id) {
      state.selectedJobId = res.result.job_id;
      state.tab = "jobs";
      state._tabUserPicked = true;
      toast(res.ok ? `作业 ${res.result.job_id} 派单完成` : `作业 ${res.result.job_id} 部分目标待处理`);
      await refreshDashboard(repo, res.result.job_id);
    } else {
      toast((res && res.error) || "派单失败，请确认 Chrome 后台扩展已连接");
    }
  };
}

function renderJobsTab(root) {
  const dash = state.dash || {};
  const jobs = dash.jobs || [];
  const activeJob = jobs.find((j) => j.job_id === state.selectedJobId) || jobs[0] || null;

  if (!jobs.length) {
    root.innerHTML = `
      <section class="card" style="text-align:center;padding:28px 18px;">
        <h3 style="margin-bottom:6px;">当前仓库尚无作业记录</h3>
        <div class="brand-sub">当前仓库：<code>${esc(dash.selected_repo || "未选择")}</code></div>
        <div style="margin-top:14px;">
          <button class="btn primary sm" id="btnGoDispatch">${ICON.send} 发起首次后台拆题派单</button>
        </div>
      </section>
    `;
    document.getElementById("btnGoDispatch").onclick = () => { state.tab = "dispatch"; state._tabUserPicked = true; render(); };
    return;
  }

  const listHtml = jobs
    .map((j) => {
      const dots = Object.entries(j.targets || {})
        .map(([t, s]) => `<span class="mini-dot" style="${groupVars(s.group || "1")}" title="${esc(t)}">${esc(s.group || t[0].toUpperCase())}</span>`)
        .join("");
      return `
        <button class="job-item ${activeJob && activeJob.job_id === j.job_id ? "active" : ""}" data-select-job="${esc(j.job_id)}">
          <div class="job-meta"><span>${esc(j.job_id.slice(0, 14))}</span><span>${esc(j.base_sha)}</span></div>
          <div class="job-q">${esc(j.question)}</div>
          <div class="mini-dots">${dots}</div>
        </button>
      `;
    })
    .join("");

  const targets = activeJob ? Object.entries(activeJob.targets || {}) : [];
  const targetsHtml = targets
    .map(([tName, slot]) => {
      const grp = slot.group || "1";
      const replyPill = slot.reply_status === "collected"
        ? `<span class="pill ok">R${slot.reply_round || 1} 已回收 · ${slot.candidate_count || 0} 补丁块</span>`
        : "";
      return `
        <div class="target-row" style="${groupVars(grp)}">
          <div class="card-head" style="margin-bottom:4px;">
            <div class="row">
              ${slot.group ? `<span class="num-badge">${esc(slot.group)}</span>` : ""}
              <strong class="mono">${esc(tName)}</strong>
              ${statusPill(slot.status)}
              ${replyPill}
              <span class="pill muted">R${slot.latest_round || 1}</span>
            </div>
            <div class="row">
              ${slot.status === "uncertain" ? `<button class="btn xs" data-reconcile="${esc(tName)}" ${state.busy ? "disabled" : ""}>核对回执</button>` : ""}
              ${slot.status === "sent" ? `<button class="btn xs" data-collect="${esc(tName)}" ${state.busy ? "disabled" : ""}>${ICON.download} 回收</button>` : ""}
              ${slot.reply_path ? `<button class="btn xs primary" data-view-reply="${esc(tName)}" ${state.busy ? "disabled" : ""}>查看回复/补丁</button>` : ""}
            </div>
          </div>
          ${slot.subtask_question ? `<div class="brand-sub">子任务：${esc(slot.subtask_question)}</div>` : ""}
          ${slot.receipt ? `<div class="brand-sub">回执：${esc(slot.receipt)}</div>` : ""}
          ${
            slot.status === "sent"
              ? `<div class="row" style="margin-top:8px;">
                   <input type="text" data-fu-input="${esc(tName)}" placeholder="在原后台会话追加 Round ${(slot.latest_round || 1) + 1} 追问…" style="flex:1;" />
                   <button class="btn xs" data-fu-send="${esc(tName)}" ${state.busy ? "disabled" : ""}>${ICON.send} 追问</button>
                 </div>`
              : ""
          }
        </div>
      `;
    })
    .join("");

  let viewerHtml = "";
  if (state.replyViewer && state.replyViewer.jobId === activeJob.job_id) {
    const rv = state.replyViewer;
    const candBlocks = (rv.candidates || [])
      .map((c) => {
        const diffPill = c.git_apply_check
          ? c.git_apply_check.applicable
            ? `<span class="pill ok">git apply 通过</span>`
            : `<span class="pill err">git apply 冲突</span>`
          : `<span class="pill muted">${esc(c.language)}</span>`;
        const code = (rv.candidateContents && rv.candidateContents[c.saved_path]) || "";
        return `
          <div class="target-row" style="margin-top:8px;">
            <div class="card-head" style="margin-bottom:4px;">
              <div class="row">
                <strong>候选补丁 #${c.index}</strong>
                ${diffPill}
                ${c.target_path_hint ? `<span class="mono">${esc(c.target_path_hint)}</span>` : ""}
              </div>
              <button class="btn xs" data-open-file="${esc(c.saved_path)}">${ICON.focus} 侧边栏打开</button>
            </div>
            <pre class="code-pre">${renderDiffCode(code)}</pre>
          </div>
        `;
      })
      .join("");
    viewerHtml = `
      <section class="card">
        <div class="card-head">
          <h3>回复内容与候选补丁 · <span class="mono">${esc(rv.target)}</span></h3>
          <button class="btn xs" id="btnCloseViewer">收起</button>
        </div>
        <div class="md-view">${renderSimpleMarkdown(rv.markdown)}</div>
        ${candBlocks}
      </section>
    `;
  }

  const verHtml = (activeJob.verifications || [])
    .slice()
    .reverse()
    .map(
      (v) => `
      <div class="row" style="justify-content:space-between;padding:6px 0;border-top:1px solid var(--border);">
        <span class="mono">#${v.index} ${esc((v.command || []).join(" "))}</span>
        ${v.passed ? '<span class="pill ok">通过</span>' : `<span class="pill err">失败 (exit ${v.returncode})</span>`}
      </div>
    `
    )
    .join("");

  root.innerHTML = `
    <div class="job-split">
      <aside class="job-list">${listHtml}</aside>
      <div>
        <section class="card">
          <div class="card-head">
            <div>
              <div class="job-meta" style="justify-content:flex-start;gap:8px;"><span>${esc(activeJob.job_id)}</span><span>HEAD ${esc(activeJob.base_sha)}</span></div>
              <h3 style="margin-top:3px;">${esc(activeJob.question)}</h3>
            </div>
            <div class="row">
              ${activeJob.summary_path ? `<button class="btn sm" id="btnViewSummary" ${state.busy ? "disabled" : ""}>${ICON.spark} 汇总摘要</button>` : ""}
              <button class="btn primary sm" id="btnCollectAll" ${state.busy ? "disabled" : ""}>${ICON.download} 并发回收</button>
            </div>
          </div>
          ${targetsHtml}
        </section>
        ${viewerHtml}
        <section class="card">
          <div class="card-head"><h3>${ICON.term} 本地构建 / 测试验证闭环</h3></div>
          <div class="row">
            <input type="text" id="inpVerifyCmd" value="${esc(state.verifyCmd)}" placeholder="例如：swift test 或 python3 -m unittest" style="flex:1;" />
            <select id="selVerifyTarget">
              <option value="">不绑定追问目标</option>
              ${targets.map(([t]) => `<option value="${esc(t)}" ${state.verifyTarget === t ? "selected" : ""}>失败追问 → ${esc(t)}</option>`).join("")}
            </select>
            <button class="btn sm" id="btnRunVerify" ${state.busy ? "disabled" : ""}>运行验证</button>
            <button class="btn primary sm" id="btnRunVerifyFu" ${state.busy ? "disabled" : ""}>失败自动追问</button>
          </div>
          ${verHtml ? `<div style="margin-top:10px;">${verHtml}</div>` : ""}
        </section>
      </div>
    </div>
  `;

  root.querySelectorAll("[data-select-job]").forEach((btn) => {
    btn.onclick = () => { state.selectedJobId = btn.dataset.selectJob; state.replyViewer = null; render(); };
  });
  const sumBtn = document.getElementById("btnViewSummary");
  if (sumBtn && activeJob.summary_path) {
    sumBtn.onclick = async () => {
      const res = await callTool("app_read_reply", { repo_path: dash.selected_repo, reply_path: activeJob.summary_path, candidate_paths: [] });
      if (res && res.ok) {
        state.replyViewer = { jobId: activeJob.job_id, target: "summary.md（本地汇总摘要）", markdown: res.reply_markdown, candidates: [], candidateContents: {} };
        render();
      }
    };
  }
  document.getElementById("btnCollectAll").onclick = async () => {
    toast("正在从后台标签页回收所有已完成回复…");
    const res = await callTool("app_collect", { repo_path: dash.selected_repo, job_id: activeJob.job_id, wait: 15 });
    toast(res && res.ok ? "全部回复已回收" : "部分目标仍在生成中，稍后可再次点击回收");
    await refreshDashboard(dash.selected_repo, activeJob.job_id);
  };
  root.querySelectorAll("[data-collect]").forEach((btn) => {
    btn.onclick = async () => {
      const t = btn.dataset.collect;
      const res = await callTool("app_collect", { repo_path: dash.selected_repo, job_id: activeJob.job_id, target: t, wait: 15 });
      toast(res && res.ok ? `${t} 回复已回收` : `${t} 仍在生成中`);
      await refreshDashboard(dash.selected_repo, activeJob.job_id);
    };
  });
  root.querySelectorAll("[data-reconcile]").forEach((btn) => {
    btn.onclick = async () => {
      const t = btn.dataset.reconcile;
      const res = await callTool("app_reconcile", { repo_path: dash.selected_repo, job_id: activeJob.job_id, target: t });
      toast(res && res.result ? `核对结果: ${res.result.reconcile_outcome}` : "核对失败");
      await refreshDashboard(dash.selected_repo, activeJob.job_id);
    };
  });
  root.querySelectorAll("[data-view-reply]").forEach((btn) => {
    btn.onclick = async () => {
      const t = btn.dataset.viewReply;
      const slot = activeJob.targets[t];
      const candPaths = (slot.candidates || []).map((c) => c.saved_path);
      const res = await callTool("app_read_reply", { repo_path: dash.selected_repo, reply_path: slot.reply_path, candidate_paths: candPaths });
      if (res && res.ok) {
        state.replyViewer = { jobId: activeJob.job_id, target: t, markdown: res.reply_markdown, candidates: slot.candidates || [], candidateContents: res.candidates || {} };
        render();
      }
    };
  });
  root.querySelectorAll("[data-fu-send]").forEach((btn) => {
    btn.onclick = async () => {
      const t = btn.dataset.fuSend;
      const input = root.querySelector(`[data-fu-input="${CSS.escape(t)}"]`);
      const q = input ? input.value.trim() : "";
      if (!q) { toast("请输入追问内容"); return; }
      toast(`正在向 ${t} 原会话后台追问…`);
      const res = await callTool("app_followup", { repo_path: dash.selected_repo, job_id: activeJob.job_id, target: t, question: q, collect: true, wait: 90 });
      toast(res && res.ok ? `${t} 追问并回收完成` : (res && res.error) || "追问失败");
      await refreshDashboard(dash.selected_repo, activeJob.job_id);
    };
  });
  const closeBtn = document.getElementById("btnCloseViewer");
  if (closeBtn) closeBtn.onclick = () => { state.replyViewer = null; render(); };
  root.querySelectorAll("[data-open-file]").forEach((btn) => {
    btn.onclick = async () => {
      try {
        await app.request({ method: "com.google.antigravity/toggle-aux-pane", params: { tabType: "fileView", uri: "file://" + btn.dataset.openFile } }, ToggleAuxPaneSchema);
      } catch (_) {
        copyText(btn.dataset.openFile, "已复制候选补丁文件路径");
      }
    };
  });
  document.getElementById("inpVerifyCmd").oninput = (e) => { state.verifyCmd = e.target.value; };
  document.getElementById("selVerifyTarget").onchange = (e) => { state.verifyTarget = e.target.value; };

  async function runVerify(autoFollowup) {
    const parts = document.getElementById("inpVerifyCmd").value.trim().split(/\s+/).filter(Boolean);
    if (!parts.length) { toast("请输入验证命令"); return; }
    if (autoFollowup && !state.verifyTarget) { toast("自动追问需先选择一个绑定目标"); return; }
    const res = await callTool("app_verify", { repo_path: dash.selected_repo, job_id: activeJob.job_id, target: state.verifyTarget || undefined, cmd_args: parts, auto_followup: autoFollowup, collect: autoFollowup });
    const passed = res && res.result && res.result.verification && res.result.verification.passed;
    toast(passed ? "本地验证通过！" : autoFollowup ? "验证失败，已自动向原会话追问" : "验证失败，已生成精简报错简报");
    await refreshDashboard(dash.selected_repo, activeJob.job_id);
  }
  document.getElementById("btnRunVerify").onclick = () => runVerify(false);
  document.getElementById("btnRunVerifyFu").onclick = () => runVerify(true);
}

function renderFlowTab(root) {
  const legend = Object.entries(GROUP_THEME)
    .map(([k, v]) => `<span class="pill" style="background:${v.bg};color:${v.css};border-color:color-mix(in srgb, ${v.css} 30%, transparent);">${k} 号 · ${v.name}</span>`)
    .join("");
  root.innerHTML = `
    <section class="card">
      <div class="card-head"><h3>端到端纯后台多模型闭环架构</h3><span class="pill ok">零抢焦点 · 零剪贴板污染</span></div>
      <div class="flow-track">
        <div class="flow-card">
          <span class="flow-step-tag">01 拆题规划</span>
          <div class="flow-title">Antigravity 子任务拆分</div>
          <div class="flow-desc">通过 <code>/web-handoff</code> 或本面板，把开发任务拆分到 1–8 号分组，携带仓库内受限上下文与验收标准。</div>
        </div>
        <div class="flow-card">
          <span class="flow-step-tag">02 后台桥接</span>
          <div class="flow-title">Unix Socket ↔ Native Host</div>
          <div class="flow-desc">本地 CLI 通过用户私有套接字连接由 Chrome 拉起的 <code>chrome_native_host.py</code>，无需远程调试端口或反复弹窗授权。</div>
        </div>
        <div class="flow-card">
          <span class="flow-step-tag">03 1–8 分组</span>
          <div class="flow-title">Chrome 后台静默派单</div>
          <div class="flow-desc">MV3 扩展用 <code>active: false</code> 在彩色折叠分组内打开并校验已登录账号，合成 DOM 事件提交，各站并行思考。</div>
        </div>
        <div class="flow-card">
          <span class="flow-step-tag">04 回收预检</span>
          <div class="flow-title">防截断 Markdown 与候选补丁</div>
          <div class="flow-desc">确认无 Stop 按钮、Copy 栏就绪且双次快照稳定后，DOM 无损转 Markdown 并提取补丁至 <code>.git/ios-handoff/</code>，自动跑只读 <code>git apply --check</code>。</div>
        </div>
        <div class="flow-card">
          <span class="flow-step-tag">05 验证追问</span>
          <div class="flow-title">本地测试与 Round 2+ 迭代</div>
          <div class="flow-desc">运行 <code>verify</code> 本地编译/测试；失败自动提炼关键报错，携带轮次标记发回原分组后台标签页，直至验证通过。</div>
        </div>
      </div>
      <div class="legend-strip">${legend}</div>
    </section>
  `;
}

function render() {
  renderHeaderAndBanner();
  const root = document.getElementById("viewRoot");
  if (!root) return;
  if (state.tab === "groups") renderGroupsTab(root);
  else if (state.tab === "dispatch") renderDispatchTab(root);
  else if (state.tab === "jobs") renderJobsTab(root);
  else renderFlowTab(root);
}

document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.onclick = () => { state.tab = btn.dataset.tab; state._tabUserPicked = true; render(); };
});
document.getElementById("btnRefresh").onclick = () => refreshDashboard();

app.ontoolinput = ({ arguments: args }) => {
  if (args && args.tab) state.tab = args.tab;
  if (args && args.job_id) state.selectedJobId = args.job_id;
  render();
};
app.ontoolresult = (result) => {
  if (result && result.structuredContent) applyDashboardData(result.structuredContent);
};
app.onhostcontextchanged = (ctx) => {
  if (ctx && ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx && ctx.styles && ctx.styles.variables) applyHostStyleVariables(ctx.styles.variables);
};

async function boot() {
  await app.connect();
  const ctx = app.getHostContext();
  if (ctx && ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx && ctx.styles && ctx.styles.variables) applyHostStyleVariables(ctx.styles.variables);
  const caps = app.getHostCapabilities();
  state.canMessageHost = Boolean(caps && caps.message);
  render();
  if (!state.dash) await refreshDashboard();
}

boot().catch((err) => toast("初始化失败: " + (err && err.message ? err.message : String(err))));
