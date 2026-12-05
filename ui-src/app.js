import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";
import { z } from "zod";

const ToggleAuxPaneSchema = z.object({ isError: z.boolean().optional() }).passthrough();
const SERVICES = ["gemini", "gemini@u1", "gemini@u2", "chatgpt", "grok"];
const SVC_LABEL = {
  gemini: "Gemini",
  "gemini@u1": "Gemini u1",
  "gemini@u2": "Gemini u2",
  chatgpt: "ChatGPT",
  grok: "Grok",
};

const state = {
  tab: "workspace",
  dash: null,
  busy: false,
  selectedJobId: null,
  showAdvanced: false,
  slots: {
    "1": { on: true, service: "gemini", subtask: "" },
    "2": { on: true, service: "gemini@u1", subtask: "" },
    "3": { on: true, service: "gemini@u2", subtask: "" },
    "4": { on: false, service: "chatgpt", subtask: "" },
    "5": { on: false, service: "gemini", subtask: "" },
    "6": { on: false, service: "chatgpt", subtask: "" },
    "7": { on: false, service: "grok", subtask: "" },
    "8": { on: false, service: "chatgpt", subtask: "" },
  },
  question: "",
  contextFiles: "",
  includeDiff: false,
  endMarker: "",
  strictEndMarker: false,
  attachments: [],
  viewer: null,
  verifyCmd: "swift test",
  verifyTarget: "",
  watchingJobId: null,
  canMessageHost: false,
};

let watchSeq = 0;
let toastTimer = null;
const app = new App({ name: "Web Handoff", version: "2.3.0" }, {});

function fmtBytes(n) {
  if (!n || n < 1024) return `${n || 0} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("读取文件失败"));
    reader.readAsDataURL(file);
  });
}

async function stageFiles(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  let added = 0;
  for (const file of files) {
    if (state.attachments.length >= 8) {
      toast("单轮最多附加 8 个文件");
      break;
    }
    if (!file.size) {
      toast(`跳过空文件：${file.name}`);
      continue;
    }
    if (file.size > 12 * 1024 * 1024) {
      toast(`「${file.name}」超过 12 MB 上限`);
      continue;
    }
    try {
      const dataUrl = await readFileAsDataUrl(file);
      const b64 = dataUrl.includes(",") ? dataUrl.split(",", 2)[1] : dataUrl;
      const mime = file.type || "application/octet-stream";
      const name = file.name || `screenshot-${Date.now()}.png`;
      const res = await callTool("app_stage_attachment", { name, mime, base64: b64 }, true);
      if (res && res.ok) {
        state.attachments.push({
          path: res.path,
          name: res.name,
          mime: res.mime,
          size: res.size,
          thumbUrl: mime.startsWith("image/") ? dataUrl : null,
        });
        added++;
      } else {
        toast((res && res.error) || `附件上传准备失败：${name}`);
      }
    } catch (e) {
      toast(e.message || "读取附件失败");
    }
  }
  if (added > 0) {
    toast(`已添加 ${added} 个原生附件（后台直传，不弹系统窗口）`);
    render();
  }
}

function esc(v) {
  return String(v ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function gVars(num) {
  const k = String(num || "1");
  return `--gc:var(--g${k});--gc-bg:var(--g${k}-bg);`;
}

function toast(msg) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 2800);
}

function renderDiff(text) {
  const lines = String(text || "").split("\n");
  const isDiff = lines.some((l) => l.startsWith("--- ")) && lines.some((l) => l.startsWith("+++ "));
  if (!isDiff) return esc(text);
  return lines
    .map((l) => {
      if (l.startsWith("+") && !l.startsWith("+++")) return `<span class="diff-add">${esc(l)}</span>`;
      if (l.startsWith("-") && !l.startsWith("---")) return `<span class="diff-del">${esc(l)}</span>`;
      if (l.startsWith("@@")) return `<span class="diff-hunk">${esc(l)}</span>`;
      return esc(l);
    })
    .join("\n");
}

function renderMd(md) {
  return String(md || "")
    .split(/(```[\s\S]*?```)/g)
    .map((part) => {
      if (part.startsWith("```") && part.endsWith("```")) {
        const inner = part.slice(3, -3);
        const nl = inner.indexOf("\n");
        const code = nl >= 0 ? inner.slice(nl + 1) : inner;
        return `<pre class="code-pre">${renderDiff(code.replace(/\n$/, ""))}</pre>`;
      }
      return part
        .split(/\n{2,}/)
        .map((b) => {
          const t = b.trim();
          if (!t) return "";
          if (/^#{1,3}\s/.test(t)) {
            const lvl = t.match(/^#+/)[0].length;
            return `<h${lvl}>${esc(t.replace(/^#+\s*/, ""))}</h${lvl}>`;
          }
          return `<p>${esc(t).replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>").replace(/\n/g, "<br/>")}</p>`;
        })
        .join("");
    })
    .join("");
}

function statusPill(s, watchStatus, blockReason) {
  if (watchStatus === "blocked") {
    const rMap = { captcha: "需人机验证", "rate-limit": "触发限流", login: "需重新登录", "site-error": "站点报错" };
    return `<span class="pill err">受阻 · ${esc(rMap[blockReason] || blockReason || "需查看")}</span>`;
  }
  const map = {
    sent: ["info", "后台守候结束词"],
    collected: ["ok", "已回收"],
    generating: ["warn", "后台生成中"],
    uncertain: ["err", "待核对"],
    "not-sent": ["muted", "未发送"],
    pending: ["muted", "待派单"],
  };
  const [cls, txt] = map[s] || ["muted", s || "空闲"];
  return `<span class="pill ${cls}">${esc(txt)}</span>`;
}

async function callTool(name, args = {}, silentBusy = false) {
  if (!silentBusy) { state.busy = true; render(); }
  try {
    const res = await app.callServerTool({ name, arguments: args });
    return res && res.structuredContent ? res.structuredContent : res;
  } catch (err) {
    if (!silentBusy) toast("操作失败: " + (err && err.message ? err.message : String(err)));
    return null;
  } finally {
    if (!silentBusy) { state.busy = false; render(); }
  }
}

async function refresh(repoPath, jobId, silent = false) {
  const args = {};
  if (repoPath !== undefined) args.repo_path = repoPath;
  else if (state.dash && state.dash.selected_repo) args.repo_path = state.dash.selected_repo;
  if (jobId) args.job_id = jobId;
  const data = await callTool("app_get_dashboard", args, silent);
  if (data && data.chrome) applyDashboard(data);
}

function jobHasActiveWatchers(job) {
  if (!job || !job.targets) return false;
  return Object.values(job.targets).some(
    (s) => s.status === "sent" && s.reply_status !== "collected" && s.watch_status !== "blocked"
  );
}

function applyDashboard(data) {
  state.dash = data;
  if (data.initial_tab && !state._userPickedTab) {
    state.tab = data.initial_tab === "results" || data.initial_tab === "jobs" ? "results" : "workspace";
  }
  if (data.focus_job_id) state.selectedJobId = data.focus_job_id;
  else if (data.jobs && data.jobs.length && !data.jobs.some((j) => j.job_id === state.selectedJobId)) {
    state.selectedJobId = data.jobs[0].job_id;
  }
  render();
  const active = (data.jobs || []).find((j) => j.job_id === state.selectedJobId);
  if (active && jobHasActiveWatchers(active) && state.watchingJobId !== active.job_id && data.selected_repo) {
    startEventWatch(data.selected_repo, active.job_id, active.updated_ms || 0);
  }
}

function stopEventWatch() {
  watchSeq++;
  state.watchingJobId = null;
}

function startEventWatch(repoPath, jobId, initialMtime = 0) {
  stopEventWatch();
  const token = ++watchSeq;
  state.watchingJobId = jobId;
  render();

  (async () => {
    let sinceMs = initialMtime;
    while (token === watchSeq && state.watchingJobId === jobId) {
      const res = await callTool(
        "app_wait_update",
        { repo_path: repoPath, job_id: jobId, since_ms: sinceMs, timeout_ms: 25000 },
        true
      );
      if (token !== watchSeq || state.watchingJobId !== jobId) return;
      if (!res) {
        await new Promise((r) => setTimeout(r, 3000));
        continue;
      }
      if (res.updated_ms) sinceMs = res.updated_ms;
      if (res.changed && res.dashboard) {
        state.dash = res.dashboard;
        render();
        const job = (res.dashboard.jobs || []).find((j) => j.job_id === jobId);
        if (!job) {
          stopEventWatch();
          return;
        }
        const entries = Object.values(job.targets || {});
        const anyBlocked = entries.some((s) => s.watch_status === "blocked" && s.reply_status !== "collected");
        const stillWatching = jobHasActiveWatchers(job);
        if (!stillWatching) {
          stopEventWatch();
          toast(anyBlocked ? "有分组遇到验证或限流，请点击「切入处理」" : "全部后台分组回复已事件推送回收完毕！");
          render();
          return;
        }
      }
    }
  })();
}

function renderTop() {
  const pill = document.getElementById("connPill");
  const strip = document.getElementById("setupStrip");
  const countEl = document.getElementById("jobCount");
  const dash = state.dash;
  countEl.textContent = dash && dash.jobs ? String(dash.jobs.length) : "0";

  document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === state.tab));

  if (!dash || !dash.chrome) {
    pill.className = "pill muted";
    pill.innerHTML = '<span class="dot"></span>连接中';
    strip.innerHTML = "";
    return;
  }

  const ch = dash.chrome;
  if (ch.connected) {
    const active = Object.values(ch.groups || {}).filter((g) => g.exists).length;
    pill.className = "pill ok";
    pill.innerHTML = `<span class="dot"></span>Chrome 后台已连 · ${active}/8 组`;
    strip.innerHTML = "";
  } else {
    pill.className = "pill warn";
    pill.innerHTML = `<span class="dot"></span>未连接 Chrome 扩展`;
    const hasStore = Boolean(ch.store_extension_id);
    strip.innerHTML = `
      <div class="setup-strip">
        <div class="setup-copy">
          ${
            hasStore
              ? `<strong>复用当前 Chrome（官方商店一键安装）：</strong>点击右侧按钮写入官方 External Extensions 预装并打开商店页，点一下「添加至 Chrome」即可永久启用。`
              : `<strong>复用当前 Chrome（5 秒拖入一次，永久保留全部登录态）：</strong>点右侧按钮打开扩展目录与 <code>chrome://extensions</code>，开启开发者模式后拖入 <code>chrome-extension</code> 即可。`
          }
        </div>
        <div class="row">
          ${
            hasStore
              ? `<button class="btn primary sm" id="btnStoreInstall" ${state.busy ? "disabled" : ""}>商店一键安装到当前 Chrome</button>`
              : `<button class="btn primary sm" id="btnOneClickExt" ${state.busy ? "disabled" : ""}>拖入当前 Chrome（推荐）</button>`
          }
          <button class="btn sm" id="btnAutoLaunch" ${state.busy ? "disabled" : ""}>启动独立 Chrome</button>
          <button class="btn sm ghost" id="btnCheckNow" ${state.busy ? "disabled" : ""}>检测</button>
        </div>
      </div>
    `;
    const storeBtn = document.getElementById("btnStoreInstall");
    if (storeBtn) {
      storeBtn.onclick = async () => {
        const res = await callTool("app_chrome_setup", { open_store: true });
        toast(res && res.ok ? "已写入官方预装并打开 Chrome 商店页，点「添加至 Chrome」即可" : (res && res.error) || "操作失败");
      };
    }
    const extBtn = document.getElementById("btnOneClickExt");
    if (extBtn) {
      extBtn.onclick = async () => {
        const res = await callTool("app_open_chrome_installer");
        toast(res && res.ok ? "已打开 Finder 与 Chrome 扩展页，开启开发者模式后直接拖入文件夹即可" : (res && res.error) || "请手动打开 chrome://extensions");
      };
    }
    document.getElementById("btnAutoLaunch").onclick = async () => {
      toast("正在拉起独立持久化 Chrome 并自动加载扩展…");
      const res = await callTool("app_launch_chrome", {});
      if (res && res.ok) {
        toast("独立 Chrome 已启动并自动连接！");
        await refresh();
      } else {
        toast((res && res.error) || "启动失败");
      }
    };
    document.getElementById("btnCheckNow").onclick = () => refresh();
  }
}

function renderWorkspace(root) {
  const dash = state.dash || {};
  const ch = dash.chrome || {};
  const connected = Boolean(ch.connected);
  const groups = ch.groups || {};
  const selectedKeys = [];

  let tiles = "";
  for (let i = 1; i <= 8; i++) {
    const k = String(i);
    const s = state.slots[k];
    if (s.on) selectedKeys.push(k);
    const g = groups[k] || { exists: false, tab_count: 0, collapsed: false, tabs: [] };
    const meta = g.exists
      ? `${g.tab_count} 页 · ${g.collapsed ? "已折叠" : "展开中"}`
      : "空闲分组";
    tiles += `
      <div class="g-tile ${s.on ? "selected" : ""}" style="${gVars(k)}" data-tile="${k}">
        <div class="g-top">
          <span class="g-num">${k}</span>
          <button class="g-svc" data-cycle-svc="${k}" title="点击切换模型">${SVC_LABEL[s.service]}</button>
        </div>
        <div class="g-meta">${esc(meta)}</div>
        <div class="g-foot">
          <span class="sub">${s.on ? "参与派单" : "点击选中"}</span>
          ${
            g.exists && connected
              ? `<div class="row" style="gap:3px;">
                   <button class="btn xs ghost" data-g-focus="${k}" title="切入查看">切入</button>
                   <button class="btn xs ghost" data-g-fold="${k}" title="折叠">折叠</button>
                 </div>`
              : ""
          }
        </div>
      </div>
    `;
  }

  const advHtml = state.showAdvanced
    ? `
      <div class="adv-box">
        <div class="row">
          <input type="text" id="inpRepo" value="${esc(dash.selected_repo || "")}" placeholder="本地 Git 项目路径" style="flex:1;" />
          <button class="btn xs" id="btnSwitchRepo">切换项目</button>
        </div>
        <input type="text" id="inpFiles" value="${esc(state.contextFiles)}" placeholder="本地文件（<=16KB 或 :1-80 切片注入；>16KB / 图片 / PDF 自动升级为原生上传）" />
        ${selectedKeys
          .map(
            (k) => `
          <div class="subtask-line">
            <span class="pill" style="background:var(--g${k}-bg);color:var(--g${k});justify-content:center;">${k} 号 ${SVC_LABEL[state.slots[k].service]}</span>
            <input type="text" data-sub="${k}" value="${esc(state.slots[k].subtask)}" placeholder="留空复用总需求；填写则作为 ${k} 号独立子任务" />
          </div>
        `
          )
          .join("")}
        <input type="text" id="inpEndMarker" value="${esc(state.endMarker)}" placeholder="自定义结尾收尾词（留空自动生成唯一暗号，如 [[WH_END:xxxx-r1]]）" />
        <div class="row" style="gap:14px;">
          <label class="row sub" style="cursor:pointer;">
            <input type="checkbox" id="chkStrictMarker" ${state.strictEndMarker ? "checked" : ""} /> 严格等待结束词才收尾（关闭 5 秒静默回退）
          </label>
          <label class="row sub" style="cursor:pointer;">
            <input type="checkbox" id="chkDiff" ${state.includeDiff ? "checked" : ""} /> 附带未提交改动（git diff HEAD）
          </label>
        </div>
      </div>
    `
    : "";

  const repoShort = dash.selected_repo ? dash.selected_repo.split("/").filter(Boolean).pop() : "未选仓库";
  const attHtml = state.attachments.length
    ? `<div class="att-bar">${state.attachments
        .map(
          (a, idx) => `
          <span class="att-chip" title="${esc(a.name)}">
            ${a.thumbUrl ? `<img class="att-thumb" src="${a.thumbUrl}" alt="" />` : `<span>📎</span>`}
            <span class="att-name">${esc(a.name)}</span>
            <span class="att-size">${fmtBytes(a.size)}</span>
            <button class="att-rm" data-att-rm="${idx}" title="移除">×</button>
          </span>`
        )
        .join("")}</div>`
    : "";

  root.innerHTML = `
    <section class="card">
      <div class="card-head">
        <div>
          <h3>1–8 号 Chrome 后台分组</h3>
          <span class="sub">点卡片选中参与派单，点右上标签切换 Gemini / ChatGPT / Grok</span>
        </div>
        <div class="row">
          <button class="btn xs" id="btnInit4" ${!connected || state.busy ? "disabled" : ""}>预建 1–4 组</button>
          <button class="btn xs" id="btnFoldAll" ${!connected || state.busy ? "disabled" : ""}>全部折叠</button>
        </div>
      </div>
      <div class="grid-8">${tiles}</div>
    </section>

    <section class="card">
      <div class="card-head">
        <h3>并发派单（零抢焦点 · 原生附件直传）</h3>
        <span class="pill muted">${esc(repoShort)}</span>
      </div>
      <div class="drop-wrap" id="dropWrap">
        <textarea id="txtQ" rows="3" placeholder="输入需求，支持直接 Cmd+V 粘贴截图，或拖入 PNG/PDF/长文件（>16KB 自动原生上传）">${esc(state.question)}</textarea>
      </div>
      ${attHtml}
      <input type="file" id="inpAtt" multiple style="display:none;" />
      ${advHtml}
      <div class="card-head" style="margin:10px 0 0;padding-top:10px;border-top:1px solid var(--border);">
        <div class="row">
          <button class="btn xs" id="btnPickAtt" ${state.busy ? "disabled" : ""}>📎 截图 / 文件${state.attachments.length ? ` (${state.attachments.length})` : ""}</button>
          <button class="btn xs ghost" id="btnAdv">${state.showAdvanced ? "收起高级 ▾" : "高级（独立子任务 / 切片 / 换仓库）▸"}</button>
        </div>
        <div class="row">
          ${state.canMessageHost ? `<button class="btn sm" id="btnAskAgy" ${state.busy ? "disabled" : ""}>让 Antigravity 拆题</button>` : ""}
          <button class="btn primary sm" id="btnGo" ${state.busy ? "disabled" : ""}>后台并发派单（${selectedKeys.length} 组）</button>
        </div>
      </div>
    </section>
  `;

  root.querySelectorAll("[data-tile]").forEach((tile) => {
    tile.onclick = (e) => {
      if (e.target.closest("button")) return;
      const k = tile.dataset.tile;
      state.slots[k].on = !state.slots[k].on;
      render();
    };
  });
  root.querySelectorAll("[data-cycle-svc]").forEach((btn) => {
    btn.onclick = (e) => {
      e.stopPropagation();
      const k = btn.dataset.cycleSvc;
      const idx = SERVICES.indexOf(state.slots[k].service);
      state.slots[k].service = SERVICES[(idx + 1) % SERVICES.length];
      state.slots[k].on = true;
      render();
    };
  });
  root.querySelectorAll("[data-g-focus]").forEach((btn) => {
    btn.onclick = async (e) => {
      e.stopPropagation();
      await callTool("app_groups_action", { op: "focus", group: btn.dataset.gFocus });
      toast(`已切入 ${btn.dataset.gFocus} 号分组`);
    };
  });
  root.querySelectorAll("[data-g-fold]").forEach((btn) => {
    btn.onclick = async (e) => {
      e.stopPropagation();
      await callTool("app_groups_action", { op: "collapse", group: btn.dataset.gFold });
      await refresh(undefined, undefined, true);
    };
  });

  document.getElementById("btnInit4").onclick = async () => {
    await callTool("app_groups_action", { op: "init", groups: "1-4", service: "gemini" });
    toast("已在后台建好并折叠 1–4 组");
    await refresh();
  };
  document.getElementById("btnFoldAll").onclick = async () => {
    await callTool("app_groups_action", { op: "collapse_all" });
    toast("已全部折叠");
    await refresh();
  };
  const txtQ = document.getElementById("txtQ");
  txtQ.oninput = (e) => { state.question = e.target.value; };
  txtQ.addEventListener("paste", (e) => {
    const items = e.clipboardData && e.clipboardData.files ? Array.from(e.clipboardData.files) : [];
    if (items.length) {
      e.preventDefault();
      stageFiles(items);
    }
  });
  const dropWrap = document.getElementById("dropWrap");
  dropWrap.addEventListener("dragover", (e) => { e.preventDefault(); dropWrap.classList.add("dragover"); });
  dropWrap.addEventListener("dragleave", () => dropWrap.classList.remove("dragover"));
  dropWrap.addEventListener("drop", (e) => {
    e.preventDefault();
    dropWrap.classList.remove("dragover");
    if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
      stageFiles(e.dataTransfer.files);
    }
  });
  const inpAtt = document.getElementById("inpAtt");
  document.getElementById("btnPickAtt").onclick = () => inpAtt.click();
  inpAtt.onchange = (e) => {
    if (e.target.files && e.target.files.length) stageFiles(e.target.files);
    e.target.value = "";
  };
  root.querySelectorAll("[data-att-rm]").forEach((btn) => {
    btn.onclick = () => {
      state.attachments.splice(Number(btn.dataset.attRm), 1);
      render();
    };
  });
  document.getElementById("btnAdv").onclick = () => { state.showAdvanced = !state.showAdvanced; render(); };

  if (state.showAdvanced) {
    document.getElementById("btnSwitchRepo").onclick = async () => {
      const p = document.getElementById("inpRepo").value.trim();
      if (p) { await refresh(p); toast("已切换项目"); }
    };
    document.getElementById("inpFiles").oninput = (e) => { state.contextFiles = e.target.value; };
    document.getElementById("inpEndMarker").oninput = (e) => { state.endMarker = e.target.value; };
    document.getElementById("chkStrictMarker").onchange = (e) => { state.strictEndMarker = e.target.checked; };
    document.getElementById("chkDiff").onchange = (e) => { state.includeDiff = e.target.checked; };
    root.querySelectorAll("[data-sub]").forEach((inp) => {
      inp.oninput = (e) => { state.slots[inp.dataset.sub].subtask = e.target.value; };
    });
  }

  const askBtn = document.getElementById("btnAskAgy");
  if (askBtn) {
    askBtn.onclick = async () => {
      const q = state.question.trim();
      if (!q) { toast("请先输入需求"); return; }
      const targets = selectedKeys.map((k) => `chrome/${k}/${state.slots[k].service}`);
      await app.sendMessage({
        role: "user",
        content: [{ type: "text", text: `/web-handoff 请把以下需求并发拆给 ${targets.join("、") || "chrome/1/gemini、chrome/2/chatgpt"}，使用本地代码切片和 --compact 省额模式回收并验证：${q}` }],
      });
      toast("已交由 Antigravity 自动拆题");
    };
  }

  document.getElementById("btnGo").onclick = async () => {
    const repo = (state.showAdvanced && document.getElementById("inpRepo") ? document.getElementById("inpRepo").value : dash.selected_repo || "").trim();
    const q = state.question.trim();
    if (!repo) { state.showAdvanced = true; render(); toast("请先填一次本地 Git 仓库路径"); return; }
    if (!selectedKeys.length) { toast("请至少点选 1 个分组"); return; }

    const targets = selectedKeys.map((k) => `chrome/${k}/${state.slots[k].service}`);
    const subtasks = {};
    let hasCustom = false;
    for (const k of selectedKeys) {
      const t = `chrome/${k}/${state.slots[k].service}`;
      if (state.slots[k].subtask.trim()) {
        subtasks[t] = { question: state.slots[k].subtask.trim() };
        hasCustom = true;
      }
    }
    if (!q && !hasCustom) { toast("请输入需求内容"); return; }
    if (hasCustom) {
      for (const t of targets) if (!subtasks[t]) subtasks[t] = { question: q };
    }
    const files = state.contextFiles.split(/[,，\n]+/).map((s) => s.trim()).filter(Boolean);

    toast(`正在并发派单到 ${targets.length} 个后台分组…`);
    // Fast non-blocking dispatch first, then live 3s background polling in the Results view!
    const res = await callTool("app_dispatch", {
      repo_path: repo,
      question: q,
      targets,
      subtasks: hasCustom ? subtasks : undefined,
      shared_context_files: files.length ? files : undefined,
      attachments: state.attachments.length ? state.attachments.map((a) => a.path) : undefined,
      end_marker: state.endMarker.trim() || undefined,
      strict_end_marker: state.strictEndMarker,
      include_git_diff: state.includeDiff,
      concise: true,
      collect: false,
      expand_groups: false,
    });
    if (res && res.result && res.result.job_id) {
      state.attachments = [];
      state.selectedJobId = res.result.job_id;
      state.tab = "results";
      state._userPickedTab = true;
      toast("已异步发出！后台扩展正在监听结束词，完成后自动落盘回收");
      await refresh(repo, res.result.job_id);
      const job = (state.dash && state.dash.jobs || []).find((j) => j.job_id === res.result.job_id);
      if (job && jobHasActiveWatchers(job)) {
        startEventWatch(repo, res.result.job_id, job.updated_ms || 0);
      }
    } else {
      toast((res && res.error) || "派单失败，请先确认 Chrome 后台扩展已连接");
    }
  };
}

function renderResults(root) {
  const dash = state.dash || {};
  const jobs = dash.jobs || [];
  const active = jobs.find((j) => j.job_id === state.selectedJobId) || jobs[0] || null;

  if (!jobs.length) {
    root.innerHTML = `<section class="card" style="text-align:center;padding:24px;"><div class="sub">当前项目还没有派单记录，切回「工作台」发起首次后台并发派单即可。</div></section>`;
    return;
  }

  const listHtml = jobs
    .map(
      (j) => `
      <button class="job-btn ${active && active.job_id === j.job_id ? "active" : ""}" data-job="${esc(j.job_id)}">
        <div class="sub mono">${esc(j.job_id.slice(0, 14))} · ${esc(j.base_sha)}</div>
        <div class="job-q">${esc(j.question)}</div>
      </button>
    `
    )
    .join("");

  const entries = active ? Object.entries(active.targets || {}) : [];
  const targetsHtml = entries
    .map(([tName, s]) => {
      const grp = s.group || "1";
      const isDone = s.reply_status === "collected";
      return `
        <div class="t-row" style="${gVars(grp)}">
          <div class="card-head" style="margin-bottom:4px;">
            <div class="row">
              ${s.group ? `<span class="g-num">${esc(s.group)}</span>` : ""}
              <strong class="mono">${esc(tName)}</strong>
              ${s.attachments && s.attachments.length ? `<span class="pill muted" title="${esc(s.attachments.map((a) => a.name).join(", "))}">📎 ${s.attachments.length}</span>` : ""}
              ${isDone ? `<span class="pill ok">已回收 R${s.reply_round || 1}${s.end_marker_matched ? " · 结束词确认" : ""} · ${s.candidate_count || 0} 补丁</span>` : statusPill(s.status, s.watch_status, s.block_reason)}
            </div>
            <div class="row">
              ${s.watch_status === "blocked" && s.group ? `<button class="btn xs danger" data-focus-grp="${esc(s.group)}">切入处理</button>` : ""}
              ${s.status === "uncertain" ? `<button class="btn xs" data-rec="${esc(tName)}">核对</button>` : ""}
              ${s.status === "sent" && !isDone ? `<button class="btn xs" data-col="${esc(tName)}">立即回收</button>` : ""}
              ${s.reply_path ? `<button class="btn xs primary" data-view="${esc(tName)}">看回复/补丁</button>` : ""}
            </div>
          </div>
          ${s.watch_status === "blocked" && s.watch_detail ? `<div class="sub" style="color:var(--err);">${esc(s.watch_detail)}</div>` : s.receipt ? `<div class="sub">${esc(s.receipt)}</div>` : ""}
          ${
            s.status === "sent"
              ? `<div class="row" style="margin-top:7px;">
                   <input type="text" data-fu-in="${esc(tName)}" placeholder="原会话追问（Round ${(s.latest_round || 1) + 1}）…" style="flex:1;" />
                   <button class="btn xs" data-fu-go="${esc(tName)}">追问</button>
                 </div>`
              : ""
          }
        </div>
      `;
    })
    .join("");

  let viewerHtml = "";
  if (state.viewer && state.viewer.jobId === active.job_id) {
    const v = state.viewer;
    const candsHtml = (v.candidates || [])
      .map((c) => {
        const canApply = Boolean(c.git_apply_check && c.git_apply_check.applicable);
        const badge = c.git_apply_check
          ? canApply
            ? '<span class="pill ok">diff 校验通过</span>'
            : '<span class="pill err">diff 冲突</span>'
          : `<span class="pill muted">${esc(c.language)}</span>`;
        return `
          <div class="t-row" style="margin-top:8px;">
            <div class="card-head" style="margin-bottom:4px;">
              <div class="row"><strong>候选 #${c.index}</strong>${badge}${c.target_path_hint ? `<span class="mono">${esc(c.target_path_hint)}</span>` : ""}</div>
              <div class="row">
                ${canApply ? `<button class="btn xs ok" data-apply="${esc(c.saved_path)}">一键应用补丁</button><button class="btn xs" data-revert="${esc(c.saved_path)}">撤销</button>` : ""}
                <button class="btn xs" data-open="${esc(c.saved_path)}">侧边栏打开</button>
              </div>
            </div>
            <pre class="code-pre">${renderDiff((v.candidateContents && v.candidateContents[c.saved_path]) || "")}</pre>
          </div>
        `;
      })
      .join("");
    viewerHtml = `
      <section class="card">
        <div class="card-head">
          <h3>${esc(v.title)}</h3>
          <button class="btn xs" id="btnCloseV">收起</button>
        </div>
        <div class="md-box">${renderMd(v.markdown)}</div>
        ${candsHtml}
      </section>
    `;
  }

  const verList = (active.verifications || [])
    .slice()
    .reverse()
    .map((v) => `<div class="row" style="justify-content:space-between;padding-top:6px;"><span class="mono">#${v.index} ${esc((v.command || []).join(" "))}</span>${v.passed ? '<span class="pill ok">通过</span>' : `<span class="pill err">失败 (${v.returncode})</span>`}</div>`)
    .join("");

  root.innerHTML = `
    <div class="split">
      <aside class="job-list">${listHtml}</aside>
      <div>
        <section class="card">
          <div class="card-head">
            <div>
              <div class="sub mono">${esc(active.job_id)} ${state.watchingJobId === active.job_id ? "· 后台事件守候中（不限时）" : ""}</div>
              <h3>${esc(active.question)}</h3>
            </div>
            <div class="row">
              ${active.summary_path ? `<button class="btn xs" id="btnSum">汇总摘要</button>` : ""}
              <button class="btn primary xs" id="btnColAll" ${state.busy ? "disabled" : ""}>并发回收</button>
            </div>
          </div>
          ${targetsHtml}
        </section>
        ${viewerHtml}
        <section class="card">
          <div class="row">
            <input type="text" id="inpVer" value="${esc(state.verifyCmd)}" placeholder="本地验证命令，如 swift test" style="flex:1;" />
            <select id="selVerT">
              <option value="">验证目标</option>
              ${entries.map(([t]) => `<option value="${esc(t)}" ${state.verifyTarget === t ? "selected" : ""}>失败追问 → ${esc(t)}</option>`).join("")}
            </select>
            <button class="btn xs" id="btnVer">跑测试</button>
            <button class="btn primary xs" id="btnVerFu">失败自动追问</button>
          </div>
          ${verList}
        </section>
      </div>
    </div>
  `;

  root.querySelectorAll("[data-job]").forEach((b) => {
    b.onclick = () => {
      state.selectedJobId = b.dataset.job;
      state.viewer = null;
      const picked = jobs.find((j) => j.job_id === state.selectedJobId);
      if (picked && jobHasActiveWatchers(picked) && dash.selected_repo) {
        startEventWatch(dash.selected_repo, picked.job_id, picked.updated_ms || 0);
      } else {
        stopEventWatch();
      }
      render();
    };
  });
  root.querySelectorAll("[data-focus-grp]").forEach((b) => {
    b.onclick = async () => {
      await callTool("app_groups_action", { op: "focus", group: b.dataset.focusGrp });
      toast(`已切入 ${b.dataset.focusGrp} 号分组处理验证/限流`);
    };
  });
  const sumBtn = document.getElementById("btnSum");
  if (sumBtn && active.summary_path) {
    sumBtn.onclick = async () => {
      const r = await callTool("app_read_reply", { repo_path: dash.selected_repo, reply_path: active.summary_path, candidate_paths: [] });
      if (r && r.ok) { state.viewer = { jobId: active.job_id, title: "summary.md 省额汇总摘要", markdown: r.reply_markdown, candidates: [], candidateContents: {} }; render(); }
    };
  }
  document.getElementById("btnColAll").onclick = async () => {
    const r = await callTool("app_collect", { repo_path: dash.selected_repo, job_id: active.job_id, wait: 10 });
    toast(r && r.ok ? "全部回复已回收" : "部分组仍在生成，稍后会自动完成");
    await refresh(dash.selected_repo, active.job_id);
  };
  root.querySelectorAll("[data-col]").forEach((b) => {
    b.onclick = async () => {
      const r = await callTool("app_collect", { repo_path: dash.selected_repo, job_id: active.job_id, target: b.dataset.col, wait: 10 });
      toast(r && r.ok ? "已回收" : "仍在生成中");
      await refresh(dash.selected_repo, active.job_id);
    };
  });
  root.querySelectorAll("[data-rec]").forEach((b) => {
    b.onclick = async () => {
      const r = await callTool("app_reconcile", { repo_path: dash.selected_repo, job_id: active.job_id, target: b.dataset.rec });
      toast(r && r.result ? `核对结果: ${r.result.reconcile_outcome}` : "核对失败");
      await refresh(dash.selected_repo, active.job_id);
    };
  });
  root.querySelectorAll("[data-view]").forEach((b) => {
    b.onclick = async () => {
      const t = b.dataset.view;
      const slot = active.targets[t];
      const r = await callTool("app_read_reply", { repo_path: dash.selected_repo, reply_path: slot.reply_path, candidate_paths: (slot.candidates || []).map((c) => c.saved_path) });
      if (r && r.ok) {
        state.viewer = { jobId: active.job_id, title: `${t} 回复与候选补丁`, markdown: r.reply_markdown, candidates: slot.candidates || [], candidateContents: r.candidates || {} };
        render();
      }
    };
  });
  root.querySelectorAll("[data-fu-go]").forEach((b) => {
    b.onclick = async () => {
      const t = b.dataset.fuGo;
      const inp = root.querySelector(`[data-fu-in="${CSS.escape(t)}"]`);
      const q = inp ? inp.value.trim() : "";
      if (!q) { toast("请输入追问内容"); return; }
      const r = await callTool("app_followup", { repo_path: dash.selected_repo, job_id: active.job_id, target: t, question: q, collect: false });
      toast(r && r.ok ? "已异步发出追问，后台监听结束词中…" : (r && r.error) || "追问失败");
      await refresh(dash.selected_repo, active.job_id);
      if (r && r.ok) {
        const job = (state.dash && state.dash.jobs || []).find((j) => j.job_id === active.job_id);
        startEventWatch(dash.selected_repo, active.job_id, (job && job.updated_ms) || 0);
      }
    };
  });
  const closeV = document.getElementById("btnCloseV");
  if (closeV) closeV.onclick = () => { state.viewer = null; render(); };
  root.querySelectorAll("[data-apply]").forEach((b) => {
    b.onclick = async () => {
      const r = await callTool("app_apply_patch", { repo_path: dash.selected_repo, patch_path: b.dataset.apply, reverse: false });
      toast(r && r.ok ? "补丁已应用到本地工作区！" : (r && r.error) || "应用失败");
    };
  });
  root.querySelectorAll("[data-revert]").forEach((b) => {
    b.onclick = async () => {
      const r = await callTool("app_apply_patch", { repo_path: dash.selected_repo, patch_path: b.dataset.revert, reverse: true });
      toast(r && r.ok ? "已撤销该补丁改动" : (r && r.error) || "撤销失败");
    };
  });
  root.querySelectorAll("[data-open]").forEach((b) => {
    b.onclick = async () => {
      try {
        await app.request({ method: "com.google.antigravity/toggle-aux-pane", params: { tabType: "fileView", uri: "file://" + b.dataset.open } }, ToggleAuxPaneSchema);
      } catch (_) {
        toast("补丁路径: " + b.dataset.open);
      }
    };
  });

  document.getElementById("inpVer").oninput = (e) => { state.verifyCmd = e.target.value; };
  document.getElementById("selVerT").onchange = (e) => { state.verifyTarget = e.target.value; };
  async function runVer(autoFu) {
    const parts = state.verifyCmd.trim().split(/\s+/).filter(Boolean);
    if (!parts.length) { toast("请输入测试命令"); return; }
    if (autoFu && !state.verifyTarget) { toast("请先选择失败追问目标"); return; }
    const r = await callTool("app_verify", { repo_path: dash.selected_repo, job_id: active.job_id, target: state.verifyTarget || undefined, cmd_args: parts, auto_followup: autoFu, collect: false });
    const passed = r && r.result && r.result.verification && r.result.verification.passed;
    toast(passed ? "本地验证通过！" : autoFu ? "验证失败，已异步追问原会话并开启事件守候" : "验证失败，已生成精简报错简报");
    await refresh(dash.selected_repo, active.job_id);
    if (!passed && autoFu) {
      const job = (state.dash && state.dash.jobs || []).find((j) => j.job_id === active.job_id);
      startEventWatch(dash.selected_repo, active.job_id, (job && job.updated_ms) || 0);
    }
  }
  document.getElementById("btnVer").onclick = () => runVer(false);
  document.getElementById("btnVerFu").onclick = () => runVer(true);
}

function render() {
  renderTop();
  const root = document.getElementById("root");
  if (!root) return;
  if (state.tab === "results") renderResults(root);
  else renderWorkspace(root);
}

document.querySelectorAll(".tab-btn").forEach((b) => {
  b.onclick = () => { state.tab = b.dataset.tab; state._userPickedTab = true; render(); };
});
document.getElementById("btnRefresh").onclick = () => refresh();

app.ontoolinput = ({ arguments: args }) => {
  if (args && args.tab) state.tab = args.tab === "results" || args.tab === "jobs" ? "results" : "workspace";
  if (args && args.job_id) state.selectedJobId = args.job_id;
  render();
};
app.ontoolresult = (r) => { if (r && r.structuredContent) applyDashboard(r.structuredContent); };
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
  if (!state.dash) await refresh();
}
boot().catch((err) => toast("初始化失败: " + (err && err.message ? err.message : String(err))));
