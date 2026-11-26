"use strict";

const select = (id) => document.getElementById(id);
const transcript = select("transcript");
const requestInput = select("request");
const sendButton = select("send");
const workflowList = select("workflows");
const sessionKey = location.hash.slice(1) || sessionStorage.getItem("jarvis-session");
if (location.hash && sessionKey) {
  sessionStorage.setItem("jarvis-session", sessionKey);
  history.replaceState(null, "", location.pathname);
}

const actionLabels = {
  reply: "Conversation",
  system_status: "Check CPU and RAM",
  read_clipboard: "Explain clipboard",
  read_screen: "Explain screen",
  preview_sort: "Preview folder sort",
  sort_folder: "Organize folder",
  start_server: "Start dev server",
  stop_server: "Stop dev server",
  open_target: "Open app, file or page",
  open_clipboard_link: "Open clipboard link",
  focus_app: "Switch to app",
  minimize_app: "Minimize app",
  close_app: "Close app",
  volume: "Control volume",
  brightness: "Control brightness",
  media: "Control playback",
  battery_status: "Check battery",
  take_screenshot: "Take screenshot",
  web_search: "Search the web",
  youtube_search: "Search YouTube",
  youtube_channel: "Open YouTube channel",
  youtube_video: "Open YouTube video",
  youtube_result: "Open YouTube result",
  show_targets: "Show screen targets",
  pointer: "Click or drag",
  scroll: "Scroll the app",
  press_key: "Press a key",
  type_text: "Type or replace text",
  select_sentence: "Select last sentence",
  dictation: "Dictation",
  cancel: "Cancel",
  browser_control: "Control browser",
  fill_contact: "Fill contact details",
  find_file: "Find files",
  pick_file: "Choose file result",
  rename_file: "Rename file",
  move_file: "Move file",
  copy_file: "Copy file",
  undo_file: "Restore files",
  snap_window: "Position window",
  arrange_windows: "Arrange two windows",
  audio_output: "Switch audio output",
};
const statusLabels = {
  completed: "Completed",
  awaiting_approval: "Awaiting approval",
  declined: "Declined",
  error: "Error",
};

let session = null;
let pending = null;
let approvalControls = null;
let busy = false;

async function api(path, data) {
  const headers = { Authorization: `Bearer ${sessionKey ?? ""}` };
  const options = { headers };
  if (data !== undefined) {
    headers["Content-Type"] = "application/json";
    options.method = "POST";
    options.body = JSON.stringify(data);
  }
  const response = await fetch(path, options);
  const payload = await response.json();
  if (!response.ok) {
    const error = new Error(payload.error || "The local session could not handle this request.");
    error.status = response.status;
    throw error;
  }
  return payload;
}

function updateControls() {
  const locked = !session || busy || Boolean(pending);
  requestInput.disabled = locked;
  sendButton.disabled = locked || !requestInput.value.trim();
  workflowList.querySelectorAll("button").forEach((button) => { button.disabled = locked; });
  approvalControls?.querySelectorAll("button").forEach((button) => { button.disabled = busy; });

  const [state, label] = !session ? ["offline", "Disconnected"]
    : busy ? ["working", "Working"]
    : pending ? ["awaiting", "Awaiting approval"]
    : ["ready", "Session ready"];
  const sessionState = select("session-state");
  if (sessionState.textContent !== label) sessionState.textContent = label;
  select("connection").className = `connection ${state}`;
}

function message(speaker, text, style = "") {
  const item = document.createElement("article");
  item.className = `message ${speaker} ${style}`;
  const author = document.createElement("div");
  author.className = "speaker";
  author.textContent = speaker === "user" ? "You" : "Jarvis";
  const body = document.createElement("div");
  body.className = "bubble";
  body.textContent = text;
  item.append(author, body);
  transcript.append(item);
  transcript.scrollTop = transcript.scrollHeight;
  return body;
}

function field(id, value, row) {
  select(id).textContent = value ?? "";
  if (row) select(row).hidden = value === null || value === "";
}

function duration(ms) {
  if (ms === null) return null;
  return ms === 0 ? "< 0.1 ms" : `${ms.toFixed(1)} ms`;
}

function inspect(result) {
  select("empty-inspector").hidden = true;
  select("receipt").hidden = false;
  const status = select("result-state");
  status.className = `result-state ${result.status}`;
  status.textContent = statusLabels[result.status];
  field("result-action", actionLabels[result.action] ?? "Model routing");
  field("result-target", result.target, "target-row");
  field("result-routing", duration(result.routing_ms), "routing-row");
  field("result-execution", duration(result.action_ms), "execution-row");

  select("move-plan").hidden = result.moves.length === 0;
  select("moves").replaceChildren(...result.moves.map(([name, category]) => {
    const move = document.createElement("li");
    const source = document.createElement("strong");
    const destination = document.createElement("small");
    source.textContent = name;
    destination.textContent = `→ ${category}/`;
    move.append(source, destination);
    return move;
  }));
}

function render(result) {
  pending = result.approval_id ? result : null;
  approvalControls?.remove();
  approvalControls = null;
  const style = pending ? "proposal" : result.status === "error" ? "error" : "";
  const body = message("assistant", result.message, style);
  if (pending) {
    approvalControls = document.createElement("div");
    approvalControls.className = "approval-actions";
    for (const [label, approved] of [["Approve", true], ["Decline", false]]) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = approved ? "primary" : "secondary";
      button.textContent = label;
      button.addEventListener("click", () => answerApproval(approved));
      approvalControls.append(button);
    }
    body.append(approvalControls);
  } else if (result.action === "start_server" && result.status === "completed") {
    const url = result.message.match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0];
    if (url) {
      const link = document.createElement("a");
      link.className = "server-link";
      link.href = url;
      link.rel = "noopener noreferrer";
      link.target = "_blank";
      link.textContent = "Open local server ↗";
      body.append(link);
    }
  }
  inspect(result);
  transcript.scrollTop = transcript.scrollHeight;
}

async function runTurn(path, data) {
  busy = true;
  updateControls();
  try {
    render(await api(path, data));
  } catch (error) {
    message("assistant", error.message, "error");
    if (error.status === 409) {
      try {
        const current = await api("/api/session");
        if (current.pending) render(current.pending);
        else {
          pending = null;
          approvalControls?.remove();
          approvalControls = null;
          select("receipt").hidden = true;
          select("empty-inspector").hidden = false;
        }
      } catch (_) {
        // The session may have ended while the browser was open.
      }
    }
  } finally {
    busy = false;
    updateControls();
    if (pending) approvalControls?.querySelector(".secondary")?.focus();
    else requestInput.focus();
  }
}

function submit(text) {
  const request = text.trim();
  if (!request || !session || busy || pending) return;
  requestInput.value = "";
  message("user", request);
  return runTurn("/api/turn", { message: request });
}

function answerApproval(approved) {
  if (busy || !pending) return;
  return runTurn("/api/approval", { approval_id: pending.approval_id, approved });
}

function addWorkflows(group, entries) {
  if (entries.length === 0) return;
  const section = document.createElement("section");
  section.className = "workflow-group";
  const title = document.createElement("h3");
  title.textContent = group;
  section.append(title);
  for (const [icon, label, prompt] of entries) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "workflow";
    const mark = document.createElement("span");
    mark.className = "workflow-icon";
    mark.setAttribute("aria-hidden", "true");
    mark.textContent = icon;
    button.append(mark, label);
    button.addEventListener("click", () => submit(prompt));
    section.append(button);
  }
  workflowList.append(section);
}

async function connect() {
  try {
    session = await api("/api/session");
    select("runtime-mode").textContent = session.demo ? "Demo workspace" : "Local model";
    select("runtime-note").textContent = session.demo
      ? "Sample desktop data and a temporary inbox. The demo server runs on this machine."
      : "This session uses your configured desktop and local Ollama model.";
    select("model-label").textContent = session.model;

    addWorkflows("Desktop", [
      ["▣", "Explain screen", "Explain what is on the screen"],
      ["▤", "Explain clipboard", "Summarize my clipboard"],
      ["∿", "Check CPU and RAM", "How much CPU and RAM am I using?"],
    ]);
    const operations = [];
    if (session.folders.length) {
      const name = session.folders[0];
      operations.push(["◫", "Preview folder sort", `Preview sorting the ${name} folder`]);
      operations.push(["≡", "Organize files", `Organize the ${name} folder`]);
    }
    if (session.projects.length) {
      const name = session.projects[0];
      operations.push(["▶", "Start dev server", `Start the ${name} server`]);
      operations.push(["■", "Stop dev server", `Stop the ${name} server`]);
    }
    addWorkflows("Automation", operations);
    addWorkflows("Laptop", [
      ["♪", "Check volume", "Check the volume"],
      ["◉", "Check brightness", "Check the brightness"],
      ["▶", "Open YouTube", "Open YouTube"],
    ]);
    message("assistant", "Choose a workflow or describe a task. You can inspect the selected action and approve changes to files or a server launch.");
    if (session.pending) render(session.pending);
  } catch (error) {
    message("assistant", error.message, "error");
  }
  updateControls();
}

select("composer").addEventListener("submit", (event) => {
  event.preventDefault();
  submit(requestInput.value);
});
requestInput.addEventListener("input", updateControls);
requestInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    submit(requestInput.value);
  }
});
connect();
