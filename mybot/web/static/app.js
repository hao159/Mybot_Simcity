"use strict";
// Server text only ever reaches the page through textContent / value, never as HTML.

const $ = (id) => document.getElementById(id);
const clone = (v) => JSON.parse(JSON.stringify(v));
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const nf = new Intl.NumberFormat("vi-VN");

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith("data-") || key.startsWith("aria-") || key === "for") node.setAttribute(key, value);
    else node[key] = value;
  }
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"), use = document.createElementNS(svg.namespaceURI, "use");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", `/static/icons.svg#${name}`);
  svg.append(use);
  return svg;
}

const STATE = {
  idle: "Đang nghỉ", starting: "Đang khởi động", running: "Đang chạy", paused: "Tạm dừng",
  stopping: "Đang kết thúc", safe_stopped: "Đã dừng an toàn", offline: "Mất kết nối",
};
const FLOW = {
  general: "Thu tài nguyên, xin quân, nâng tường", army: "Huấn luyện quân", attack: "Tấn công",
  clan_games: "Clan Games", clan_capital: "Thủ phủ Clan", multi_village: "Đổi làng", rewards: "Nhận quà sự kiện", builder: "Làng phụ",
};
const FLOW_SHORT = {
  general: "Việc trong làng", army: "Quân đội", attack: "Tấn công", clan_games: "Clan Games",
  clan_capital: "Thủ phủ Clan", multi_village: "Chuyển làng", rewards: "Quà sự kiện", builder: "Làng phụ",
};
const SCREEN = {
  home: "Làng chính", battle_menu: "Menu tấn công", army: "Quân đội", events: "Sự kiện", profile: "Hồ sơ",
  settings: "Cài đặt game", exit_dialog: "Hộp thoại thoát game", scout: "Xem làng đối thủ", battle: "Đang đánh",
  battle_end: "Kết quả trận", surrender_dialog: "Hộp thoại đầu hàng", searching: "Đang tìm đối thủ",
  switch_id: "Đổi Supercell ID", connection_lost: "Mất kết nối mạng", another_device: "Có thiết bị khác đang chơi",
  clan_games: "Clan Games", capital_map: "Bản đồ Thủ phủ", raid_map: "Bản đồ đột kích", raid_army: "Quân đột kích",
  raid_field: "Trận đột kích", raid_end: "Kết quả đột kích", loading: "Đang tải",
  builder_home: "Làng phụ", builder_menu: "Menu đánh làng phụ", builder_searching: "Đang tìm đối thủ làng phụ",
  builder_battle: "Trận làng phụ", builder_end: "Kết quả trận làng phụ", builder_bonus: "Thưởng sao làng phụ",
  elixir_cart: "Xe dầu", free_boost: "Tháp đồng hồ", welcome_back: "Chào mừng trở lại", storage_full: "Kho vật phẩm đầy", idle_out: "Bị ngắt vì để yên quá lâu",
};
const STAT = {
  attacks: "Trận đánh", stars: "Sao", gold: "Vàng", elixir: "Tiên dược", dark: "Hắc ám", walls: "Tường",
  builder_attacks: "Trận làng phụ", builder_gold: "Vàng làng phụ",
};

const app = {
  tab: "overview", instance: "", statuses: {}, instances: [], job: {}, villages: {}, online: false, schema: null,
  global: null, profiles: [], draftGlobal: null, drafts: {}, village: null, errors: {}, logs: [],
  get status() { return this.statuses[this.instance] || { state: "idle", instance: this.instance }; },  // of the BlueStacks being looked at
};

// ---------- server ----------
class ApiError extends Error {
  constructor(message, errors = []) { super(message); this.errors = errors; }
}

async function call(method, path, body) {
  let res;
  try {
    res = await fetch(path, {
      method, headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch { throw new ApiError("Không liên lạc được với MyBot. Kiểm tra cửa sổ chạy bot."); }
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new ApiError(data.error || `Máy chủ báo lỗi ${res.status}. Xem cửa sổ chạy bot để biết chi tiết.`, data.errors);
  }
  return res;
}
const json = async (...args) => (await call(...args)).json();

let toastTimer;
function toast(message, bad = false) {
  $("toast").textContent = message;
  $("toast").classList.toggle("bad", bad);
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, bad ? 9000 : 3500);
}

async function busy(button, work) {
  button.disabled = true;
  try { return await work(); }
  catch (err) { toast(err.message, true); }
  finally { button.disabled = false; }
}

// ---------- drafts ----------
const getPath = (obj, path) => path.split(".").reduce((o, k) => o?.[k], obj);
function setPath(obj, path, value) {
  const keys = path.split("."), last = keys.pop();
  keys.reduce((o, k) => o[k], obj)[last] = value;
}
const savedProfile = (id) => app.profiles.find((p) => p.id === id);
const docOf = (doc) => (doc === "global" ? app.draftGlobal : app.drafts[doc]);
const savedOf = (doc) => (doc === "global" ? app.global : savedProfile(doc));
const dirtyDocs = () => ["global", ...app.profiles.map((p) => p.id)].filter((d) => !same(docOf(d), savedOf(d)));

function adopt(global, profiles, keepDrafts) {
  const dirty = keepDrafts && app.global ? dirtyDocs() : [];
  const old = { global: app.draftGlobal, ...app.drafts };
  app.global = global;
  app.profiles = profiles;
  app.draftGlobal = dirty.includes("global") ? old.global : clone(global);
  app.drafts = Object.fromEntries(profiles.map((p) => [p.id, dirty.includes(p.id) ? old[p.id] : clone(p)]));
  const ids = profiles.map((p) => p.id);
  if (!ids.includes(app.draftGlobal.active_profile)) app.draftGlobal.active_profile = global.active_profile;
  if (!ids.includes(app.village)) app.village = ids.includes(global.active_profile) ? global.active_profile : ids[0];
  if (!machines().includes(app.instance)) app.instance = machines()[0];
  renderForms();
}

async function reload(keepDrafts = true) {
  const [global, profiles, found] = await Promise.all([json("GET", "/api/settings"), json("GET", "/api/profiles"), json("GET", "/api/instances")]);
  app.instances = found.instances;
  app.job = found.job;
  adopt(global, profiles, keepDrafts);
}

async function saveAll() {
  app.errors = {};
  let failed = null;
  for (const doc of dirtyDocs()) {
    try {
      const sent = clone(docOf(doc));
      const saved = doc === "global" ? await json("PUT", "/api/settings", sent) : await json("PUT", `/api/profiles/${doc}`, sent);
      if (doc === "global") { app.global = saved; if (same(app.draftGlobal, sent)) app.draftGlobal = clone(saved); }
      else {
        app.profiles = app.profiles.map((p) => (p.id === doc ? saved : p));
        if (same(app.drafts[doc], sent)) app.drafts[doc] = clone(saved);
      }
    } catch (err) {
      failed = failed || err;
      for (const e of err.errors || []) app.errors[`${doc}:${e.field}`] = e.message;
    }
  }
  renderForms();
  if (failed) { showFirstError(); toast(failed.message, true); return false; }
  toast("Đã lưu thay đổi.");
  return true;
}

function showFirstError() {
  const key = Object.keys(app.errors)[0];
  if (!key) return;
  const at = key.indexOf(":"), doc = key.slice(0, at);
  if (doc !== "global" && doc !== app.village) { app.village = doc; renderForms(); }
  const node = [...document.querySelectorAll("[data-key]")].find((n) => n.dataset.key === key);
  if (!node) return;
  showTab(node.closest("section").id.slice(4));
  node.focus();
}

// ---------- forms ----------
const VS = "settings.";
const FORMS = {
  loot: [
    { path: VS + "gold_threshold", label: "Vàng", type: "int" },
    { path: VS + "elixir_threshold", label: "Tiên dược", type: "int" },
    { path: VS + "dark_elixir_threshold", label: "Tiên dược hắc ám", type: "int" },
    { path: VS + "loot_rule", label: "Cách xét mục tiêu", type: "select", options: [["any", "Chỉ cần một loại đạt mức"], ["all", "Tất cả các loại phải đạt mức"]],
      hint: "Đặt mức 0 để bỏ qua một loại tài nguyên." },
    { path: VS + "dead_base_only", label: "Chỉ đánh nhà chết", type: "bool",
      hint: "Trụ hết đạn (Inferno tắt lửa, đại bàng gục đầu), hoặc thợ ngủ hết mà máy bơm đầy và vàng dầu nhiều. Vẫn phải đạt mức tài nguyên ở trên." },
    { path: VS + "max_searches", label: "Số lần tìm tối đa", type: "int", hint: "Hết số lần này mà chưa gặp làng đạt mức thì bot bỏ lượt đánh." },
  ],
  wall: [
    { path: VS + "upgrade_wall", label: "Tự nâng tường khi dư tài nguyên", type: "bool" },
    { path: VS + "wall_level", label: "Nâng tường đang ở cấp", type: "range", when: "upgrade_wall", hint: "Cấp hiện tại của tường. Chọn 14 thì bot tìm tường cấp 14 để nâng lên 15." },
    { path: VS + "wall_gold_threshold", label: "Nâng khi vàng đạt", type: "int", when: "upgrade_wall" },
    { path: VS + "wall_elixir_threshold", label: "Nâng khi tiên dược đạt", type: "int", when: "upgrade_wall" },
  ],
  misc: [
    { path: VS + "request_troops", label: "Xin quân trong Clan", type: "bool" },
    { path: VS + "event_rewards", label: "Tự nhận quà sự kiện", type: "bool",
      hint: "Chỉ nhận quà miễn phí có chữ Claim. Ô phải chọn 1 trong 2 món thì chừa lại cho bạn chọn." },
    { path: VS + "event_hours", label: "Kiểm tra quà sau mỗi (giờ)", type: "int", when: "event_rewards" },
    { path: VS + "enable_stats", label: "Ghi thống kê cho làng này", type: "bool" },
  ],
  attack: [
    { path: VS + "attack_enabled", label: "Tự tấn công", type: "bool" },
    { path: VS + "end_battle_early", label: "Hết cái để cướp thì rời trận", type: "bool", when: "attack_enabled",
      hint: "Rời khi đã được 50% và cướp gần hết vàng, dầu, hoặc khi 25 giây không phá thêm được gì (hết quân)." },
    { path: VS + "stop_when_gold_full", label: "Kho vàng đầy thì thôi đánh", type: "bool", when: "attack_enabled",
      hint: "Bot không mua lính, không đi đánh nữa rồi tự dừng. Khi chạy luân phiên thì chuyển sang làng khác." },
    { path: VS + "attack", label: "Chiến thuật", type: "select", when: "attack_enabled",
      options: [["Dragon_Attack", "Rồng"], ["ElectroDragon_Attack", "Rồng Điện"], ["Goblin_Attack", "Goblin cướp kho"]],
      hint: "Goblin: tìm nhà có nhiều mỏ, máy bơm, kho ở vòng ngoài; kho sau tường thì ném phép Nhảy lên tường. Dùng Goblin tàng hình nếu đang còn hạn, hết hạn thì dùng Goblin thường." },
    { path: VS + "goblin_renew", label: "Tự gia hạn Goblin tàng hình", type: "bool", when: (p) => p.settings.attack_enabled && p.settings.attack === "Goblin_Attack",
      hint: "Tốn 25.000 dầu đen cho mỗi 3 ngày. Không bao giờ dùng gem hay Super Potion." },
  ],
  train: [
    { path: VS + "train_mode", label: "Cách huấn luyện", type: "select", options: [["smart", "Smart Train"], ["quick", "Quick Train"]],
      hint: "Smart Train tự xóa đội hình khác và mua đủ combo của chiến thuật (Rồng hoặc Rồng Điện + Bóng, 4 Cuồng nộ, 3 Đóng băng; hoặc toàn Goblin, 4 Nhảy, 3 Đóng băng). Quick Train dùng đội hình đã lưu trong game (Army 1 đến 6)." },
    { path: VS + "quick_slot", label: "Đội hình Quick Train", type: "range", when: (p) => p.settings.train_mode === "quick" },
  ],
  builder: [
    { path: VS + "builder_base", label: "Tự sang làng phụ", type: "bool",
      hint: "Bot đi thuyền sang, thu vàng, dầu, gem từ mỏ và xe dầu, bật tăng tốc miễn phí của tháp đồng hồ, đánh rồi về làng chính." },
    { path: VS + "builder_attacks", label: "Số trận mỗi lần sang", type: "int", when: "builder_base",
      hint: "0 là chỉ thu tài nguyên. Bot dùng đội quân bạn đã xếp sẵn trong game và thả hết ở góc bản đồ xa nhà địch nhất, hợp với Phù thủy bóng đêm." },
    { path: VS + "builder_star_only", label: "Hết thưởng sao thì thôi đánh", type: "bool", when: "builder_base" },
    { path: VS + "builder_mins", label: "Sang lại sau mỗi (phút)", type: "int", when: "builder_base" },
  ],
  games: [{ path: VS + "enable_clan_games", label: "Tự làm Clan Games", type: "bool",
    hint: "Bot đọc mô tả từng nhiệm vụ, nhận cái nhiều điểm nhất so với thời gian phải đánh, rồi tự đánh để làm. Nhiệm vụ đòi lính hay phép riêng thì bot dùng combo rồng, bớt bóng để thêm lính đó." }],
  capital: [
    { path: VS + "enable_clan_capital", label: "Tự đánh Thủ phủ Clan", type: "bool" },
    { path: VS + "capital_hall_level", label: "Cấp Capital Hall", type: "range", when: "enable_clan_capital" },
  ],
  multi: [
    { doc: "global", path: "multi_village", label: "Chạy lần lượt các làng đang bật", type: "bool" },
    { doc: "global", path: "multi_interval_mins", label: "Số phút mỗi làng", type: "int", when: (g) => g.multi_village },
    { doc: "global", path: "active_profile", label: "Làng chạy khi không luân phiên", type: "select",
      options: () => app.profiles.map((p) => [p.id, p.label]), when: (g) => !g.multi_village },
  ],
  device: [
    { doc: "global", path: "serial", label: "Địa chỉ giả lập (serial)", type: "text", hint: "Ví dụ 127.0.0.1:5556. Giả lập phải đặt màn hình 1600x900." },
    { doc: "global", path: "adb_path", label: "Đường dẫn adb.exe", type: "text", wide: true },
    { doc: "global", path: "adb_server_port", label: "Cổng ADB riêng của bot", type: "int", plain: true, hint: "Giữ khác 5037 để không đụng phần mềm khác đang dùng ADB." },
    { doc: "global", path: "game_package", label: "Tên gói game", type: "text", wide: true },
  ],
  pace: [
    { doc: "global", path: "loop_delay_secs", label: "Số giây nghỉ giữa hai vòng", type: "int" },
    { doc: "global", path: "max_cycles", label: "Số vòng tối đa", type: "int", hint: "0 nghĩa là chạy đến khi bấm Kết thúc." },
  ],
  update: [
    { doc: "global", path: "auto_update", label: "Tự cài bản mới khi không làng nào đang chạy", type: "bool", hint: "Tắt thì MyBot chỉ báo, bấm Cập nhật mới cài." },
  ],
};
const VILLAGE_FIELDS = [
  { path: "label", label: "Tên làng", type: "text" },
  { path: "player_tag", label: "Tag người chơi", type: "text", hint: "Ví dụ #2ABC9Y8", upper: true },
  { path: "account_name", label: "Tên trong Supercell ID", type: "text", hint: "Đúng như trong danh sách đổi tài khoản." },
];

function limits(doc, path) {
  const field = path.split(".").pop();
  if (doc === "global") return app.schema.global.properties[field];
  return (path.startsWith(VS) ? app.schema.profile.$defs.VillageSettings : app.schema.profile).properties[field];
}
const parseInt10 = (text) => {
  const digits = text.trim().replace(/[.,\s]/g, "");
  return /^-?\d{1,15}$/.test(digits) ? Number(digits) : text.trim();
};
const showInt = (f, v) => (typeof v === "number" && !f.plain ? nf.format(v) : String(v ?? ""));

let refreshers = [];
function buildField(f, doc) {
  const key = `${doc}:${f.path}`, id = `f-${key}`, value = getPath(docOf(doc), f.path);
  let input;
  if (f.type === "bool") input = el("input", { type: "checkbox", checked: value });
  else if (f.type === "select" || f.type === "range") {
    const { minimum, maximum } = f.type === "range" ? limits(doc, f.path) : {};
    const options = f.type === "range"
      ? Array.from({ length: maximum - minimum + 1 }, (_, i) => [minimum + i, String(minimum + i)])
      : typeof f.options === "function" ? f.options() : f.options;
    input = el("select", {}, ...options.map(([v, text]) => el("option", { value: v, textContent: text })));
    input.value = value;
  } else {
    input = el("input", { type: "text", autocomplete: "off", spellcheck: false, value: f.type === "int" ? showInt(f, value) : value });
    if (f.type === "int") { input.inputMode = "numeric"; input.classList.add("number"); }
    if (f.wide) input.classList.add("wide");
  }
  input.id = id;
  input.dataset.key = key;
  const error = el("p", { className: "error", id: `${id}-error`, hidden: true });
  const hint = f.hint ? el("p", { className: "hint", id: `${id}-hint`, textContent: f.hint }) : null;
  input.setAttribute("aria-describedby", [hint?.id, error.id].filter(Boolean).join(" "));

  input.addEventListener(f.type === "bool" || input.tagName === "SELECT" ? "change" : "input", () => {
    const next = f.type === "bool" ? input.checked : f.type === "range" ? Number(input.value)
      : f.type === "int" ? parseInt10(input.value) : f.upper ? input.value.trim().toUpperCase() : input.value;
    setPath(docOf(doc), f.path, next);
    delete app.errors[key];
    refresh();
  });
  if (f.type === "int") input.addEventListener("blur", () => { input.value = showInt(f, getPath(docOf(doc), f.path)); });

  const label = f.type === "bool" ? el("label", { className: "check", for: id }, input, el("span", { textContent: f.label }))
    : el("label", { for: id, textContent: f.label });
  const row = el("div", { className: f.type === "bool" ? "field toggle" : "field" }, label, f.type === "bool" ? null : input, hint, error);

  refreshers.push(() => {
    const draft = docOf(doc);
    if (!draft) return;
    row.classList.toggle("changed", !same(getPath(draft, f.path), getPath(savedOf(doc), f.path)));
    if (f.when) input.disabled = !(typeof f.when === "string" ? draft.settings[f.when] : f.when(draft));
    const message = app.errors[key];
    error.hidden = !message;
    error.textContent = message || "";
    input.setAttribute("aria-invalid", message ? "true" : "false");
  });
  return row;
}

function renderForms() {
  if (!app.global || !app.schema || !app.village) return;
  refreshers = [];
  for (const node of document.querySelectorAll("[data-form]")) {
    node.replaceChildren(...FORMS[node.dataset.form].map((f) => buildField(f, f.doc || app.village)));
  }
  $("village-pick").replaceChildren(...app.profiles.map((p) => el("option", { value: p.id, textContent: p.label })));
  $("village-pick").value = app.village;
  $("villages").replaceChildren(...app.profiles.map(buildVillage));
  loadVillages();
  renderJob();
  renderSwitches();
  renderQuick();
  renderTasks();
  refresh();
  renderStatus();
}

// ---------- several BlueStacks ----------
const machines = () => [...new Set(app.profiles.map((p) => p.instance))].sort();  // those with a village; "" is the one in the settings
const machineOf = (name) => app.instances.find((i) => (name ? i.name === name : i.main));
const machineLabel = (name) => machineOf(name)?.label || name || "BlueStacks chính";
const villagesOn = (name) => app.profiles.filter((p) => p.instance === name);
const nextVillage = (name = app.instance) => villagesOn(name).find((p) => p.id === app.global?.active_profile)
  || villagesOn(name).find((p) => p.enabled) || villagesOn(name)[0];
const resting = (s) => !s || ["idle", "safe_stopped"].includes(s.state);
function renderFleet() {
  const names = machines();
  $("fleet").hidden = names.length < 2;
  if (names.length < 2) return;
  const keep = $("rail").contains(document.activeElement) ? app.instance : null;
  $("rail").replaceChildren(...names.map((name) => {
    const s = app.statuses[name], state = app.online ? s?.state || "idle" : "offline";
    const who = savedProfile(s?.profile_id && !resting(s) ? s.profile_id : nextVillage(name)?.id);
    const b = el("button", { type: "button", className: "machine", "aria-pressed": String(name === app.instance) },
      el("strong", { textContent: villagesOn(name).length > 1 ? villagesOn(name).map((p) => p.label).join(", ") : who?.label || name }),
      el("span", { className: "chip", "data-state": state, textContent: STATE[state] || state }),
      el("small", { textContent: s?.state === "safe_stopped" ? s.reason : !resting(s) && s.activity || machineLabel(name) }));
    b.addEventListener("click", () => selectMachine(name));
    return b;
  }));
  if (keep !== null) $("rail").querySelector("[aria-pressed=true]")?.focus();
  $("start-all").disabled = !app.online || !names.some((n) => resting(app.statuses[n]));
  $("end-all").disabled = !app.online || names.every((n) => resting(app.statuses[n]));
}
function selectMachine(name) {
  app.instance = name;
  $("shot").hidden = true;
  $("shot-empty").hidden = false;
  $("shot-caption").textContent = "";
  renderSwitches();
  renderQuick();
  renderStatus();
  takeShot();
}
function renderJob() {
  const { state, text } = app.job, node = $("job");
  node.hidden = !state;
  node.className = state === "failed" ? "notice bad" : "notice";
  node.textContent = state === "running" ? `${text}…` : text;
  for (const b of document.querySelectorAll("[data-new-machine]")) b.disabled = state === "running";
}

const INFO = [
  ["town_hall", "Nhà chính cấp"], ["level", "Cấp người chơi"], ["gold", "Vàng"], ["elixir", "Tiên dược"], ["dark", "Hắc ám"],
  ["gems", "Gem"], ["builders", "Thợ rảnh"], ["lab", "Phòng nghiên cứu rảnh"],
];
function infoRows(info) {
  const get = (key) => info[key]?.value;
  return INFO.map(([key, label]) => {
    let text = get(key) === undefined ? null : nf.format(get(key));
    if (key === "gold" && get("gold_full")) text = `${text} (đầy)`;
    if (get(`${key}_total`) !== undefined) text = `${get(`${key}_free`)}/${get(`${key}_total`)}`;
    return text === null ? null : el("div", {}, el("dt", { textContent: label }), el("dd", { textContent: text }));
  }).filter(Boolean);
}
const infoTime = (info) => Object.values(info).map((v) => v.at).sort().at(-1);
// Always visible: the village being played, or the one that Start would play. Laid out like the game's own HUD.
const HUD = [["gold", "Vàng"], ["elixir", "Tiên dược"], ["dark", "Hắc ám"], ["gems", "Gem"], ["builders", "Thợ rảnh"], ["lab", "Nghiên cứu rảnh"]];
function renderStrip() {
  const id = target(), info = app.villages[id] || {};
  const get = (key) => info[key]?.value;
  $("strip").hidden = !savedProfile(id);
  if (!savedProfile(id)) return;
  const label = savedProfile(id).label, hall = get("town_hall");
  const who = el("div", { className: "who" }, el("span", { className: "hall", title: "Cấp nhà chính", textContent: hall ?? "?" }),
    el("div", {}, el("strong", { textContent: get("name") || label }), el("span", { textContent: [get("name") ? label : "",
      hall ? `nhà chính ${hall}` : "", get("level") ? `cấp ${get("level")}` : ""].filter(Boolean).join(", ") || "Bấm Đọc làng để lấy thông tin" })));
  const bars = HUD.map(([key, name]) => {
    const pair = get(`${key}_total`) !== undefined, value = pair ? `${get(`${key}_free`)}/${get(`${key}_total`)}` : get(key);
    if (value === undefined) return null;
    const full = key === "gold" && get("gold_full");
    return el("div", { className: full ? "bar full" : "bar", "data-key": key, title: name }, el("dt", { textContent: name }),
      el("dd", { textContent: pair ? value : nf.format(value) }), full ? el("em", { textContent: "đầy" }) : null, icon(key));
  }).filter(Boolean);
  const at = infoTime(info);
  $("strip").replaceChildren(who, el("dl", {}, ...bars));
  $("strip").title = at ? `Cập nhật lúc ${when(at)}` : "";
}
function fillInfo(node, info) {
  const rows = infoRows(info), at = infoTime(info);
  node.replaceChildren(...(rows.length ? [el("dl", {}, ...rows), info.tag ? el("p", { className: "hint", textContent: `Tag đọc từ game: ${info.tag.value}` }) : "", el("p", { className: "hint", textContent: `Cập nhật lúc ${when(at)}` })]
    : [el("p", { className: "hint", textContent: "Chưa có thông tin làng. Bot tự ghi mỗi vòng, hoặc bấm Đọc từ game." })]));
}
async function loadVillages() {
  try {
    const all = app.villages = await json("GET", "/api/villages");
    renderStrip();
    for (const [id, info] of Object.entries(all)) { const node = document.getElementById(`info-${id}`); if (node) fillInfo(node, info); }
  } catch (err) { toast(err.message, true); }
}

function buildVillage(p) {
  const info = el("div", { className: "info", id: `info-${p.id}` });
  const read = el("button", { type: "button", className: "plain", textContent: "Đọc từ game" });
  read.addEventListener("click", () => {
    if (!confirm(`Game có đang mở đúng tài khoản của “${p.label}” không? Thông tin đọc được sẽ lưu vào làng này.`)) return;
    busy(read, async () => { await json("POST", `/api/villages/${p.id}/read`); await loadVillages(); toast(`Đã đọc thông tin ${p.label}.`); });
  });
  const remove = el("button", { type: "button", className: "plain danger", textContent: "Xoá làng" });
  remove.addEventListener("click", () => {
    if (!confirm(`Xoá “${p.label}” cùng cài đặt của làng? Tài khoản trong game không bị ảnh hưởng.`)) return;
    busy(remove, async () => {
      await json("DELETE", `/api/profiles/${p.id}`);
      await reload();
      toast(`Đã xoá ${p.label}.`);
    });
  });
  const alone = villagesOn(p.instance).length === 1;
  const own = alone ? null : el("button", { type: "button", className: "plain", "data-new-machine": p.id, textContent: "Tạo BlueStacks riêng" });
  own?.addEventListener("click", () => {
    if (!confirm(`Tạo BlueStacks riêng cho “${p.label}”? Mọi BlueStacks đang mở sẽ bị đóng, việc này mất vài phút.`)) return;
    busy(own, async () => { app.job = (await json("POST", "/api/instances", { profile_id: p.id })).job; }).finally(renderJob);
  });
  return el("li", {}, info, ...VILLAGE_FIELDS.map((f) => buildField(f, p.id)),
    buildField({ path: "instance", label: "Chạy trên", type: "select", options: machineOptions(p.instance) }, p.id),
    el("div", { className: "foot" }, alone ? null : buildField({ path: "enabled", label: "Cho làng này tham gia luân phiên", type: "bool" }, p.id), own, read, remove));
}
function machineOptions(current) {
  const all = [["", machineLabel("")], ...app.instances.filter((i) => !i.main).map((i) => [i.name, i.label])];
  return all.some(([name]) => name === current) ? all : [...all, [current, `${current} (không còn)`]];
}

function renderTasks() {
  const settings = app.drafts[app.village].settings, known = app.schema.clan_games_kinds;
  // Ids this version no longer knows stay visible so they can be unticked.
  const ids = [...Object.keys(known), ...settings.clan_games_kinds.filter((t) => !(t in known))];
  $("tasks").replaceChildren(...ids.map((task) => {
    const box = el("input", { type: "checkbox", checked: settings.clan_games_kinds.includes(task) });
    box.addEventListener("change", () => {
      const others = settings.clan_games_kinds.filter((t) => t !== task);
      const saved = savedProfile(app.village).settings.clan_games_kinds;
      const next = box.checked ? [...others, task] : others;
      // Ticking back to what was saved must not count as a change of order.
      settings.clan_games_kinds = same([...next].sort(), [...saved].sort()) ? [...saved] : next;
      refresh();
    });
    return el("li", {}, el("label", { className: "check" }, box, el("span", { textContent: known[task] || task })));
  }));
}

function refresh() {
  for (const run of refreshers) run();
  $("task-count").textContent = `Đã chọn ${app.drafts[app.village].settings.clan_games_kinds.length} loại.`;
  const dirty = dirtyDocs();
  $("savebar").hidden = !dirty.length;
  if (dirty.length) {
    const names = dirty.map((d) => (d === "global" ? "cài đặt chung của bot" : savedProfile(d).label));
    const live = !["idle", "safe_stopped"].includes(app.status.state);
    const effect = !live ? "" : needsRestart() ? " Bot chỉ nhận thay đổi này ở lần Bắt đầu tới." : " Bot nhận thay đổi từ vòng sau.";
    $("save-text").textContent = `Chưa lưu: ${names.join(", ")}.${effect}`;
  }
}
// The runner fixes these for the whole run; everything else is read again every cycle.
const needsRestart = () => ["multi_village", "active_profile", "serial", "adb_path", "adb_server_port", "game_package"]
  .some((key) => app.draftGlobal[key] !== app.global[key]);

// ---------- status ----------
function renderStatus() {
  const s = app.status, state = app.online ? s.state : "offline";
  const stopped = s.state === "idle" || s.state === "safe_stopped";
  $("offline").hidden = app.online || !app.schema;
  $("deck").dataset.state = $("mini-state").dataset.state = state;
  $("state-title").textContent = $("mini-state").textContent = STATE[state] || state;
  $("state-reason").hidden = !(s.state === "safe_stopped" && s.reason);
  if ($("state-reason").textContent !== (s.reason || "")) $("state-reason").textContent = s.reason || "";

  const name = (id) => savedProfile(id)?.label || id;
  const detail = [];
  if (!app.online) detail.push("Chưa biết bot đang làm gì.");
  else if (s.state === "safe_stopped") detail.push("Bot không chạm vào game nữa. Xem ảnh trong Nhật ký, xử lý trong game rồi bấm Bắt đầu.");
  else if (stopped && app.global) {
    if (s.reason) detail.push(`${s.reason}.`);
    const on = villagesOn(app.instance).filter((p) => p.enabled).length;
    detail.push(app.global.multi_village && on > 1 ? `Sẽ chạy luân phiên ${on} làng, mỗi làng ${app.global.multi_interval_mins} phút.`
      : `Sẽ chạy: ${nextVillage()?.label}.`);
  } else {
    if (s.profile_id) detail.push(`${name(s.profile_id)}.`);
    if (s.flow) detail.push(`${FLOW[s.flow] || s.flow}.`);
    if (s.cycle) detail.push(`Vòng ${s.cycle}.`);
    if (s.started_at) detail.push(`Bắt đầu lúc ${when(s.started_at)}.`);
  }
  $("state-detail").textContent = detail.join(" ");
  renderNow();
  renderFleet();

  $("btn-start").disabled = !app.online || !stopped;
  $("btn-pause").disabled = !app.online || !["running", "paused"].includes(s.state);
  $("btn-pause").querySelector("span").textContent = s.state === "paused" ? "Tiếp tục" : "Tạm dừng";
  $("btn-pause").querySelector("use").setAttribute("href", `/static/icons.svg#${s.state === "paused" ? "play" : "pause"}`);
  $("btn-end").disabled = !app.online || stopped || s.state === "stopping";
  renderStrip();
  for (const b of document.querySelectorAll("[data-action]")) b.disabled = !app.online || !stopped;
  $("mini-end").hidden = $("btn-end").disabled || app.tab === "overview";
}

function renderNow() {
  const s = app.status;
  $("now").hidden = !app.online || ["idle", "safe_stopped"].includes(s.state);
  if ($("now").hidden) return;
  $("now").dataset.state = s.state;
  const job = s.action && document.querySelector(`[data-action="${s.action}"] span`)?.textContent;
  $("now-flow").textContent = s.state === "running" && (FLOW_SHORT[s.flow] || job) || STATE[s.state];
  $("now-text").textContent = s.activity || "Đang chuẩn bị";
  const secs = s.activity_at ? Math.max(0, Math.round((Date.now() - new Date(s.activity_at)) / 1000)) : 0;
  const screen = SCREEN[s.screen];
  $("now-where").textContent = [screen && `Màn hình: ${screen}`, secs >= 3 && (secs < 60 ? `${secs} giây` : `${Math.floor(secs / 60)} phút ${secs % 60} giây`)]
    .filter(Boolean).join(", ");
}
setInterval(renderNow, 1000);

function setStatus(s) {
  const was = app.statuses[s.instance]?.state;
  app.statuses[s.instance] = s;
  if (s.instance !== app.instance) {
    renderFleet();
    if (was !== s.state) refreshStats();
    return;
  }
  renderStatus();
  if (app.global) refresh();
  if (was !== s.state && app.tab === "logs") loadDebug();
  if (was !== s.state) refreshStats();
}

const command = (button, path) => async () => {
  button.disabled = true;
  try { setStatus(await json("POST", path, { instance: app.instance })); } catch (err) { toast(err.message, true); }
  renderStatus();
};

// ---------- quick switches: saved at once, no save bar ----------
const QUICK = [
  ["attack_enabled", "army", "Tự tấn công"], ["dead_base_only", "skull", "Chỉ đánh nhà chết", "Trụ hết đạn, hoặc thợ ngủ hết và máy bơm đầy"],
  ["end_battle_early", "stop", "Hết cái để cướp thì rời trận"], ["stop_when_gold_full", "gold", "Kho vàng đầy thì thôi đánh"], ["upgrade_wall", "wall", "Tự nâng tường"],
  ["event_rewards", "gift", "Tự nhận quà sự kiện"], ["builder_base", "boat", "Tự sang làng phụ"], ["enable_clan_games", "games", "Tự làm Clan Games"],
];
function renderQuick() {
  const profile = savedProfile(target());
  if (!profile) return;
  $("quick-title").textContent = `${profile.label} sẽ làm gì`;
  $("quick").replaceChildren(...QUICK.map(([key, name, text, hint]) => {
    const input = el("input", { type: "checkbox", checked: profile.settings[key], id: `quick-${key}` });
    input.disabled = key === "dead_base_only" && !profile.settings.attack_enabled;
    input.addEventListener("change", async () => {
      const next = clone(savedProfile(profile.id));
      next.settings[key] = input.checked;
      try {
        const saved = await json("PUT", `/api/profiles/${profile.id}`, next);
        app.profiles = app.profiles.map((p) => (p.id === saved.id ? saved : p));
        app.drafts[saved.id].settings[key] = saved.settings[key];
        renderForms();
        document.getElementById(`quick-${key}`)?.focus();
      } catch (err) { input.checked = !input.checked; toast(err.message, true); }
    });
    return el("label", { className: "switch" }, icon(name), el("span", {}, text, hint ? el("small", { textContent: hint }) : null), input);
  }));
}

// ---------- one-off jobs ----------
const target = () => (villagesOn(app.instance).some((p) => p.id === app.status.profile_id) ? app.status.profile_id : nextVillage()?.id);  // the village named in the strip
document.querySelector(".tools").addEventListener("click", (e) => {
  const button = e.target.closest("[data-action]");
  if (!button) return;
  const { action, village } = button.dataset;
  busy(button, async () => {
    setStatus(await json("POST", "/api/action", { action, profile_id: village || target() }));
  }).finally(renderStatus);
});
function renderSwitches() {
  $("switches").replaceChildren(...villagesOn(app.instance).filter((p) => p.player_tag).map((p) =>
    el("button", { type: "button", className: "tile", "data-action": "switch", "data-village": p.id }, icon("switch"), el("span", { textContent: `Sang ${p.label}` }))));
}

// ---------- time ----------
const toDate = (t) => new Date(typeof t === "number" ? t * 1000 : t);
function when(t) {
  const d = toDate(t);
  if (Number.isNaN(d.getTime())) return String(t ?? "");
  const today = d.toDateString() === new Date().toDateString();
  return d.toLocaleString("vi-VN", today ? { timeStyle: "medium" } : { dateStyle: "short", timeStyle: "short" });
}

// ---------- logs ----------
const rank = (level) => ({ debug: 0, info: 1, warning: 2, warn: 2, error: 3, critical: 3 }[level] ?? 1);
function logRow(entry) {
  const r = rank(entry.level);
  const data = Object.entries(entry.data || {}).filter(([k, v]) => k !== "image" && v !== "" && !same(v, {}));
  const more = data.length
    ? el("details", {}, el("summary", { textContent: "Chi tiết" }),
      el("pre", { textContent: data.map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`).join("\n") })) : null;
  return el("li", { "data-level": r === 3 ? "error" : r === 2 ? "warning" : "info" },
    el("time", { textContent: when(entry.ts) }), el("div", {}, machines().length > 1 && savedProfile(entry.profile_id) ? el("b", { className: "whose", textContent: savedProfile(entry.profile_id).label }) : null, el("span", { textContent: entry.msg }), more));
}
function fillLog(list, entries, empty) {
  list.replaceChildren(...(entries.length ? entries.map(logRow) : [el("li", { className: "empty", textContent: empty })]));
  list.scrollTop = list.scrollHeight;
}
function pushRow(list, entry) {
  const atEnd = list.scrollHeight - list.scrollTop - list.clientHeight < 40;
  list.querySelector(".empty")?.remove();
  list.append(logRow(entry));
  while (list.children.length > 1000) list.firstElementChild.remove();
  if (atEnd) list.scrollTop = list.scrollHeight;
}
const wanted = (e) => {
  const min = rank($("log-level").value || "debug"), text = $("log-search").value.trim().toLocaleLowerCase("vi");
  return rank(e.level) >= min && (!text || String(e.msg).toLocaleLowerCase("vi").includes(text));
};
function renderLogs() {
  fillLog($("live-log"), app.logs.slice(-100), "Chưa có gì. Nhật ký hiện ở đây khi bot chạy.");
  renderFullLog();
}
const renderFullLog = () => fillLog($("full-log"), app.logs.filter(wanted),
  app.logs.length ? "Không có dòng nào khớp bộ lọc." : "Chưa có nhật ký.");
function addLog(entry) {
  app.logs.push(entry);
  if (app.logs.length > 1000) app.logs.shift();
  pushRow($("live-log"), entry);
  if (wanted(entry)) pushRow($("full-log"), entry);
}

async function loadDebug() {
  try {
    const images = await json("GET", "/api/debug");
    $("debug").replaceChildren(...(images.length ? images.map((image) => {
      const src = `/api/debug/${encodeURIComponent(image.name)}`;
      const open = el("button", { type: "button" },
        el("img", { src, alt: "", loading: "lazy" }), el("span", { textContent: `${when(image.time)}, ${image.name}` }));
      open.addEventListener("click", () => {
        $("viewer-img").src = src;
        $("viewer-img").alt = `Màn hình lúc ${when(image.time)}`;
        $("viewer-name").textContent = image.name;
        $("viewer").showModal();
      });
      return el("li", {}, open);
    }) : [el("li", { className: "empty", textContent: "Chưa có ảnh. Bot lưu ảnh màn hình mỗi khi dừng an toàn." })]));
  } catch (err) { toast(err.message, true); }
}

// ---------- stats ----------
function table(node, heads, rows, empty) {
  if (!rows.length) return node.replaceChildren(el("tbody", {}, el("tr", {}, el("td", { textContent: empty }))));
  const cell = (tag, v, i) => el(tag, { textContent: typeof v === "number" ? nf.format(v) : v ?? "", className: heads[i].cls || "" });
  node.replaceChildren(
    el("thead", {}, el("tr", {}, ...heads.map((h, i) => { const th = cell("th", h.text, i); th.scope = "col"; return th; }))),
    el("tbody", {}, ...rows.map((r) => el("tr", {}, ...r.map((v, i) => cell("td", v, i))))));
}
const ATTACK = { Dragon_Attack: "Rồng", ElectroDragon_Attack: "Rồng Điện", Goblin_Attack: "Goblin cướp kho", Builder_Base: "Làng phụ" };
const short = new Intl.NumberFormat("vi-VN", { notation: "compact", maximumFractionDigits: 1 });
const one = new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 1 });
const isoDay = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const stat = { days: 1, from: "", to: "", village: "", place: "home", data: null, other: null, request: 0 };

/** "2026-12-26T23" | "2026-12-26" | "2026-12" as an axis label, or in full for tooltips and tables. */
function bucket(at, full) {
  const [y, m, d, h] = at.split(/[-T]/);
  if (h) return full ? `${h}:00 đến ${h}:59` : `${+h}h`;
  if (d) return full ? `${d}/${m}/${y}` : `${+d}/${+m}`;
  return full ? `Tháng ${+m}/${y}` : `${+m}/${y.slice(2)}`;
}

function svgEl(tag, attrs = {}, text) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (text !== undefined) node.textContent = text;
  return node;
}

/** Columns over time from a single zero line. One shared tooltip lists every series; arrow keys move it. */
function columns(node, title, rows, series) {
  const W = node.clientWidth, H = 220, left = 52, right = 6, top = 12, bottom = 26;
  if (!W) return;
  if (!rows.some((r) => series.some((s) => r[s.key]))) {
    return node.replaceChildren(el("p", { className: "chart-empty", textContent: "Chưa có trận nào trong khoảng này." }));
  }
  const peak = Math.max(...rows.flatMap((r) => series.map((s) => r[s.key])));
  const raw = peak / 4, power = 10 ** Math.floor(Math.log10(raw));
  const step = Math.max(1, [1, 2, 2.5, 5, 10].find((n) => n * power >= raw - 1e-9) * power);
  const unit = step % 1 ? Math.ceil(step) : step, max = Math.ceil(peak / unit) * unit;
  const y = (v) => H - bottom - (v / max) * (H - top - bottom), band = (W - left - right) / rows.length;
  const thick = Math.max(1, Math.min(24, (band * 0.72 - 2 * (series.length - 1)) / series.length));
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, height: H, tabindex: 0, role: "img",
    "aria-label": `${title}. Dùng phím mũi tên để xem từng cột; số liệu đầy đủ ở các bảng bên dưới.` });
  for (let v = 0; v <= max; v += unit) {
    svg.append(svgEl("line", { x1: left, x2: W - right, y1: y(v), y2: y(v), class: v ? "grid" : "base" }),
      svgEl("text", { x: left - 8, y: y(v) + 4, "text-anchor": "end" }, short.format(v)));
  }
  const every = Math.ceil(42 / band), tip = el("div", { className: "tip", hidden: true });
  const groups = rows.map((row, i) => {
    const mid = left + band * (i + 0.5), group = svgEl("g", { class: "col" });
    group.append(svgEl("rect", { x: left + band * i, y: top, width: band, height: H - top - bottom, class: "hit" }));
    series.forEach((s, n) => {
      if (!row[s.key]) return;
      const x = mid + (n - series.length / 2) * (thick + 2) + 1, h = Math.max(2, H - bottom - y(row[s.key])), r = Math.min(4, thick / 2, h);
      group.append(svgEl("path", { fill: s.color,
        d: `M${x} ${H - bottom}v${r - h}q0 ${-r} ${r} ${-r}h${thick - 2 * r}q${r} 0 ${r} ${r}v${h - r}z` }));
    });
    if (i % every === 0) svg.append(svgEl("text", { x: mid, y: H - 7, "text-anchor": "middle" }, bucket(row.at)));
    svg.append(group);
    group.addEventListener("pointerenter", () => show(i));
    return group;
  });
  let at = -1;
  function show(i) {
    groups[at]?.classList.remove("on");
    at = i;
    tip.hidden = i < 0;
    if (i < 0) return;
    groups[i].classList.add("on");
    tip.replaceChildren(el("span", { textContent: bucket(rows[i].at, true) }), ...series.map((s) => {
      const line = el("p", {}, el("strong", { textContent: nf.format(rows[i][s.key]) }), ` ${s.name}`);
      line.style.setProperty("--c", s.color);
      return line;
    }));
    const x = left + band * (i + 0.5), w = tip.offsetWidth;
    tip.style.left = `${Math.max(0, Math.min(W - w, x + band / 2 + 8 + w > W ? x - band / 2 - 8 - w : x + band / 2 + 8))}px`;
  }
  svg.addEventListener("pointerleave", () => show(-1));
  svg.addEventListener("blur", () => show(-1));
  svg.addEventListener("keydown", (e) => {
    const move = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (e.key === "Escape") show(-1);
    if (!move) return;
    e.preventDefault();
    show(at < 0 ? (move > 0 ? 0 : rows.length - 1) : Math.max(0, Math.min(rows.length - 1, at + move)));
  });
  node.replaceChildren(svg, tip);
}

function drawCharts() {
  const d = stat.data;
  if (!d || app.tab !== "stats") return;
  const home = stat.place === "home";  // battles of the Builder Base only pay gold
  $("dash").classList.toggle("builder", !home);
  $("panel-dark").hidden = $("legend-elixir").hidden = !home;
  $("loot-title").textContent = home ? "Vàng và tiên dược cướp được" : "Vàng làng phụ kiếm được";
  columns($("chart-loot"), $("loot-title").textContent, d.series, [{ key: "gold", name: "vàng", color: "var(--c-gold)" },
    ...(home ? [{ key: "elixir", name: "tiên dược", color: "var(--c-elixir)" }] : [])]);
  if (home) columns($("chart-dark"), "Hắc ám cướp được", d.series, [{ key: "dark", name: "hắc ám", color: "var(--c-dark)" }]);
  columns($("chart-attacks"), "Số trận đánh", d.series, [{ key: "attacks", name: "trận", color: "var(--blue)" }]);
}

function drawStats() {
  const d = stat.data, t = d.total, b = d.before, name = (id) => savedProfile(id)?.label || id || "";
  const rate = (s) => (s.attacks ? (100 * s.wins) / s.attacks : null), each = (v) => (t.attacks ? `${short.format(v / t.attacks)} mỗi trận` : "");
  const card = (symbol, label, value, note, now, old, points) => {
    let change = null;
    if (b && now !== null && old !== null && (points || old)) {
      const by = points ? now - old : (100 * (now - old)) / old, flat = Math.abs(by) < 0.5;
      const amount = `${nf.format(Math.abs(Math.round(by)))}${points ? " điểm" : "%"}`;
      change = el("span", { className: `delta ${flat ? "" : by > 0 ? "up" : "down"}`,
        textContent: flat ? "Ngang kỳ trước" : `${by > 0 ? "▲" : "▼"} ${amount} so với kỳ trước` });
    }
    return el("div", { "data-key": symbol }, icon(symbol), el("dt", { textContent: label }),
      el("dd", {}, el("strong", { textContent: value }), el("span", { textContent: note }), change));
  };
  const win = rate(t), pct = (v) => (v === null ? "–" : `${Math.round(v)}%`);
  const home = stat.place === "home", levels = home ? [3, 2, 1, 0] : [6, 5, 4, 3, 2, 1, 0];
  $("kpis").replaceChildren(...[
    card("gold", "Vàng", short.format(t.gold), each(t.gold), t.gold, b?.gold),
    home && card("elixir", "Tiên dược", short.format(t.elixir), each(t.elixir), t.elixir, b?.elixir),
    home && card("dark", "Hắc ám", short.format(t.dark), each(t.dark), t.dark, b?.dark),
    card("army", "Trận đánh", nf.format(t.attacks), t.walls ? `${nf.format(t.walls)} tường đã nâng` : `${nf.format(t.stars)} sao`, t.attacks, b?.attacks),
    card("play", "Tỷ lệ thắng", pct(win), `${nf.format(t.wins)} trên ${nf.format(t.attacks)} trận`, win, b ? rate(b) : null, true),
    card("overview", "Phá hủy TB", pct(t.avg_percent), t.avg_stars === null ? "" : `${one.format(t.avg_stars)} sao mỗi trận`, t.avg_percent, b ? b.avg_percent : null, true)].filter(Boolean));

  const known = levels.map((n) => d.stars[n] || 0), all = known.reduce((x, y) => x + y, 0);
  $("chart-stars").replaceChildren(...(all ? known.map((count, i) => {
    const bar = el("span", { className: "track" }, el("i"));
    bar.firstChild.style.width = `${(100 * count) / Math.max(...known)}%`;
    return el("p", { title: `${count} trên ${all} trận, ${Math.round((100 * count) / all)}%` },
      el("span", { textContent: `${levels[i]} sao` }), bar, el("strong", { textContent: nf.format(count) }));
  }) : [el("p", { className: "chart-empty", textContent: "Chưa có trận nào trong khoảng này." })]));
  if (all && all < t.attacks) $("chart-stars").append(el("small", { className: "muted", textContent: `${t.attacks - all} trận không đọc được số sao.` }));
  drawCharts();

  const o = stat.other;
  $("brief").hidden = !o;
  if (o) {
    const s = o.total, tile = (symbol, label, value, note) => el("div", { "data-key": symbol }, icon(symbol),
      el("dt", { textContent: label }), el("dd", {}, el("strong", { textContent: value }), el("span", { textContent: note })));
    $("brief-kpis").replaceChildren(
      tile("gold", "Vàng làng phụ", short.format(s.gold), s.attacks ? `${short.format(s.gold / s.attacks)} mỗi trận` : ""),
      tile("army", "Trận đánh", nf.format(s.attacks), `${nf.format(s.stars)} sao`),
      tile("play", "Tỷ lệ thắng", pct(rate(s)), `${nf.format(s.wins)} trên ${nf.format(s.attacks)} trận`),
      tile("overview", "Phá hủy TB", pct(s.avg_percent), s.avg_stars === null ? "" : `${one.format(s.avg_stars)} sao mỗi trận`));
  }

  const num = (text) => ({ text, cls: "num" });
  const heads = [num("Trận"), num("Thắng"), num("Vàng"), num("Tiên dược"), num("Hắc ám"), num("Sao"), num("Phá hủy TB")];
  const cells = (s) => [s.attacks, pct(rate(s)), s.gold, s.elixir, s.dark, s.stars, pct(s.avg_percent)];
  table($("stats-villages"), [{ text: "Làng" }, ...heads], d.villages.map((v) => [name(v.profile_id), ...cells(v)]), "Chưa có trận nào trong khoảng này.");
  const unit = { hour: "giờ", day: "ngày", month: "tháng" }[d.unit];
  $("stats-time-title").textContent = `Theo ${unit}`;
  table($("stats-time"), [{ text: unit[0].toUpperCase() + unit.slice(1) }, ...heads],
    d.series.filter((s) => s.attacks).reverse().map((s) => [bucket(s.at, true), ...cells(s)]), "Chưa có trận nào trong khoảng này.");
  const read = (v) => v ?? "–";
  table($("stats-battles"), [{ text: "Lúc" }, { text: "Làng" }, { text: "Kiểu đánh" }, num("Sao"), num("Phá hủy"), num("Vàng"), num("Tiên dược"), num("Hắc ám")],
    [...d.battles, ...(o?.battles || [])].sort((x, y) => (x.ts < y.ts ? 1 : -1)).map((x) => [when(x.ts), name(x.profile_id), ATTACK[x.attack] || "–", read(x.stars), pct(x.percent), read(x.gold), read(x.elixir), read(x.dark)]),
    "Chưa có trận nào trong khoảng này.");
  table($("stats-sessions"), [{ text: "Bắt đầu" }, { text: "Kết thúc" }, { text: "Làng" }, { text: "Lý do dừng", cls: "wrap" }, ...Object.values(STAT).map(num)],
    d.sessions.map((s) => [when(s.started_at), when(s.ended_at), s.multi_village ? "Nhiều làng" : name(s.profile_id),
      s.state === "safe_stopped" ? `Dừng an toàn: ${s.reason}` : s.reason || "", ...Object.keys(STAT).map((k) => s.stats?.[k] ?? 0)]),
    "Không có phiên nào trong khoảng này.");
}

async function loadStats() {
  const request = ++stat.request, today = new Date();
  if (stat.days) {  // counted from today every time, so a page left open moves on after midnight
    stat.to = isoDay(today);
    stat.from = isoDay(new Date(today.getFullYear(), today.getMonth(), today.getDate() - stat.days + 1));
  }
  const all = stat.days === 0;
  for (const b of $("stat-filters").querySelectorAll("[data-days]")) b.setAttribute("aria-pressed", String(+b.dataset.days === stat.days));
  const options = [["", "Tất cả làng"], ...app.profiles.map((p) => [p.id, p.label])];
  if (!options.some(([id]) => id === stat.village)) stat.village = "";
  $("stat-village").replaceChildren(...options.map(([value, textContent]) => el("option", { value, textContent })));
  $("stat-village").value = stat.village;
  const load = (place) => json("GET", `/api/dashboard?${new URLSearchParams({
    profile: stat.village, place, ...(all ? {} : { from: stat.from, to: stat.to }) })}`);
  $("dash").classList.add("busy");
  try {
    // The main view also sums up the Builder Base and lists its battles.
    const [data, other] = await Promise.all([load(stat.place), stat.place === "home" ? load("builder") : null]);
    if (request !== stat.request) return;
    stat.data = data;
    stat.other = other;
    if (all) { stat.from = data.from; stat.to = data.to; }
    $("stat-from").value = $("stat-to").min = stat.from;
    $("stat-to").value = $("stat-from").max = stat.to;
    drawStats();
  } catch (err) { toast(err.message, true); } finally {
    if (request === stat.request) $("dash").classList.remove("busy");
  }
}
let statTimer;
const refreshStats = () => { clearTimeout(statTimer); statTimer = setTimeout(() => app.tab === "stats" && loadStats(), 1000); };
for (const b of $("stat-filters").querySelectorAll("[data-days]")) b.addEventListener("click", () => { stat.days = +b.dataset.days; loadStats(); });
for (const id of ["stat-from", "stat-to"]) $(id).addEventListener("change", () => {
  const from = $("stat-from").value, to = $("stat-to").value;
  if (!from || !to || from > to) return;  // still being typed
  Object.assign(stat, { days: null, from, to });
  loadStats();
});
$("stat-village").addEventListener("change", () => { stat.village = $("stat-village").value; loadStats(); });
$("brief-more").addEventListener("click", () => { stat.place = $("stat-place").value = "builder"; loadStats(); scrollTo(0, 0); });
$("stat-place").addEventListener("change", () => { stat.place = $("stat-place").value; loadStats(); });
let chartWidth = 0;
new ResizeObserver(([entry]) => {
  const width = Math.round(entry.contentRect.width);
  if (width && width !== chartWidth) { chartWidth = width; requestAnimationFrame(drawCharts); }
}).observe($("dash"));

// ---------- screenshot ----------
let shotUrl, shotBusy = false;
async function takeShot() {
  if (shotBusy) return;
  shotBusy = $("shot-now").disabled = true;
  try {
    const from = app.instance, res = await call("GET", `/api/screenshot?instance=${encodeURIComponent(from)}`);
    if (from !== app.instance) return;
    const blob = await res.blob(), screen = res.headers.get("X-Screen");
    if (shotUrl) URL.revokeObjectURL(shotUrl);
    $("shot").src = shotUrl = URL.createObjectURL(blob);
    $("shot").hidden = false;
    $("shot-empty").hidden = true;
    const at = new Date().toLocaleTimeString("vi-VN");
    $("shot-caption").textContent = screen === "unknown" ? `Bot không nhận ra màn hình này. Chụp lúc ${at}.`
      : `Bot nhận ra: ${SCREEN[screen] || screen} (chắc ${Math.round(res.headers.get("X-Confidence") * 100)}%). Chụp lúc ${at}.`;
  } catch (err) {
    $("shot-auto").checked = false;
    $("shot-caption").textContent = `Không chụp được: ${err.message}`;
  } finally { shotBusy = $("shot-now").disabled = false; }
}
setInterval(() => {
  if ($("shot-auto").checked && app.tab === "overview" && !document.hidden) takeShot();
}, 5000);

// ---------- new versions ----------
let updateTimer;
function renderUpdate(u) {
  const working = u.state === "working", offer = u.latest && !u.obstacle;
  $("update").hidden = !(working || offer);
  $("update-text").textContent = u.text || `Có MyBot ${u.latest} (đang dùng ${u.version}).`;
  $("update-go").hidden = working;
  $("update-state").className = u.state === "error" ? "error" : "";
  $("update-state").textContent = `Đang dùng ${u.version}. ${u.text || (u.latest ? `Có bản ${u.latest}. ${u.obstacle}` : "")}`;
  clearTimeout(updateTimer);
  updateTimer = setTimeout(loadUpdate, working ? 1000 : 60000);
}
async function loadUpdate(ask = () => json("GET", "/api/update")) {
  try { renderUpdate(await ask()); }
  catch { clearTimeout(updateTimer); updateTimer = setTimeout(loadUpdate, 60000); }
}
$("update-go").addEventListener("click", () => busy($("update-go"), async () => renderUpdate(await json("POST", "/api/update"))));
$("update-check").addEventListener("click", () => busy($("update-check"), async () => renderUpdate(await json("POST", "/api/update/check"))));

// ---------- live events ----------
function connect() {
  const ws = new WebSocket(`ws://${location.host}/api/events`);
  let gotStatus;
  const firstStatus = new Promise((resolve) => { gotStatus = resolve; });
  const missed = [];  // log events that arrive while the history is loading
  ws.onopen = async () => {
    try {
      const [logs, schema] = await Promise.all([json("GET", "/api/logs?limit=500"), app.schema || json("GET", "/api/schema"), firstStatus]);
      app.schema = schema;
      for (const [name, ok] of Object.entries(schema.verified)) $(`${name}-unverified`).hidden = ok;
      await reload();
      const seen = new Set(logs.map((e) => `${e.ts}|${e.msg}`));
      app.logs = [...logs, ...missed.filter((e) => !seen.has(`${e.ts}|${e.msg}`))];
      app.online = true;
      renderStatus();
      refresh();
      refreshStats();
      renderLogs();
      showTab(app.tab);
      loadUpdate();
    } catch (err) { toast(err.message, true); ws.close(); }
  };
  ws.onmessage = ({ data }) => {
    const event = JSON.parse(data);
    if (event.type === "status") {
      if (app.online) setStatus(event); else app.statuses[event.instance] = event;
      gotStatus();
    } else if (event.type === "log") app.online ? addLog(event) : missed.push(event);
    else if (event.type === "village") loadVillages();
    else if (event.type === "stats") refreshStats();
    else if (event.type === "job") { app.job = event; renderJob(); }
    else if (event.type === "profiles") reload();
  };
  ws.onclose = () => {
    app.online = false;
    renderStatus();
    $("offline").hidden = false;
    setTimeout(connect, 2000);
  };
}

// ---------- tabs and buttons ----------
const tabs = [...document.querySelectorAll("[role=tab]")];
function showTab(name) {
  if (!tabs.some((t) => t.dataset.tab === name)) name = "overview";
  const changed = app.tab !== name;
  app.tab = name;
  for (const t of tabs) {
    const on = t.dataset.tab === name;
    t.id = `tabbtn-${t.dataset.tab}`;
    t.setAttribute("aria-selected", String(on));
    t.setAttribute("aria-controls", `tab-${t.dataset.tab}`);
    t.tabIndex = on ? 0 : -1;
    $(`tab-${t.dataset.tab}`).hidden = !on;
    if (on && t.parentElement.scrollWidth > t.parentElement.clientWidth) {
      t.parentElement.scrollLeft = t.offsetLeft - (t.parentElement.clientWidth - t.offsetWidth) / 2;
    }
  }
  $("village-bar").hidden = !["general", "army", "games", "capital"].includes(name);
  if (location.hash !== `#${name}`) history.replaceState(null, "", `#${name}`);
  if (changed) window.scrollTo(0, 0);
  renderStatus();
  if (!app.online) return;
  if (name === "stats") loadStats();
  if (name === "overview") { $("live-log").scrollTop = $("live-log").scrollHeight; if ($("shot").hidden) takeShot(); }
  if (name === "logs") { loadDebug(); $("full-log").scrollTop = $("full-log").scrollHeight; }
}
for (const t of tabs) t.addEventListener("click", () => showTab(t.dataset.tab));
$("tabs").addEventListener("keydown", (e) => {
  const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
  if (!step) return;
  e.preventDefault();
  const next = tabs[(tabs.findIndex((t) => t.dataset.tab === app.tab) + step + tabs.length) % tabs.length];
  showTab(next.dataset.tab);
  next.focus();
});
window.addEventListener("hashchange", () => showTab(location.hash.slice(1)));

$("btn-start").addEventListener("click", async () => {
  if (dirtyDocs().length) {
    if (!confirm("Có thay đổi chưa lưu. Lưu rồi bắt đầu?")) return;
    if (!(await saveAll())) return;
  }
  await command($("btn-start"), "/api/start")();
});
$("btn-pause").addEventListener("click", () => command($("btn-pause"), app.status.state === "paused" ? "/api/resume" : "/api/pause")());
$("btn-end").addEventListener("click", command($("btn-end"), "/api/end"));
$("mini-end").addEventListener("click", command($("mini-end"), "/api/end"));
$("start-all").addEventListener("click", async () => {
  if (dirtyDocs().length && !(confirm("Có thay đổi chưa lưu. Lưu rồi bắt đầu?") && await saveAll())) return;
  busy($("start-all"), () => json("POST", "/api/start-all")).finally(renderFleet);
});
$("end-all").addEventListener("click", () => busy($("end-all"), () => json("POST", "/api/end-all")).finally(renderFleet));
$("shot-now").addEventListener("click", takeShot);
$("shot-auto").addEventListener("change", (e) => { if (e.target.checked) takeShot(); });
$("log-level").addEventListener("change", renderFullLog);
$("log-search").addEventListener("input", renderFullLog);
$("viewer-close").addEventListener("click", () => $("viewer").close());
$("village-pick").addEventListener("change", (e) => { app.village = e.target.value; renderForms(); });
$("save").addEventListener("click", () => busy($("save"), saveAll));
$("discard").addEventListener("click", () => { app.errors = {}; $("toast").hidden = true; adopt(app.global, app.profiles, false); });

$("add-village").addEventListener("click", () => busy($("add-village"), async () => {
  let n = 1;
  while (savedProfile(`village_${n}`)) n += 1;
  await json("POST", "/api/profiles", { id: `village_${n}`, label: `Làng ${n}` });
  await reload();
  toast(`Đã thêm Làng ${n}. Điền tag và tên tài khoản cho làng.`);
  document.getElementById(`f-village_${n}:label`)?.focus();
}));

$("tasks-none").addEventListener("click", () => {
  app.drafts[app.village].settings.clan_games_kinds = [];
  renderTasks();
  refresh();
});

$("check-connection").addEventListener("click", async () => {
  const out = $("connection-result"), button = $("check-connection");
  if (dirtyDocs().includes("global") && !(await saveAll())) return;
  button.disabled = true;
  out.className = "";
  out.textContent = "Đang kết nối…";
  try {
    const r = await json("POST", "/api/connection");
    out.className = r.ok ? "good" : "error";
    out.textContent = !r.ok ? `Kết nối được, nhưng màn hình là ${r.width}x${r.height}. Đặt giả lập về 1600x900.`
      : !r.game_in_foreground ? "Kết nối được. Game chưa mở trên màn hình."
        : `Kết nối được. Game đang mở${r.screen === "unknown" ? ", nhưng bot không nhận ra màn hình." : ` ở màn hình ${SCREEN[r.screen] || r.screen}.`}`;
  } catch (err) {
    out.className = "error";
    out.textContent = `Không kết nối được: ${err.message}`;
  } finally { button.disabled = false; }
});

$("import-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const out = $("import-result"), button = e.submitter || e.target.querySelector("button");
  if (dirtyDocs().length && !confirm("Nhập cài đặt cũ sẽ bỏ các thay đổi chưa lưu. Tiếp tục?")) return;
  button.disabled = true;
  try {
    const { result } = await json("POST", "/api/import", { folder: $("import-folder").value });
    await reload(false);
    out.className = result.length ? "good" : "error";
    out.textContent = result.length ? `Đã nhập: ${result.map((p) => p.label).join(", ")}.`
      : "Không có cài đặt làng nào trong thư mục này (cần file Village_1.json, Village_2.json…).";
  } catch (err) { out.className = "error"; out.textContent = err.message; }
  finally { button.disabled = false; }
});

for (const form of document.querySelectorAll("form:not([id])")) {
  form.addEventListener("submit", (e) => { e.preventDefault(); if (dirtyDocs().length) saveAll(); });
}
window.addEventListener("beforeunload", (e) => { if (app.global && dirtyDocs().length) e.preventDefault(); });

showTab(location.hash.slice(1) || "overview");
connect();
