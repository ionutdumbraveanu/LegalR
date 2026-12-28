import { renderSafeMarkdown } from "/static/markdown.js";

const appState = {
  config: null,
  sessions: [],
  currentSessionId: null,
  currentContext: { persona: "in_house", language: "en", jurisdiction_profile: "ro_eu" },
  attachments: [], // [{ name, path }]
  isStreaming: false,
  activeAbortController: null,
  activeTurn: null,
  pendingHitl: null,
  pendingDeleteSessionId: null,
  autoScrollEnabled: true,
};

const els = {
  appShell: document.getElementById("app-shell"),
  mainWorkspace: document.querySelector(".main-workspace"),
  sidebarCollapseBtn: document.getElementById("sidebar-collapse-btn"),
  mobileMenuBtn: document.getElementById("mobile-menu-btn"),
  sidebarBackdrop: document.getElementById("sidebar-backdrop"),
  newChatBtn: document.getElementById("new-chat-btn"),
  sessionList: document.getElementById("session-list"),
  modelPill: document.getElementById("model-pill"),
  contextChipLabel: document.getElementById("context-chip-label"),
  metaJurisdiction: document.getElementById("meta-jurisdiction"),
  metaSources: document.getElementById("meta-sources"),
  metaTokens: document.getElementById("meta-tokens"),
  welcomeScreen: document.getElementById("welcome-screen"),
  starterGrid: document.getElementById("starter-grid"),
  chatScroll: document.getElementById("chat-scroll"),
  chatThread: document.getElementById("chat-thread"),
  scrollBottomBtn: document.getElementById("scroll-bottom-btn"),
  toastRegion: document.getElementById("toast-region"),
  dropOverlay: document.getElementById("drop-overlay"),
  chatForm: document.getElementById("chat-form"),
  chatInput: document.getElementById("chat-input"),
  sendBtn: document.getElementById("send-btn"),
  stopBtn: document.getElementById("stop-btn"),
  attachmentBar: document.getElementById("attachment-bar"),
  attachPopover: document.getElementById("attach-popover"),
  uploadFileTrigger: document.getElementById("upload-file-trigger"),
  fileInput: document.getElementById("file-input"),
  sampleFilesList: document.getElementById("sample-files-list"),
  hitlDialog: document.getElementById("hitl-dialog"),
  hitlHint: document.getElementById("hitl-hint"),
  hitlToolName: document.getElementById("hitl-tool-name"),
  hitlArgsPreview: document.getElementById("hitl-args-preview"),
  settingsDialog: document.getElementById("settings-dialog"),
  settingsForm: document.getElementById("settings-form"),
  settingsRuntimeInfo: document.getElementById("settings-runtime-info"),
  themeSystemLabel: document.getElementById("theme-system-label"),
  openSettingsBtn: document.getElementById("open-settings-btn"),
  contextChipBtn: document.getElementById("context-chip-btn"),
  closeSettingsBtn: document.getElementById("close-settings-btn"),
  confirmDeleteDialog: document.getElementById("confirm-delete-dialog"),
  confirmDeleteDesc: document.getElementById("confirm-delete-desc"),
};

/* ==========================================================================
   Toasts & Error Formatting
   ========================================================================== */

function showToast(message, variant = "info", durationMs = 4500) {
  const toast = document.createElement("div");
  toast.className = `toast${variant === "error" ? " error" : ""}`;
  toast.textContent = message;
  els.toastRegion.appendChild(toast);
  setTimeout(() => {
    toast.remove();
  }, durationMs);
}

function parseErrorDetail(rawText, fallbackStatus) {
  if (!rawText) return `HTTP ${fallbackStatus}`;
  try {
    const parsed = JSON.parse(rawText);
    if (typeof parsed.detail === "string") return parsed.detail;
    if (Array.isArray(parsed.detail) && parsed.detail[0]?.msg) {
      return parsed.detail[0].msg;
    }
  } catch {
    // Plain text response
  }
  return rawText;
}

/* ==========================================================================
   Theme Management (3-state: System / Light / Dark synced via <meta>)
   ========================================================================== */

const darkMediaQuery = window.matchMedia("(prefers-color-scheme: dark)");

function getStoredTheme() {
  try {
    const val = localStorage.getItem("color-scheme");
    return val === "light" || val === "dark" ? val : "system";
  } catch {
    return "system";
  }
}

function applyTheme(choice) {
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (meta) {
    meta.content = choice === "light" || choice === "dark" ? choice : "light dark";
  }
  try {
    if (choice === "light" || choice === "dark") {
      localStorage.setItem("color-scheme", choice);
    } else {
      localStorage.removeItem("color-scheme");
    }
  } catch {
    // Ignore storage restriction errors; theme is still applied to DOM.
  }
  updateSystemThemeLabel();
}

function updateSystemThemeLabel() {
  els.themeSystemLabel.textContent = `System (${darkMediaQuery.matches ? "Dark" : "Light"})`;
}

darkMediaQuery.addEventListener("change", updateSystemThemeLabel);

window.addEventListener("storage", (e) => {
  if (e.key === "color-scheme") {
    const meta = document.querySelector('meta[name="color-scheme"]');
    if (meta) {
      meta.content = e.newValue === "light" || e.newValue === "dark" ? e.newValue : "light dark";
    }
    if (els.settingsDialog.open) {
      syncSettingsFormFromState();
    }
  }
});

/* ==========================================================================
   Native Dialog Fallbacks (closedby="any" / "none" + commandfor support)
   ========================================================================== */

function installDialogFallbacks() {
  if (!("commandForElement" in HTMLButtonElement.prototype)) {
    els.openSettingsBtn.addEventListener("click", () => openSettingsModal());
    els.contextChipBtn.addEventListener("click", () => openSettingsModal());
    els.closeSettingsBtn.addEventListener("click", () => els.settingsDialog.close("cancel"));
  } else {
    els.openSettingsBtn.addEventListener("click", () => syncSettingsFormFromState());
    els.contextChipBtn.addEventListener("click", () => syncSettingsFormFromState());
  }

  if (!("closedBy" in HTMLDialogElement.prototype)) {
    const outside = (e, dialog) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
      let pressedOutside = false;
      dialog.addEventListener("pointerdown", (e) => {
        pressedOutside = outside(e, dialog);
      });
      dialog.addEventListener("pointerup", (e) => {
        if (pressedOutside && outside(e, dialog)) dialog.close("cancel");
      });
    }
    for (const dialog of document.querySelectorAll('dialog[closedby="none"]')) {
      dialog.addEventListener("cancel", (e) => {
        e.preventDefault();
      });
    }
  }
}

function syncSettingsFormFromState() {
  updateSystemThemeLabel();
  const personaInput = els.settingsForm.querySelector(
    `input[name="persona"][value="${appState.currentContext.persona}"]`
  );
  if (personaInput) personaInput.checked = true;

  const langInput = els.settingsForm.querySelector(
    `input[name="language"][value="${appState.currentContext.language}"]`
  );
  if (langInput) langInput.checked = true;

  const theme = getStoredTheme();
  const themeInput = els.settingsForm.querySelector(`input[name="theme"][value="${theme}"]`);
  if (themeInput) themeInput.checked = true;
}

function openSettingsModal() {
  syncSettingsFormFromState();
  if (!els.settingsDialog.open) {
    els.settingsDialog.showModal();
  }
}

/* ==========================================================================
   API Helpers & Session Management
   ========================================================================== */

class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

async function apiJson(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (!res.ok) {
    const detail = parseErrorDetail(await res.text(), res.status);
    throw new ApiError(res.status, detail);
  }
  return res.json();
}

function abortActiveStream() {
  if (appState.activeAbortController) {
    appState.activeAbortController.abort();
    appState.activeAbortController = null;
  }
}

function personaLabel(persona) {
  const map = { in_house: "In-House", law_firm: "Law Firm", solo: "Solo" };
  return map[persona] || "In-House";
}

function updateContextUI(snapshot) {
  if (!snapshot) return;
  appState.currentContext = {
    persona: snapshot.persona || appState.currentContext.persona,
    language: snapshot.language || appState.currentContext.language,
    jurisdiction_profile: snapshot.jurisdiction_profile || "ro_eu",
  };
  const lang = appState.currentContext.language.toUpperCase();
  const matterSuffix = snapshot.matter_id ? ` · ${snapshot.matter_id}` : "";
  els.contextChipLabel.textContent = `${personaLabel(appState.currentContext.persona)} · ${lang} · EU/RO${matterSuffix}`;

  els.metaJurisdiction.textContent = (snapshot.jurisdiction_profile || "ro_eu").toUpperCase();
  els.metaSources.textContent = String(snapshot.grounded_sources_count ?? 0);
  const tokens = snapshot.token_usage?.total_tokens ?? 0;
  const cost = snapshot.token_usage?.estimated_cost_usd ?? 0;
  els.metaTokens.textContent = tokens > 0 ? `${tokens.toLocaleString()} ($${cost.toFixed(4)})` : "0";
}

async function refreshSessionsList() {
  const data = await apiJson("/api/sessions");
  appState.sessions = data.sessions || [];
  renderSessionsList();
}

function renderSessionsList() {
  els.sessionList.replaceChildren();
  for (const sess of appState.sessions) {
    const isActive = sess.session_id === appState.currentSessionId;
    const li = document.createElement("li");
    li.className = `session-item${isActive ? " active" : ""}`;

    const selectBtn = document.createElement("button");
    selectBtn.type = "button";
    selectBtn.className = "session-select-btn";
    selectBtn.textContent = sess.title;
    selectBtn.title = sess.title;
    if (isActive) {
      selectBtn.setAttribute("aria-current", "page");
    }
    selectBtn.addEventListener("click", () => {
      loadSession(sess.session_id).catch((err) => {
        showToast(`Failed to open session: ${err.message}`, "error");
      });
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "session-delete-btn";
    delBtn.setAttribute("aria-label", `Delete ${sess.title}`);
    delBtn.textContent = "×";
    delBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      requestDeleteSession(sess);
    });

    li.append(selectBtn, delBtn);
    els.sessionList.appendChild(li);
  }
}

function requestDeleteSession(sess) {
  if (sess.message_count > 0) {
    appState.pendingDeleteSessionId = sess.session_id;
    els.confirmDeleteDesc.textContent =
      `Delete "${sess.title}"? This will permanently remove its conversation history and uploaded documents.`;
    if (!els.confirmDeleteDialog.open) {
      els.confirmDeleteDialog.showModal();
    }
  } else {
    deleteSession(sess.session_id).catch((err) => {
      showToast(`Failed to delete session: ${err.message}`, "error");
    });
  }
}

async function createNewSession() {
  abortActiveStream();
  appState.activeTurn = null;
  appState.pendingHitl = null;

  const data = await apiJson("/api/sessions", {
    method: "POST",
    body: JSON.stringify(appState.currentContext),
  });
  appState.currentSessionId = data.session_id;
  appState.attachments = [];
  appState.autoScrollEnabled = true;
  renderAttachments();
  updateContextUI(data.state);
  els.chatThread.replaceChildren();
  els.chatThread.hidden = true;
  els.welcomeScreen.hidden = false;
  els.scrollBottomBtn.hidden = true;
  closeMobileDrawer();
  await refreshSessionsList();
  els.chatInput.focus();
}

async function loadSession(sessionId) {
  abortActiveStream();
  appState.activeTurn = null;
  appState.pendingHitl = null;

  const data = await apiJson(`/api/sessions/${sessionId}`);
  appState.currentSessionId = sessionId;
  appState.attachments = [];
  appState.autoScrollEnabled = true;
  renderAttachments();
  updateContextUI(data.state);
  els.chatThread.replaceChildren();

  if (data.messages && data.messages.length > 0) {
    els.welcomeScreen.hidden = true;
    els.chatThread.hidden = false;
    for (const msg of data.messages) {
      if (msg.role === "user") {
        appendUserMessage(msg.content, msg.attachments || []);
      } else {
        const turn = createAssistantTurnElement();
        finalizeAssistantTurn(turn, msg);
      }
    }
    scrollToBottom(true);
  } else {
    els.welcomeScreen.hidden = false;
    els.chatThread.hidden = true;
  }

  if (data.pending_hitl) {
    openHitlModal({ ...data.pending_hitl, session_id: sessionId });
  }
  closeMobileDrawer();
  renderSessionsList();
}

async function deleteSession(sessionId) {
  if (appState.currentSessionId === sessionId) {
    abortActiveStream();
  }
  await apiJson(`/api/sessions/${sessionId}`, { method: "DELETE" });
  if (appState.currentSessionId === sessionId) {
    await refreshSessionsList();
    if (appState.sessions.length > 0) {
      await loadSession(appState.sessions[0].session_id);
    } else {
      await createNewSession();
    }
  } else {
    await refreshSessionsList();
  }
}

/* ==========================================================================
   Attachments & Sample Files
   ========================================================================== */

function addAttachment(name, path) {
  if (appState.attachments.some((a) => a.path === path)) return;
  appState.attachments.push({ name, path });
  renderAttachments();
}

function renderAttachments() {
  els.attachmentBar.replaceChildren();
  els.attachmentBar.hidden = appState.attachments.length === 0;
  for (const att of appState.attachments) {
    const chip = document.createElement("span");
    chip.className = "attachment-chip";
    chip.textContent = att.name;

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.setAttribute("aria-label", `Remove ${att.name}`);
    removeBtn.textContent = "×";
    removeBtn.addEventListener("click", () => {
      appState.attachments = appState.attachments.filter((a) => a.path !== att.path);
      renderAttachments();
    });

    chip.appendChild(removeBtn);
    els.attachmentBar.appendChild(chip);
  }
}

function renderSampleFilesMenu(samples) {
  els.sampleFilesList.replaceChildren();
  for (const s of samples || []) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "popover-item";
    btn.textContent = s.name;
    btn.addEventListener("click", () => {
      addAttachment(s.name, s.path);
      if (els.attachPopover.matches(":popover-open")) {
        els.attachPopover.hidePopover();
      }
      els.chatInput.focus();
    });
    els.sampleFilesList.appendChild(btn);
  }
}

async function handleFileUpload(fileList) {
  if (!appState.currentSessionId) {
    await createNewSession();
  }
  for (const file of Array.from(fileList)) {
    const formData = new FormData();
    formData.append("file", file);
    try {
      const res = await fetch(`/api/sessions/${appState.currentSessionId}/upload`, {
        method: "POST",
        body: formData,
      });
      if (!res.ok) {
        const detail = parseErrorDetail(await res.text(), res.status);
        showToast(`Upload failed for ${file.name}: ${detail}`, "error");
        continue;
      }
      const uploaded = await res.json();
      addAttachment(uploaded.name, uploaded.path);
      showToast(`Attached ${uploaded.name}`);
    } catch (err) {
      showToast(`Upload failed for ${file.name}: ${err.message}`, "error");
    }
  }
}

/* ==========================================================================
   Smart Auto-Scroll & Message Rendering
   ========================================================================== */

function isNearBottom() {
  const { scrollTop, scrollHeight, clientHeight } = els.chatScroll;
  return scrollHeight - (scrollTop + clientHeight) <= 80;
}

function scrollToBottom(force = false) {
  if (!force && !appState.autoScrollEnabled) return;
  els.chatScroll.scrollTop = els.chatScroll.scrollHeight;
  els.scrollBottomBtn.hidden = true;
}

els.chatScroll.addEventListener("scroll", () => {
  const near = isNearBottom();
  appState.autoScrollEnabled = near;
  els.scrollBottomBtn.hidden = near || els.chatThread.hidden;
});

els.scrollBottomBtn.addEventListener("click", () => {
  appState.autoScrollEnabled = true;
  scrollToBottom(true);
});

function appendUserMessage(text, attachments = []) {
  els.welcomeScreen.hidden = true;
  els.chatThread.hidden = false;

  const row = document.createElement("div");
  row.className = "message-row user";

  if (attachments.length > 0) {
    const attWrap = document.createElement("div");
    attWrap.className = "user-attachments";
    for (const path of attachments) {
      const pill = document.createElement("span");
      pill.className = "file-pill";
      pill.textContent = path.split("/").pop() || path;
      attWrap.appendChild(pill);
    }
    row.appendChild(attWrap);
  }

  const bubble = document.createElement("div");
  bubble.className = "user-bubble";
  bubble.textContent = text;
  row.appendChild(bubble);

  els.chatThread.appendChild(row);
  appState.autoScrollEnabled = true;
  scrollToBottom(true);
}

function createAssistantTurnElement() {
  const row = document.createElement("div");
  row.className = "message-row assistant";

  const turn = document.createElement("div");
  turn.className = "assistant-turn";

  const avatar = document.createElement("div");
  avatar.className = "assistant-avatar thinking";
  avatar.innerHTML =
    '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 2C12.8 7.2 16.8 11.2 22 12C16.8 12.8 12.8 16.8 12 22C11.2 16.8 7.2 12.8 2 12C7.2 11.2 11.2 7.2 12 2Z"></path></svg>';

  const body = document.createElement("div");
  body.className = "assistant-body";

  const details = document.createElement("details");
  details.className = "activity-details";
  details.open = true;

  const summary = document.createElement("summary");
  summary.textContent = "Routing legal request…";

  const stepsWrap = document.createElement("div");
  stepsWrap.className = "activity-steps";

  details.append(summary, stepsWrap);

  const contentEl = document.createElement("div");
  contentEl.className = "markdown-content";

  const footer = document.createElement("div");
  footer.className = "assistant-footer";
  footer.hidden = true;

  body.append(details, contentEl, footer);
  turn.append(avatar, body);
  row.appendChild(turn);
  els.chatThread.appendChild(row);
  scrollToBottom();

  return { row, avatar, details, summary, stepsWrap, contentEl, footer, toolCount: 0 };
}

function appendTraceStep(turn, label) {
  turn.toolCount += 1;
  turn.summary.textContent = `Working (${turn.toolCount} tool step${turn.toolCount === 1 ? "" : "s"})…`;
  const pill = document.createElement("span");
  pill.className = "trace-pill";
  pill.textContent = label;
  turn.stepsWrap.appendChild(pill);
  scrollToBottom();
}

function finalizeAssistantTurn(turn, msg) {
  turn.avatar.classList.remove("thinking");

  const trace = msg.trace || [];
  if (trace.length > 0) {
    if (turn.stepsWrap.childElementCount === 0) {
      for (const step of trace) {
        if (step.type === "tool_call") {
          const pill = document.createElement("span");
          pill.className = "trace-pill";
          pill.textContent = `${step.agent} → ${step.tool}`;
          turn.stepsWrap.appendChild(pill);
        }
      }
    }
    const calls = Math.max(
      turn.toolCount,
      trace.filter((s) => s.type === "tool_call").length
    );
    turn.summary.textContent = `${msg.author || "LegalR"} · ${calls} tool call${calls === 1 ? "" : "s"}`;
    turn.details.open = false;
  } else if (turn.toolCount > 0) {
    turn.summary.textContent = `${msg.author || "LegalR"} · ${turn.toolCount} tool call${turn.toolCount === 1 ? "" : "s"}`;
    turn.details.open = false;
  } else {
    turn.details.hidden = true;
  }

  renderSafeMarkdown(turn.contentEl, msg.content || "");

  turn.footer.replaceChildren();
  const badges = document.createElement("div");
  badges.className = "assistant-badges";

  if (msg.judge_passed === true) {
    const badge = document.createElement("span");
    badge.className = "verify-badge passed";
    const iter = msg.judge_iteration || 1;
    const max = msg.judge_max_iterations || 3;
    badge.textContent = `Judge Verified · ${iter}/${max}`;
    badges.appendChild(badge);
  } else if (msg.judge_passed === false) {
    const badge = document.createElement("span");
    badge.className = "verify-badge review";
    badge.textContent = "Needs Lawyer Review";
    badges.appendChild(badge);
  }

  const copyBtn = document.createElement("button");
  copyBtn.type = "button";
  copyBtn.className = "copy-btn";
  copyBtn.textContent = "Copy";
  copyBtn.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(msg.content || "");
      copyBtn.textContent = "Copied";
      setTimeout(() => {
        copyBtn.textContent = "Copy";
      }, 1600);
    } catch {
      copyBtn.textContent = "Copy failed";
    }
  });

  turn.footer.append(badges, copyBtn);
  turn.footer.hidden = false;
  scrollToBottom();
}

/* ==========================================================================
   SSE Streaming
   ========================================================================== */

async function consumeSseResponse(res, turn, targetSessionId) {
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let receivedMessage = false;

  const processFrame = (frame) => {
    if (!frame.trim()) return;
    if (appState.currentSessionId !== targetSessionId) return;

    let eventName = "message";
    const dataLines = [];
    for (const line of frame.split("\n")) {
      if (line.startsWith("event:")) eventName = line.slice(6).trim();
      else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
    }
    if (dataLines.length === 0) return;

    let data;
    try {
      data = JSON.parse(dataLines.join("\n"));
    } catch {
      return;
    }

    if (eventName === "tool_call") {
      appendTraceStep(turn, `${data.agent} → ${data.tool}`);
    } else if (eventName === "agent") {
      turn.summary.textContent = `${data.agent} is verifying & drafting…`;
    } else if (eventName === "hitl_request") {
      turn.summary.textContent = `Paused for lawyer approval (${data.tool_name})`;
      turn.avatar.classList.remove("thinking");
      appState.activeTurn = turn;
      openHitlModal({ ...data, session_id: targetSessionId });
    } else if (eventName === "message") {
      receivedMessage = true;
      appState.activeTurn = null;
      finalizeAssistantTurn(turn, data);
    } else if (eventName === "state") {
      updateContextUI(data);
    } else if (eventName === "error") {
      turn.avatar.classList.remove("thinking");
      turn.details.open = false;
      appState.activeTurn = null;
      const errBox = document.createElement("div");
      errBox.className = "error-banner";
      errBox.textContent = `Error (${data.type || "Runtime"}): ${data.message}`;
      turn.contentEl.replaceChildren(errBox);
    } else if (eventName === "done") {
      if (!receivedMessage && !data.paused_for_hitl) {
        turn.avatar.classList.remove("thinking");
        appState.activeTurn = null;
      }
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) {
      buffer += decoder.decode(); // flush trailing multi-byte UTF-8
      break;
    }
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");

    const frames = buffer.split("\n\n");
    buffer = frames.pop() || "";
    for (const frame of frames) {
      processFrame(frame);
    }
  }

  if (buffer.trim()) {
    processFrame(buffer.replace(/\r\n/g, "\n"));
  }
}

async function sendPrompt(text, explicitAttachments = null) {
  if (appState.isStreaming) return;
  const trimmed = text.trim();
  if (!trimmed) return;

  if (!appState.currentSessionId) {
    await createNewSession();
  }

  const targetSessionId = appState.currentSessionId;
  const attachments = explicitAttachments ?? appState.attachments.map((a) => a.path);
  appState.attachments = [];
  renderAttachments();
  els.chatInput.value = "";
  updateComposerButtons();

  appendUserMessage(trimmed, attachments);
  const turn = createAssistantTurnElement();

  const controller = new AbortController();
  appState.activeAbortController = controller;
  appState.isStreaming = true;
  updateComposerButtons();

  try {
    const res = await fetch(`/api/sessions/${targetSessionId}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: trimmed, attachments }),
      signal: controller.signal,
    });
    if (res.status === 404) {
      showToast("Session expired after server reload — starting a new session.", "error");
      await createNewSession();
      return;
    }
    if (!res.ok) {
      throw new Error(parseErrorDetail(await res.text(), res.status));
    }
    await consumeSseResponse(res, turn, targetSessionId);
    if (appState.currentSessionId === targetSessionId) {
      await refreshSessionsList();
    }
  } catch (err) {
    turn.avatar.classList.remove("thinking");
    if (err.name === "AbortError") {
      turn.details.open = false;
      turn.summary.textContent = "Stopped";
      if (!turn.contentEl.hasChildNodes()) {
        const note = document.createElement("p");
        note.className = "modal-desc";
        note.textContent = "Response stopped by user.";
        turn.contentEl.replaceChildren(note);
      }
    } else {
      const errBox = document.createElement("div");
      errBox.className = "error-banner";
      errBox.textContent = `Request failed: ${err.message}`;
      turn.contentEl.replaceChildren(errBox);
    }
  } finally {
    if (appState.activeAbortController === controller) {
      appState.activeAbortController = null;
    }
    appState.isStreaming = false;
    updateComposerButtons();
    els.chatInput.focus();
  }
}

/* ==========================================================================
   HITL Lawyer Approval Modal (<dialog>)
   ========================================================================== */

function openHitlModal(hitlData) {
  appState.pendingHitl = hitlData;
  els.hitlHint.textContent = hitlData.hint || "Lawyer approval is required before executing this action.";
  els.hitlToolName.textContent = hitlData.tool_name || "sensitive_tool";
  els.hitlArgsPreview.textContent = JSON.stringify(hitlData.args_preview || {}, null, 2);
  if (!els.hitlDialog.open) {
    els.hitlDialog.showModal();
  }
}

els.hitlDialog.addEventListener("close", async () => {
  const decision = els.hitlDialog.returnValue;
  els.hitlDialog.returnValue = "";
  const hitl = appState.pendingHitl;
  appState.pendingHitl = null;
  const targetSessionId = hitl?.session_id || appState.currentSessionId;
  if (!hitl || !targetSessionId || targetSessionId !== appState.currentSessionId) return;

  const confirmed = decision === "approve";
  const turn = appState.activeTurn || createAssistantTurnElement();
  turn.avatar.classList.add("thinking");
  turn.details.hidden = false;
  turn.details.open = true;
  turn.summary.textContent = confirmed
    ? `Approved '${hitl.tool_name}' — resuming…`
    : `Declined '${hitl.tool_name}' — updating response…`;

  const controller = new AbortController();
  appState.activeAbortController = controller;
  appState.isStreaming = true;
  updateComposerButtons();

  try {
    const res = await fetch(`/api/sessions/${targetSessionId}/confirm`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        confirmation_id: hitl.confirmation_id,
        confirmed,
      }),
      signal: controller.signal,
    });
    if (!res.ok) throw new Error(parseErrorDetail(await res.text(), res.status));
    await consumeSseResponse(res, turn, targetSessionId);
    if (appState.currentSessionId === targetSessionId) {
      await refreshSessionsList();
    }
  } catch (err) {
    turn.avatar.classList.remove("thinking");
    if (err.name === "AbortError") {
      turn.summary.textContent = "Stopped";
    } else {
      const errBox = document.createElement("div");
      errBox.className = "error-banner";
      errBox.textContent = `Confirmation failed: ${err.message}`;
      turn.contentEl.replaceChildren(errBox);
    }
  } finally {
    if (appState.activeAbortController === controller) {
      appState.activeAbortController = null;
    }
    appState.isStreaming = false;
    updateComposerButtons();
  }
});

/* ==========================================================================
   Settings & Delete Confirmation Modals
   ========================================================================== */

els.settingsDialog.addEventListener("close", async () => {
  const action = els.settingsDialog.returnValue;
  els.settingsDialog.returnValue = "";
  if (action !== "save") return;

  const formData = new FormData(els.settingsForm);
  const persona = String(formData.get("persona") || "in_house");
  const language = String(formData.get("language") || "en");
  const theme = String(formData.get("theme") || "system");

  applyTheme(theme);

  if (appState.currentSessionId) {
    try {
      const data = await apiJson(`/api/sessions/${appState.currentSessionId}/context`, {
        method: "PATCH",
        body: JSON.stringify({ persona, language }),
      });
      updateContextUI(data.state);
      showToast("Matter preferences saved.");
    } catch (err) {
      showToast(`Could not save preferences: ${err.message}`, "error");
    }
  } else {
    updateContextUI({ persona, language, jurisdiction_profile: "ro_eu" });
  }
});

els.confirmDeleteDialog.addEventListener("close", async () => {
  const action = els.confirmDeleteDialog.returnValue;
  els.confirmDeleteDialog.returnValue = "";
  const targetId = appState.pendingDeleteSessionId;
  appState.pendingDeleteSessionId = null;
  if (action !== "confirm" || !targetId) return;

  try {
    await deleteSession(targetId);
  } catch (err) {
    showToast(`Failed to delete session: ${err.message}`, "error");
  }
});

/* ==========================================================================
   Composer Controls, Drag-and-Drop & Drawer Navigation
   ========================================================================== */

function updateComposerButtons() {
  els.sendBtn.hidden = appState.isStreaming;
  els.stopBtn.hidden = !appState.isStreaming;
  els.sendBtn.disabled = appState.isStreaming || !els.chatInput.value.trim();
}

function closeMobileDrawer() {
  els.appShell.classList.remove("mobile-drawer-open");
  els.sidebarBackdrop.hidden = true;
  els.mobileMenuBtn.setAttribute("aria-expanded", "false");
}

els.sidebarCollapseBtn.addEventListener("click", () => {
  if (window.innerWidth <= 760) {
    closeMobileDrawer();
  } else {
    const collapsed = els.appShell.classList.toggle("sidebar-collapsed");
    els.sidebarCollapseBtn.setAttribute("aria-expanded", String(!collapsed));
  }
});

els.mobileMenuBtn.addEventListener("click", () => {
  els.appShell.classList.add("mobile-drawer-open");
  els.sidebarBackdrop.hidden = false;
  els.mobileMenuBtn.setAttribute("aria-expanded", "true");
});

els.sidebarBackdrop.addEventListener("click", closeMobileDrawer);

window.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && els.appShell.classList.contains("mobile-drawer-open")) {
    closeMobileDrawer();
  }
});

els.newChatBtn.addEventListener("click", () => {
  createNewSession().catch((err) => {
    showToast(`Could not create session: ${err.message}`, "error");
  });
});

els.stopBtn.addEventListener("click", () => {
  abortActiveStream();
});

els.starterGrid.addEventListener("click", (e) => {
  const card = e.target.closest(".starter-card");
  if (!card) return;
  const prompt = card.dataset.prompt || "";
  const sample = card.dataset.sample;
  sendPrompt(prompt, sample ? [sample] : []);
});

els.uploadFileTrigger.addEventListener("click", () => {
  if (els.attachPopover.matches(":popover-open")) {
    els.attachPopover.hidePopover();
  }
  els.fileInput.click();
});

els.fileInput.addEventListener("change", async () => {
  if (els.fileInput.files && els.fileInput.files.length > 0) {
    await handleFileUpload(els.fileInput.files);
    els.fileInput.value = "";
  }
});

// Drag-and-drop file upload onto workspace
let dragDepth = 0;
els.mainWorkspace.addEventListener("dragenter", (e) => {
  if (!e.dataTransfer?.types?.includes("Files")) return;
  e.preventDefault();
  dragDepth += 1;
  els.dropOverlay.hidden = false;
});
els.mainWorkspace.addEventListener("dragover", (e) => {
  if (!e.dataTransfer?.types?.includes("Files")) return;
  e.preventDefault();
});
els.mainWorkspace.addEventListener("dragleave", (e) => {
  if (!e.dataTransfer?.types?.includes("Files")) return;
  dragDepth = Math.max(0, dragDepth - 1);
  if (dragDepth === 0) {
    els.dropOverlay.hidden = true;
  }
});
els.mainWorkspace.addEventListener("drop", async (e) => {
  e.preventDefault();
  dragDepth = 0;
  els.dropOverlay.hidden = true;
  if (e.dataTransfer?.files?.length) {
    await handleFileUpload(e.dataTransfer.files);
  }
});

// IME-safe Enter-to-submit (handles Safari keyCode 229 fallback)
els.chatInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    if (event.isComposing || event.keyCode === 229) {
      return;
    }
    if (!els.sendBtn.disabled) {
      els.chatForm.requestSubmit();
    }
  }
});

els.chatInput.addEventListener("input", updateComposerButtons);

els.chatForm.addEventListener("submit", (event) => {
  event.preventDefault();
  sendPrompt(els.chatInput.value);
});

async function init() {
  installDialogFallbacks();
  updateSystemThemeLabel();
  updateComposerButtons();

  const config = await apiJson("/api/config");
  appState.config = config;
  els.modelPill.textContent = `${config.model} · EU/RO`;
  els.settingsRuntimeInfo.textContent =
    `Model: ${config.model} · HITL: ${config.hitl_mode} · Judge Gate: max ${config.judge_max_iterations} iterations`;
  renderSampleFilesMenu(config.samples);

  await refreshSessionsList();
  if (appState.sessions.length > 0) {
    await loadSession(appState.sessions[0].session_id);
  } else {
    await createNewSession();
  }
}

init().catch((err) => {
  console.error("LegalR UI initialization failed:", err);
  showToast(`Failed to connect to LegalR backend: ${err.message}`, "error", 10000);
});
