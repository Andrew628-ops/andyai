import { apiHeaders, initializeAuth, requireSignIn } from "/static/auth.js";

const $ = (selector) => document.querySelector(selector);
let STORAGE_KEY;
let ACTIVE_KEY;
let DRAFT_KEY;
const prompt = $("#prompt");
const messages = $("#messages");
const scrollArea = $("#scroll-area");
const sidebar = $("#sidebar");
let currentUser = null;
let conversations = [];
let activeId = null;
let newDraft = "";
let controller = null;
let configured = false;
let toastTimer;
let draftTimer;
let pendingAction = null;

function readStorage(key) {
  try { return localStorage.getItem(key); } catch { return null; }
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(svg.namespaceURI, "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

function loadConversations() {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || "[]");
    if (!Array.isArray(saved)) return [];
    return saved.filter((chat) => chat && typeof chat.id === "string"
      && typeof chat.title === "string" && Array.isArray(chat.messages))
      .slice(0, 50).map((chat) => ({
        id: chat.id,
        title: chat.title.slice(0, 70),
        draft: typeof chat.draft === "string" ? chat.draft.slice(0, 16000) : "",
        messages: chat.messages.filter((message) => message
          && ["user", "assistant"].includes(message.role)
          && typeof message.content === "string").map((message) => ({
            role: message.role,
            content: message.content,
            status: message.status === "streaming" ? "stopped" : message.status,
            error: typeof message.error === "string" ? message.error : "",
          })),
      }));
  } catch {
    return [];
  }
}

function save() {
  if (!currentUser) return;
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(conversations));
    localStorage.setItem(ACTIVE_KEY, activeId || "");
    localStorage.setItem(DRAFT_KEY, newDraft);
  } catch {
    toast("Browser storage is unavailable or full. This conversation may not be saved.");
  }
}

function rememberDraft() {
  if (!currentUser) return;
  const chat = activeChat();
  if (chat) chat.draft = prompt.value;
  else newDraft = prompt.value;
}

function toast(text) {
  clearTimeout(toastTimer);
  $("#toast").textContent = text;
  $("#toast").hidden = false;
  toastTimer = setTimeout(() => { $("#toast").hidden = true; }, 4500);
}

function activeChat() {
  return conversations.find((chat) => chat.id === activeId);
}

function openSidebar(open) {
  const mobile = window.matchMedia("(max-width: 700px)").matches;
  const visible = !!currentUser && mobile && open;
  sidebar.classList.toggle("open", visible);
  $("#sidebar-backdrop").hidden = !visible;
  $("#menu-button").setAttribute("aria-expanded", String(visible));
  sidebar.inert = mobile && !visible;
  $(".main").inert = visible;
  if (visible) $("#new-chat").focus();
}

function updateComposer() {
  $("#send-button").disabled = !currentUser || !configured || !prompt.value.trim() || !!controller;
  $("#send-button").hidden = !!controller;
  $("#stop-button").hidden = !controller;
  $("#export-chat").disabled = !!controller || !activeChat()?.messages.length;
  const count = $("#character-count");
  count.hidden = prompt.value.length < 14000;
  count.textContent = `${prompt.value.length.toLocaleString()} / 16,000`;
  count.classList.toggle("limit", prompt.value.length >= 16000);
  prompt.style.height = "auto";
  prompt.style.height = `${Math.min(prompt.scrollHeight, 160)}px`;
}

function scrollToBottom() {
  scrollArea.scrollTop = scrollArea.scrollHeight;
  updateJumpButton();
}

function updateJumpButton() {
  $("#jump-to-latest").hidden = !activeChat()?.messages.length
    || scrollArea.scrollHeight - scrollArea.scrollTop - scrollArea.clientHeight < 180;
}

function renderHistory() {
  const history = $("#history");
  history.replaceChildren();
  const query = $("#history-search").value.trim().toLocaleLowerCase();
  const matches = conversations.filter((chat) => !query
    || chat.title.toLocaleLowerCase().includes(query)
    || chat.messages.some((message) => message.content.toLocaleLowerCase().includes(query)));
  $("#history-count").textContent = conversations.length;
  if (!matches.length) {
    history.append(element("p", "history-empty", query
      ? "No conversations found. Try another word."
      : "A fresh start. Your conversations will appear here as you chat."));
  }
  for (const chat of matches) {
    const row = element("div", `history-item${chat.id === activeId ? " active" : ""}`);
    const select = element("button", "history-select");
    select.append(icon("chat"), element("span", "", chat.title));
    select.title = chat.title;
    select.setAttribute("aria-current", chat.id === activeId ? "true" : "false");
    select.addEventListener("click", () => {
      if (controller) return toast("Stop the current reply before switching conversations.");
      rememberDraft();
      activeId = chat.id;
      render();
      save();
      openSidebar(false);
      prompt.focus();
    });
    const controls = element("div", "history-controls");
    const rename = element("button", "icon-button history-rename");
    rename.append(icon("write"));
    rename.setAttribute("aria-label", `Rename ${chat.title}`);
    rename.title = "Rename conversation";
    rename.addEventListener("click", () => showConversationDialog(chat, "rename"));
    const remove = element("button", "icon-button history-delete");
    remove.append(icon("trash"));
    remove.setAttribute("aria-label", `Delete ${chat.title}`);
    remove.title = "Delete conversation";
    remove.addEventListener("click", () => showConversationDialog(chat, "delete"));
    controls.append(rename, remove);
    row.append(select, controls);
    history.append(row);
  }
}

function showConversationDialog(chat, action) {
  if (controller) return toast("Stop the current reply before editing conversations.");
  rememberDraft();
  openSidebar(false);
  const renaming = action === "rename";
  pendingAction = { id: chat.id, action };
  $("#dialog-title").textContent = renaming ? "Rename conversation" : "Delete conversation?";
  $("#dialog-description").textContent = renaming
    ? "Give this conversation a name that’s easy to find."
    : `“${chat.title}” will be removed from this browser. This cannot be undone.`;
  $("#dialog-input-group").hidden = !renaming;
  $("#conversation-name").disabled = !renaming;
  $("#conversation-name").value = chat.title;
  $("#conversation-name").setCustomValidity("");
  $("#dialog-confirm").textContent = renaming ? "Save name" : "Delete conversation";
  $("#dialog-confirm").classList.toggle("danger", !renaming);
  $("#conversation-dialog").showModal();
  if (renaming) $("#conversation-name").select();
  else $("#dialog-cancel").focus();
}

function syncThemeButton() {
  const dark = document.documentElement.dataset.theme === "dark";
  const button = $("#theme-toggle");
  const label = `Switch to ${dark ? "light" : "dark"} theme`;
  button.replaceChildren(icon(dark ? "sun" : "moon"));
  button.setAttribute("aria-label", label);
  button.title = label;
  document.querySelector('meta[name="theme-color"]').setAttribute("content", dark ? "#17161d" : "#fbfafc");
}

async function copyText(text, button, label = "") {
  try {
    await navigator.clipboard.writeText(text);
    button.replaceChildren(icon("check"));
    if (label) button.append(document.createTextNode("Copied"));
    toast("Copied to clipboard.");
    setTimeout(() => {
      button.replaceChildren(icon("copy"));
      if (label) button.append(document.createTextNode(label));
    }, 1800);
  } catch {
    toast("Copy is unavailable. Select the text to copy it.");
  }
}

// Build a small Markdown subset with DOM nodes. Model/user HTML is always text.
function inline(parent, text) {
  for (const part of text.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*|\[[^\]\n]+\]\([^\s)]+\))/g)) {
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      parent.append(element("code", "", part.slice(1, -1)));
    } else if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      parent.append(element("strong", "", part.slice(2, -2)));
    } else {
      const link = part.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
      if (link) {
        try {
          const url = new URL(link[2]);
          if (url.protocol === "https:" || url.protocol === "http:") {
            const anchor = element("a", "", link[1]);
            anchor.href = url.href;
            anchor.target = "_blank";
            anchor.rel = "noopener noreferrer";
            parent.append(anchor);
            continue;
          }
        } catch { /* Invalid links remain plain text. */ }
      }
      parent.append(document.createTextNode(part));
    }
  }
}

function renderMarkdown(target, text) {
  target.replaceChildren();
  const sections = text.split("```");
  sections.forEach((section, index) => {
    if (index % 2 === 1) {
      const language = section.match(/^([\w+#.-]*)\n/);
      const code = (language ? section.slice(language[0].length) : section).replace(/\n$/, "");
      const block = element("div", "code-block");
      const heading = element("div", "code-heading");
      const copy = element("button", "copy-code");
      copy.type = "button";
      copy.append(icon("copy"), document.createTextNode("Copy code"));
      copy.addEventListener("click", () => copyText(code, copy, "Copy code"));
      heading.append(element("span", "", language?.[1] || "Code"), copy);
      const pre = element("pre");
      pre.append(element("code", "", code));
      block.append(heading, pre);
      target.append(block);
      return;
    }
    let paragraph = [];
    let list = null;
    const flush = () => {
      if (paragraph.length) {
        const p = element("p");
        inline(p, paragraph.join("\n"));
        target.append(p);
        paragraph = [];
      }
    };
    for (const line of section.split("\n")) {
      const heading = line.match(/^(#{1,3})\s+(.+)$/);
      const bullet = line.match(/^\s*([-*]|\d+\.)\s+(.+)$/);
      if (heading) {
        flush();
        list = null;
        const h = element(`h${heading[1].length + 1}`);
        inline(h, heading[2]);
        target.append(h);
      } else if (bullet) {
        flush();
        const type = /^\d/.test(bullet[1]) ? "ol" : "ul";
        if (!list || list.tagName.toLowerCase() !== type) {
          list = element(type);
          target.append(list);
        }
        const li = element("li");
        inline(li, bullet[2]);
        list.append(li);
      } else if (!line.trim()) {
        flush();
        list = null;
      } else {
        list = null;
        paragraph.push(line);
      }
    }
    flush();
  });
}

function renderMessage(message, index, chat) {
  const row = element("article", `message ${message.role}`);
  const avatar = element("div", "message-avatar");
  avatar.setAttribute("aria-hidden", "true");
  if (message.role === "user") avatar.textContent = "Y";
  else avatar.append(icon("spark"));
  const main = element("div", "message-main");
  const author = element("div", "message-author", message.role === "user" ? "You" : "AndyAI");
  if (message.role === "assistant") author.append(element("span", "", "ASSISTANT"));
  const content = element("div", "message-content");
  if (message.content) {
    if (message.role === "assistant") renderMarkdown(content, message.content);
    else content.append(element("p", "", message.content));
  } else if (message.status === "streaming") {
    const thinking = element("div", "thinking");
    thinking.setAttribute("aria-label", "AndyAI is thinking");
    thinking.append(element("span"), element("span"), element("span"));
    content.append(thinking);
  }
  main.append(author, content);
  if (message.error) main.append(element("div", "message-error", message.error));
  if (message.role === "assistant" && message.status !== "streaming") {
    const actions = element("div", "message-actions");
    if (message.content) {
      const copy = element("button", "icon-button");
      copy.append(icon("copy"));
      copy.setAttribute("aria-label", "Copy reply");
      copy.title = "Copy reply";
      copy.addEventListener("click", () => copyText(message.content, copy));
      actions.append(copy);
    }
    if (message.status === "stopped") actions.append(element("span", "message-status", "Reply stopped"));
    if ((message.error || message.status === "stopped") && index === chat.messages.length - 1) {
      const retry = element("button", "retry-button");
      retry.append(icon("retry"), document.createTextNode("Try again"));
      retry.addEventListener("click", () => {
        if (controller || !configured) return;
        const userMessage = chat.messages[index - 1];
        if (userMessage?.role !== "user") return;
        chat.messages.splice(index - 1, 2);
        sendMessage(userMessage.content, true);
      });
      actions.append(retry);
    }
    main.append(actions);
  }
  row.append(avatar, main);
  return row;
}

function renderMessages() {
  const chat = activeChat();
  const hasMessages = !!chat?.messages.length;
  $("#welcome").hidden = hasMessages;
  messages.hidden = !hasMessages;
  messages.replaceChildren();
  if (chat) chat.messages.forEach((message, index) => messages.append(renderMessage(message, index, chat)));
  $("#chat-title").textContent = chat?.title || "Your thinking space";
}

function render() {
  const chat = activeChat();
  prompt.value = chat ? chat.draft || "" : newDraft;
  renderHistory();
  renderMessages();
  updateComposer();
  scrollToBottom();
}

function contextFor(chat, latestPrompt) {
  const history = [];
  // Only complete pairs enter future context; failed or interrupted replies do not.
  for (let index = 0; index < chat.messages.length - 1; index++) {
    const user = chat.messages[index];
    const assistant = chat.messages[index + 1];
    if (user.role === "user" && assistant.role === "assistant"
      && assistant.status === "complete" && assistant.content && !assistant.error
      && user.content.length <= 16000 && assistant.content.length <= 16000) {
      history.push({ role: "user", content: user.content }, { role: "assistant", content: assistant.content });
      index++;
    }
  }
  history.push({ role: "user", content: latestPrompt });
  while (history.length > 39 || history.reduce((sum, message) => sum + message.content.length, 0) > 60000) {
    history.splice(0, 2);
  }
  return history;
}

async function consumeStream(response, onEvent) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let data = [];
  let terminal = false;
  function dispatch() {
    if (!data.length) return;
    const item = JSON.parse(data.join("\n"));
    data = [];
    onEvent(item);
    if (item.type === "done" || item.type === "error") terminal = true;
  }
  function line(value) {
    value = value.replace(/\r$/, "");
    if (!value) dispatch();
    else if (value.startsWith("data:")) data.push(value.slice(5).replace(/^ /, ""));
  }
  try {
    while (!terminal) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      let newline;
      while (!terminal && (newline = buffer.indexOf("\n")) !== -1) {
        line(buffer.slice(0, newline));
        buffer = buffer.slice(newline + 1);
      }
      if (done) {
        if (buffer) line(buffer);
        dispatch();
        break;
      }
    }
    if (!terminal) throw new Error("The connection closed before the reply finished. Please try again.");
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

async function sendMessage(text, preserveDraft = false) {
  text = text.trim();
  if (!text || controller || !currentUser) return;
  const ownerId = currentUser.id;
  if (!configured) return toast("Connect your AI provider before sending a message.");
  if (text.length > 16000) return toast("Please shorten your message to 16,000 characters.");
  let chat = activeChat();
  if (!chat) {
    if (conversations.length >= 50) return toast("You have 50 saved conversations. Delete one to start another.");
    chat = { id: crypto.randomUUID(), title: text.slice(0, 55), messages: [], draft: "" };
    conversations.unshift(chat);
    activeId = chat.id;
    newDraft = "";
  }
  if (!preserveDraft) chat.draft = "";
  $("#history-search").value = "";
  const context = contextFor(chat, text);
  chat.messages.push({ role: "user", content: text, status: "complete" });
  const reply = { role: "assistant", content: "", status: "streaming", error: "" };
  chat.messages.push(reply);
  controller = new AbortController();
  const currentController = controller;
  prompt.value = "";
  render();
  save();
  $("#announcer").textContent = "AndyAI is preparing a reply.";
  let paintTimer;
  const paint = () => {
    if (currentUser?.id !== ownerId || activeId !== chat.id) return;
    const nearBottom = scrollArea.scrollHeight - scrollArea.scrollTop - scrollArea.clientHeight < 100;
    const last = messages.lastElementChild;
    if (last) last.replaceWith(renderMessage(reply, chat.messages.length - 1, chat));
    if (nearBottom) scrollToBottom();
    updateJumpButton();
    paintTimer = null;
  };
  try {
    const response = await fetch("/chat", {
      method: "POST",
      headers: apiHeaders(),
      body: JSON.stringify({ messages: context }),
      signal: currentController.signal,
    });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      if (response.status === 401 || response.status === 409) {
        reply.status = "error";
        reply.error = "Please log in and retry your message.";
        requireSignIn(typeof body.detail === "string" ? body.detail : undefined);
        return;
      }
      throw new Error(typeof body.detail === "string" ? body.detail : "Your message could not be sent. Try a shorter message or start a new chat.");
    }
    if (!response.body || !response.headers.get("content-type")?.includes("text/event-stream")) {
      throw new Error("The server returned an unexpected reply. Please try again.");
    }
    await consumeStream(response, (item) => {
      if (item.type === "delta" && typeof item.text === "string") {
        reply.content += item.text;
        if (!paintTimer) paintTimer = setTimeout(paint, 40);
      } else if (item.type === "error") {
        throw new Error(typeof item.message === "string" ? item.message : "The reply could not be completed.");
      } else if (item.type === "done") {
        reply.status = "complete";
      }
    });
  } catch (error) {
    if (currentController.signal.aborted) reply.status = "stopped";
    else {
      reply.status = "error";
      reply.error = error instanceof TypeError ? "Could not reach the server. Check your connection and try again." : error.message;
    }
  } finally {
    clearTimeout(paintTimer);
    if (controller === currentController) controller = null;
    paint();
    if (currentUser?.id === ownerId) {
      updateComposer();
      save();
      $("#announcer").textContent = reply.error || (reply.status === "stopped" ? "Reply stopped." : "AndyAI's reply is ready.");
      prompt.focus();
    }
  }
}

$("#chat-form").addEventListener("submit", (event) => {
  event.preventDefault();
  sendMessage(prompt.value);
});
prompt.addEventListener("input", () => {
  updateComposer();
  rememberDraft();
  clearTimeout(draftTimer);
  draftTimer = setTimeout(save, 250);
});
prompt.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    if (!$("#send-button").disabled) sendMessage(prompt.value);
  }
});
$("#stop-button").addEventListener("click", () => controller?.abort());
$("#new-chat").addEventListener("click", () => {
  if (controller) return toast("Stop the current reply before starting a new conversation.");
  rememberDraft();
  activeId = null;
  $("#history-search").value = "";
  render();
  save();
  openSidebar(false);
  prompt.focus();
});
document.querySelectorAll("[data-prompt]").forEach((button) => {
  button.addEventListener("click", () => {
    prompt.value = button.dataset.prompt;
    updateComposer();
    rememberDraft();
    save();
    prompt.focus();
  });
});
$("#sidebar .brand").addEventListener("click", (event) => {
  event.preventDefault();
  $("#new-chat").click();
});
$("#history-search").addEventListener("input", renderHistory);
$("#close-sidebar").addEventListener("click", () => {
  openSidebar(false);
  $("#menu-button").focus();
});
$("#theme-toggle").addEventListener("click", () => {
  const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem("andyai.theme", theme); } catch { toast("Theme changed for this visit."); }
  syncThemeButton();
});
$("#export-chat").addEventListener("click", () => {
  const chat = activeChat();
  if (!chat?.messages.length || controller) return;
  const text = `# ${chat.title}\n\n` + chat.messages.map((message) =>
    `## ${message.role === "user" ? "You" : "AndyAI"}\n\n${message.content}`
    + (message.error ? `\n\nReply error: ${message.error}` : "")
    + (message.status === "stopped" ? "\n\nReply stopped." : "")
  ).join("\n\n---\n\n") + "\n";
  const url = URL.createObjectURL(new Blob([text], { type: "text/markdown;charset=utf-8" }));
  const link = element("a");
  link.href = url;
  link.download = `${chat.title.replace(/[^\p{L}\p{N}._-]+/gu, "-").slice(0, 80) || "andyai-chat"}.md`;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  toast("Conversation downloaded.");
});
$("#dialog-close").addEventListener("click", () => $("#conversation-dialog").close());
$("#dialog-cancel").addEventListener("click", () => $("#conversation-dialog").close());
$("#conversation-dialog").addEventListener("close", () => {
  // A delayed close event must not clear a dialog that was already reopened.
  if ($("#conversation-dialog").open) return;
  pendingAction = null;
  if (currentUser) prompt.focus();
});
$("#conversation-name").addEventListener("input", () => $("#conversation-name").setCustomValidity(""));
$("#dialog-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!pendingAction || controller) return;
  const chat = conversations.find((item) => item.id === pendingAction.id);
  if (!chat) return $("#conversation-dialog").close();
  if (pendingAction.action === "rename") {
    const name = $("#conversation-name").value.trim();
    if (!name) {
      $("#conversation-name").setCustomValidity("Enter a name for this conversation.");
      return $("#conversation-name").reportValidity();
    }
    chat.title = name;
  } else {
    conversations = conversations.filter((item) => item.id !== chat.id);
    if (activeId === chat.id) activeId = null;
  }
  save();
  $("#conversation-dialog").close();
  render();
});
scrollArea.addEventListener("scroll", updateJumpButton, { passive: true });
$("#jump-to-latest").addEventListener("click", scrollToBottom);
$("#menu-button").addEventListener("click", () => openSidebar(!sidebar.classList.contains("open")));
$("#sidebar-backdrop").addEventListener("click", () => {
  openSidebar(false);
  $("#menu-button").focus();
});
document.addEventListener("keydown", (event) => {
  if (!currentUser) return;
  if ($("#conversation-dialog").open) return;
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    openSidebar(true);
    $("#history-search").focus();
  }
  if ((event.ctrlKey || event.metaKey) && event.shiftKey && event.key.toLowerCase() === "o") {
    event.preventDefault();
    $("#new-chat").click();
  }
  if (event.key === "Tab" && sidebar.classList.contains("open")) {
    const focusable = [...sidebar.querySelectorAll('a[href], button:not(:disabled), input:not(:disabled)')]
      .filter((node) => node.getClientRects().length);
    const first = focusable[0];
    const last = focusable.at(-1);
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last?.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first?.focus();
    }
  }
  if (event.key === "Escape" && sidebar.classList.contains("open")) {
    openSidebar(false);
    $("#menu-button").focus();
  }
});
window.matchMedia("(max-width: 700px)").addEventListener("change", () => openSidebar(false));
window.addEventListener("pagehide", () => { clearTimeout(draftTimer); rememberDraft(); save(); });
document.addEventListener("andyai:session", (event) => {
  const user = event.detail;
  if (user?.id === currentUser?.id) return;
  clearTimeout(draftTimer);
  controller?.abort();
  controller = null;
  for (const chat of conversations) {
    for (const message of chat.messages) if (message.status === "streaming") message.status = "stopped";
  }
  rememberDraft();
  save();
  $("#conversation-dialog").close();
  currentUser = user;
  conversations = [];
  activeId = null;
  newDraft = "";
  $("#history-search").value = "";
  $("#announcer").textContent = "";
  clearTimeout(toastTimer);
  $("#toast").hidden = true;
  $("#toast").textContent = "";
  if (user) {
    // Anonymous history is left untouched; it is never assigned to an arbitrary account.
    const namespace = `andyai.user.${user.id}`;
    STORAGE_KEY = `${namespace}.conversations.v1`;
    ACTIVE_KEY = `${namespace}.active-conversation`;
    DRAFT_KEY = `${namespace}.new-draft`;
    conversations = loadConversations();
    const rememberedId = readStorage(ACTIVE_KEY);
    activeId = rememberedId === null ? conversations[0]?.id ?? null
      : conversations.find((chat) => chat.id === rememberedId)?.id ?? null;
    newDraft = (readStorage(DRAFT_KEY) || "").slice(0, 16000);
  }
  render();
  openSidebar(false);
  requestAnimationFrame(updateComposer);
});
document.addEventListener("andyai:logging-out", () => controller?.abort());
document.addEventListener("andyai:notice", (event) => toast(event.detail));
syncThemeButton();
render();
openSidebar(false);
const authentication = initializeAuth();

try {
  const response = await fetch("/api/config", { signal: AbortSignal.timeout(10000) });
  if (!response.ok) throw new Error("Configuration unavailable");
  const config = await response.json();
  configured = config.configured === true;
  const providerName = config.provider === "groq" ? "Groq" : "OpenAI";
  const modelNames = { "openai/gpt-oss-20b": "GPT OSS 20B", "openai/gpt-oss-120b": "GPT OSS 120B", "gpt-5-mini": "GPT-5 mini" };
  $("#model-name").textContent = modelNames[config.model] || config.model || "Assistant";
  $("#model-name").title = `${providerName} · ${config.model || "Assistant"}`;
  $("#api-key-name").textContent = config.provider === "groq" ? "GROQ_API_KEY" : "OPENAI_API_KEY";
  $("#connection-label").textContent = configured ? "Ready to chat" : "Setup needed";
  $("#connection").classList.toggle("ready", configured);
  $("#setup-notice").hidden = configured;
} catch {
  $("#connection-label").textContent = "Offline";
  $("#connection-notice").hidden = false;
}
updateComposer();
await authentication;
