const STATUS_LABELS = {
  sending: "派单中",
  sent: "已发送",
  generating: "生成中",
  collected: "已回收",
  "not-sent": "未发送",
  uncertain: "待核对",
};

function sendMsg(payload) {
  return new Promise((resolve) => chrome.runtime.sendMessage(payload, resolve));
}

function render(data) {
  const badge = document.getElementById("connBadge");
  const errBox = document.getElementById("errBox");
  const grid = document.getElementById("grid");

  if (!data || !data.groups) {
    badge.className = "badge off";
    badge.innerHTML = '<span class="dot"></span>未响应';
    errBox.textContent = (data && data.error) || "无法读取扩展状态";
    return;
  }

  badge.className = data.connected ? "badge ok" : "badge off";
  badge.innerHTML = data.connected
    ? '<span class="dot"></span>已连 Antigravity'
    : '<span class="dot"></span>未连本地宿主';
  errBox.textContent = !data.connected && data.last_error ? "宿主状态: " + data.last_error : "";

  grid.innerHTML = "";
  for (let i = 1; i <= 8; i++) {
    const key = String(i);
    const info = data.groups[key];
    const card = document.createElement("div");
    card.className = "slot" + (info.exists ? "" : " empty");
    card.style.setProperty("--gc", `var(--g${key})`);
    card.style.setProperty("--gc-bg", `var(--g${key}-bg)`);

    const services = Array.from(new Set((info.tabs || []).map((t) => t.service).filter(Boolean)));
    const taskState = info.last_task && info.last_task.status ? STATUS_LABELS[info.last_task.status] || info.last_task.status : "";
    const statusText = info.exists
      ? `${info.tab_count} 页${services.length ? " · " + services.join(" / ") : ""}`
      : "未创建";

    card.innerHTML = `
      <div class="slot-top">
        <span class="num">${key}</span>
        <span class="state">${taskState || (info.collapsed ? "已折叠" : info.exists ? "已展开" : "空闲")}</span>
      </div>
      <div class="meta" title="${statusText}">${statusText}</div>
      <div class="actions">
        <button data-focus="${key}" ${info.exists ? "" : "disabled"}>切入</button>
        <button data-collapse="${key}" ${info.exists ? "" : "disabled"}>折叠</button>
      </div>
    `;
    grid.appendChild(card);
  }

  grid.querySelectorAll("[data-focus]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      render(await sendMsg({ action: "groups", op: "focus", group: btn.dataset.focus }));
    });
  });
  grid.querySelectorAll("[data-collapse]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      render(await sendMsg({ action: "groups", op: "collapse", groups: [btn.dataset.collapse] }));
    });
  });
}

async function refresh() {
  render(await sendMsg({ action: "popup_status" }));
}

document.getElementById("btnInit4").addEventListener("click", async () => {
  render(await sendMsg({ action: "groups", op: "init", groups: ["1", "2", "3", "4"], service: "gemini", collapse: true }));
});
document.getElementById("btnInit8").addEventListener("click", async () => {
  render(await sendMsg({ action: "groups", op: "init", groups: ["1", "2", "3", "4", "5", "6", "7", "8"], service: "gemini", collapse: true }));
});
document.getElementById("btnCollapse").addEventListener("click", async () => {
  render(await sendMsg({ action: "groups", op: "collapse", all: true }));
});
document.getElementById("btnReconnect").addEventListener("click", async () => {
  render(await sendMsg({ action: "reconnect" }));
});

refresh();
