"use strict";

const REFRESH_MS = 5000;
const FIRST = ["waiting", "now"]; // what needs the owner stays on the first screen
const byId = (id) => document.getElementById(id);
const drawn = new WeakMap(); // node -> the data it was drawn from
let csrf = "";
let paused = false;
let used = true;
let timer = 0;
let stopped = false;
let stoppedAt = -Infinity;

function el(tag, props, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter(Boolean));
  return node;
}

function say(text) {
  byId("result-text").textContent = text;
  byId("result").classList.toggle("quiet", !text); // stays in the tree, so it is announced
}

function setText(id, text) {
  if (byId(id).textContent !== text) byId(id).textContent = text;
}

async function call(path, body) {
  const headers = body ? {"Content-Type": "application/json", "X-Panel-CSRF": csrf}
    : {"X-Panel-Active": used ? "1" : "0"};
  const response = await fetch(path, {
    method: body ? "POST" : "GET", headers, body: body && JSON.stringify(body), cache: "no-store",
  });
  const data = await response.json();
  if (!response.ok) throw Object.assign(new Error(data.error), {status: response.status});
  return data;
}

async function act(name, args) {
  let done = false;
  say("Working…");
  try {
    say((await call(`/api/${name}`, args)).message);
    done = true;
  } catch (error) {
    say(error.status ? error.message : "No answer from the panel. Check below whether it happened.");
  }
  await refresh();
  return done;
}

function closeForm(card) {
  card.querySelector(".confirm")?.remove();
}

function openForm(card, action, opener) {
  closeForm(card);
  const input = action.ask ? el("input", {type: "text", maxLength: 300}) : null;
  if (input) input.dataset.focus = "reason";
  const yes = el("button", {type: "button", textContent: `Yes, ${action.label.toLowerCase()}`,
    className: action.danger ? "danger sure" : "primary"});
  const no = el("button", {type: "button", textContent: "Cancel"});
  yes.dataset.focus = "yes";
  no.dataset.focus = "no";
  const cancel = () => { closeForm(card); opener.focus(); };
  yes.addEventListener("click", () => {
    closeForm(card);
    act(action.do, input ? {...action.args, reason: input.value} : action.args);
  });
  no.addEventListener("click", cancel);
  const question = input ? el("label", {textContent: action.ask}, input) : el("p", {textContent: action.confirm});
  const form = el("div", {className: "confirm"}, question, el("div", {className: "actions"}, yes, no));
  form.dataset.do = action.do;
  form.dataset.action = JSON.stringify(action);
  form.addEventListener("keydown", (event) => {
    if (event.key === "Escape") cancel();
    if (event.key === "Enter" && input && event.target === input) yes.click();
  });
  card.append(form);
  return input || no;
}

function button(card, action, name) {
  const node = el("button", {type: "button", textContent: action.label,
    className: action.danger ? "danger" : ""});
  node.dataset.focus = action.do;
  node.dataset.do = action.do;
  if (name) node.setAttribute("aria-label", `${action.label}: ${name}`);
  node.addEventListener("click", () => {
    if (action.confirm || action.ask) openForm(card, action, node).focus();
    else act(action.do, action.args);
  });
  return node;
}

function hersBadge() {
  return el("span", {className: "hers", textContent: "Her words"});
}

function fieldList(fields, titleSaysHers) {
  const list = el("dl", {});
  for (const [label, text, hers] of fields) {
    const badge = hers && !titleSaysHers && !label.startsWith("Her ") ? hersBadge() : null;
    if (label || badge) list.append(el("dt", {textContent: label}, badge));
    list.append(el("dd", {textContent: text}));
  }
  return list;
}

function factRow(facts) {
  if (!facts.length) return null;
  return el("dl", {className: "facts"}, ...facts.map(([label, text]) =>
    el("div", {}, el("dt", {textContent: label}), el("dd", {textContent: text}))));
}

// One bar per trait, 0 to 100, with a mark at the baseline; the words beside it say the same.
function barList(bars) {
  if (!bars.length) return null;
  return el("ul", {className: "bars"}, ...bars.map(([name, value, base]) => {
    const drawing = byId("bar").content.firstElementChild.cloneNode(true);
    drawing.querySelector(".value").setAttribute("width", value);
    drawing.querySelector(".base").setAttribute("x", base - 0.4);
    return el("li", {}, el("span", {textContent: name}), drawing,
      el("span", {className: "amount", textContent: `${value} now, baseline ${base}`}));
  }));
}

function codeBlock(item) {
  if (!item.code) return [];
  const code = el("pre", {textContent: item.code, tabIndex: 0});
  code.setAttribute("role", "group");
  code.setAttribute("aria-label", `Exact arguments of ${item.tool}, ${item.ref}`);
  return [el("p", {className: "label", textContent: `Tool ${item.tool}, exact arguments`}), code];
}

function moreBlock(details) {
  if (!details.length) return null;
  const summary = el("summary", {textContent: "More"});
  summary.dataset.focus = "more";
  return el("details", {}, summary, el("ul", {}, ...details.map((line) => el("li", {textContent: line}))));
}

function drawItem(item) {
  const card = el("article", {className: item.look});
  const head = el("div", {className: "head"}, el("h3", {textContent: item.title}),
    item.tag ? el("span", {className: "tag", textContent: item.tag}) : null,
    item.hers ? hersBadge() : null);
  const buttons = item.actions.map((action) => button(card, action, item.title));
  card.append(...[head, fieldList(item.fields, item.hers), barList(item.bars), factRow(item.facts),
    ...codeBlock(item), moreBlock(item.details), el("div", {className: "actions"}, ...buttons),
    item.ref ? el("p", {className: "ref", textContent: `Reference ${item.ref}`}) : null].filter(Boolean));
  return card;
}

// A redrawn card keeps what the owner was doing with it. A confirmation is
// dropped on purpose: the thing changed, so it has to be read again.
function carry(old, card, item) {
  const open = old.querySelector("details")?.open;
  if (open && card.querySelector("details")) card.querySelector("details").open = true;
  const form = old.querySelector(".confirm");
  const asked = form && item.actions.find((action) => action.do === form.dataset.do
    && (action.ask || JSON.stringify(action) === form.dataset.action));
  if (asked) {
    const opener = card.querySelector(`button[data-do="${asked.do}"]`);
    openForm(card, asked, opener);
    if (asked.ask) card.querySelector(".confirm input").value = form.querySelector("input").value;
  } else if (form) {
    say("Something you were about to confirm has changed. Read it again.");
  }
}

function update(parent, items) {
  const old = new Map([...parent.children].map((node) => [node.dataset.key, node]));
  const wanted = items.map((item) => {
    const before = old.get(item.key);
    const data = JSON.stringify(item);
    if (before && drawn.get(before) === data) return before;
    const card = drawItem(item);
    card.dataset.key = item.key;
    drawn.set(card, data);
    if (before) {
      const focused = before.contains(document.activeElement) ? document.activeElement.dataset.focus : "";
      carry(before, card, item);
      before.replaceWith(card);
      if (focused) card.querySelector(`[data-focus="${focused}"]`)?.focus({preventScroll: true});
    }
    return card;
  });
  for (const node of [...parent.children]) if (!wanted.includes(node)) node.remove();
  wanted.forEach((node, index) => {
    if (parent.children[index] !== node) parent.insertBefore(node, parent.children[index] || null);
  });
}

// Drawn once, so a refresh never takes away what is being typed.
function addForm(add) {
  const input = el("input", {type: "text", maxLength: 1000, required: true});
  const form = el("form", {className: "add"}, el("label", {textContent: add.field}, input),
    el("button", {type: "submit", textContent: add.label}));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const text = input.value;
    if (await act(add.do, {text}) && input.value === text) input.value = "";
  });
  return form;
}

function makeSection(section) {
  const id = `s-${section.id}`;
  const node = el("section", {id}, el("h2", {id: `${id}-title`, textContent: section.title}),
    el("p", {className: "note"}), section.add ? addForm(section.add) : null,
    el("p", {className: "empty"}), el("div", {className: "items"}),
    el("div", {className: "controls"}));
  node.setAttribute("aria-labelledby", `${id}-title`);
  byId(FIRST.includes(section.id) ? "first" : "rest").append(node);
  byId("nav").append(el("a", {href: `#${id}`, textContent: section.title}));
  return node;
}

function drawSection(section) {
  const node = byId(`s-${section.id}`) || makeSection(section);
  const [note, empty, items, controls] = ["note", "empty", "items", "controls"]
    .map((name) => node.querySelector(`.${name}`));
  note.textContent = section.error || section.note;
  note.hidden = !note.textContent;
  empty.textContent = section.empty;
  empty.hidden = Boolean(section.error || section.items.length || !section.empty);
  update(items, section.items);
  const data = JSON.stringify(section.actions);
  if (drawn.get(controls) !== data) {
    const focused = controls.contains(document.activeElement);
    drawn.set(controls, data);
    const row = el("div", {className: "actions"});
    row.append(...section.actions.map((action) => button(controls, action)));
    controls.replaceChildren(row);
    if (focused) controls.querySelector("button")?.focus({preventScroll: true});
  }
}

function draw(data) {
  csrf = data.csrf;
  if (data.status.stopped && !stopped) stoppedAt = performance.now();
  stopped = data.status.stopped;
  setText("status", data.status.running + (stopped ? ". Stopped by you." : "."));
  setText("stopped", stopped ? data.status.stop_line : "");
  byId("stopped").hidden = !stopped;
  const stop = byId("stop");
  stop.textContent = stopped ? "Resume" : "Stop";
  stop.className = stopped ? "primary" : "danger";
  data.sections.forEach(drawSection);
}

async function refresh() {
  clearTimeout(timer);
  const active = used;
  try {
    draw(await call("/api/state"));
    if (active) used = false;
    setText("lost", "");
  } catch (error) {
    setText("lost", error.status === 401
      ? "This tab is not signed in. Start the panel again and use the new link."
      : "Lost the connection to the panel. What you see may be out of date.");
  }
  clearTimeout(timer); // a click may have started a second refresh meanwhile
  if (!paused) timer = setTimeout(refresh, REFRESH_MS);
}

async function start() {
  const token = location.hash.length === 65 ? location.hash.slice(1) : "";
  if (token) {
    history.replaceState(null, "", location.pathname);
    try {
      csrf = (await call("/api/session", {token})).csrf;
    } catch (error) {
      say(error.message);
    }
  }
  await refresh();
}

for (const event of ["pointerdown", "pointermove", "keydown", "scroll"]) {
  addEventListener(event, () => { used = true; }, {passive: true, capture: true});
}
byId("stop").addEventListener("click", () => {
  if (stopped && performance.now() - stoppedAt < 2000) return; // a double click on Stop must not resume her
  act(stopped ? "resume" : "stop", {});
});
byId("dismiss").addEventListener("click", () => say(""));
byId("updates").addEventListener("click", () => {
  paused = !paused;
  byId("updates").setAttribute("aria-pressed", String(paused));
  if (paused) clearTimeout(timer);
  else refresh();
});
start();
