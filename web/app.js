const byId = (id) => document.getElementById(id);
const loginForm = byId("login-form");
const loginStatus = byId("login-status");
const workspaceStatus = byId("workspace-status");
const folderList = byId("folder-list");
const fileList = byId("file-list");
const filePicker = byId("file-picker");
const uploadProgress = byId("upload-progress");
const progress = byId("progress");

let sessionToken = "";
let selectedFolder = null;
let folders = [];
let busy = false;

function notice(element, message = "", isError = false) {
  element.textContent = message;
  element.dataset.error = String(isError);
}

function showLogin(message = "") {
  sessionToken = "";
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
  const detail = typeof result?.detail === "string" ? result.detail : `Request failed (${status}).`;
  return Object.assign(new Error(detail), { status });
}

async function request(path, options = {}) {
  const headers = new Headers(options.headers);
  if (sessionToken) headers.set("Authorization", `Bearer ${sessionToken}`);
  const response = await fetch(path, { ...options, headers });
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
    filename.textContent = file.filename;
    const controls = document.createElement("div");
    controls.className = "actions";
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
    row.append(filename, controls);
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

function uploadFile(file, folder) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    // File.name carries the original basename, including its extension.
    const query = new URLSearchParams({ filename: file.name, folder_id: folder.id });
    xhr.open("POST", `/uploads?${query}`);
    xhr.setRequestHeader("Authorization", `Bearer ${sessionToken}`);
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.responseType = "json";
    xhr.upload.addEventListener("progress", (event) => {
      if (event.lengthComputable && event.total > 0) progress.value = Math.round(event.loaded / event.total * 100);
    });
    xhr.upload.addEventListener("load", () => notice(workspaceStatus, "Saving file…"));
    xhr.addEventListener("load", () => {
      if (xhr.status === 201) resolve(xhr.response);
      else reject(requestError(xhr.status, xhr.response));
    });
    xhr.addEventListener("error", () => reject(new Error("The upload lost its connection.")));
    xhr.addEventListener("abort", () => reject(new Error("Upload canceled.")));
    xhr.send(file);
  });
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
  void runAction(async () => {
    progress.value = 0;
    uploadProgress.hidden = false;
    notice(workspaceStatus, `Uploading ${file.name}…`);
    try {
      const saved = await uploadFile(file, selectedFolder);
      await selectFolder(selectedFolder);
      notice(workspaceStatus, `Uploaded ${saved.filename}.`);
    } finally {
      uploadProgress.hidden = true;
    }
  });
});
