"use strict";

const form = document.getElementById("preferences");
const message = document.getElementById("message");
const save = document.getElementById("save");
const reload = document.getElementById("reload");
const token = document.querySelector('meta[name="mss-token"]').content;
let current = null;
let selected = new Set();
let saving = false;

function notify(text, error = false) {
  message.textContent = text;
  message.dataset.error = String(error);
}

function network() {
  return form.elements.network.value;
}

function updateCount() {
  document.getElementById("selection-count").textContent = `已选择 ${selected.size} 个渠道`;
  save.disabled = saving || !network() || !current;
}

function renderSources() {
  if (!current) return;
  const mode = network();
  document.getElementById("source-section").hidden = !mode;
  document.getElementById("network-note").textContent = mode === "china"
    ? "中国版按常识基线筛选；未做大陆现场实测。当前不可达或受验证阻断的动作会跳过。"
    : mode === "international" ? "国际版展示可勾选的补充渠道。实际检索取决于网络、平台权限和已选范围。" : "先选择网络模式，再选择渠道。";
  const allowed = new Set(current.groups.flatMap(group => group.sources)
    .filter(source => mode === "international" || source.network.china_allowed).map(source => source.id));
  selected = new Set([...selected].filter(id => allowed.has(id)));
  const container = document.getElementById("source-groups");
  container.replaceChildren();
  for (const group of current.groups) {
    const rows = group.sources.filter(source => allowed.has(source.id));
    if (group.id !== "general" && !rows.length) continue;
    const section = document.createElement(group.id === "general" ? "section" : "details");
    const title = document.createElement(group.id === "general" ? "h3" : "summary");
    title.textContent = `${group.name} · ${rows.length} 个渠道`;
    section.append(title);
    const grid = document.createElement("div");
    grid.className = "source-grid";
    for (const source of rows) {
      const label = document.createElement("label");
      label.className = "source";
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.value = source.id;
      checkbox.name = "source";
      checkbox.checked = selected.has(source.id);
      checkbox.addEventListener("change", () => {
        if (checkbox.checked) selected.add(source.id); else selected.delete(source.id);
        updateCount();
        notify("");
      });
      const copy = document.createElement("span");
      const name = document.createElement("span");
      name.className = "source-title";
      name.textContent = source.name;
      const hint = document.createElement("span");
      hint.className = "source-hint";
      hint.textContent = source.observation.summary || source.tags.join(" · ");
      copy.append(name, hint);
      label.append(checkbox, copy);
      grid.append(label);
    }
    section.append(grid);
    container.append(section);
  }
  updateCount();
}

async function load() {
  try {
    const response = await fetch("/api/state", {cache: "no-store"});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "无法载入配置");
    current = data;
    selected = new Set(data.selected_sources);
    if (data.network) form.elements.network.value = data.network;
    form.elements.routing.value = data.routing;
    reload.hidden = true;
    renderSources();
  } catch (error) {
    notify(error.message || "无法载入配置，请重试", true);
    reload.hidden = false;
  }
}

for (const radio of form.querySelectorAll('input[name="network"]')) {
  radio.addEventListener("change", () => {renderSources(); notify("");});
}
reload.addEventListener("click", load);
form.addEventListener("submit", async event => {
  event.preventDefault();
  if (!current || saving || !network()) return;
  const scenarios = ["general", ...current.groups.filter(group => group.id !== "general"
    && group.sources.some(source => selected.has(source.id))).map(group => group.id)];
  saving = true;
  updateCount();
  try {
    const response = await fetch("/api/save", {
      method: "POST", headers: {"Content-Type": "application/json", "X-MSS-Token": token},
      body: JSON.stringify({network: network(), routing: form.elements.routing.value,
        scenarios, sources: [...selected], revision: current.revision}),
    });
    const data = await response.json();
    if (!response.ok) {
      if (response.status === 409) reload.hidden = false;
      throw new Error(data.error || "保存失败，选择已保留");
    }
    current.revision = data.revision;
    notify(`已保存 ${data.selected_count} 个渠道。检索时先尝试公开访问，必要时再处理登录。`);
  } catch (error) {
    notify(error.message || "保存失败，选择已保留", true);
  } finally {
    saving = false;
    updateCount();
  }
});

load();
