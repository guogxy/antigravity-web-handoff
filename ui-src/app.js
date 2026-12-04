import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";
import { z } from "zod";

const ToggleAuxPaneSchema = z.object({ isError: z.boolean().optional() }).passthrough();

const GROUP_COLORS = {
  "1": "blue",
  "2": "cyan",
  "3": "green",
  "4": "yellow",
  "5": "orange",
  "6": "pink",
  "7": "purple",
  "8": "red",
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
  dispatchCollect: true,
  dispatchCollapse: true,
  replyViewer: null,
  verifyCmd: "swift test",
  verifyTarget: "",
  canMessageHost: false,
};

const app = new App({ name: "Web Handoff", version: "1.3.0" }, {});

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

let toastTimer = null;
function toast(msg) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 3200);
}

async function callTool(name, args = {}) {
  state.busy = true;
  render();
  try {
    const res = await app.callServerTool({ name, arguments: args });
    return res && res.structuredContent ? res.structuredContent : res;
  } catch (err) {
    toast("调用失败: " + (err && err.message ? err.message : String(err)));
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
  if (data && data.chrome) {
    applyDashboardData(data);
  }
}

function applyDashboardData(data) {
  if (!data) return;
  state.dash = data;
  if (data.initial_tab && !state._tabUserPicked) {
    state.tab = data.initial_tab;
  }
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
  return `<span class="badge ${cls}">${esc(label)}</span>`;
}

function renderTopAndBanner() {
  const pill = document.getElementById("connPill");
  const banner = document.getElementById("setupBanner");
  const chrome = state.dash && state.dash.chrome;

  if (!chrome) {
    pill.className = "badge muted";
    pill.innerHTML = '<span class="dot"></span>等待数据…';
    banner.innerHTML = "";
    return;
  }

  if (chrome.connected) {
    const activeCount = Object.values(chrome.groups || {}).filter((g) => g.exists).length;
    pill.className = "badge ok";
    pill.innerHTML = `<span class="dot"></span>Chrome 后台已连 · ${activeCount}/8 组`;
    banner.innerHTML = "";
  } else {
    pill.className = "badge warn";
    pill.innerHTML = '<span class="dot"></span>Chrome 后台扩展未连接';
    const extDir = state.dash.extension_dir || "~/.gemini/config/plugins/antigravity-web-handoff/skills/web-handoff/chrome-extension";
    banner.innerHTML = `
      <div class="callout">
        <strong>一次启用后台零抢焦点模式：</strong>
        打开 Chrome → <code>chrome://extensions</code> → 开启右上角「开发者模式」→ 点击「加载已解压的扩展程序」→ 选择目录：
        <div style="margin-top:4px;"><code>${esc(extDir)}</code></div>
        <div class="callout-row">
          <span>本地宿主清单：${chrome.manifest_installed ? "✅ 已注册" : "⚠️ 尚未注册"}（扩展 ID: <code>${esc(chrome.extension_id || "")}</code>）</span>
          <div class="row-inline">
            <button class="btn sm" id="btnRegisterHost" ${state.busy ? "disabled" : ""}>注册/修复本地宿主</button>
            <button class="btn sm primary" id="btnRecheckConn" ${state.busy ? "disabled" : ""}>我已加载，重新检测</button>
          </div>
        </div>
      </div>
    `;
    const regBtn = document.getElementById("btnRegisterHost");
    if (regBtn) {
      regBtn.onclick = async () => {
        const res = await callTool("app_chrome_setup");
        toast(res && res.ok ? "Chrome Native Messaging 宿主已注册" : (res && res.error) || "注册失败");
        await refreshDashboard();
      };
    }
    const recheckBtn = document.getElementById("btnRecheckConn");
    if (recheckBtn) recheckBtn.onclick = () => refreshDashboard();
  }

  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === state.tab);
  });
}

function renderGroupsTab(root) {
  const chrome = (state.dash && state.dash.chrome) || {};
  const connected = Boolean(chrome.connected);
  const groups = chrome.groups || {};

  let cards = "";
  for (let i = 1; i <= 8; i++) {
    const key = String(i);
    const g = groups[key] || { group: key, color: GROUP_COLORS[key], exists: false, collapsed: false, tab_count: 0, tabs: [] };
    const tabsHtml =
      g.tabs && g.tabs.length
        ? g.tabs
            .slice(0, 3)
            .map((t) => `<div class="group-tab-item" title="${esc(t.url)}">• ${esc(t.service ? `[${t.service}] ` : "")}${esc(t.title || t.url)}</div>`)
            .join("")
        : `<div class="group-tab-item" style="opacity:0.7;">${g.exists ? "空分组" : "尚未创建，派单或建组时自动生成"}</div>`;
    const stateBadge = g.last_task && g.last_task.status
      ? statusPill(g.last_task.status)
      : g.exists
      ? `<span class="badge muted">${g.collapsed ? "已折叠" : "已展开"} · ${g.tab_count} 页</span>`
      : `<span class="badge muted">空闲</span>`;

    cards += `
      <div class="group-card">
        <div class="group-head">
          <div class="row-inline">
            <span class="group-pill c-${esc(g.color || GROUP_COLORS[key])}">${key}</span>
            <strong>${key} 号分组</strong>
          </div>
          ${stateBadge}
        </div>
        <div class="group-tabs">${tabsHtml}</div>
        <div class="group-actions">
          <button class="btn sm" data-g-focus="${key}" ${!connected || !g.exists || state.busy ? "disabled" : ""}>切换</button>
          <button class="btn sm" data-g-collapse="${key}" ${!connected || !g.exists || state.busy ? "disabled" : ""}>折叠</button>
          <button class="btn sm danger" data-g-close="${key}" ${!connected || !g.exists || state.busy ? "disabled" : ""}>关闭</button>
        </div>
      </div>
    `;
  }

  root.innerHTML = `
    <div class="toolbar">
      <select id="selInitService">
        <option value="gemini" ${state.initService === "gemini" ? "selected" : ""}>初始页: Gemini</option>
        <option value="chatgpt" ${state.initService === "chatgpt" ? "selected" : ""}>初始页: ChatGPT</option>
        <option value="grok" ${state.initService === "grok" ? "selected" : ""}>初始页: Grok</option>
      </select>
      <button class="btn primary" id="btnInit4" ${!connected || state.busy ? "disabled" : ""}>后台建 1–4 组</button>
      <button class="btn" id="btnInit8" ${!connected || state.busy ? "disabled" : ""}>后台建 1–8 组</button>
      <button class="btn" id="btnCollapseAll" ${!connected || state.busy ? "disabled" : ""}>全部折叠</button>
    </div>
    <div class="groups-grid">${cards}</div>
  `;

  document.getElementById("selInitService").onchange = (e) => {
    state.initService = e.target.value;
  };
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
    toast(res && res.ok ? "已折叠全部 1–8 号分组" : (res && res.error) || "折叠失败");
    await refreshDashboard();
  };
  root.querySelectorAll("[data-g-focus]").forEach((btn) => {
    btn.onclick = async () => {
      const g = btn.dataset.gFocus;
      await callTool("app_groups_action", { op: "focus", group: g });
      toast(`已切换到 Chrome ${g} 号分组`);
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
      toast(`已关闭 ${g} 号分组内标签页`);
      await refreshDashboard();
    };
  });
}

function renderDispatchTab(root) {
  const dash = state.dash || {};
  const repoVal = dash.selected_repo || "";
  const defaults = dash.defaults || [];
  let slotRows = "";

  for (let i = 1; i <= 8; i++) {
    const k = String(i);
    const s = state.dispatchSlots[k];
    slotRows += `
      <div class="slot-row ${s.enabled ? "" : "disabled"}">
        <label class="slot-check">
          <input type="checkbox" data-slot-en="${k}" ${s.enabled ? "checked" : ""} />
          <span class="group-pill c-${GROUP_COLORS[k]}" style="width:20px;height:20px;font-size:11px;">${k}</span>
        </label>
        <select data-slot-svc="${k}" ${s.enabled ? "" : "disabled"}>
          <option value="gemini" ${s.service === "gemini" ? "selected" : ""}>Gemini</option>
          <option value="chatgpt" ${s.service === "chatgpt" ? "selected" : ""}>ChatGPT</option>
          <option value="grok" ${s.service === "grok" ? "selected" : ""}>Grok</option>
        </select>
        <input type="text" data-slot-sub="${k}" value="${esc(s.subtask)}" placeholder="留空则发送上方总问题；填写则作为 ${k} 号分组独立子任务" ${s.enabled ? "" : "disabled"} />
      </div>
    `;
  }

  const recentOptions = (dash.recent_repos || [])
    .map((r) => `<option value="${esc(r)}">${esc(r)}</option>`)
    .join("");

  root.innerHTML = `
    <div class="card">
      <h3>目标 Git 项目与总问题</h3>
      <div class="field">
        <label>本地 Git 仓库路径（作业账本与候选补丁均存放在该仓库 .git/ios-handoff/ 内，不污染工作区）</label>
        <div class="row-inline">
          <input type="text" id="inpRepo" value="${esc(repoVal)}" placeholder="/Users/.../your-git-project" style="flex:1;" />
          <button class="btn" id="btnLoadRepo" ${state.busy ? "disabled" : ""}>加载仓库</button>
        </div>
        ${recentOptions ? `<div style="margin-top:6px;"><select id="selRecentRepo"><option value="">从最近仓库选择…</option>${recentOptions}</select></div>` : ""}
      </div>
      <div class="field">
        <label>总问题 / 任务目标</label>
        <textarea id="txtQuestion" rows="3" placeholder="例如：审查 ImageCache.swift 的并发竞态，并给出可验证的修复 diff">${esc(state.dispatchQuestion)}</textarea>
      </div>
      <div class="field">
        <label>按 1–8 号分组分配站点与子任务（当前已保存默认目标：${defaults.length ? esc(defaults.join(", ")) : "未设置"}）</label>
        <div class="slot-table">${slotRows}</div>
      </div>
      <div class="row-inline" style="justify-content:space-between; margin-top:10px;">
        <div class="row-inline">
          <label class="row-inline" style="gap:4px;"><input type="checkbox" id="chkCollect" ${state.dispatchCollect ? "checked" : ""} /> 派单后自动等待回收 Markdown</label>
          <label class="row-inline" style="gap:4px;"><input type="checkbox" id="chkCollapse" ${state.dispatchCollapse ? "checked" : ""} /> 保持分组折叠（零打扰）</label>
        </div>
        <div class="row-inline">
          <button class="btn" id="btnSaveDefaults" ${state.busy ? "disabled" : ""}>存为默认目标</button>
          ${state.canMessageHost ? `<button class="btn" id="btnAskAgent" ${state.busy ? "disabled" : ""}>让 Antigravity 自动拆题</button>` : ""}
          <button class="btn primary" id="btnRunDispatch" ${state.busy ? "disabled" : ""}>后台静默派单</button>
        </div>
      </div>
    </div>
  `;

  document.getElementById("btnLoadRepo").onclick = async () => {
    const p = document.getElementById("inpRepo").value.trim();
    if (!p) return;
    await refreshDashboard(p);
    toast("已切换仓库");
  };
  const selRecent = document.getElementById("selRecentRepo");
  if (selRecent) {
    selRecent.onchange = async (e) => {
      if (e.target.value) await refreshDashboard(e.target.value);
    };
  }
  document.getElementById("txtQuestion").oninput = (e) => { state.dispatchQuestion = e.target.value; };
  document.getElementById("chkCollect").onchange = (e) => { state.dispatchCollect = e.target.checked; };
  document.getElementById("chkCollapse").onchange = (e) => { state.dispatchCollapse = e.target.checked; };

  root.querySelectorAll("[data-slot-en]").forEach((cb) => {
    cb.onchange = (e) => {
      state.dispatchSlots[cb.dataset.slotEn].enabled = e.target.checked;
      render();
    };
  });
  root.querySelectorAll("[data-slot-svc]").forEach((sel) => {
    sel.onchange = (e) => {
      state.dispatchSlots[sel.dataset.slotSvc].service = e.target.value;
    };
  });
  root.querySelectorAll("[data-slot-sub]").forEach((inp) => {
    inp.oninput = (e) => {
      state.dispatchSlots[inp.dataset.slotSub].subtask = e.target.value;
    };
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
    if (!targets.length) { toast("请先勾选至少一个分组"); return; }
    const res = await callTool("app_save_defaults", { targets });
    toast(res && res.ok ? `已保存 ${targets.length} 个默认分组目标` : (res && res.error) || "保存失败");
    await refreshDashboard();
  };

  const askBtn = document.getElementById("btnAskAgent");
  if (askBtn) {
    askBtn.onclick = async () => {
      const q = document.getElementById("txtQuestion").value.trim();
      const { targets } = selectedTargetsAndSubtasks();
      if (!q) { toast("请先填写总问题或任务目标"); return; }
      try {
        await app.sendMessage({
          role: "user",
          content: [{ type: "text", text: `/web-handoff 请把以下任务拆分到 ${targets.join("、") || "chrome/1/gemini、chrome/2/chatgpt"} 后台分组执行并回收验证：${q}` }],
        });
        toast("已发送给 Antigravity 对话执行");
      } catch (err) {
        toast("发送对话失败: " + err.message);
      }
    };
  }

  document.getElementById("btnRunDispatch").onclick = async () => {
    const repo = document.getElementById("inpRepo").value.trim();
    const q = document.getElementById("txtQuestion").value.trim();
    const { targets, subtasks } = selectedTargetsAndSubtasks();
    if (!repo) { toast("请填写本地 Git 仓库路径"); return; }
    if (!targets.length) { toast("请至少勾选一个 1–8 分组"); return; }
    if (!q && !Object.keys(subtasks).length) { toast("请填写总问题或至少一个子任务"); return; }

    // If any slot has a custom subtask, fill remaining enabled slots with overall question so all run together.
    let finalSubtasks = null;
    if (Object.keys(subtasks).length > 0) {
      finalSubtasks = {};
      for (const t of targets) {
        finalSubtasks[t] = subtasks[t] || { question: q };
      }
    }
    toast("正在后台静默派单，无需切换窗口…");
    const res = await callTool("app_dispatch", {
      repo_path: repo,
      question: q,
      targets,
      subtasks: finalSubtasks || undefined,
      collect: state.dispatchCollect,
      wait: 120,
      expand_groups: !state.dispatchCollapse,
    });
    if (res && res.result && res.result.job_id) {
      state.selectedJobId = res.result.job_id;
      state.tab = "jobs";
      state._tabUserPicked = true;
      toast(res.ok ? `作业 ${res.result.job_id} 派单完成` : `作业 ${res.result.job_id} 部分完成，请查看状态`);
      await refreshDashboard(repo, res.result.job_id);
    } else {
      toast((res && res.error) || "派单失败，请检查 Chrome 后台扩展是否已加载");
    }
  };
}

function renderJobsTab(root) {
  const dash = state.dash || {};
  const jobs = dash.jobs || [];
  const activeJob = jobs.find((j) => j.job_id === state.selectedJobId) || jobs[0] || null;

  if (!jobs.length) {
    root.innerHTML = `
      <div class="card">
        <h3>当前仓库尚无作业记录</h3>
        <div class="brand-sub">当前仓库：<code>${esc(dash.selected_repo || "(未选择)")}</code></div>
        <div style="margin-top:10px;">你可以切换到「后台拆题派单」发起一次后台任务，或在 Antigravity 对话中直接使用 <code>/web-handoff</code>。</div>
      </div>
    `;
    return;
  }

  const listHtml = jobs
    .map(
      (j) => `
      <button class="job-item ${activeJob && activeJob.job_id === j.job_id ? "active" : ""}" data-select-job="${esc(j.job_id)}">
        <div class="job-id">${esc(j.job_id)} · ${esc(j.base_sha)}</div>
        <div class="job-q">${esc(j.question)}</div>
      </button>
    `
    )
    .join("");

  const targets = activeJob ? Object.entries(activeJob.targets || {}) : [];
  const targetsHtml = targets
    .map(([tName, slot]) => {
      const grpPill = slot.group
        ? `<span class="group-pill c-${GROUP_COLORS[slot.group] || "blue"}" style="width:20px;height:20px;font-size:11px;">${esc(slot.group)}</span>`
        : "";
      const replyBadge = slot.reply_status === "collected"
        ? `<span class="badge ok">已回收 R${slot.reply_round || 1} · ${slot.candidate_count || 0} 候选块</span>`
        : "";
      return `
        <div class="target-card">
          <div class="target-head">
            <div class="row-inline">
              ${grpPill}
              <strong class="mono">${esc(tName)}</strong>
              ${statusPill(slot.status)}
              ${replyBadge}
              <span class="badge muted">R${slot.latest_round || 1}</span>
            </div>
            <div class="row-inline">
              ${slot.status === "uncertain" ? `<button class="btn sm" data-reconcile="${esc(tName)}" ${state.busy ? "disabled" : ""}>核对回执</button>` : ""}
              ${slot.status === "sent" ? `<button class="btn sm" data-collect="${esc(tName)}" ${state.busy ? "disabled" : ""}>回收回复</button>` : ""}
              ${slot.reply_path ? `<button class="btn sm primary" data-view-reply="${esc(tName)}" ${state.busy ? "disabled" : ""}>查看回复/补丁</button>` : ""}
            </div>
          </div>
          ${slot.subtask_question ? `<div class="brand-sub" style="margin-top:4px;">子任务：${esc(slot.subtask_question)}</div>` : ""}
          ${slot.receipt ? `<div class="brand-sub" style="margin-top:2px;">回执：${esc(slot.receipt)}</div>` : ""}
          ${
            slot.status === "sent"
              ? `<div class="row-inline" style="margin-top:6px;">
                   <input type="text" data-fu-input="${esc(tName)}" placeholder="在原会话继续追问（自动附带 Round ${(slot.latest_round || 1) + 1}）…" style="flex:1;" />
                   <button class="btn sm" data-fu-send="${esc(tName)}" ${state.busy ? "disabled" : ""}>原会话追问</button>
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
        const diffBadge = c.git_apply_check
          ? c.git_apply_check.applicable
            ? `<span class="badge ok">git apply --check 通过</span>`
            : `<span class="badge err">git apply 冲突</span>`
          : `<span class="badge muted">${esc(c.language)}</span>`;
        const code = (rv.candidateContents && rv.candidateContents[c.saved_path]) || "";
        return `
          <div class="target-card">
            <div class="target-head">
              <div class="row-inline">
                <strong>候选 #${c.index}</strong>
                ${diffBadge}
                ${c.target_path_hint ? `<span class="mono">${esc(c.target_path_hint)}</span>` : ""}
              </div>
              <button class="btn sm" data-open-file="${esc(c.saved_path)}">侧边栏打开</button>
            </div>
            <pre class="codebox">${esc(code)}</pre>
          </div>
        `;
      })
      .join("");
    viewerHtml = `
      <div class="card">
        <div class="target-head">
          <h3>回复原文与候选补丁 · <span class="mono">${esc(rv.target)}</span></h3>
          <button class="btn sm" id="btnCloseViewer">收起</button>
        </div>
        <pre class="codebox">${esc(rv.markdown)}</pre>
        ${candBlocks ? `<div style="margin-top:10px;">${candBlocks}</div>` : ""}
      </div>
    `;
  }

  const verHtml = (activeJob.verifications || [])
    .slice()
    .reverse()
    .map(
      (v) => `
      <div class="row-inline" style="justify-content:space-between; padding:4px 0; border-top:1px solid var(--border);">
        <span class="mono">#${v.index} ${esc((v.command || []).join(" "))}</span>
        <span>${v.passed ? '<span class="badge ok">通过</span>' : `<span class="badge err">失败 (exit ${v.returncode})</span>`}</span>
      </div>
    `
    )
    .join("");

  root.innerHTML = `
    <div class="job-split">
      <div class="job-list">${listHtml}</div>
      <div>
        <div class="card">
          <div class="target-head" style="margin-bottom:8px;">
            <div>
              <div class="job-id">${esc(activeJob.job_id)} · HEAD ${esc(activeJob.base_sha)}</div>
              <h3 style="margin:2px 0 0;">${esc(activeJob.question)}</h3>
            </div>
            <button class="btn primary sm" id="btnCollectAll" ${state.busy ? "disabled" : ""}>全部回收</button>
          </div>
          ${targetsHtml}
        </div>
        ${viewerHtml}
        <div class="card">
          <h3>本地构建 / 测试验证闭环（verify）</h3>
          <div class="row-inline">
            <input type="text" id="inpVerifyCmd" value="${esc(state.verifyCmd)}" placeholder="例如：swift test 或 python3 -m unittest" style="flex:1;" />
            <select id="selVerifyTarget">
              <option value="">不绑定追问目标</option>
              ${targets.map(([t]) => `<option value="${esc(t)}" ${state.verifyTarget === t ? "selected" : ""}>失败追问 → ${esc(t)}</option>`).join("")}
            </select>
            <button class="btn" id="btnRunVerify" ${state.busy ? "disabled" : ""}>运行验证</button>
            <button class="btn primary" id="btnRunVerifyFu" ${state.busy ? "disabled" : ""}>失败自动追问</button>
          </div>
          ${verHtml ? `<div style="margin-top:8px;">${verHtml}</div>` : ""}
        </div>
      </div>
    </div>
  `;

  root.querySelectorAll("[data-select-job]").forEach((btn) => {
    btn.onclick = () => {
      state.selectedJobId = btn.dataset.selectJob;
      state.replyViewer = null;
      render();
    };
  });

  document.getElementById("btnCollectAll").onclick = async () => {
    toast("正在从后台标签页回收所有已完成回复…");
    const res = await callTool("app_collect", { repo_path: dash.selected_repo, job_id: activeJob.job_id, wait: 15 });
    toast(res && res.ok ? "全部回复已回收" : "部分目标仍在生成中或未就绪");
    await refreshDashboard(dash.selected_repo, activeJob.job_id);
  };

  root.querySelectorAll("[data-collect]").forEach((btn) => {
    btn.onclick = async () => {
      const t = btn.dataset.collect;
      const res = await callTool("app_collect", { repo_path: dash.selected_repo, job_id: activeJob.job_id, target: t, wait: 15 });
      toast(res && res.ok ? `${t} 回复已回收` : `${t} 仍在生成中，请稍后再试`);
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
      const res = await callTool("app_read_reply", {
        repo_path: dash.selected_repo,
        reply_path: slot.reply_path,
        candidate_paths: candPaths,
      });
      if (res && res.ok) {
        state.replyViewer = {
          jobId: activeJob.job_id,
          target: t,
          markdown: res.reply_markdown,
          candidates: slot.candidates || [],
          candidateContents: res.candidates || {},
        };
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
      const res = await callTool("app_followup", {
        repo_path: dash.selected_repo,
        job_id: activeJob.job_id,
        target: t,
        question: q,
        collect: true,
        wait: 90,
      });
      toast(res && res.ok ? `${t} 追问并回收完成` : (res && res.error) || "追问失败");
      await refreshDashboard(dash.selected_repo, activeJob.job_id);
    };
  });

  const closeBtn = document.getElementById("btnCloseViewer");
  if (closeBtn) closeBtn.onclick = () => { state.replyViewer = null; render(); };

  root.querySelectorAll("[data-open-file]").forEach((btn) => {
    btn.onclick = async () => {
      const uri = "file://" + btn.dataset.openFile;
      try {
        await app.request(
          { method: "com.google.antigravity/toggle-aux-pane", params: { tabType: "fileView", uri } },
          ToggleAuxPaneSchema
        );
      } catch (_) {
        toast("当前视图不支持侧边栏打开文件，路径：" + btn.dataset.openFile);
      }
    };
  });

  document.getElementById("inpVerifyCmd").oninput = (e) => { state.verifyCmd = e.target.value; };
  document.getElementById("selVerifyTarget").onchange = (e) => { state.verifyTarget = e.target.value; };

  async function runVerify(autoFollowup) {
    const raw = document.getElementById("inpVerifyCmd").value.trim();
    const parts = raw.split(/\s+/).filter(Boolean);
    if (!parts.length) { toast("请输入本地验证命令"); return; }
    if (autoFollowup && !state.verifyTarget) { toast("自动追问需先选择一个绑定目标"); return; }
    const res = await callTool("app_verify", {
      repo_path: dash.selected_repo,
      job_id: activeJob.job_id,
      target: state.verifyTarget || undefined,
      cmd_args: parts,
      auto_followup: autoFollowup,
      collect: autoFollowup,
    });
    const passed = res && res.result && res.result.verification && res.result.verification.passed;
    toast(passed ? "本地验证通过！" : autoFollowup ? "验证失败，已向原会话发出报错追问" : "验证失败，已生成精简报错简报");
    await refreshDashboard(dash.selected_repo, activeJob.job_id);
  }
  document.getElementById("btnRunVerify").onclick = () => runVerify(false);
  document.getElementById("btnRunVerifyFu").onclick = () => runVerify(true);
}

function renderFlowTab(root) {
  root.innerHTML = `
    <div class="card">
      <h3>端到端纯后台多模型协同流程</h3>
      <div class="flow-steps">
        <div class="flow-node">
          <div class="flow-num">STEP 01</div>
          <div class="flow-title">Antigravity 拆题</div>
          <div class="flow-desc">通过 <code>/web-handoff</code> 或本图形工作台，将大任务按职责拆为 1–8 号分组子任务（携带仓库内受限上下文与验收条件）。</div>
        </div>
        <div class="flow-node">
          <div class="flow-num">STEP 02</div>
          <div class="flow-title">Unix 套接字 → Native Host</div>
          <div class="flow-desc">本地 CLI 通过用户私有套接字连接由 Chrome 拉起的 <code>chrome_native_host.py</code>，零远程调试弹窗、零剪贴板占用。</div>
        </div>
        <div class="flow-node">
          <div class="flow-num">STEP 03</div>
          <div class="flow-title">Chrome 1–8 折叠分组</div>
          <div class="flow-desc">MV3 扩展用 <code>active: false</code> 在后台建立彩色分组 1–8，合成 DOM 事件填入并提交，各站并行生成，完全不抢前台焦点。</div>
        </div>
        <div class="flow-node">
          <div class="flow-num">STEP 04</div>
          <div class="flow-title">防截断回收与候选补丁</div>
          <div class="flow-desc">确认无 Stop 按钮、Copy 栏就绪且双次快照稳定后，DOM 无损转 Markdown，代码块/diff 隔离存入 <code>.git/ios-handoff/</code> 并做只读 <code>git apply --check</code>。</div>
        </div>
        <div class="flow-node">
          <div class="flow-num">STEP 05</div>
          <div class="flow-title">本地验证与原会话追问</div>
          <div class="flow-desc">本地跑 <code>verify</code> 编译/测试；失败自动提炼关键报错，携带 <code>Round: 2+</code> 标记发回原分组标签页迭代直至通过。</div>
        </div>
      </div>
      <div class="brand-sub">支持任意组合：Chrome 1–8 号分组（蓝/青/绿/黄/橙/粉/紫/红）同时挂载 Gemini、ChatGPT、Grok，点击浏览器工具栏插件图标或本面板「1–8 分组」即可随时折叠或切入查看。</div>
    </div>
  `;
}

function render() {
  renderTopAndBanner();
  const root = document.getElementById("viewRoot");
  if (!root) return;
  if (state.tab === "groups") renderGroupsTab(root);
  else if (state.tab === "dispatch") renderDispatchTab(root);
  else if (state.tab === "jobs") renderJobsTab(root);
  else renderFlowTab(root);
}

document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.onclick = () => {
    state.tab = btn.dataset.tab;
    state._tabUserPicked = true;
    render();
  };
});

document.getElementById("btnRefresh").onclick = () => refreshDashboard();

app.ontoolinput = ({ arguments: args }) => {
  if (args && args.tab) state.tab = args.tab;
  if (args && args.job_id) state.selectedJobId = args.job_id;
  render();
};

app.ontoolresult = (result) => {
  if (result && result.structuredContent) {
    applyDashboardData(result.structuredContent);
  }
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
  if (!state.dash) {
    await refreshDashboard();
  }
}

boot().catch((err) => {
  toast("初始化失败: " + (err && err.message ? err.message : String(err)));
});
