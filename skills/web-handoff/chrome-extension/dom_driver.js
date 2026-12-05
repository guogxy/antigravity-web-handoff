/* Background-safe DOM driver for Gemini, ChatGPT, and Grok web sessions.
 * Injected via chrome.scripting.executeScript into background tabs without
 * stealing focus or touching the OS clipboard. Also importable in Node tests.
 */
(function (root) {
  "use strict";

  function norm(text) {
    return String(text || "").replace(/\s+/g, " ").trim();
  }

  function normalizeNewlines(text) {
    return String(text || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  }

  function draftMatches(actual, expected) {
    const a = normalizeNewlines(actual).replace(/\u00a0/g, " ").trim();
    const e = normalizeNewlines(expected).replace(/\u00a0/g, " ").trim();
    if (!e) return false;
    return a === e || norm(a) === norm(e);
  }

  function turnMatches(text, jobId, target, round) {
    const n = norm(text);
    if (!n.includes("Job ID: " + jobId) || !n.includes("Target: " + target)) {
      return false;
    }
    const r = Number(round || 1);
    if (r <= 1) {
      return !n.includes("Target: " + target + " Round: ");
    }
    const marker = "Target: " + target + " Round: " + String(r);
    return n === marker || n.includes(marker + " ") || n.endsWith(marker);
  }

  function isVisible(el) {
    if (!el || el.nodeType !== 1) return false;
    if (el.hidden) return false;
    const style = typeof getComputedStyle === "function" ? getComputedStyle(el) : null;
    if (style && (style.display === "none" || style.visibility === "hidden")) return false;
    return true;
  }

  function elementLabels(el) {
    if (!el) return [];
    const vals = [
      el.getAttribute && el.getAttribute("aria-label"),
      el.getAttribute && el.getAttribute("title"),
      el.getAttribute && el.getAttribute("data-tooltip"),
      el.innerText || el.textContent,
    ];
    return vals.map(norm).filter(Boolean);
  }

  function hasExactLabel(el, allowed) {
    const lowerSet = new Set(allowed.map((s) => s.toLowerCase()));
    return elementLabels(el).some((lbl) => lowerSet.has(lbl.toLowerCase()));
  }

  function hasPrefixLabel(el, prefixes) {
    return elementLabels(el).some((lbl) => {
      const low = lbl.toLowerCase();
      return prefixes.some((p) => low.startsWith(p.toLowerCase()));
    });
  }

  function detectService(urlString) {
    try {
      const u = new URL(urlString || (typeof location !== "undefined" ? location.href : ""));
      if (u.protocol !== "https:") return null;
      if (u.hostname === "gemini.google.com") return "gemini";
      if (u.hostname === "chatgpt.com") return "chatgpt";
      if (u.hostname === "grok.com") return "grok";
    } catch (_) {}
    return null;
  }

  function isConversationUrl(service, urlString) {
    try {
      const u = new URL(urlString);
      if (u.protocol !== "https:") return false;
      if (service === "gemini" && u.hostname === "gemini.google.com") {
        return /^\/(u\/\d+\/)?app\/[A-Za-z0-9_-]+\/?$/.test(u.pathname);
      }
      if (service === "chatgpt" && u.hostname === "chatgpt.com") {
        return /^\/c\/[A-Za-z0-9_-]+\/?$/.test(u.pathname);
      }
      if (service === "grok" && u.hostname === "grok.com") {
        return /^\/c\/[A-Za-z0-9_-]+\/?$/.test(u.pathname) || /^\/chat\/[A-Za-z0-9_-]+\/?$/.test(u.pathname);
      }
    } catch (_) {}
    return false;
  }

  function readComposerText(el) {
    if (!el) return "";
    if (el.tagName === "TEXTAREA" || el.tagName === "INPUT") {
      return el.value || "";
    }
    return el.innerText || el.textContent || "";
  }

  function isComposerBlank(service, el) {
    if (!el) return false;
    if (service === "gemini" && el.classList && el.classList.contains("ql-blank")) {
      return true;
    }
    const raw = normalizeNewlines(readComposerText(el)).trim();
    if (!raw) return true;
    const placeholders = [
      "enter a prompt for gemini",
      "ask gemini",
      "问问 gemini",
      "向 gemini 提问",
      "为 gemini 输入提示",
      "ask anything",
      "message chatgpt",
      "询问 chatgpt",
      "询问任何问题",
      "what do you want to know?",
    ];
    if (placeholders.includes(raw.toLowerCase())) {
      const placeholderAttr = norm(el.getAttribute("data-placeholder") || el.getAttribute("aria-label") || "").toLowerCase();
      if (!placeholderAttr || placeholderAttr.includes(raw.toLowerCase()) || raw.toLowerCase().includes(placeholderAttr)) {
        return true;
      }
    }
    return false;
  }

  function findComposer(service, doc) {
    const d = doc || document;
    if (service === "chatgpt") {
      const byId = d.querySelector("#prompt-textarea");
      if (byId && isVisible(byId)) return byId;
      const pm = Array.from(d.querySelectorAll('div.ProseMirror[contenteditable="true"], textarea')).find(isVisible);
      if (pm) return pm;
    } else if (service === "gemini") {
      const selectors = [
        'rich-textarea div.ql-editor[contenteditable="true"]',
        'div.ql-editor.textarea[contenteditable="true"]',
        'div.ql-editor[contenteditable="true"]:not(.ql-clipboard)',
        '[role="textbox"][contenteditable="true"]',
      ];
      for (const sel of selectors) {
        const match = Array.from(d.querySelectorAll(sel)).find(
          (el) => isVisible(el) && !(el.classList && el.classList.contains("ql-clipboard"))
        );
        if (match) return match;
      }
    } else if (service === "grok") {
      const match = Array.from(
        d.querySelectorAll('textarea, div.ProseMirror[contenteditable="true"], [role="textbox"][contenteditable="true"]')
      ).find(isVisible);
      if (match) return match;
    }
    return null;
  }

  function detectAccount(service, expected, doc) {
    const d = doc || document;
    if (service === "gemini") {
      const controls = Array.from(d.querySelectorAll("a[aria-label], button[aria-label]"));
      for (const el of controls) {
        const lbl = norm(el.getAttribute("aria-label") || "");
        const low = lbl.toLowerCase();
        if (
          ["google account", "google 账号", "google 帐号", "google 帳戶", "google アカウント"].some((p) =>
            low.startsWith(p)
          )
        ) {
          const m = lbl.match(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/);
          if (m) {
            const email = m[0];
            if (expected && expected.toLowerCase() !== email.toLowerCase()) {
              return { ok: false, error: "The active Gemini identity (" + email + ") differs from its saved binding." };
            }
            return { ok: true, identity: expected || email };
          }
        }
      }
      const loginBtn = Array.from(d.querySelectorAll("a, button")).find(
        (el) => isVisible(el) && hasExactLabel(el, ["sign in", "log in", "登录", "登入"])
      );
      if (loginBtn) {
        return { ok: false, error: "Gemini is showing a sign-in screen in this Chrome profile." };
      }
      return { ok: false, error: "Gemini did not expose a signed-in account on this page." };
    }

    if (service === "chatgpt") {
      const loginBtn = Array.from(d.querySelectorAll("a, button")).find(
        (el) =>
          isVisible(el) &&
          hasExactLabel(el, ["log in", "login", "sign in", "sign up for free", "登录", "登入", "免费注册", "免費註冊"])
      );
      if (loginBtn) {
        return { ok: false, error: "ChatGPT is showing a sign-in screen in this Chrome profile." };
      }
      const profile =
        d.querySelector('[data-testid="profile-button"]') ||
        Array.from(d.querySelectorAll("button")).find((btn) =>
          hasExactLabel(btn, [
            "open profile menu",
            "open account menu",
            "profile menu",
            "打开个人资料菜单",
            "打开个人资料菜单栏",
            "打开账户菜单",
            "打开帐户菜单",
            "打开个人菜单",
            "开启用户菜单",
            "打開個人資料選單",
          ])
        );
      if (!profile) {
        return { ok: false, error: "ChatGPT did not expose its signed-in profile menu." };
      }
      if (expected) {
        const matched = elementLabels(profile).some((l) => l.toLowerCase().includes(expected.toLowerCase()));
        if (!matched) {
          return {
            ok: false,
            error: "This ChatGPT profile does not expose the saved identity (" + expected + ").",
          };
        }
        return { ok: true, identity: expected };
      }
      const label = norm(profile.innerText || profile.getAttribute("aria-label") || "");
      return { ok: true, identity: label || "Current signed-in ChatGPT account" };
    }

    // Grok
    const signInGate = Array.from(d.querySelectorAll("a, button")).find(
      (el) => isVisible(el) && hasExactLabel(el, ["sign in", "log in", "登录", "create account"])
    );
    if (signInGate && !findComposer("grok", d)) {
      return { ok: false, error: "Grok is showing a sign-in screen." };
    }
    return { ok: true, identity: expected || "Current signed-in Grok account" };
  }

  function insertPrompt(service, el, prompt) {
    if (!el) return { ok: false, error: "Composer element missing." };
    const text = normalizeNewlines(prompt);

    if (el.tagName === "TEXTAREA" || el.tagName === "INPUT") {
      const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, "value");
      if (setter && setter.set) {
        setter.set.call(el, text);
      } else {
        el.value = text;
      }
      el.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: text }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      return { ok: draftMatches(readComposerText(el), text) };
    }

    // ContentEditable (ProseMirror for ChatGPT, Quill for Gemini).
    // Method 1: Synthetic DataTransfer paste event (never touches OS clipboard!).
    try {
      el.focus({ preventScroll: true });
      const sel = window.getSelection();
      if (sel) {
        const range = document.createRange();
        range.selectNodeContents(el);
        sel.removeAllRanges();
        sel.addRange(range);
      }
      if (typeof DataTransfer !== "undefined" && typeof ClipboardEvent !== "undefined") {
        const dt = new DataTransfer();
        dt.setData("text/plain", text);
        const pasteEvt = new ClipboardEvent("paste", {
          clipboardData: dt,
          bubbles: true,
          cancelable: true,
        });
        el.dispatchEvent(pasteEvt);
      }
    } catch (_) {}

    if (draftMatches(readComposerText(el), text)) {
      return { ok: true };
    }

    // Method 2: execCommand('insertText') in contentEditable
    try {
      if (isComposerBlank(service, el)) {
        el.focus({ preventScroll: true });
        document.execCommand("selectAll", false, null);
        document.execCommand("insertText", false, text);
      }
    } catch (_) {}

    if (draftMatches(readComposerText(el), text)) {
      return { ok: true };
    }

    // Method 3: Paragraph DOM construction + InputEvent
    if (isComposerBlank(service, el)) {
      el.innerHTML = "";
      const lines = text.split("\n");
      for (const line of lines) {
        const p = document.createElement("p");
        if (line.length === 0) {
          p.appendChild(document.createElement("br"));
        } else {
          p.textContent = line;
        }
        el.appendChild(p);
      }
      if (el.classList) el.classList.remove("ql-blank");
      el.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: text }));
    }

    return { ok: draftMatches(readComposerText(el), text) };
  }

  function isButtonEnabled(btn) {
    if (!btn || !isVisible(btn)) return false;
    if (btn.disabled) return false;
    if (btn.getAttribute("aria-disabled") === "true") return false;
    return true;
  }

  function findSendButton(service, doc) {
    const d = doc || document;
    if (service === "chatgpt") {
      const direct = d.querySelector('button[data-testid="send-button"]');
      if (isButtonEnabled(direct)) return direct;
    } else if (service === "gemini") {
      const direct =
        d.querySelector("button.send-button") ||
        d.querySelector('button[aria-label="Send message"]') ||
        d.querySelector('button[aria-label="发送消息"]') ||
        d.querySelector('button[aria-label="发送"]');
      if (isButtonEnabled(direct)) return direct;
    }
    const allowed = [
      "send",
      "send message",
      "send prompt",
      "send (enter)",
      "submit prompt",
      "发送",
      "发送提示",
      "发送消息",
      "傳送",
      "傳送訊息",
      "发送提示词",
      "プロンプトを送信する",
      "メッセージを送信",
    ];
    return (
      Array.from(d.querySelectorAll("button")).find((btn) => isButtonEnabled(btn) && hasExactLabel(btn, allowed)) ||
      null
    );
  }

  function isGenerating(service, doc) {
    const d = doc || document;
    if (service === "chatgpt") {
      const stop = d.querySelector('button[data-testid="stop-button"]');
      if (stop && isVisible(stop)) return true;
    } else if (service === "gemini") {
      const stopIcon = d.querySelector(
        'mat-icon[fonticon="stop"], [data-mat-icon-name="stop"], button.stop, .stop-icon'
      );
      if (stopIcon && isVisible(stopIcon)) return true;
    }
    const stopLabels = [
      "stop",
      "stop response",
      "stop streaming",
      "stop generating",
      "停止",
      "停止回答",
      "停止生成",
      "停止流式传输",
      "停止回应",
      "停止回應",
      "回答を停止",
      "生成を停止",
    ];
    return Array.from(d.querySelectorAll("button")).some((btn) => isVisible(btn) && hasExactLabel(btn, stopLabels));
  }

  function isTurnCopyButton(btn) {
    if (!btn || !isVisible(btn)) return false;
    const testId = (btn.getAttribute("data-testid") || btn.getAttribute("data-test-id") || "").toLowerCase();
    if (testId === "copy-turn-action-button" || testId === "copy-button") return true;
    const allowed = [
      "copy",
      "copy response",
      "copy message",
      "copy turn",
      "复制",
      "复制回复",
      "复制消息",
      "复制回答",
      "複製",
      "複製回覆",
      "コピー",
      "回答をコピー",
    ];
    return hasExactLabel(btn, allowed);
  }

  function detectCodeLanguage(preOrBlock) {
    if (!preOrBlock) return "";
    const code = preOrBlock.querySelector ? preOrBlock.querySelector("code") : null;
    if (code && code.className) {
      const m = String(code.className).match(/(?:^|\s)language-([a-zA-Z0-9_+#.-]+)/);
      if (m) return m[1].toLowerCase();
    }
    if (preOrBlock.querySelector) {
      const header = preOrBlock.querySelector(
        ".code-block-decoration span, .code-block-decoration, [data-testid='code-block-lang'], .flex.items-center span"
      );
      if (header) {
        const candidate = norm(header.textContent || "").split(" ")[0].toLowerCase();
        if (/^[a-z0-9_+#.-]{1,20}$/.test(candidate) && !["copy", "复制", "download"].includes(candidate)) {
          return candidate;
        }
      }
    }
    return "";
  }

  function shouldSkipNode(el) {
    if (!el || el.nodeType !== 1) return false;
    const tag = (el.tagName || "").toLowerCase();
    if (["button", "svg", "style", "script", "noscript", "textarea", "input", "nav"].includes(tag)) {
      return true;
    }
    if (tag === "model-thoughts" || tag === "message-actions" || tag === "tts-control" || tag === "source-footnote") {
      return true;
    }
    const cls = typeof el.className === "string" ? el.className.toLowerCase() : "";
    if (
      cls.includes("thoughts-container") ||
      cls.includes("thought-process") ||
      cls.includes("code-block-decoration") ||
      cls.includes("sr-only") ||
      cls.includes("visually-hidden")
    ) {
      return true;
    }
    if (el.getAttribute && el.getAttribute("aria-hidden") === "true" && tag !== "code") {
      return true;
    }
    return false;
  }

  function renderInline(node) {
    if (!node) return "";
    if (node.nodeType === 3) {
      return String(node.nodeValue || "");
    }
    if (node.nodeType !== 1 || shouldSkipNode(node)) return "";
    const tag = (node.tagName || "").toLowerCase();
    if (tag === "br") return "\n";
    if (tag === "code") {
      const txt = String(node.textContent || "");
      const fence = txt.includes("`") ? "``" : "`";
      return fence + txt + fence;
    }
    const inner = Array.from(node.childNodes || []).map(renderInline).join("");
    if (tag === "strong" || tag === "b") return inner.trim() ? "**" + inner.trim() + "**" : "";
    if (tag === "em" || tag === "i") return inner.trim() ? "*" + inner.trim() + "*" : "";
    if (tag === "a") {
      const href = node.getAttribute && node.getAttribute("href");
      const label = inner.trim() || href || "";
      return href && /^https?:\/\//.test(href) ? "[" + label + "](" + href + ")" : label;
    }
    return inner;
  }

  function renderTable(tableEl) {
    const rows = Array.from(tableEl.querySelectorAll("tr")).map((tr) =>
      Array.from(tr.querySelectorAll("th, td")).map((cell) => norm(renderInline(cell)).replace(/\|/g, "\\|"))
    );
    const valid = rows.filter((r) => r.length > 0);
    if (!valid.length) return "";
    const cols = Math.max(...valid.map((r) => r.length));
    const pad = (row) => {
      const copy = row.slice();
      while (copy.length < cols) copy.push("");
      return "| " + copy.join(" | ") + " |";
    };
    const sep = "| " + Array(cols).fill("---").join(" | ") + " |";
    return [pad(valid[0]), sep, ...valid.slice(1).map(pad)].join("\n");
  }

  function domToMarkdown(rootEl) {
    if (!rootEl) return "";
    const blocks = [];

    function walk(node, listDepth) {
      if (!node) return;
      if (node.nodeType === 3) {
        const t = norm(node.nodeValue || "");
        if (t) blocks.push(t);
        return;
      }
      if (node.nodeType !== 1 || shouldSkipNode(node)) return;
      const tag = (node.tagName || "").toLowerCase();

      if (tag === "code-block" || tag === "pre") {
        const codeEl = tag === "code-block" ? node.querySelector("pre code, code, pre") : node.querySelector("code") || node;
        const codeText = normalizeNewlines((codeEl && codeEl.textContent) || "").replace(/\n$/, "");
        if (codeText.trim()) {
          const lang = detectCodeLanguage(node);
          const fence = codeText.includes("```") ? "````" : "```";
          blocks.push(fence + lang + "\n" + codeText + "\n" + fence);
        }
        return;
      }

      if (/^h[1-6]$/.test(tag)) {
        const level = Number(tag.slice(1));
        const text = norm(renderInline(node));
        const low = text.toLowerCase();
        if (
          text &&
          ![
            "gemini said",
            "gemini 说",
            "chatgpt said:",
            "chatgpt said",
            "chatgpt 说：",
            "chatgpt 说",
            "最新一条回复",
            "latest response",
          ].includes(low)
        ) {
          blocks.push("#".repeat(level) + " " + text);
        }
        return;
      }

      if (tag === "p") {
        const text = normalizeNewlines(renderInline(node)).trim();
        if (text) blocks.push(text);
        return;
      }

      if (tag === "blockquote") {
        const inner = domToMarkdown(node);
        if (inner) {
          blocks.push(
            inner
              .split("\n")
              .map((l) => "> " + l)
              .join("\n")
          );
        }
        return;
      }

      if (tag === "table") {
        const tbl = renderTable(node);
        if (tbl) blocks.push(tbl);
        return;
      }

      if (tag === "ul" || tag === "ol") {
        const items = Array.from(node.children || []).filter((c) => (c.tagName || "").toLowerCase() === "li");
        const lines = [];
        items.forEach((li, idx) => {
          const prefix = "  ".repeat(listDepth) + (tag === "ol" ? String(idx + 1) + ". " : "- ");
          const parts = [];
          const sublists = [];
          for (const ch of Array.from(li.childNodes || [])) {
            const ctag = ch.nodeType === 1 ? (ch.tagName || "").toLowerCase() : "";
            if (ctag === "ul" || ctag === "ol") {
              sublists.push(ch);
            } else if (ctag === "pre" || ctag === "code-block") {
              const subMd = domToMarkdown(ch);
              if (subMd) parts.push("\n" + subMd);
            } else {
              parts.push(renderInline(ch));
            }
          }
          const body = normalizeNewlines(parts.join("")).trim();
          if (body) lines.push(prefix + body);
          for (const sub of sublists) {
            const nested = [];
            const prevLen = blocks.length;
            walk(sub, listDepth + 1);
            while (blocks.length > prevLen) nested.push(blocks.pop());
            nested.reverse().forEach((n) => lines.push(n));
          }
        });
        if (lines.length) blocks.push(lines.join("\n"));
        return;
      }

      for (const ch of Array.from(node.childNodes || [])) {
        walk(ch, listDepth);
      }
    }

    walk(rootEl, 0);
    return blocks
      .join("\n\n")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
  }

  function findTurns(service, doc) {
    const d = doc || document;
    const turns = [];

    if (service === "chatgpt") {
      const nodes = Array.from(d.querySelectorAll("[data-message-author-role]"));
      for (const node of nodes) {
        const role = node.getAttribute("data-message-author-role");
        if (role !== "user" && role !== "assistant") continue;
        const article = node.closest("article, [data-testid^='conversation-turn-']") || node.parentElement || node;
        const copyBtn =
          role === "assistant"
            ? Array.from(article.querySelectorAll("button")).find(isTurnCopyButton) || null
            : null;
        turns.push({
          role,
          text: node.innerText || node.textContent || "",
          contentRoot: node.querySelector(".markdown, .prose") || node,
          hasCopyButton: Boolean(copyBtn),
        });
      }
      return turns;
    }

    if (service === "gemini") {
      const containers = Array.from(d.querySelectorAll("div.conversation-container, user-query, model-response"));
      const seen = new Set();
      for (const el of containers) {
        const tag = (el.tagName || "").toLowerCase();
        if (tag === "div" && el.classList.contains("conversation-container")) {
          const uq = el.querySelector("user-query");
          const mr = el.querySelector("model-response");
          if (uq && !seen.has(uq)) {
            seen.add(uq);
            turns.push({ role: "user", text: uq.innerText || uq.textContent || "", contentRoot: uq, hasCopyButton: false });
          }
          if (mr && !seen.has(mr)) {
            seen.add(mr);
            const mdRoot = mr.querySelector("message-content .markdown, message-content, .model-response-text") || mr;
            const copyBtn = Array.from(mr.querySelectorAll("button")).find(isTurnCopyButton) || null;
            turns.push({
              role: "assistant",
              text: mdRoot.innerText || mdRoot.textContent || "",
              contentRoot: mdRoot,
              hasCopyButton: Boolean(copyBtn),
            });
          }
        } else if (tag === "user-query" && !seen.has(el)) {
          seen.add(el);
          turns.push({ role: "user", text: el.innerText || el.textContent || "", contentRoot: el, hasCopyButton: false });
        } else if (tag === "model-response" && !seen.has(el)) {
          seen.add(el);
          const mdRoot = el.querySelector("message-content .markdown, message-content, .model-response-text") || el;
          const copyBtn = Array.from(el.querySelectorAll("button")).find(isTurnCopyButton) || null;
          turns.push({
            role: "assistant",
            text: mdRoot.innerText || mdRoot.textContent || "",
            contentRoot: mdRoot,
            hasCopyButton: Boolean(copyBtn),
          });
        }
      }
      return turns;
    }

    // Grok / generic fallback by message bubbles
    const generic = Array.from(d.querySelectorAll(".message-bubble, [data-testid='message-bubble']"));
    generic.forEach((el, idx) => {
      const txt = el.innerText || el.textContent || "";
      const isUser = txt.includes("Job ID: ") && txt.includes("Target: ");
      const parent = el.parentElement || el;
      const copyBtn = !isUser ? Array.from(parent.querySelectorAll("button")).find(isTurnCopyButton) || null : null;
      turns.push({
        role: isUser ? "user" : "assistant",
        text: txt,
        contentRoot: el,
        hasCopyButton: Boolean(copyBtn) || idx > 0,
      });
    });
    return turns;
  }

  function inspectTurnState(service, jobId, target, round, doc) {
    const turns = findTurns(service, doc);
    let matchedIndex = -1;
    for (let i = turns.length - 1; i >= 0; i--) {
      if (turns[i].role === "user" && turnMatches(turns[i].text, jobId, target, round)) {
        matchedIndex = i;
        break;
      }
    }
    if (matchedIndex === -1) {
      return { foundUser: false, hasAssistant: false, hasCopyButton: false, markdown: "", generating: isGenerating(service, doc) };
    }
    const next = turns[matchedIndex + 1];
    if (!next || next.role !== "assistant") {
      return { foundUser: true, hasAssistant: false, hasCopyButton: false, markdown: "", generating: isGenerating(service, doc) };
    }
    const md = domToMarkdown(next.contentRoot) || normalizeNewlines(next.text).trim();
    return {
      foundUser: true,
      hasAssistant: Boolean(md),
      hasCopyButton: Boolean(next.hasCopyButton),
      markdown: md,
      generating: isGenerating(service, doc),
    };
  }

  function base64ToUint8Array(b64) {
    const bin = typeof atob === "function" ? atob(b64) : Buffer.from(b64, "base64").toString("binary");
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }

  function buildFiles(attachments) {
    const files = [];
    for (const item of attachments || []) {
      if (!item || !item.name || !item.base64) continue;
      const bytes = base64ToUint8Array(item.base64);
      const mime = item.mime || "application/octet-stream";
      files.push(new File([bytes], item.name, { type: mime, lastModified: Date.now() }));
    }
    return files;
  }

  function findFileInput(doc, composer) {
    const d = doc || document;
    const scope =
      (composer &&
        (composer.closest("form, .input-area-container, .bottom-container, [data-testid='composer-background']") ||
          composer.parentElement)) ||
      null;
    const pick = (list) =>
      list.find((el) => el.multiple || !el.accept || el.accept.includes("*") || el.accept.includes(".pdf")) || list[0] || null;
    if (scope) {
      const scoped = Array.from(scope.querySelectorAll('input[type="file"]')).filter((el) => !el.disabled);
      if (scoped.length) return pick(scoped);
    }
    const inputs = Array.from(d.querySelectorAll('input[type="file"]')).filter((el) => !el.disabled);
    return inputs.length ? pick(inputs) : null;
  }

  function attachFiles(service, attachments, doc, opts) {
    const d = doc || document;
    const options = opts || {};
    const files = buildFiles(attachments);
    if (!files.length) return { ok: true, count: 0, method: "none" };
    if (typeof DataTransfer === "undefined") {
      return { ok: false, error: "Browser DataTransfer API is unavailable." };
    }

    const dt = new DataTransfer();
    for (const f of files) dt.items.add(f);
    const composer = findComposer(service, d);

    // Strategy 1: Native <input type="file"> (zero OS file dialog, zero focus change).
    if (!options.skipFileInput) {
      const input = findFileInput(d, composer);
      if (input) {
        try {
          input.files = dt.files;
          input.dispatchEvent(new Event("input", { bubbles: true }));
          input.dispatchEvent(new Event("change", { bubbles: true }));
          return { ok: true, count: files.length, method: "file-input" };
        } catch (_) {}
      }
    }

    // Strategy 2: Synthetic DragEvent('drop') on composer / form dropzone (works on Gemini, ChatGPT, Grok).
    const dropTarget =
      (composer && (composer.closest("form, .input-area-container, [data-testid='composer-background']") || composer)) ||
      d.body;
    if (!options.skipDrop && dropTarget && typeof DragEvent !== "undefined") {
      try {
        for (const type of ["dragenter", "dragover", "drop"]) {
          dropTarget.dispatchEvent(new DragEvent(type, { dataTransfer: dt, bubbles: true, cancelable: true }));
        }
        return { ok: true, count: files.length, method: "synthetic-drop" };
      } catch (_) {}
    }

    // Strategy 3: Synthetic ClipboardEvent('paste') on composer (great for PNG/JPG screenshots).
    if (composer && typeof ClipboardEvent !== "undefined") {
      try {
        composer.focus({ preventScroll: true });
        composer.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true }));
        return { ok: true, count: files.length, method: "synthetic-paste" };
      } catch (_) {}
    }

    return { ok: false, error: "No file input or drop target accepted native attachments." };
  }

  function checkAttachmentsReady(service, expectedNames, doc) {
    const d = doc || document;
    const composer = findComposer(service, d);
    const scope =
      (composer &&
        (composer.closest("form, .input-area-container, .bottom-container, [data-testid='composer-background']") ||
          composer.parentElement)) ||
      d.body;
    if (!scope) return { ready: false, uploading: false, matched: 0 };

    const uploading = Array.from(
      scope.querySelectorAll('[role="progressbar"], .uploading, [data-testid*="uploading"], mat-progress-spinner, circle.animate-spin')
    ).some(isVisible);

    const scopeText = (scope.innerText || scope.textContent || "").toLowerCase();
    let matched = 0;
    for (const name of expectedNames || []) {
      const base = String(name || "").toLowerCase();
      if (base && scopeText.includes(base)) matched++;
    }
    const hasRemoveBtn = Array.from(scope.querySelectorAll("button")).some((btn) => {
      if (!isVisible(btn)) return false;
      return elementLabels(btn).some((l) => {
        const low = l.toLowerCase();
        return low.includes("remove") || low.includes("delete") || low.includes("移除") || low.includes("删除");
      });
    });
    const hasPreviewImg = Array.from(scope.querySelectorAll('img[src^="blob:"], img[src^="data:image"]')).some(isVisible);
    const detected = matched > 0 || hasRemoveBtn || hasPreviewImg;
    return { ready: detected && !uploading, uploading, detected, matched };
  }

  const api = {
    norm,
    draftMatches,
    turnMatches,
    detectService,
    isConversationUrl,
    findComposer,
    readComposerText,
    isComposerBlank,
    detectAccount,
    insertPrompt,
    attachFiles,
    checkAttachmentsReady,
    findSendButton,
    isGenerating,
    domToMarkdown,
    findTurns,
    inspectTurnState,
  };

  root.__webHandoffDriver = api;
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : window);
