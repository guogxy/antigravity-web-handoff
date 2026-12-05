// MV3 Service Worker for Web Handoff Background Chrome Bridge (Tab Groups 1-8).
// Keeps all browser operations in background tabs (active: false) without stealing focus.

const NATIVE_HOST_NAME = "com.guogxy.web_handoff";
const GROUP_NUMBERS = ["1", "2", "3", "4", "5", "6", "7", "8"];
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
const SERVICE_URLS = {
  gemini: "https://gemini.google.com/app",
  chatgpt: "https://chatgpt.com/",
  grok: "https://grok.com/",
};

let nativePort = null;
let reconnectTimer = null;
let connectedAt = null;
let lastError = null;
const chunkBuffers = new Map();

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function normalizeGroup(value) {
  const g = String(value || "").trim();
  return GROUP_NUMBERS.includes(g) ? g : null;
}

function serviceFromUrl(url) {
  try {
    const u = new URL(url || "");
    if (u.protocol !== "https:") return null;
    if (u.hostname === "gemini.google.com") return "gemini";
    if (u.hostname === "chatgpt.com") return "chatgpt";
    if (u.hostname === "grok.com") return "grok";
  } catch (_) {}
  return null;
}

function isApprovedConversationUrl(service, url) {
  try {
    const u = new URL(url || "");
    if (u.protocol !== "https:") return false;
    if (service === "gemini" && u.hostname === "gemini.google.com") {
      return /^\/(u\/\d+\/)?app\/[A-Za-z0-9_-]+\/?$/.test(u.pathname);
    }
    if (service === "chatgpt" && u.hostname === "chatgpt.com") {
      return /^\/c\/[A-Za-z0-9_-]+\/?$/.test(u.pathname);
    }
    if (service === "grok" && u.hostname === "grok.com") {
      return /^\/(c|chat)\/[A-Za-z0-9_-]+\/?$/.test(u.pathname);
    }
  } catch (_) {}
  return false;
}

async function loadState() {
  const data = await chrome.storage.local.get(["jobs", "slotStatus"]);
  return {
    jobs: data.jobs || {},
    slotStatus: data.slotStatus || {},
  };
}

async function saveSlotStatus(group, patch) {
  const { slotStatus } = await loadState();
  slotStatus[group] = {
    ...(slotStatus[group] || {}),
    ...patch,
    updatedAt: new Date().toISOString(),
  };
  await chrome.storage.local.set({ slotStatus });
}

async function getTargetWindow() {
  const windows = await chrome.windows.getAll({ windowTypes: ["normal"] });
  if (!windows.length) {
    throw new Error("No normal Chrome window is open.");
  }
  const focused = windows.find((w) => w.focused);
  return focused || windows[0];
}

async function findGroupByNumber(groupNum, windowId) {
  const query = windowId ? { windowId, title: groupNum } : { title: groupNum };
  const groups = await chrome.tabGroups.query(query);
  return groups[0] || null;
}

async function putTabInNumberedGroup(tabId, groupNum, windowId, collapseIfBackground = true) {
  const existing = await findGroupByNumber(groupNum, windowId);
  let groupId;
  if (existing) {
    groupId = await chrome.tabs.group({ tabIds: [tabId], groupId: existing.id });
  } else {
    groupId = await chrome.tabs.group({
      tabIds: [tabId],
      createProperties: { windowId },
    });
  }
  const updateProps = {
    title: groupNum,
    color: GROUP_COLORS[groupNum] || "blue",
  };
  if (collapseIfBackground) {
    // Only collapse if none of the tabs in this group is the user's currently active tab.
    const tabsInGroup = await chrome.tabs.query({ groupId });
    if (!tabsInGroup.some((t) => t.active)) {
      updateProps.collapsed = true;
    }
  }
  await chrome.tabGroups.update(groupId, updateProps);
  return groupId;
}

async function waitForTabComplete(tabId, timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const tab = await chrome.tabs.get(tabId);
    if (tab.status === "complete" && tab.url && tab.url.startsWith("https://")) {
      return tab;
    }
    await sleep(250);
  }
  return chrome.tabs.get(tabId);
}

async function injectDriver(tabId) {
  await chrome.scripting.executeScript({
    target: { tabId },
    files: ["dom_driver.js"],
  });
}

async function runInTab(tabId, func, args = []) {
  await injectDriver(tabId);
  const results = await chrome.scripting.executeScript({
    target: { tabId },
    func,
    args,
  });
  return results && results[0] ? results[0].result : null;
}

async function createBackgroundTabInGroup(url, groupNum, windowId, collapseGroup = true) {
  const tab = await chrome.tabs.create({
    windowId,
    url,
    active: false,
  });
  await putTabInNumberedGroup(tab.id, groupNum, windowId, collapseGroup);
  return waitForTabComplete(tab.id, 20000);
}

async function listGroupsSnapshot() {
  const windows = await chrome.windows.getAll({ windowTypes: ["normal"] });
  const allGroups = await chrome.tabGroups.query({});
  const allTabs = await chrome.tabs.query({});
  const { slotStatus } = await loadState();

  const groups = {};
  for (const num of GROUP_NUMBERS) {
    const grp = allGroups.find((g) => g.title === num) || null;
    const tabs = grp
      ? allTabs
          .filter((t) => t.groupId === grp.id)
          .map((t) => ({
            tab_id: t.id,
            title: t.title || "",
            url: t.url || "",
            service: serviceFromUrl(t.url),
            active: Boolean(t.active),
          }))
      : [];
    groups[num] = {
      group: num,
      color: GROUP_COLORS[num],
      exists: Boolean(grp),
      group_id: grp ? grp.id : null,
      collapsed: grp ? Boolean(grp.collapsed) : false,
      tab_count: tabs.length,
      tabs,
      last_task: slotStatus[num] || null,
    };
  }
  return {
    connected: Boolean(nativePort),
    connected_at: connectedAt,
    extension_id: chrome.runtime.id,
    extension_version: chrome.runtime.getManifest().version,
    window_count: windows.length,
    groups,
  };
}

async function locateConversationTab(req) {
  const service = req.service;
  const jobId = req.job_id;
  const target = req.target;
  const groupNum = normalizeGroup(req.group);
  const checkedIds = new Set();

  async function checkTab(tabId) {
    if (!tabId || checkedIds.has(tabId)) return null;
    checkedIds.add(tabId);
    let tab;
    try {
      tab = await chrome.tabs.get(tabId);
    } catch (_) {
      return null;
    }
    if (serviceFromUrl(tab.url) !== service) return null;
    try {
      const state = await runInTab(
        tab.id,
        (svc, jid, tgt) => {
          const d = globalThis.__webHandoffDriver;
          return d ? d.inspectTurnState(svc, jid, tgt, 1, document) : null;
        },
        [service, jobId, target]
      );
      if (state && state.foundUser) {
        return tab;
      }
    } catch (_) {}
    return null;
  }

  // 1. Direct tab_id match
  if (req.tab_id) {
    const found = await checkTab(Number(req.tab_id));
    if (found) return found;
  }

  // 2. Search tabs inside the assigned numbered Tab Group first
  if (groupNum) {
    const grp = await findGroupByNumber(groupNum);
    if (grp) {
      const grpTabs = await chrome.tabs.query({ groupId: grp.id });
      for (const tab of grpTabs.reverse()) {
        const found = await checkTab(tab.id);
        if (found) return found;
      }
    }
  }

  // 3. Search any other open tab on the same service
  const allTabs = await chrome.tabs.query({});
  for (const tab of allTabs.reverse()) {
    if (serviceFromUrl(tab.url) === service) {
      const found = await checkTab(tab.id);
      if (found) return found;
    }
  }

  // 4. Reopen recorded conversation URL in background inside the group
  if (req.chat_url && isApprovedConversationUrl(service, req.chat_url)) {
    const win = await getTargetWindow();
    const reopened = await createBackgroundTabInGroup(req.chat_url, groupNum || "1", win.id, true);
    const deadline = Date.now() + 14000;
    while (Date.now() < deadline) {
      checkedIds.delete(reopened.id);
      const found = await checkTab(reopened.id);
      if (found) return found;
      await sleep(450);
    }
  }

  return null;
}

async function attachFilesInTab(tabId, service, attachments) {
  if (!Array.isArray(attachments) || !attachments.length) {
    return { ok: true, count: 0, method: "none" };
  }
  const names = attachments.map((a) => a.name).filter(Boolean);
  let res = await runInTab(
    tabId,
    (svc, list, opts) => {
      const d = globalThis.__webHandoffDriver;
      return d ? d.attachFiles(svc, list, document, opts) : { ok: false, error: "DOM driver not loaded." };
    },
    [service, attachments, {}]
  );
  if (!res || !res.ok) {
    return { ok: false, error: (res && res.error) || "Failed to attach files in background tab." };
  }
  // Wait up to 16s for previews to appear and upload spinners to finish before sending.
  // If file-input produced zero reaction after 2.2s, cascade once to synthetic-drop (and paste if needed).
  const startedAt = Date.now();
  const deadline = startedAt + 16000;
  let fallbackAttempted = false;
  let lastState = null;
  while (Date.now() < deadline) {
    lastState = await runInTab(
      tabId,
      (svc, expectedNames) => {
        const d = globalThis.__webHandoffDriver;
        return d ? d.checkAttachmentsReady(svc, expectedNames, document) : { ready: false };
      },
      [service, names]
    );
    if (lastState && lastState.ready) {
      return { ok: true, count: attachments.length, method: res.method };
    }
    if (!fallbackAttempted && Date.now() - startedAt > 2200 && lastState && !lastState.detected && !lastState.uploading) {
      fallbackAttempted = true;
      const nextOpts = res.method === "file-input" ? { skipFileInput: true } : { skipFileInput: true, skipDrop: true };
      const retryRes = await runInTab(
        tabId,
        (svc, list, opts) => {
          const d = globalThis.__webHandoffDriver;
          return d ? d.attachFiles(svc, list, document, opts) : { ok: false };
        },
        [service, attachments, nextOpts]
      );
      if (retryRes && retryRes.ok) {
        res = retryRes;
      }
    }
    await sleep(350);
  }
  if (lastState && lastState.uploading) {
    return { ok: false, error: "Attachment upload was still in progress after 16s." };
  }
  // Fallback: if drop/paste triggered without matching chip text, allow a brief settle if method succeeded.
  return { ok: true, count: attachments.length, method: res.method, unverifiedChip: true };
}

async function handleSend(req) {
  const service = req.service;
  const target = req.target;
  const groupNum = normalizeGroup(req.group) || "1";
  const jobId = req.job_id;
  const prompt = req.prompt;
  const expectedIdentity = req.expected_identity || null;
  const collapseGroup = req.collapse_group !== false;

  if (!SERVICE_URLS[service]) {
    return { target, group: groupNum, outcome: "not-sent", detail: "Unsupported service: " + service };
  }

  await saveSlotStatus(groupNum, { jobId, target, service, status: "sending" });
  const win = await getTargetWindow();

  async function findReusableBlankTab(temporaryChat) {
    if (temporaryChat) return null;
    const grp = await findGroupByNumber(groupNum, win.id);
    if (!grp) return null;
    const tabsInGroup = await chrome.tabs.query({ groupId: grp.id });
    for (const candidate of tabsInGroup.reverse()) {
      if (serviceFromUrl(candidate.url) !== service) continue;
      if (isApprovedConversationUrl(service, candidate.url)) continue;
      try {
        const probe = await runInTab(
          candidate.id,
          (svc) => {
            const d = globalThis.__webHandoffDriver;
            if (!d) return null;
            const composer = d.findComposer(svc, document);
            const turns = d.findTurns(svc, document);
            return {
              hasComposer: Boolean(composer),
              blank: composer ? d.isComposerBlank(svc, composer) : false,
              emptyHistory: turns.length === 0,
            };
          },
          [service]
        );
        if (probe && probe.hasComposer && probe.blank && probe.emptyHistory) {
          return candidate;
        }
      } catch (_) {}
    }
    return null;
  }

  async function prepareFreshTab(temporaryChat) {
    let url = SERVICE_URLS[service];
    if (service === "chatgpt" && temporaryChat) {
      url = "https://chatgpt.com/?temporary-chat=true";
    }
    const reused = await findReusableBlankTab(temporaryChat);
    const tab = reused || (await createBackgroundTabInGroup(url, groupNum, win.id, collapseGroup));

    // Wait for composer + signed-in account in the background tab.
    const deadline = Date.now() + 20000;
    let readyState = null;
    while (Date.now() < deadline) {
      try {
        readyState = await runInTab(
          tab.id,
          (svc, exp) => {
            const d = globalThis.__webHandoffDriver;
            const composer = d.findComposer(svc, document);
            const acct = d.detectAccount(svc, exp, document);
            return {
              hasComposer: Boolean(composer),
              blank: composer ? d.isComposerBlank(svc, composer) : false,
              account: acct,
            };
          },
          [service, expectedIdentity]
        );
        if (readyState && readyState.hasComposer && readyState.account && readyState.account.ok) {
          break;
        }
        if (readyState && readyState.account && !readyState.account.ok && readyState.account.error.includes("sign-in")) {
          break;
        }
      } catch (_) {}
      await sleep(350);
    }

    if (!readyState || !readyState.hasComposer) {
      return { ok: false, tab, error: "Composer was not found in the background tab." };
    }
    if (!readyState.account || !readyState.account.ok) {
      return { ok: false, tab, error: (readyState.account && readyState.account.error) || "Signed-in account could not be verified." };
    }
    if (!readyState.blank) {
      if (service === "chatgpt" && !temporaryChat) {
        // Preserve existing draft without touching it; open a clean temporary chat tab in the same group.
        try {
          await chrome.tabs.remove(tab.id);
        } catch (_) {}
        return prepareFreshTab(true);
      }
      return { ok: false, tab, error: "The new tab contains an existing draft; it was preserved." };
    }
    return { ok: true, tab, identity: readyState.account.identity };
  }

  const prep = await prepareFreshTab(false);
  if (!prep.ok) {
    await saveSlotStatus(groupNum, { jobId, target, service, status: "not-sent", detail: prep.error });
    return {
      target,
      group: groupNum,
      tab_id: prep.tab ? prep.tab.id : null,
      outcome: "not-sent",
      identity: "",
      receipt: "",
      detail: prep.error,
    };
  }

  const tabId = prep.tab.id;
  const identity = prep.identity;
  const attachments = Array.isArray(req.attachments) ? req.attachments : [];

  if (attachments.length) {
    const up = await attachFilesInTab(tabId, service, attachments);
    if (!up.ok) {
      await saveSlotStatus(groupNum, { jobId, target, service, tabId, status: "not-sent", detail: up.error });
      return { target, group: groupNum, tab_id: tabId, outcome: "not-sent", identity, receipt: "", detail: up.error };
    }
  }

  const insertRes = await runInTab(
    tabId,
    (svc, text) => {
      const d = globalThis.__webHandoffDriver;
      const composer = d.findComposer(svc, document);
      if (!composer || !d.isComposerBlank(svc, composer)) {
        return { ok: false, error: "Composer disappeared or received a draft before insertion." };
      }
      const res = d.insertPrompt(svc, composer, text);
      return res.ok ? { ok: true } : { ok: false, error: "Could not verify the full prompt in the background composer." };
    },
    [service, prompt]
  );

  if (!insertRes || !insertRes.ok) {
    const err = (insertRes && insertRes.error) || "Prompt insertion failed.";
    await saveSlotStatus(groupNum, { jobId, target, service, tabId, status: "not-sent", detail: err });
    return { target, group: groupNum, tab_id: tabId, outcome: "not-sent", identity, receipt: "", detail: err };
  }

  // Wait up to 4s for an enabled Send button, then click it via DOM events.
  let submitted = false;
  const sendDeadline = Date.now() + 4500;
  while (Date.now() < sendDeadline) {
    const clickRes = await runInTab(
      tabId,
      (svc, text) => {
        const d = globalThis.__webHandoffDriver;
        const composer = d.findComposer(svc, document);
        if (!composer || !d.draftMatches(d.readComposerText(composer), text)) {
          return { state: "changed" };
        }
        const btn = d.findSendButton(svc, document);
        if (!btn) return { state: "waiting" };
        btn.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, cancelable: true }));
        btn.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true }));
        btn.click();
        btn.dispatchEvent(new MouseEvent("mouseup", { bubbles: true, cancelable: true }));
        btn.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, cancelable: true }));
        return { state: "clicked" };
      },
      [service, prompt]
    );
    if (clickRes && clickRes.state === "clicked") {
      submitted = true;
      break;
    }
    if (clickRes && clickRes.state === "changed") {
      return {
        target,
        group: groupNum,
        tab_id: tabId,
        outcome: "not-sent",
        identity,
        receipt: "",
        detail: "Verified draft changed before clicking Send.",
      };
    }
    await sleep(250);
  }

  if (!submitted) {
    return {
      target,
      group: groupNum,
      tab_id: tabId,
      outcome: "not-sent",
      identity,
      receipt: "",
      detail: "No enabled Send button appeared in the background tab.",
    };
  }

  // Verify outgoing turn appeared; if composer STILL holds exact draft after 1.5s, press Enter once.
  let enterFallbackUsed = false;
  const verifyDeadline = Date.now() + 18000;
  const startWait = Date.now();
  let confirmed = false;

  while (Date.now() < verifyDeadline) {
    const probe = await runInTab(
      tabId,
      (svc, jid, tgt, text, allowEnter) => {
        const d = globalThis.__webHandoffDriver;
        const turn = d.inspectTurnState(svc, jid, tgt, 1, document);
        if (turn.foundUser) return { confirmed: true };
        if (allowEnter) {
          const composer = d.findComposer(svc, document);
          const btn = d.findSendButton(svc, document);
          if (composer && btn && !d.isComposerBlank(svc, composer) && d.draftMatches(d.readComposerText(composer), text)) {
            composer.dispatchEvent(
              new KeyboardEvent("keydown", { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true })
            );
            return { confirmed: false, pressedEnter: true };
          }
        }
        return { confirmed: false };
      },
      [service, jobId, target, prompt, !enterFallbackUsed && Date.now() - startWait > 1600]
    );
    if (probe && probe.pressedEnter) enterFallbackUsed = true;
    if (probe && probe.confirmed) {
      confirmed = true;
      break;
    }
    await sleep(400);
  }

  if (!confirmed) {
    await saveSlotStatus(groupNum, { jobId, target, service, tabId, status: "uncertain" });
    return {
      target,
      group: groupNum,
      tab_id: tabId,
      outcome: "uncertain",
      identity,
      receipt: "",
      detail: "Send was triggered in background tab, but matching authored turn could not be confirmed.",
    };
  }

  // Give SPA router up to 2.5s to assign permanent /app/<id> or /c/<id> URL.
  let chatUrl = (await chrome.tabs.get(tabId)).url || "";
  const urlDeadline = Date.now() + 2500;
  while (Date.now() < urlDeadline) {
    const liveTab = await chrome.tabs.get(tabId);
    if (liveTab.url) chatUrl = liveTab.url;
    if (isApprovedConversationUrl(service, chatUrl)) break;
    await sleep(250);
  }

  await saveSlotStatus(groupNum, { jobId, target, service, tabId, chatUrl, round: 1, status: "sent" });
  return {
    target,
    group: groupNum,
    tab_id: tabId,
    chat_url: chatUrl,
    round: 1,
    outcome: "sent",
    identity,
    receipt: "Background Chrome Group " + groupNum + " verified outgoing turn (Job ID + Target).",
    detail: "Sent in background tab without stealing focus.",
  };
}

async function handleCollect(req) {
  const service = req.service;
  const target = req.target;
  const groupNum = normalizeGroup(req.group) || "1";
  const jobId = req.job_id;
  const round = Number(req.round || 1);
  const expectedIdentity = req.expected_identity || null;

  const tab = await locateConversationTab(req);
  if (!tab) {
    return {
      target,
      group: groupNum,
      round,
      outcome: "not-found",
      identity: "",
      receipt: "",
      detail: "Could not locate background tab for Job ID " + jobId + " in Group " + groupNum + ".",
    };
  }

  const probe1 = await runInTab(
    tab.id,
    (svc, exp, jid, tgt, rnd) => {
      const d = globalThis.__webHandoffDriver;
      const acct = d.detectAccount(svc, exp, document);
      const turn = d.inspectTurnState(svc, jid, tgt, rnd, document);
      return { account: acct, turn };
    },
    [service, expectedIdentity, jobId, target, round]
  );

  if (!probe1 || !probe1.account || !probe1.account.ok) {
    return {
      target,
      group: groupNum,
      tab_id: tab.id,
      chat_url: tab.url,
      round,
      outcome: "error",
      identity: "",
      receipt: "",
      detail: (probe1 && probe1.account && probe1.account.error) || "Account check failed during background collect.",
    };
  }

  const identity = probe1.account.identity;
  const t1 = probe1.turn;
  if (!t1.foundUser) {
    return {
      target,
      group: groupNum,
      tab_id: tab.id,
      chat_url: tab.url,
      round,
      outcome: "not-sent",
      identity,
      receipt: "",
      detail: "Round " + round + " user turn not found in conversation.",
    };
  }

  if (t1.generating || !t1.hasAssistant || !t1.hasCopyButton) {
    await saveSlotStatus(groupNum, { jobId, target, service, tabId: tab.id, chatUrl: tab.url, round, status: "generating" });
    return {
      target,
      group: groupNum,
      tab_id: tab.id,
      chat_url: tab.url,
      round,
      outcome: "generating",
      identity,
      receipt: "",
      detail: t1.generating ? "Model is still generating in background tab." : "Assistant reply toolbar not ready yet.",
    };
  }

  // Stability check across 1.2s to guarantee no thinking-model pause is mistaken for completion.
  await sleep(1200);
  const probe2 = await runInTab(
    tab.id,
    (svc, jid, tgt, rnd) => {
      const d = globalThis.__webHandoffDriver;
      return d.inspectTurnState(svc, jid, tgt, rnd, document);
    },
    [service, jobId, target, round]
  );

  if (!probe2 || probe2.generating || !probe2.hasCopyButton || probe2.markdown !== t1.markdown) {
    await saveSlotStatus(groupNum, { jobId, target, service, tabId: tab.id, chatUrl: tab.url, round, status: "generating" });
    return {
      target,
      group: groupNum,
      tab_id: tab.id,
      chat_url: tab.url,
      round,
      outcome: "generating",
      identity,
      receipt: "",
      detail: "Assistant response text is still stabilizing.",
    };
  }

  const liveTab = await chrome.tabs.get(tab.id);
  await saveSlotStatus(groupNum, { jobId, target, service, tabId: tab.id, chatUrl: liveTab.url, round, status: "collected" });
  return {
    target,
    group: groupNum,
    tab_id: tab.id,
    chat_url: liveTab.url,
    round,
    outcome: "collected",
    identity,
    reply_markdown: probe2.markdown,
    reply_format: "dom-markdown",
    receipt: "Collected stable Markdown from background Chrome Group " + groupNum + " Round " + round + ".",
    detail: "Collected in background without touching clipboard or foreground focus.",
  };
}

async function handleFollowup(req) {
  const service = req.service;
  const target = req.target;
  const groupNum = normalizeGroup(req.group) || "1";
  const jobId = req.job_id;
  const round = Number(req.round || 2);
  const prompt = req.prompt;
  const expectedIdentity = req.expected_identity || null;

  const tab = await locateConversationTab(req);
  if (!tab) {
    return {
      target,
      group: groupNum,
      round,
      outcome: "not-sent",
      identity: "",
      receipt: "",
      detail: "Could not locate original background conversation tab for follow-up.",
    };
  }

  const pre = await runInTab(
    tab.id,
    (svc, exp, jid, tgt, rnd) => {
      const d = globalThis.__webHandoffDriver;
      const acct = d.detectAccount(svc, exp, document);
      if (!acct.ok) return { ok: false, error: acct.error };
      if (d.isGenerating(svc, document)) {
        return { ok: false, error: "The conversation is still generating; wait before sending follow-up." };
      }
      const existing = d.inspectTurnState(svc, jid, tgt, rnd, document);
      if (existing.foundUser) {
        return { ok: false, error: "Round " + rnd + " already appears in this conversation." };
      }
      const composer = d.findComposer(svc, document);
      if (!composer) return { ok: false, error: "Reply composer not found in existing conversation." };
      if (!d.isComposerBlank(svc, composer)) {
        return { ok: false, error: "The existing conversation composer contains an unsent draft; preserved." };
      }
      return { ok: true, identity: acct.identity };
    },
    [service, expectedIdentity, jobId, target, round]
  );

  if (!pre || !pre.ok) {
    return {
      target,
      group: groupNum,
      tab_id: tab.id,
      chat_url: tab.url,
      round,
      outcome: "not-sent",
      identity: "",
      receipt: "",
      detail: (pre && pre.error) || "Pre-check failed for follow-up.",
    };
  }

  const identity = pre.identity;
  const attachments = Array.isArray(req.attachments) ? req.attachments : [];
  if (attachments.length) {
    const up = await attachFilesInTab(tab.id, service, attachments);
    if (!up.ok) {
      return { target, group: groupNum, tab_id: tab.id, chat_url: tab.url, round, outcome: "not-sent", identity, receipt: "", detail: up.error };
    }
  }

  const ins = await runInTab(
    tab.id,
    (svc, text) => {
      const d = globalThis.__webHandoffDriver;
      const composer = d.findComposer(svc, document);
      if (!composer || !d.isComposerBlank(svc, composer)) return { ok: false };
      return d.insertPrompt(svc, composer, text);
    },
    [service, prompt]
  );

  if (!ins || !ins.ok) {
    return {
      target,
      group: groupNum,
      tab_id: tab.id,
      chat_url: tab.url,
      round,
      outcome: "not-sent",
      identity,
      receipt: "",
      detail: "Could not insert follow-up prompt into background composer.",
    };
  }

  let submitted = false;
  const sendDeadline = Date.now() + 4500;
  while (Date.now() < sendDeadline) {
    const res = await runInTab(
      tab.id,
      (svc, text) => {
        const d = globalThis.__webHandoffDriver;
        const composer = d.findComposer(svc, document);
        if (!composer || !d.draftMatches(d.readComposerText(composer), text)) return { state: "changed" };
        const btn = d.findSendButton(svc, document);
        if (!btn) return { state: "waiting" };
        btn.click();
        return { state: "clicked" };
      },
      [service, prompt]
    );
    if (res && res.state === "clicked") {
      submitted = true;
      break;
    }
    if (res && res.state === "changed") break;
    await sleep(250);
  }

  if (!submitted) {
    return {
      target,
      group: groupNum,
      tab_id: tab.id,
      chat_url: tab.url,
      round,
      outcome: "not-sent",
      identity,
      receipt: "",
      detail: "No enabled Send button appeared for follow-up.",
    };
  }

  const verifyDeadline = Date.now() + 18000;
  let enterUsed = false;
  const startWait = Date.now();
  let confirmed = false;

  while (Date.now() < verifyDeadline) {
    const probe = await runInTab(
      tab.id,
      (svc, jid, tgt, rnd, text, allowEnter) => {
        const d = globalThis.__webHandoffDriver;
        if (d.inspectTurnState(svc, jid, tgt, rnd, document).foundUser) return { confirmed: true };
        if (allowEnter) {
          const composer = d.findComposer(svc, document);
          const btn = d.findSendButton(svc, document);
          if (composer && btn && !d.isComposerBlank(svc, composer) && d.draftMatches(d.readComposerText(composer), text)) {
            composer.dispatchEvent(
              new KeyboardEvent("keydown", { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true })
            );
            return { confirmed: false, pressedEnter: true };
          }
        }
        return { confirmed: false };
      },
      [service, jobId, target, round, prompt, !enterUsed && Date.now() - startWait > 1600]
    );
    if (probe && probe.pressedEnter) enterUsed = true;
    if (probe && probe.confirmed) {
      confirmed = true;
      break;
    }
    await sleep(400);
  }

  const liveTab = await chrome.tabs.get(tab.id);
  if (!confirmed) {
    await saveSlotStatus(groupNum, { jobId, target, service, tabId: tab.id, chatUrl: liveTab.url, round, status: "uncertain" });
    return {
      target,
      group: groupNum,
      tab_id: tab.id,
      chat_url: liveTab.url,
      round,
      outcome: "uncertain",
      identity,
      receipt: "",
      detail: "Follow-up Send was triggered, but Round " + round + " turn could not be confirmed.",
    };
  }

  await saveSlotStatus(groupNum, { jobId, target, service, tabId: tab.id, chatUrl: liveTab.url, round, status: "sent" });
  return {
    target,
    group: groupNum,
    tab_id: tab.id,
    chat_url: liveTab.url,
    round,
    outcome: "sent",
    identity,
    receipt: "Verified follow-up Round " + round + " in background Chrome Group " + groupNum + ".",
    detail: "Sent follow-up in background without stealing focus.",
  };
}

async function handleReconcile(req) {
  const service = req.service;
  const target = req.target;
  const groupNum = normalizeGroup(req.group) || "1";
  const jobId = req.job_id;
  const round = Number(req.round || 1);

  const tab = await locateConversationTab(req);
  if (!tab) {
    return {
      target,
      group: groupNum,
      round,
      outcome: "not-found",
      detail: "No background tab contains matching Job ID and Target.",
    };
  }
  const turn = await runInTab(
    tab.id,
    (svc, jid, tgt, rnd) => {
      const d = globalThis.__webHandoffDriver;
      return d ? d.inspectTurnState(svc, jid, tgt, rnd, document) : null;
    },
    [service, jobId, target, round]
  );
  if (turn && turn.foundUser) {
    return {
      target,
      group: groupNum,
      tab_id: tab.id,
      chat_url: tab.url,
      round,
      outcome: "sent",
      receipt: "Reconciled visible turn in background Chrome Group " + groupNum + " Round " + round + ".",
      detail: "Found matching turn in background tab.",
    };
  }
  return {
    target,
    group: groupNum,
    tab_id: tab.id,
    chat_url: tab.url,
    round,
    outcome: "not-found",
    detail: "Round " + round + " turn was not present in the located conversation tab.",
  };
}

async function handleGroupsCommand(req) {
  const op = req.op || "list";
  const win = await getTargetWindow();

  if (op === "list") {
    return listGroupsSnapshot();
  }

  if (op === "init") {
    const nums = (req.groups || GROUP_NUMBERS).map(normalizeGroup).filter(Boolean);
    const service = req.service || "gemini";
    const url = SERVICE_URLS[service] || "chrome://newtab";
    const collapse = req.collapse !== false;
    for (const num of nums) {
      const existing = await findGroupByNumber(num, win.id);
      if (!existing) {
        await createBackgroundTabInGroup(url, num, win.id, collapse);
      } else {
        await chrome.tabGroups.update(existing.id, { title: num, color: GROUP_COLORS[num] });
      }
    }
    return listGroupsSnapshot();
  }

  if (op === "focus") {
    const num = normalizeGroup(req.group);
    if (!num) throw new Error("Group must be 1 through 8.");
    const grp = await findGroupByNumber(num);
    if (!grp) throw new Error("Tab Group " + num + " does not exist yet.");
    await chrome.tabGroups.update(grp.id, { collapsed: false });
    const tabs = await chrome.tabs.query({ groupId: grp.id });
    if (tabs.length) {
      await chrome.tabs.update(tabs[tabs.length - 1].id, { active: true });
      await chrome.windows.update(grp.windowId, { focused: true });
    }
    return listGroupsSnapshot();
  }

  if (op === "collapse") {
    const nums = req.all ? GROUP_NUMBERS : (req.groups || []).map(normalizeGroup).filter(Boolean);
    for (const num of nums) {
      const grp = await findGroupByNumber(num);
      if (grp) {
        const tabs = await chrome.tabs.query({ groupId: grp.id });
        if (!tabs.some((t) => t.active)) {
          await chrome.tabGroups.update(grp.id, { collapsed: true });
        }
      }
    }
    return listGroupsSnapshot();
  }

  if (op === "close") {
    const num = normalizeGroup(req.group);
    if (!num) throw new Error("Group must be 1 through 8.");
    const grp = await findGroupByNumber(num);
    if (grp) {
      const tabs = await chrome.tabs.query({ groupId: grp.id });
      const ids = tabs.map((t) => t.id).filter(Boolean);
      if (ids.length) await chrome.tabs.remove(ids);
    }
    return listGroupsSnapshot();
  }

  throw new Error("Unsupported groups op: " + op);
}

async function dispatchRequest(msg) {
  const action = msg && msg.action;
  switch (action) {
    case "ping":
    case "status":
      return listGroupsSnapshot();
    case "groups":
      return handleGroupsCommand(msg);
    case "send":
      return handleSend(msg);
    case "collect":
      return handleCollect(msg);
    case "followup":
      return handleFollowup(msg);
    case "reconcile":
      return handleReconcile(msg);
    default:
      return { outcome: "error", detail: "Unsupported Chrome bridge action: " + String(action) };
  }
}

function connectNativeHost() {
  if (nativePort) return;
  try {
    const port = chrome.runtime.connectNative(NATIVE_HOST_NAME);
    nativePort = port;
    connectedAt = new Date().toISOString();
    lastError = null;

    port.onMessage.addListener(async (rawMessage) => {
      if (!rawMessage || typeof rawMessage !== "object") return;
      let message = rawMessage;
      if (rawMessage.__chunked) {
        const tid = rawMessage.transfer_id;
        const total = Number(rawMessage.total || 0);
        const idx = Number(rawMessage.index || 0);
        if (!tid || total <= 0 || idx < 0 || idx >= total) return;
        let buf = chunkBuffers.get(tid);
        if (!buf) {
          buf = { parts: new Array(total), received: 0 };
          chunkBuffers.set(tid, buf);
        }
        if (buf.parts[idx] === undefined) {
          buf.parts[idx] = String(rawMessage.data || "");
          buf.received += 1;
        }
        if (buf.received < total) return;
        chunkBuffers.delete(tid);
        try {
          message = JSON.parse(buf.parts.join(""));
        } catch (_) {
          return;
        }
      }
      const reqId = message.request_id;
      let payload;
      try {
        payload = await dispatchRequest(message);
      } catch (err) {
        payload = {
          target: message.target || "",
          group: message.group || "",
          outcome: "error",
          detail: err && err.message ? err.message : String(err),
        };
      }
      try {
        port.postMessage({ request_id: reqId, ok: true, payload });
      } catch (_) {}
    });

    port.onDisconnect.addListener(() => {
      const err = chrome.runtime.lastError;
      lastError = err ? err.message : "Disconnected";
      nativePort = null;
      connectedAt = null;
      scheduleReconnect();
    });

    // Send hello banner so native host immediately knows our extension ID & version.
    port.postMessage({
      event: "hello",
      extension_id: chrome.runtime.id,
      version: chrome.runtime.getManifest().version,
    });
  } catch (err) {
    lastError = err && err.message ? err.message : String(err);
    nativePort = null;
    scheduleReconnect();
  }
}

function scheduleReconnect() {
  if (reconnectTimer) return;
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    connectNativeHost();
  }, 3000);
}

chrome.runtime.onInstalled.addListener(() => {
  chrome.alarms.create("web-handoff-keepalive", { periodInMinutes: 0.5 });
  connectNativeHost();
});

chrome.runtime.onStartup.addListener(() => {
  chrome.alarms.create("web-handoff-keepalive", { periodInMinutes: 0.5 });
  connectNativeHost();
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "web-handoff-keepalive") {
    if (!nativePort) connectNativeHost();
  }
});

// Handle messages from the popup UI.
chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  (async () => {
    if (!nativePort) connectNativeHost();
    if (msg && msg.action === "popup_status") {
      const snap = await listGroupsSnapshot();
      sendResponse({ ...snap, last_error: lastError });
      return;
    }
    if (msg && msg.action === "groups") {
      const snap = await handleGroupsCommand(msg);
      sendResponse({ ...snap, last_error: lastError });
      return;
    }
    if (msg && msg.action === "reconnect") {
      if (nativePort) {
        try {
          nativePort.disconnect();
        } catch (_) {}
        nativePort = null;
      }
      connectNativeHost();
      await sleep(300);
      const snap = await listGroupsSnapshot();
      sendResponse({ ...snap, last_error: lastError });
      return;
    }
    sendResponse({ ok: false });
  })().catch((err) => sendResponse({ ok: false, error: err.message }));
  return true;
});

// Connect immediately when Service Worker boots.
chrome.alarms.create("web-handoff-keepalive", { periodInMinutes: 0.5 });
connectNativeHost();
