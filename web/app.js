const byId = (id) => document.getElementById(id);
const loginForm = byId("login-form");
const loginStatus = byId("login-status");
const workspaceStatus = byId("workspace-status");
const folderList = byId("folder-list");
const fileList = byId("file-list");
const filePicker = byId("file-picker");
const uploadProgress = byId("upload-progress");
const progress = byId("progress");
const player = byId("player");
const playerVideo = byId("player-video");

let sessionToken = "";
let selectedFolder = null;
let folders = [];
let busy = false;
let pendingUpload = null;

function notice(element, message = "", isError = false) {
  element.textContent = message;
  element.dataset.error = String(isError);
}

function showLogin(message = "") {
  player.close();
  sessionToken = "";
  pendingUpload = null;
  byId("resume-upload").hidden = true;
  selectedFolder = null;
  folders = [];
  folderList.replaceChildren();
  fileList.replaceChildren();
  byId("folder-name").value = "";
  filePicker.value = "";
  byId("workspace").hidden = true;
  byId("account").hidden = true;
  byId("sign-in").hidden = false;
  notice(workspaceStatus);
  notice(loginStatus, message, Boolean(message));
  byId("username").focus();
}

function requestError(status, result) {
  const detail = result?.detail?.message ?? result?.detail;
  const message = typeof detail === "string" ? detail : `Request failed (${status}). Check your input and try again.`;
  return Object.assign(new Error(message), { status });
}

async function request(path, options = {}) {
  const headers = new Headers(options.headers);
  if (sessionToken) headers.set("Authorization", `Bearer ${sessionToken}`);
  let response;
  try {
    response = await fetch(path, { ...options, headers });
  } catch {
    throw new Error("Cannot reach HomeCloud. Check your connection and make sure the server is running.");
  }
  if (!response.ok) {
    const result = await response.json().catch(() => null);
    throw requestError(response.status, result);
  }
  return response;
}

async function runAction(action) {
  if (busy) return;
  busy = true;
  notice(sessionToken ? workspaceStatus : loginStatus);
  document.querySelectorAll("button").forEach((button) => { button.disabled = true; });
  try {
    await action();
  } catch (error) {
    if (error.status === 401 && sessionToken) {
      showLogin("Your session ended. Sign in again.");
    } else {
      notice(sessionToken ? workspaceStatus : loginStatus, error.message, true);
    }
  } finally {
    busy = false;
    document.querySelectorAll("button").forEach((button) => { button.disabled = false; });
  }
}

function folderLabel(folder) {
  return folder.name === "/" ? "My files" : folder.name;
}

async function selectFolder(folder) {
  const result = await request(`/files?${new URLSearchParams({ folder_id: folder.id })}`);
  const files = await result.json();
  selectedFolder = folder;
  byId("folder-title").textContent = folderLabel(folder);
  byId("file-count").textContent = `${files.length} ${files.length === 1 ? "file" : "files"}`;
  byId("delete-folder").hidden = folder.name === "/" || files.length > 0;
  byId("empty-folder").hidden = files.length > 0;
  renderFolders();
  renderFiles(files);
}

function renderFolders() {
  const buttons = folders.map((folder) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = folderLabel(folder);
    button.title = button.textContent;
    button.disabled = busy;
    if (selectedFolder?.id === folder.id) button.setAttribute("aria-current", "true");
    button.addEventListener("click", () => runAction(() => selectFolder(folder)));
    return button;
  });
  folderList.replaceChildren(...buttons);
}

function fileAction(label, file, handler) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = label;
  button.disabled = busy;
  button.setAttribute("aria-label", `${label} ${file.filename}`);
  button.addEventListener("click", handler);
  return button;
}

function openEditor(row, form, trigger) {
  const controls = row.querySelector(".actions");
  controls.hidden = true;
  row.append(form);
  form.querySelector('button[type="button"]').addEventListener("click", () => {
    form.remove();
    controls.hidden = false;
    trigger.focus();
  });
}

async function editFile(file, changes) {
  const response = await request(`/files/${encodeURIComponent(file.id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(changes),
  });
  return response.json();
}

function renderFiles(files) {
  const rows = files.map((file) => {
    const row = document.createElement("li");
    const filename = document.createElement("span");
    filename.dir = "auto";
    filename.textContent = file.filename;
    const extension = file.filename.match(/\.([a-z0-9]{1,5})$/i);
    const badge = document.createElement("small");
    badge.textContent = extension ? extension[1].toUpperCase() : "FILE";
    badge.setAttribute("aria-hidden", "true");
    const controls = document.createElement("div");
    controls.className = "actions";
    if (/\.(mp4|webm)$/i.test(file.filename)) {
      controls.append(fileAction("Play", file, () => runAction(() => openPlayer(file))));
    }
    const download = fileAction("Download", file, () => runAction(() => downloadFile(file)));
    const rename = fileAction("Rename", file, () => {
      const form = byId("rename-template").content.firstElementChild.cloneNode(true);
      const input = form.elements.filename;
      input.value = file.filename;
      openEditor(row, form, rename);
      input.focus();
      const dot = file.filename.lastIndexOf(".");
      input.setSelectionRange(0, dot > 0 ? dot : file.filename.length);
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        void runAction(async () => {
          const saved = await editFile(file, { filename: input.value });
          await selectFolder(selectedFolder);
          notice(workspaceStatus, `Saved as ${saved.filename}.`);
          byId("folder-title").focus();
        });
      });
    });
    const move = fileAction("Move", file, () => {
      const destinations = folders.filter((folder) => folder.id !== selectedFolder.id);
      if (!destinations.length) {
        notice(workspaceStatus, "Add a folder first, then choose Move.");
        byId("folder-name").focus();
        return;
      }
      const form = byId("move-template").content.firstElementChild.cloneNode(true);
      const select = form.elements.destination;
      for (const folder of destinations) select.add(new Option(folderLabel(folder), folder.id));
      openEditor(row, form, move);
      select.focus();
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        void runAction(async () => {
          const destination = destinations[select.selectedIndex];
          const saved = await editFile(file, { folder_id: destination.id });
          await selectFolder(destination);
          notice(workspaceStatus, `Moved to ${folderLabel(destination)} as ${saved.filename}.`);
          byId("folder-title").focus();
        });
      });
    });
    const remove = fileAction("Delete", file, () => {
      if (!window.confirm(`Permanently delete “${file.filename}”?`)) return;
      void runAction(async () => {
        await request(`/files/${encodeURIComponent(file.id)}`, { method: "DELETE" });
        await selectFolder(selectedFolder);
        notice(workspaceStatus, `Deleted ${file.filename}.`);
        byId("folder-title").focus();
      });
    });
    remove.className = "danger";
    controls.append(download, rename, move, remove);
    row.append(badge, filename, controls);
    return row;
  });
  fileList.replaceChildren(...rows);
}

async function loadFolders(folderId) {
  const response = await request("/folders");
  folders = await response.json();
  const folder = folders.find((item) => item.id === folderId) ?? folders.find((item) => item.name === "/");
  if (!folder) throw new Error("The account has no root folder.");
  await selectFolder(folder);
}

async function sendPendingUpload() {
  const pending = pendingUpload;
  const { file, folder } = pending;
  byId("resume-upload").hidden = true;
  uploadProgress.hidden = false;
  progress.value = 0;
  const label = byId("progress-label");
  label.textContent = `Preparing ${file.name}…`;
  try {
    if (!pending.transfer) {
      const response = await request("/transfers", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filename: file.name, size: file.size, folder_id: folder.id }),
      });
      pending.transfer = await response.json();
    }
    const path = `/transfers/${encodeURIComponent(pending.transfer.id)}`;
    const state = await (await request(path, { cache: "no-store" })).json();
    let offset = state.offset;
    while (offset < file.size) {
      progress.value = Math.floor(100 * offset / file.size);
      label.textContent = `${file.name} → ${folderLabel(folder)} · ${progress.value}%`;
      const end = Math.min(offset + pending.transfer.chunk_size, file.size);
      const part = await request(`${path}/chunks?offset=${offset}`, {
        method: "PUT", body: file.slice(offset, end),
      });
      offset = (await part.json()).offset;
    }
    progress.value = 100;
    label.textContent = `Saving ${file.name}…`;
    const saved = await (await request(`${path}/complete`, { method: "POST" })).json();
    pendingUpload = null;
    try {
      await selectFolder(folder);
    } catch (error) {
      if (error.status === 401) throw error;
      notice(workspaceStatus, `Uploaded ${saved.filename}. Refresh to reload the file list.`);
      return;
    }
    notice(workspaceStatus, `Uploaded ${saved.filename}.`);
  } catch (error) {
    if (pendingUpload && (!error.status || error.status === 409 || error.status >= 500)) {
      byId("resume-upload").textContent = `Retry upload · ${file.name} → ${folderLabel(folder)}`;
      byId("resume-upload").hidden = false;
      throw new Error(`${error.message} Keep this page open and retry to resume.`, { cause: error });
    } else {
      pendingUpload = null;
    }
    throw error;
  } finally {
    uploadProgress.hidden = true;
  }
}

async function downloadFile(file) {
  const response = await request(`/files/${encodeURIComponent(file.id)}`);
  const objectUrl = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = file.filename;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(objectUrl), 30_000);
}

async function openPlayer(file) {
  const path = `/files/${encodeURIComponent(file.id)}/playback`;
  await request(path, { method: "POST" });
  byId("player-title").textContent = file.filename;
  notice(byId("player-status"));
  player.showModal();
  playerVideo.src = path;
}

player.addEventListener("close", () => {
  playerVideo.removeAttribute("src");
  playerVideo.load();
});

playerVideo.addEventListener("error", () => {
  if (player.open) {
    notice(byId("player-status"), "Playback failed. Reopen the player or download the file.", true);
  }
});

loginForm.addEventListener("submit", (event) => {
  event.preventDefault();
  void runAction(async () => {
    const username = byId("username").value.trim();
    const password = byId("password").value;
    const response = await request("/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });
    const session = await response.json();
    sessionToken = session.access_token;
    loginForm.reset();
    byId("account-name").textContent = username;
    byId("sign-in").hidden = true;
    byId("account").hidden = false;
    byId("workspace").hidden = false;
    await loadFolders();
    byId("folder-title").focus();
  });
});

byId("sign-out").addEventListener("click", () => runAction(async () => {
  try {
    await request("/logout", { method: "POST" });
    showLogin();
  } catch (error) {
    showLogin(error.status === 401 ? "" : "Signed out here. The server did not confirm logout.");
  }
}));

byId("folder-form").addEventListener("submit", (event) => {
  event.preventDefault();
  void runAction(async () => {
    const input = byId("folder-name");
    const response = await request(`/folders?${new URLSearchParams({ name: input.value.trim() })}`, { method: "POST" });
    const folder = await response.json();
    input.value = "";
    await loadFolders(folder.id);
  });
});

byId("upload-button").addEventListener("click", () => filePicker.click());
byId("refresh").addEventListener("click", () => runAction(() => loadFolders(selectedFolder?.id)));
byId("delete-folder").addEventListener("click", () => {
  const folder = selectedFolder;
  if (!folder || folder.name === "/" || !window.confirm(`Delete the empty folder “${folder.name}”?`)) return;
  void runAction(async () => {
    await request(`/folders/${encodeURIComponent(folder.id)}`, { method: "DELETE" });
    await loadFolders();
    notice(workspaceStatus, `Deleted the folder ${folder.name}.`);
    byId("folder-title").focus();
  });
});
filePicker.addEventListener("change", () => {
  const [file] = filePicker.files;
  filePicker.value = "";
  if (!file || !selectedFolder) return;
  if (file.size > 100 * 1024 * 1024) {
    notice(workspaceStatus, "This file exceeds the 100 MiB upload limit. Choose a smaller file.", true);
    return;
  }
  if (pendingUpload && !window.confirm("Replace the interrupted upload with this file?")) return;
  pendingUpload = { file, folder: selectedFolder, transfer: null };
  void runAction(sendPendingUpload);
});

byId("resume-upload").addEventListener("click", () => runAction(sendPendingUpload));
