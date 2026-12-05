import { execFile } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { promisify } from "node:util";
import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import {
  CallToolRequestSchema,
  ListResourcesRequestSchema,
  ListToolsRequestSchema,
  ReadResourceRequestSchema,
} from "@modelcontextprotocol/sdk/types.js";

const execFileAsync = promisify(execFile);

const APP_URI = "ui://web-handoff/workbench.html";
const MIME_TYPE = "text/html;profile=mcp-app";

function parseArgs(argv) {
  const out = { pluginRoot: path.resolve(path.dirname(new URL(import.meta.url).pathname), ".."), dataDir: null };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === "--plugin-root" && argv[i + 1]) out.pluginRoot = path.resolve(argv[++i]);
    else if (argv[i] === "--data-dir" && argv[i + 1]) out.dataDir = path.resolve(argv[++i]);
  }
  if (!out.dataDir) {
    out.dataDir = path.join(os.homedir(), ".config", "web-handoff", "ui-data");
  }
  return out;
}

const CONFIG = parseArgs(process.argv.slice(2));
const SCRIPT_PATH = path.join(CONFIG.pluginRoot, "skills", "web-handoff", "scripts", "browser_handoff.py");
const EXT_DIR = path.join(CONFIG.pluginRoot, "skills", "web-handoff", "chrome-extension");
const HTML_PATH = process.env.WEB_HANDOFF_APP_HTML || path.join(CONFIG.pluginRoot, "mcp", "app.html");
const STATE_FILE = path.join(CONFIG.dataDir, "workbench-state.json");
const UPLOADS_DIR = path.join(CONFIG.dataDir, "uploads");
const MAX_STAGE_BYTES = 12 * 1024 * 1024;

function findPython() {
  for (const candidate of ["/usr/bin/python3", "/opt/homebrew/bin/python3", "/usr/local/bin/python3", "python3"]) {
    if (candidate === "python3" || fs.existsSync(candidate)) return candidate;
  }
  return "python3";
}
const PYTHON = findPython();

function loadUiState() {
  try {
    const raw = fs.readFileSync(STATE_FILE, "utf8");
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed === "object") {
      return {
        selectedRepo: typeof parsed.selectedRepo === "string" ? parsed.selectedRepo : "",
        recentRepos: Array.isArray(parsed.recentRepos) ? parsed.recentRepos.filter((x) => typeof x === "string") : [],
      };
    }
  } catch (_) {}
  return { selectedRepo: "", recentRepos: [] };
}

function saveUiState(state) {
  try {
    fs.mkdirSync(path.dirname(STATE_FILE), { recursive: true, mode: 0o700 });
    fs.writeFileSync(STATE_FILE, JSON.stringify(state, null, 2) + "\n", "utf8");
  } catch (_) {}
}

function rememberRepo(repoPath) {
  if (!repoPath || typeof repoPath !== "string") return loadUiState();
  const clean = path.resolve(repoPath.trim());
  const st = loadUiState();
  st.selectedRepo = clean;
  st.recentRepos = [clean, ...st.recentRepos.filter((r) => r !== clean)].slice(0, 8);
  saveUiState(st);
  return st;
}

async function runCli(args, timeoutMs = 120000) {
  try {
    const { stdout, stderr } = await execFileAsync(PYTHON, [SCRIPT_PATH, ...args], {
      timeout: timeoutMs,
      maxBuffer: 8 * 1024 * 1024,
      env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1" },
    });
    let json = null;
    if (stdout && stdout.trim()) {
      try {
        json = JSON.parse(stdout);
      } catch (_) {}
    }
    return { exitCode: 0, json, stdout, stderr };
  } catch (err) {
    const stdout = err && err.stdout ? String(err.stdout) : "";
    const stderr = err && err.stderr ? String(err.stderr) : (err && err.message ? err.message : String(err));
    let json = null;
    if (stdout.trim()) {
      try {
        json = JSON.parse(stdout);
      } catch (_) {}
    }
    return { exitCode: typeof err.code === "number" ? err.code : 2, json, stdout, stderr };
  }
}

async function resolveGitCommonDir(repoPath) {
  if (!repoPath || !fs.existsSync(repoPath)) return null;
  try {
    const { stdout: top } = await execFileAsync("git", ["-C", repoPath, "rev-parse", "--show-toplevel"], { timeout: 5000 });
    const root = top.trim();
    const { stdout: common } = await execFileAsync("git", ["-C", root, "rev-parse", "--git-common-dir"], { timeout: 5000 });
    return { root, commonDir: path.resolve(root, common.trim()) };
  } catch (_) {
    return null;
  }
}

async function listRepoJobs(repoPath) {
  const gitInfo = await resolveGitCommonDir(repoPath);
  if (!gitInfo) return { validRepo: false, repoRoot: repoPath || "", jobs: [] };
  const jobs = [];
  const seenJobIds = new Set();
  const candidatesDirs = [
    path.join(gitInfo.commonDir, "web-handoff", "jobs"),
    path.join(gitInfo.commonDir, "ios-handoff", "browser-jobs"),
  ];
  for (const dir of candidatesDirs) {
    if (!fs.existsSync(dir)) continue;
    for (const entry of fs.readdirSync(dir)) {
      const statePath = path.join(dir, entry, "browser.json");
      if (!fs.existsSync(statePath)) continue;
      try {
        const data = JSON.parse(fs.readFileSync(statePath, "utf8"));
        const jobId = data.job_id || entry;
        if (seenJobIds.has(jobId)) continue;
        seenJobIds.add(jobId);
        const stat = fs.statSync(statePath);
        const targetsSummary = {};
        for (const [tName, slot] of Object.entries(data.targets || {})) {
          const latestReply = slot.latest_reply || null;
          const rawAtts = Array.isArray(slot.attachments)
            ? slot.attachments
            : slot.subtask && Array.isArray(slot.subtask.attachments)
              ? slot.subtask.attachments
              : [];
          targetsSummary[tName] = {
            browser: slot.browser,
            group: slot.group || null,
            service: slot.service,
            transport: slot.transport || null,
            identity: slot.identity || null,
            status: slot.status,
            receipt: slot.receipt || "",
            chat_url: slot.chat_url || null,
            tab_id: slot.tab_id ?? null,
            latest_round: slot.latest_round || 1,
            rounds_count: (slot.rounds || []).length + 1,
            subtask_role: slot.subtask && slot.subtask.role ? slot.subtask.role : null,
            subtask_question: slot.subtask && slot.subtask.question ? slot.subtask.question : null,
            attachments: rawAtts.map((a) => ({ name: a.name, size: a.size || 0, mime: a.mime || "" })),
            end_marker: slot.end_marker || null,
            watch_status: slot.watch_state ? slot.watch_state.status || null : null,
            block_reason: slot.watch_state ? slot.watch_state.block_reason || null : null,
            watch_detail: slot.watch_state ? slot.watch_state.detail || "" : "",
            reply_status: latestReply ? latestReply.status : null,
            reply_round: latestReply ? latestReply.round : null,
            completion_reason: latestReply ? latestReply.completion_reason || null : null,
            end_marker_matched: latestReply ? Boolean(latestReply.end_marker_matched) : false,
            reply_path: latestReply ? latestReply.path : null,
            candidate_count: latestReply ? latestReply.candidate_count || 0 : 0,
            candidates: latestReply && Array.isArray(latestReply.candidates) ? latestReply.candidates : [],
          };
        }
        const summaryFile = path.join(dir, entry, "summary.md");
        jobs.push({
          job_id: jobId,
          base_sha: (data.base_sha || "").slice(0, 12),
          question: data.question || "",
          created_at: data.created_at || "",
          end_marker_mode: data.end_marker_mode || "auto",
          end_marker: data.end_marker || null,
          strict_end_marker: Boolean(data.strict_end_marker),
          updated_ms: stat.mtimeMs,
          summary_path: fs.existsSync(summaryFile) ? summaryFile : null,
          targets: targetsSummary,
          verifications: Array.isArray(data.verifications) ? data.verifications.slice(-5) : [],
        });
      } catch (_) {}
    }
  }
  jobs.sort((a, b) => b.updated_ms - a.updated_ms);
  return { validRepo: true, repoRoot: gitInfo.root, jobs: jobs.slice(0, 25) };
}

async function buildDashboard(requestedRepo, focusJobId, initialTab) {
  const uiState = requestedRepo ? rememberRepo(requestedRepo) : loadUiState();
  const defaultDemo = path.join(os.homedir(), ".gemini", "antigravity", "scratch", "web-handoff-live-demo");
  let activeRepo = uiState.selectedRepo;
  if (!activeRepo && fs.existsSync(defaultDemo)) {
    activeRepo = defaultDemo;
  }

  const [chromeRes, defaultsRes, repoJobs] = await Promise.all([
    runCli(["chrome-status"], 10000),
    runCli(["defaults"], 8000),
    listRepoJobs(activeRepo),
  ]);

  const chromeStatus = chromeRes.json || {
    connected: false,
    bridge_count: 0,
    groups: {},
    extension_dir: EXT_DIR,
    manifest_installed: false,
  };
  const defaults = (defaultsRes.json && defaultsRes.json.targets) || [];

  return {
    generated_at: new Date().toISOString(),
    plugin_root: CONFIG.pluginRoot,
    extension_dir: chromeStatus.extension_dir || EXT_DIR,
    chrome: chromeStatus,
    defaults,
    selected_repo: repoJobs.validRepo ? repoJobs.repoRoot : activeRepo,
    repo_valid: repoJobs.validRepo,
    recent_repos: uiState.recentRepos,
    jobs: repoJobs.jobs,
    focus_job_id: focusJobId || (repoJobs.jobs[0] ? repoJobs.jobs[0].job_id : null),
    initial_tab: initialTab || "groups",
  };
}

function allowedStateRoots(gitInfo) {
  if (!gitInfo) return [];
  return [
    path.join(gitInfo.commonDir, "web-handoff"),
    path.join(gitInfo.commonDir, "ios-handoff"),
  ];
}

function safeReadFile(filePath, allowedRoots) {
  if (!filePath || typeof filePath !== "string") return null;
  let resolved;
  try {
    resolved = fs.realpathSync(path.resolve(filePath));
  } catch (_) {
    return null;
  }
  const roots = Array.isArray(allowedRoots) ? allowedRoots : allowedRoots ? [allowedRoots] : [];
  if (roots.length) {
    const ok = roots.some((r) => {
      let base = path.resolve(r);
      try { base = fs.realpathSync(base); } catch (_) {}
      return resolved.startsWith(base + path.sep) || resolved === base;
    });
    if (!ok) return null;
  }
  if (!fs.statSync(resolved).isFile()) return null;
  const raw = fs.readFileSync(resolved, "utf8");
  return raw.length > 250000 ? raw.slice(0, 250000) + "\n\n... [truncated]" : raw;
}

function pruneOldUploads() {
  try {
    if (!fs.existsSync(UPLOADS_DIR)) return;
    const cutoff = Date.now() - 24 * 3600 * 1000;
    for (const name of fs.readdirSync(UPLOADS_DIR)) {
      const p = path.join(UPLOADS_DIR, name);
      try {
        if (fs.statSync(p).mtimeMs < cutoff) fs.unlinkSync(p);
      } catch (_) {}
    }
  } catch (_) {}
}

function sanitizeFilename(rawName) {
  const base = path.basename(String(rawName || "attachment.bin")).replace(/[\x00-\x1f<>:"/\\|?*]+/g, "_").trim();
  return base && base !== "." && base !== ".." ? base.slice(0, 120) : "attachment.bin";
}

function resolveJobStateFile(gitInfo, jobId) {
  if (!gitInfo || !jobId || !/^web-[a-f0-9]{24}$/.test(jobId)) return null;
  const primary = path.join(gitInfo.commonDir, "web-handoff", "jobs", jobId, "browser.json");
  if (fs.existsSync(primary)) return primary;
  const legacy = path.join(gitInfo.commonDir, "ios-handoff", "browser-jobs", jobId, "browser.json");
  if (fs.existsSync(legacy)) return legacy;
  return primary;
}

function waitForFileChange(filePath, sinceMs, timeoutMs) {
  return new Promise((resolve) => {
    const maxMs = Math.max(500, Math.min(45000, Number(timeoutMs || 25000)));
    const readMtime = () => {
      try {
        return fs.statSync(filePath).mtimeMs;
      } catch (_) {
        return 0;
      }
    };
    const initial = readMtime();
    if (sinceMs && initial > sinceMs + 1) {
      resolve({ changed: true, updated_ms: initial });
      return;
    }
    const baseline = sinceMs || initial;
    let settled = false;
    let watcher = null;
    let poll = null;
    let timer = null;

    const done = (changed, mtime) => {
      if (settled) return;
      settled = true;
      if (watcher) {
        try { watcher.close(); } catch (_) {}
      }
      if (poll) clearInterval(poll);
      if (timer) clearTimeout(timer);
      resolve({ changed, updated_ms: mtime });
    };

    const check = () => {
      const m = readMtime();
      if (m > baseline + 1) done(true, m);
    };

    try {
      const dir = path.dirname(filePath);
      if (fs.existsSync(dir)) {
        watcher = fs.watch(dir, () => check());
        watcher.on("error", () => {});
      }
    } catch (_) {}

    poll = setInterval(check, 1000);
    timer = setTimeout(() => done(false, readMtime()), maxMs);
  });
}

const server = new Server(
  { name: "antigravity-web-handoff-ui", version: "2.3.0" },
  { capabilities: { tools: {}, resources: {} } }
);

server.setRequestHandler(ListResourcesRequestSchema, async () => ({
  resources: [
    {
      uri: APP_URI,
      name: "Web Handoff Workbench",
      description: "Graphical Chrome 1-8 Tab Group controller, multi-target subtask dispatcher, and closed-loop job inspector.",
      mimeType: MIME_TYPE,
      _meta: { ui: { prefersBorder: false } },
    },
  ],
}));

server.setRequestHandler(ReadResourceRequestSchema, async (req) => {
  if (req.params.uri !== APP_URI) {
    throw new Error(`Unknown resource URI: ${req.params.uri}`);
  }
  const html = fs.readFileSync(HTML_PATH, "utf8");
  return {
    contents: [
      {
        uri: APP_URI,
        mimeType: MIME_TYPE,
        text: html,
        _meta: { ui: { prefersBorder: false } },
      },
    ],
  };
});

const APP_ONLY_META = { ui: { visibility: ["app"] } };

server.setRequestHandler(ListToolsRequestSchema, async () => ({
  tools: [
    {
      name: "open_workbench",
      title: "Web Handoff",
      description:
        "Open the interactive Web Handoff graphical workbench for Chrome 1-8 numbered Tab Groups, silent background dispatching, Markdown reply & candidate patch inspection, and local verification.",
      inputSchema: {
        type: "object",
        properties: {
          repo_path: { type: "string", description: "Optional Git repository directory to inspect." },
          job_id: { type: "string", description: "Optional job ID to focus in the UI." },
          tab: {
            type: "string",
            enum: ["workspace", "results"],
            description: "Initial workbench tab to display.",
          },
        },
      },
      _meta: {
        ui: { resourceUri: APP_URI },
        "com.google.antigravity/ui": {
          entrypoints: [
            { type: "aux_pane", title: "Web Handoff" },
            { type: "global", title: "Web Handoff" },
          ],
        },
      },
    },
    {
      name: "app_get_dashboard",
      title: "Refresh Web Handoff Dashboard",
      description: "App-only: read live Chrome 1-8 Tab Groups status, defaults, and Git repo jobs.",
      inputSchema: {
        type: "object",
        properties: {
          repo_path: { type: "string" },
          job_id: { type: "string" },
        },
      },
      _meta: APP_ONLY_META,
    },
    {
      name: "app_wait_update",
      title: "Wait for Event-Driven Job Update",
      description: "App-only: wait locally on browser.json mtime/fs.watch for background Chrome push updates without polling Chrome DOM.",
      inputSchema: {
        type: "object",
        properties: {
          repo_path: { type: "string" },
          job_id: { type: "string" },
          since_ms: { type: "number" },
          timeout_ms: { type: "number" },
        },
        required: ["repo_path", "job_id"],
      },
      _meta: APP_ONLY_META,
    },
    {
      name: "app_chrome_setup",
      title: "Register Chrome Native Host & External Extension",
      description: "App-only: install/update Native Messaging host manifest and optional Chrome Web Store External Extensions JSON.",
      inputSchema: {
        type: "object",
        properties: {
          store_extension_id: { type: "string" },
          open_store: { type: "boolean" },
        },
      },
      _meta: APP_ONLY_META,
    },
    {
      name: "app_launch_chrome",
      title: "One-Click Auto-Install & Launch Chrome",
      description: "App-only: launch a dedicated persistent Chrome window and load the Web Handoff extension automatically via official CDP Extensions.loadUnpacked.",
      inputSchema: {
        type: "object",
        properties: {
          restart: { type: "boolean" },
        },
      },
      _meta: APP_ONLY_META,
    },
    {
      name: "app_open_chrome_installer",
      title: "Open Extension Folder & Chrome Extensions Page",
      description: "App-only: register native host, reveal chrome-extension folder in Finder, and open chrome://extensions for 1-drag install.",
      inputSchema: { type: "object", properties: {} },
      _meta: APP_ONLY_META,
    },
    {
      name: "app_stage_attachment",
      title: "Stage Attachment for Native Background Upload",
      description: "App-only: save a screenshot, PDF, or large file (<=12MB) into local workbench uploads storage so it can be natively uploaded to Chrome tabs.",
      inputSchema: {
        type: "object",
        properties: {
          name: { type: "string" },
          mime: { type: "string" },
          base64: { type: "string" },
        },
        required: ["name", "base64"],
      },
      _meta: APP_ONLY_META,
    },
    {
      name: "app_apply_patch",
      title: "Apply Verified Candidate Patch",
      description: "App-only: apply a candidate unified diff stored inside .git/web-handoff after verifying git apply --check.",
      inputSchema: {
        type: "object",
        properties: {
          repo_path: { type: "string" },
          patch_path: { type: "string" },
          reverse: { type: "boolean" },
        },
        required: ["repo_path", "patch_path"],
      },
      _meta: APP_ONLY_META,
    },
    {
      name: "app_groups_action",
      title: "Manage Chrome Tab Groups 1-8",
      description: "App-only: init, focus, collapse, or close numbered Chrome Tab Groups 1-8.",
      inputSchema: {
        type: "object",
        properties: {
          op: { type: "string", enum: ["list", "init", "focus", "collapse", "collapse_all", "close"] },
          groups: { type: "string" },
          group: { type: "string" },
          service: { type: "string", enum: ["gemini", "chatgpt", "grok"] },
          expand: { type: "boolean" },
        },
        required: ["op"],
      },
      _meta: APP_ONLY_META,
    },
    {
      name: "app_save_defaults",
      title: "Save Default Targets",
      description: "App-only: save or clear default browser targets.",
      inputSchema: {
        type: "object",
        properties: {
          targets: { type: "array", items: { type: "string" } },
          clear: { type: "boolean" },
        },
      },
      _meta: APP_ONLY_META,
    },
    {
      name: "app_dispatch",
      title: "Dispatch Background Tasks",
      description: "App-only: send a question or split subtasks to Chrome Tab Groups 1-8 silently.",
      inputSchema: {
        type: "object",
        properties: {
          repo_path: { type: "string" },
          question: { type: "string" },
          subtasks: { type: "object" },
          shared_context_files: { type: "array", items: { type: "string" } },
          attachments: { type: "array", items: { type: "string" } },
          end_marker: { type: "string" },
          strict_end_marker: { type: "boolean" },
          include_git_diff: { type: "boolean" },
          concise: { type: "boolean" },
          targets: { type: "array", items: { type: "string" } },
          collect: { type: "boolean" },
          wait: { type: "number" },
          expand_groups: { type: "boolean" },
        },
        required: ["repo_path"],
      },
      _meta: APP_ONLY_META,
    },
    {
      name: "app_collect",
      title: "Collect Background Replies",
      description: "App-only: collect completed Markdown replies and extract candidate patches for a job.",
      inputSchema: {
        type: "object",
        properties: {
          repo_path: { type: "string" },
          job_id: { type: "string" },
          target: { type: "string" },
          wait: { type: "number" },
        },
        required: ["repo_path", "job_id"],
      },
      _meta: APP_ONLY_META,
    },
    {
      name: "app_read_reply",
      title: "Read Reply & Candidate Patch Contents",
      description: "App-only: load full Markdown reply and candidate patch snippets stored inside the repo's .git/ios-handoff.",
      inputSchema: {
        type: "object",
        properties: {
          repo_path: { type: "string" },
          reply_path: { type: "string" },
          candidate_paths: { type: "array", items: { type: "string" } },
        },
        required: ["repo_path"],
      },
      _meta: APP_ONLY_META,
    },
    {
      name: "app_followup",
      title: "Send In-Thread Follow-Up",
      description: "App-only: send Round 2+ follow-up into the same background Chrome tab.",
      inputSchema: {
        type: "object",
        properties: {
          repo_path: { type: "string" },
          job_id: { type: "string" },
          target: { type: "string" },
          question: { type: "string" },
          attachments: { type: "array", items: { type: "string" } },
          end_marker: { type: "string" },
          strict_end_marker: { type: "boolean" },
          collect: { type: "boolean" },
          wait: { type: "number" },
        },
        required: ["repo_path", "job_id", "target", "question"],
      },
      _meta: APP_ONLY_META,
    },
    {
      name: "app_reconcile",
      title: "Reconcile Uncertain Delivery",
      description: "App-only: check background tab to reconcile an uncertain send.",
      inputSchema: {
        type: "object",
        properties: {
          repo_path: { type: "string" },
          job_id: { type: "string" },
          target: { type: "string" },
          mark_not_sent: { type: "boolean" },
        },
        required: ["repo_path", "job_id", "target"],
      },
      _meta: APP_ONLY_META,
    },
    {
      name: "app_verify",
      title: "Run Local Verification Command",
      description: "App-only: run a local build/test command via browser_handoff.py verify.",
      inputSchema: {
        type: "object",
        properties: {
          repo_path: { type: "string" },
          job_id: { type: "string" },
          target: { type: "string" },
          cmd_args: { type: "array", items: { type: "string" } },
          auto_followup: { type: "boolean" },
          collect: { type: "boolean" },
        },
        required: ["repo_path", "job_id", "cmd_args"],
      },
      _meta: APP_ONLY_META,
    },
  ],
}));

server.setRequestHandler(CallToolRequestSchema, async (req) => {
  const name = req.params.name;
  const args = req.params.arguments || {};

  if (name === "open_workbench" || name === "app_get_dashboard") {
    const dash = await buildDashboard(args.repo_path, args.job_id, args.tab);
    const activeGroups = Object.values(dash.chrome.groups || {}).filter((g) => g.exists).length;
    const summary = dash.chrome.connected
      ? `Web Handoff 后台扩展已连接（活跃分组 ${activeGroups}/8，当前仓库作业 ${dash.jobs.length} 个）。`
      : `Web Handoff 图形面板已打开。Chrome 后台扩展尚未连接，请在 chrome://extensions 加载 ${dash.extension_dir}。`;
    return {
      content: [{ type: "text", text: summary }],
      structuredContent: dash,
    };
  }

  if (name === "app_wait_update") {
    const gitInfo = await resolveGitCommonDir(args.repo_path);
    const stateFile = resolveJobStateFile(gitInfo, String(args.job_id || ""));
    if (!stateFile) {
      return {
        content: [{ type: "text", text: "Job state file not found." }],
        structuredContent: { changed: false, updated_ms: 0 },
      };
    }
    const waitRes = await waitForFileChange(stateFile, Number(args.since_ms || 0), Number(args.timeout_ms || 25000));
    const dash = waitRes.changed ? await buildDashboard(args.repo_path, String(args.job_id || "")) : null;
    return {
      content: [{ type: "text", text: waitRes.changed ? "Job state updated." : "No change yet." }],
      structuredContent: { changed: waitRes.changed, updated_ms: waitRes.updated_ms, dashboard: dash },
    };
  }

  if (name === "app_chrome_setup") {
    const cliArgs = ["chrome-setup"];
    if (args.store_extension_id) cliArgs.push("--store-extension-id", String(args.store_extension_id));
    const res = await runCli(cliArgs, 15000);
    if (res.exitCode === 0 && args.open_store && res.json && res.json.store_url && process.platform === "darwin") {
      try {
        await execFileAsync("open", ["-a", "Google Chrome", res.json.store_url], { timeout: 5000 });
      } catch (_) {}
    }
    return {
      content: [{ type: "text", text: res.exitCode === 0 ? "Chrome bridge setup completed." : res.stderr }],
      structuredContent: { ok: res.exitCode === 0, result: res.json, error: res.stderr },
    };
  }

  if (name === "app_launch_chrome") {
    const cliArgs = ["chrome-launch"];
    if (args.restart) cliArgs.push("--restart");
    const res = await runCli(cliArgs, 35000);
    return {
      content: [
        {
          type: "text",
          text: res.exitCode === 0 ? "Chrome launched with Web Handoff extension connected." : res.stderr || "Launch failed.",
        },
      ],
      structuredContent: { ok: res.exitCode === 0, result: res.json, error: res.stderr },
    };
  }

  if (name === "app_open_chrome_installer") {
    await runCli(["chrome-setup"], 15000);
    const errors = [];
    if (process.platform === "darwin") {
      try {
        await execFileAsync("open", ["-R", EXT_DIR], { timeout: 5000 });
      } catch (e) {
        errors.push("Finder: " + e.message);
      }
      try {
        await execFileAsync("open", ["-a", "Google Chrome", "chrome://extensions"], { timeout: 5000 });
      } catch (e) {
        errors.push("Chrome: " + e.message);
      }
    }
    return {
      content: [{ type: "text", text: errors.length ? errors.join("; ") : "Opened Finder and chrome://extensions." }],
      structuredContent: { ok: errors.length === 0, extension_dir: EXT_DIR, error: errors.join("; ") },
    };
  }

  if (name === "app_stage_attachment") {
    const safeName = sanitizeFilename(args.name);
    const b64 = String(args.base64 || "").replace(/^data:[^;]+;base64,/, "").trim();
    if (!b64) {
      return { content: [{ type: "text", text: "Empty attachment payload." }], structuredContent: { ok: false, error: "Empty attachment payload." } };
    }
    const buf = Buffer.from(b64, "base64");
    if (!buf.length) {
      return { content: [{ type: "text", text: "Decoded attachment is empty." }], structuredContent: { ok: false, error: "Decoded attachment is empty." } };
    }
    if (buf.length > MAX_STAGE_BYTES) {
      return {
        content: [{ type: "text", text: "Attachment exceeds 12 MB limit." }],
        structuredContent: { ok: false, error: "单个附件不能超过 12 MB" },
      };
    }
    fs.mkdirSync(UPLOADS_DIR, { recursive: true, mode: 0o700 });
    pruneOldUploads();
    const outPath = path.join(UPLOADS_DIR, `${Date.now()}-${crypto.randomBytes(4).toString("hex")}-${safeName}`);
    fs.writeFileSync(outPath, buf, { mode: 0o600 });
    return {
      content: [{ type: "text", text: `Staged ${safeName} (${buf.length} bytes)` }],
      structuredContent: {
        ok: true,
        path: outPath,
        name: safeName,
        mime: String(args.mime || "application/octet-stream"),
        size: buf.length,
      },
    };
  }

  if (name === "app_apply_patch") {
    const gitInfo = await resolveGitCommonDir(args.repo_path);
    if (!gitInfo) {
      return {
        content: [{ type: "text", text: "Invalid Git repository." }],
        structuredContent: { ok: false, error: "Invalid Git repository." },
      };
    }
    const patchText = safeReadFile(args.patch_path, allowedStateRoots(gitInfo));
    if (!patchText) {
      return {
        content: [{ type: "text", text: "Candidate patch file not found inside .git/web-handoff." }],
        structuredContent: { ok: false, error: "Candidate patch file not found." },
      };
    }
    const resolvedPatch = path.resolve(args.patch_path);
    const applyArgs = ["-C", gitInfo.root, "apply"];
    if (args.reverse) applyArgs.push("-R");
    try {
      await execFileAsync("git", [...applyArgs, "--check", resolvedPatch], { timeout: 10000 });
      await execFileAsync("git", [...applyArgs, resolvedPatch], { timeout: 10000 });
      return {
        content: [{ type: "text", text: args.reverse ? "Reverted patch cleanly." : "Applied patch cleanly." }],
        structuredContent: { ok: true, reversed: Boolean(args.reverse) },
      };
    } catch (err) {
      const msg = (err && err.stderr ? String(err.stderr) : err.message || "git apply failed").trim();
      return {
        content: [{ type: "text", text: msg }],
        structuredContent: { ok: false, error: msg },
      };
    }
  }

  if (name === "app_groups_action") {
    const cliArgs = ["chrome-groups"];
    if (args.op === "init") {
      cliArgs.push("--init", String(args.groups || "1-4"));
      if (args.service) cliArgs.push("--service", String(args.service));
      if (args.expand) cliArgs.push("--expand");
    } else if (args.op === "focus") {
      cliArgs.push("--focus", String(args.group || "1"));
    } else if (args.op === "collapse") {
      cliArgs.push("--collapse", String(args.groups || args.group || "1"));
    } else if (args.op === "collapse_all") {
      cliArgs.push("--collapse-all");
    } else if (args.op === "close") {
      cliArgs.push("--close", String(args.group || "1"));
    } else {
      cliArgs.push("--list");
    }
    const res = await runCli(cliArgs, 60000);
    return {
      content: [{ type: "text", text: res.exitCode === 0 ? `Executed groups op: ${args.op}` : res.stderr }],
      structuredContent: { ok: res.exitCode === 0, result: res.json, error: res.stderr },
    };
  }

  if (name === "app_save_defaults") {
    const cliArgs = ["defaults"];
    if (args.clear) {
      cliArgs.push("--clear");
    } else if (Array.isArray(args.targets) && args.targets.length) {
      for (const t of args.targets) cliArgs.push("--target", String(t));
    }
    const res = await runCli(cliArgs, 10000);
    return {
      content: [{ type: "text", text: res.exitCode === 0 ? "Defaults updated." : res.stderr }],
      structuredContent: { ok: res.exitCode === 0, result: res.json, error: res.stderr },
    };
  }

  if (name === "app_dispatch") {
    rememberRepo(args.repo_path);
    const cliArgs = ["send", "--repo", String(args.repo_path), "--current-accounts"];
    let tmpTasks = null;
    try {
      const hasSubtasks = args.subtasks && typeof args.subtasks === "object" && Object.keys(args.subtasks).length > 0;
      const sharedFiles = Array.isArray(args.shared_context_files)
        ? args.shared_context_files.map((x) => String(x).trim()).filter(Boolean)
        : [];
      const sharedAttachments = Array.isArray(args.attachments)
        ? args.attachments.map((x) => String(x).trim()).filter(Boolean)
        : [];
      if (hasSubtasks || sharedFiles.length > 0 || args.include_git_diff) {
        const mapped = {};
        const targetsList = Array.isArray(args.targets) ? args.targets : Object.keys(args.subtasks || {});
        for (const t of targetsList) {
          const baseSpec = hasSubtasks && args.subtasks[t] ? args.subtasks[t] : { question: args.question || "" };
          const obj = typeof baseSpec === "string" ? { question: baseSpec } : { ...baseSpec };
          if (args.include_git_diff) obj.include_git_diff = true;
          mapped[t] = obj;
        }
        tmpTasks = path.join(os.tmpdir(), `web-handoff-ui-${Date.now()}-${Math.random().toString(16).slice(2)}.json`);
        fs.writeFileSync(
          tmpTasks,
          JSON.stringify(
            {
              question: args.question || "",
              concise: args.concise !== false,
              end_marker: typeof args.end_marker === "string" && args.end_marker.trim() ? args.end_marker.trim() : undefined,
              strict_end_marker: Boolean(args.strict_end_marker),
              shared_context_files: sharedFiles.length ? sharedFiles : undefined,
              shared_attachments: sharedAttachments.length ? sharedAttachments : undefined,
              subtasks: mapped,
            },
            null,
            2
          ),
          "utf8"
        );
        cliArgs.push("--tasks-file", tmpTasks);
      } else {
        if (args.question) cliArgs.push("--question", String(args.question));
        if (Array.isArray(args.targets)) {
          for (const t of args.targets) cliArgs.push("--target", String(t));
        }
        for (const att of sharedAttachments) {
          cliArgs.push("--attach", att);
        }
        if (typeof args.end_marker === "string" && args.end_marker.trim()) {
          cliArgs.push("--end-marker", args.end_marker.trim());
        }
        if (args.strict_end_marker) {
          cliArgs.push("--strict-end-marker");
        }
      }
      if (args.expand_groups) cliArgs.push("--expand-groups");
      if (args.collect) {
        cliArgs.push("--collect", "--wait", String(args.wait || 120));
      }
      cliArgs.push("--compact");
      const extraMs = sharedAttachments.length ? 60000 : 0;
      const res = await runCli(cliArgs, (Number(args.wait || 120) + 90) * 1000 + extraMs);
      return {
        content: [{ type: "text", text: res.json ? `Job ${res.json.job_id}` : res.stderr }],
        structuredContent: { ok: res.exitCode === 0, result: res.json, error: res.stderr },
      };
    } finally {
      if (tmpTasks) {
        try { fs.unlinkSync(tmpTasks); } catch (_) {}
      }
    }
  }

  if (name === "app_collect") {
    const cliArgs = ["collect", "--repo", String(args.repo_path), "--job-id", String(args.job_id), "--wait", String(args.wait || 0)];
    if (args.target) cliArgs.push("--target", String(args.target));
    const res = await runCli(cliArgs, (Number(args.wait || 0) + 60) * 1000);
    return {
      content: [{ type: "text", text: res.json ? `Collect finished (all_collected=${res.json.all_collected})` : res.stderr }],
      structuredContent: { ok: res.exitCode === 0, result: res.json, error: res.stderr },
    };
  }

  if (name === "app_read_reply") {
    const gitInfo = await resolveGitCommonDir(args.repo_path);
    const roots = allowedStateRoots(gitInfo);
    const replyText = roots.length ? safeReadFile(args.reply_path, roots) : null;
    const candidateContents = {};
    if (roots.length && Array.isArray(args.candidate_paths)) {
      for (const p of args.candidate_paths.slice(0, 12)) {
        const txt = safeReadFile(p, roots);
        if (txt !== null) candidateContents[p] = txt;
      }
    }
    return {
      content: [{ type: "text", text: replyText ? `Loaded reply (${replyText.length} chars)` : "Reply file not found." }],
      structuredContent: { ok: replyText !== null, reply_markdown: replyText || "", candidates: candidateContents },
    };
  }

  if (name === "app_followup") {
    const cliArgs = [
      "followup",
      "--repo", String(args.repo_path),
      "--job-id", String(args.job_id),
      "--target", String(args.target),
      "--question", String(args.question),
    ];
    if (Array.isArray(args.attachments)) {
      for (const att of args.attachments.map((x) => String(x).trim()).filter(Boolean)) {
        cliArgs.push("--attach", att);
      }
    }
    if (typeof args.end_marker === "string" && args.end_marker.trim()) {
      cliArgs.push("--end-marker", args.end_marker.trim());
    }
    if (args.strict_end_marker) cliArgs.push("--strict-end-marker");
    if (args.collect) cliArgs.push("--collect", "--wait", String(args.wait || 120));
    const res = await runCli(cliArgs, (Number(args.wait || 120) + 90) * 1000);
    return {
      content: [{ type: "text", text: res.json ? `Follow-up Round ${res.json.round}: ${res.json.status}` : res.stderr }],
      structuredContent: { ok: res.exitCode === 0, result: res.json, error: res.stderr },
    };
  }

  if (name === "app_reconcile") {
    const cliArgs = ["reconcile", "--repo", String(args.repo_path), "--job-id", String(args.job_id), "--target", String(args.target)];
    if (args.mark_not_sent) cliArgs.push("--mark-not-sent");
    const res = await runCli(cliArgs, 45000);
    return {
      content: [{ type: "text", text: res.json ? `Reconcile: ${res.json.reconcile_outcome}` : res.stderr }],
      structuredContent: { ok: res.exitCode === 0, result: res.json, error: res.stderr },
    };
  }

  if (name === "app_verify") {
    const cmdArgs = Array.isArray(args.cmd_args) ? args.cmd_args.map(String).filter(Boolean) : [];
    const cliArgs = ["verify", "--repo", String(args.repo_path), "--job-id", String(args.job_id)];
    if (args.target) cliArgs.push("--target", String(args.target));
    if (args.auto_followup) cliArgs.push("--auto-followup");
    if (args.collect) cliArgs.push("--collect", "--wait", "120");
    cliArgs.push("--", ...cmdArgs);
    const res = await runCli(cliArgs, 240000);
    return {
      content: [{ type: "text", text: res.json ? `Verify passed=${res.json.verification.passed}` : res.stderr }],
      structuredContent: { ok: res.exitCode === 0, result: res.json, error: res.stderr },
    };
  }

  throw new Error(`Unknown tool: ${name}`);
});

const transport = new StdioServerTransport();
await server.connect(transport);
