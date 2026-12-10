import { createRosette, sealMarkup } from "/static/guilloche.js";

/* ---------- money rules (mirror app/fees.py; the server is the source of truth) ---------- */

const MIN_CENTS = 1000; // $10.00
const MAX_CENTS = 100000; // $1,000.00
const MIN_FEE_CENTS = 200; // $2.00

const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const money = (cents) => usd.format(cents / 100);

/** 3% of the amount, rounded half-up to the cent, never below $2.00. Integer maths only. */
function feeCents(amountCents) {
  return Math.max(Math.floor((amountCents * 3 + 50) / 100), MIN_FEE_CENTS);
}

/** Read what the person typed. Returns { cents } or { error } (error is a plain-English hint). */
function parseAmount(text) {
  let t = text.trim().replace(/^\$/, "");
  // "12,50" is a decimal comma (many locales); "1,250" or "1,250.50" use thousands commas.
  t = /^\d+,\d{1,2}$/.test(t) ? t.replace(",", ".") : t.replace(/,/g, "");
  if (t === "") return { empty: true };
  if (!/^\d*\.?\d*$/.test(t) || t === ".") return { error: "Enter a number, like 125.50.", keep: true };
  const [whole, fraction = ""] = t.split(".");
  if (fraction.length > 2) return { error: "Use at most two decimal places.", keep: true };
  const cents = parseInt(whole || "0", 10) * 100 + parseInt((fraction + "00").slice(0, 2), 10);
  if (cents < MIN_CENTS) return { error: `The smallest transfer is ${money(MIN_CENTS)}.`, cents, low: true };
  if (cents > MAX_CENTS) return { error: `The largest transfer is ${money(MAX_CENTS)}.`, cents, high: true };
  return { cents };
}

/* ---------- small helpers ---------- */

const $ = (selector) => document.querySelector(selector);
const el = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
};
const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const regionNames = new Intl.DisplayNames(["en"], { type: "region" });
const countryName = (code) => {
  try { return regionNames.of(code) || code; } catch { return code; }
};

const SEAL_COLORS = { PAID: "#0c3b2e", PENDING: "#b7791f", FAILED: "#a8261d", CANCELLED: "#7a857f" };
const STATUS_LABELS = { PAID: "Paid", PENDING: "Pending", FAILED: "Failed", CANCELLED: "Cancelled" };

/** Call the API. Never throws: returns { ok, status, data } or { ok: false, network: true }. */
async function api(path, options = {}) {
  try {
    const response = await fetch(path, {
      ...options,
      headers: { "content-type": "application/json", ...(options.headers || {}) },
    });
    const data = await response.json().catch(() => null);
    return { ok: response.ok, status: response.status, data, headers: response.headers };
  } catch {
    return { ok: false, network: true, data: { message: "Can't reach the service. Check that it is running." } };
  }
}

/* ---------- state ---------- */

const PAGE_SIZE = 20;

const state = {
  customers: [],
  recipients: [],
  customerId: null,
  filter: "ALL",
  transfers: [],
  total: 0, // how many transfers match the filter in all (the API's X-Total-Count)
  sendKey: null, // Idempotency-Key for the transfer being sent; a retry reuses it
  busy: false,
  loadToken: 0, // ignore responses that arrive after the customer has changed again
};

const ui = {
  customer: $("#customer"),
  recipient: $("#recipient"),
  amount: $("#amount"),
  hint: $("#amount-hint"),
  qAmount: $("#q-amount"),
  qFee: $("#q-fee"),
  qTotal: $("#q-total"),
  send: $("#send"),
  form: $("#send-form"),
  message: $("#form-message"),
  health: $("#health"),
  ledgerFor: $("#ledger-for"),
  ledgerMessage: $("#ledger-message"),
  rows: $("#transfers"),
  empty: $("#empty"),
  filters: [...document.querySelectorAll(".filters button")],
  pager: $("#pager"),
  count: $("#count"),
  more: $("#more"),
  customerForm: $("#customer-form"),
  customerName: $("#new-customer-name"),
  customerEmail: $("#new-customer-email"),
  customerMessage: $("#customer-message"),
  recipientForm: $("#recipient-form"),
  recipientFor: $("#recipient-for"),
  recipientName: $("#new-recipient-name"),
  recipientCountry: $("#new-recipient-country"),
  recipientPhone: $("#new-recipient-phone"),
  recipientMessage: $("#recipient-message"),
};

/* ---------- the rosette ---------- */

const rosette = createRosette($("#rosette"));
let currentU = 0.35;
let tween = null;

/** How intricate the pattern is, 0..1, from an amount in cents (log scale). */
const intricacy = (cents) =>
  Math.min(1, Math.max(0, (Math.log(cents) - Math.log(MIN_CENTS)) / (Math.log(MAX_CENTS) - Math.log(MIN_CENTS))));

function animate(duration, step, done) {
  if (tween) cancelAnimationFrame(tween);
  if (reduceMotion) { step(1); done?.(); return; }
  const start = performance.now();
  const frame = (now) => {
    const t = Math.min(1, (now - start) / duration);
    step(t);
    if (t < 1) tween = requestAnimationFrame(frame);
    else { tween = null; done?.(); }
  };
  tween = requestAnimationFrame(frame);
}

function morphTo(target) {
  const from = currentU;
  if (Math.abs(from - target) < 0.002) return;
  animate(550, (t) => {
    const eased = 1 - Math.pow(1 - t, 3);
    currentU = from + (target - from) * eased;
    rosette.draw(currentU, 0);
  });
}

/** A full turn of every harmonic: the rosette ends exactly where it began. */
function ripple() {
  const u = currentU;
  animate(1500, (t) => {
    const eased = t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
    rosette.draw(u, eased * Math.PI * 2);
  });
}

// Let the opening engraving finish, then drop its dash styles so later morphs are plain redraws.
setTimeout(() => $("#rosette").classList.remove("is-drawing"), reduceMotion ? 0 : 4200);

/* ---------- the amount and its quote ---------- */

let quoted = null; // { amountCents, feeCents, totalCents } when the amount is valid

function updateQuote() {
  const parsed = parseAmount(ui.amount.value);
  const hasError = Boolean(parsed.error);
  ui.hint.textContent = parsed.error || `Between ${money(MIN_CENTS)} and ${money(MAX_CENTS)}`;
  ui.hint.dataset.error = String(hasError);
  ui.amount.setAttribute("aria-invalid", String(hasError));

  if (parsed.cents !== undefined && !parsed.error) {
    const fee = feeCents(parsed.cents);
    quoted = { amountCents: parsed.cents, feeCents: fee, totalCents: parsed.cents + fee };
    ui.qAmount.textContent = money(parsed.cents);
    ui.qFee.textContent = money(fee);
    ui.qTotal.textContent = money(quoted.totalCents);
    ui.send.textContent = `Send ${money(parsed.cents)}`;
  } else {
    quoted = null;
    ui.qAmount.textContent = ui.qFee.textContent = ui.qTotal.textContent = "-";
    ui.send.textContent = "Send";
  }

  if (parsed.cents !== undefined && !parsed.keep) morphTo(intricacy(parsed.cents));
  refreshSendButton();
}

function refreshSendButton() {
  ui.send.disabled = state.busy || !quoted || !ui.recipient.value;
}

/* ---------- loading data ---------- */

async function checkHealth() {
  const result = await api("/health");
  ui.health.dataset.state = result.ok ? "ok" : "down";
  ui.health.textContent = result.ok ? "Connected to the database" : "The database can't be reached";
}

function fillCustomers() {
  ui.customer.replaceChildren(
    ...state.customers.map((c) => {
      const option = el("option", "", c.fullName);
      option.value = String(c.id);
      return option;
    }),
  );
  if (state.customerId) ui.customer.value = String(state.customerId);
}

function fillRecipients() {
  if (state.recipients.length === 0) {
    const option = el("option", "", "No saved recipients");
    option.value = "";
    ui.recipient.replaceChildren(option);
    ui.recipient.disabled = true;
  } else {
    ui.recipient.replaceChildren(
      ...state.recipients.map((r) => {
        const option = el("option", "", `${r.fullName} (${countryName(r.countryCode)})`);
        option.value = String(r.id);
        return option;
      }),
    );
    ui.recipient.disabled = false;
  }
  refreshSendButton();
}

async function loadCustomer(customerId) {
  const token = ++state.loadToken;
  state.customerId = customerId;
  try { localStorage.setItem("wiremit.customer", String(customerId)); } catch { /* storage may be blocked */ }

  const customer = state.customers.find((c) => c.id === customerId);
  ui.ledgerFor.textContent = customer ? `${customer.fullName}, ${customer.email}` : "";
  ui.recipientFor.textContent = customer ? `For ${customer.fullName}` : "";
  state.sendKey = null;
  setLedgerMessage("");

  const [recipients, transfers] = await Promise.all([
    api(`/customers/${customerId}/recipients`),
    fetchTransfers(customerId),
  ]);
  if (token !== state.loadToken) return; // a newer choice replaced this one

  state.recipients = recipients.ok ? recipients.data : [];
  fillRecipients();
  if (!recipients.ok) setFormMessage("error", recipients.data?.message || "Could not load recipients.");
  applyTransfers(transfers);
  if (state.recipients.length === 0 && recipients.ok) {
    setFormMessage("ok", `${customer?.fullName ?? "This customer"} has no saved recipients, so there is nobody to send to yet.`);
  } else if (ui.message.dataset.kind === "ok" && ui.message.textContent.includes("no saved recipients")) {
    setFormMessage("", "");
  }
}

function fetchTransfers(customerId, offset = 0, limit = PAGE_SIZE) {
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (state.filter !== "ALL") params.set("status", state.filter);
  return api(`/customers/${customerId}/transfers?${params}`);
}

/** Reload the list, keeping as many rows on screen as were already loaded (the API allows 200). */
async function reloadTransfers(freshId = null) {
  const token = state.loadToken;
  const keep = Math.min(200, Math.max(PAGE_SIZE, state.transfers.length));
  const result = await fetchTransfers(state.customerId, 0, keep);
  if (token !== state.loadToken) return;
  applyTransfers(result, freshId);
}

async function showMore() {
  const token = state.loadToken;
  ui.more.disabled = true;
  const result = await fetchTransfers(state.customerId, state.transfers.length);
  ui.more.disabled = false;
  if (token !== state.loadToken) return;
  if (!result.ok) {
    setLedgerMessage("error", result.data?.message || "Could not load more transfers.");
    return;
  }
  state.transfers = state.transfers.concat(result.data);
  state.total = Number(result.headers?.get("X-Total-Count") ?? state.transfers.length);
  renderTransfers(null);
}

function applyTransfers(result, freshId = null) {
  if (!result.ok) {
    state.transfers = [];
    state.total = 0;
    renderTransfers(freshId);
    setLedgerMessage("error", result.data?.message || "Could not load transfers.");
    return;
  }
  state.transfers = result.data;
  state.total = Number(result.headers?.get("X-Total-Count") ?? result.data.length);
  renderTransfers(freshId);
}

/* ---------- rendering the ledger ---------- */

function setFormMessage(kind, text) {
  ui.message.dataset.kind = kind;
  ui.message.textContent = text;
}
function setLedgerMessage(kind, text = "") {
  ui.ledgerMessage.dataset.kind = kind || "";
  ui.ledgerMessage.textContent = text;
}

function renderTransfers(freshId) {
  const names = new Map(state.recipients.map((r) => [r.id, r.fullName]));
  const items = state.transfers.map((t) => {
    const row = el("li", "row");
    row.dataset.status = t.status;
    row.dataset.id = String(t.id);
    if (t.id === freshId) row.classList.add("fresh");

    const seal = el("div", "seal");
    seal.innerHTML = sealMarkup({
      id: t.id,
      cents: Math.round(t.amount * 100),
      color: SEAL_COLORS[t.status] || SEAL_COLORS.CANCELLED,
    });

    const who = el("div", "who");
    who.append(el("div", "who-name", names.get(t.recipientId) ?? `Recipient ${t.recipientId}`));
    const meta = el("div", "who-meta");
    const status = el("span", "status", STATUS_LABELS[t.status] ?? t.status);
    status.dataset.status = t.status;
    const when = el("time", "", new Date(t.createdAt).toLocaleString(undefined, {
      day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
    }));
    when.dateTime = t.createdAt;
    meta.append(status, when);
    who.append(meta);

    const figures = el("div", "figures");
    figures.append(
      el("div", "figure-amount", money(Math.round(t.amount * 100))),
      el("div", "figure-total", `${money(Math.round(t.total * 100))} total`),
    );
    if (t.status === "PENDING") {
      const actions = el("div", "settle");
      const buttons = [];
      const make = (className, label, aria, onClick) => {
        const b = el("button", className, label);
        b.type = "button";
        b.setAttribute("aria-label", `${aria} ${t.id}`);
        b.addEventListener("click", () => onClick(b));
        buttons.push(b);
        return b;
      };
      const lock = () => buttons.forEach((b) => { b.disabled = true; });
      actions.append(
        make("pay", "Mark paid", "Mark as paid: transfer", (b) => { lock(); settleTransfer(t.id, "PAID"); }),
        make("fail", "Mark failed", "Mark as failed: transfer", (b) => { lock(); settleTransfer(t.id, "FAILED"); }),
        make("cancel", "Cancel transfer", "Cancel transfer", (b) => { lock(); cancelTransfer(t.id, b); }),
      );
      figures.append(actions);
    }

    row.append(seal, who, figures);
    return row;
  });
  ui.rows.replaceChildren(...items);

  const filtered = state.filter !== "ALL";
  ui.empty.hidden = items.length > 0;
  ui.empty.textContent = items.length > 0 ? "" : filtered
    ? `No ${STATUS_LABELS[state.filter].toLowerCase()} transfers for this customer.`
    : "No transfers yet. Send the first one from the left.";

  ui.pager.hidden = items.length === 0;
  ui.count.textContent = `Showing ${items.length} of ${Math.max(state.total, items.length)}`;
  ui.more.hidden = items.length >= state.total;
}

/* ---------- actions ---------- */

async function createTransfer(event) {
  event.preventDefault();
  if (!quoted || !ui.recipient.value || state.busy) return;
  state.busy = true;
  refreshSendButton();
  setFormMessage("", "");

  // One key per attempt: if the connection drops and the person presses Send again, the server
  // recognises the repeat and returns the first transfer instead of creating a second one.
  state.sendKey ??= newKey();
  const result = await api("/transfers", {
    method: "POST",
    headers: { "Idempotency-Key": state.sendKey },
    body: JSON.stringify({
      customerId: state.customerId,
      recipientId: Number(ui.recipient.value),
      amount: quoted.amountCents / 100,
    }),
  });

  state.busy = false;
  refreshSendButton();

  if (!result.ok) {
    setFormMessage("error", result.data?.message || "The transfer could not be created.");
    return;
  }
  state.sendKey = null;
  const t = result.data;
  setFormMessage("ok", `Transfer ${t.id} is pending. Total to pay: ${money(Math.round(t.total * 100))}.`);
  ripple();
  setFilter("ALL", false);
  await reloadTransfers(t.id);
}

async function cancelTransfer(id, button) {
  button.disabled = true;
  const result = await api(`/transfers/${id}/cancel`, { method: "PATCH" });
  if (result.ok) {
    setLedgerMessage("ok", `Transfer ${id} cancelled.`);
  } else {
    setLedgerMessage("error", result.data?.message || `Transfer ${id} could not be cancelled.`);
  }
  await reloadTransfers(result.ok ? id : null); // refresh either way: a conflict means the list was stale
}

function newKey() {
  if (globalThis.crypto?.randomUUID) return crypto.randomUUID();
  return `k-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

async function settleTransfer(id, status) {
  const result = await api(`/transfers/${id}/status`, { method: "PATCH", body: JSON.stringify({ status }) });
  if (result.ok) {
    setLedgerMessage("ok", `Transfer ${id} marked ${STATUS_LABELS[status].toLowerCase()}.`);
  } else {
    setLedgerMessage("error", result.data?.message || `Transfer ${id} could not be updated.`);
  }
  await reloadTransfers(result.ok ? id : null);
}

function setDrawerMessage(node, kind, text) {
  node.dataset.kind = kind;
  node.textContent = text;
}

async function addCustomer(event) {
  event.preventDefault();
  const button = ui.customerForm.querySelector("button");
  button.disabled = true;
  setDrawerMessage(ui.customerMessage, "", "");
  const result = await api("/customers", {
    method: "POST",
    body: JSON.stringify({ fullName: ui.customerName.value, email: ui.customerEmail.value }),
  });
  button.disabled = false;
  if (!result.ok) {
    setDrawerMessage(ui.customerMessage, "error", result.data?.message || "The customer could not be added.");
    return;
  }
  const created = result.data;
  state.customers.push(created);
  state.customerId = created.id;
  fillCustomers();
  ui.customerForm.reset();
  setDrawerMessage(ui.customerMessage, "ok", `${created.fullName} added. Now add a recipient for them.`);
  state.sendKey = null;
  await loadCustomer(created.id);
  $("#recipient-drawer").open = true;
  ui.recipientName.focus();
}

async function addRecipient(event) {
  event.preventDefault();
  if (!state.customerId) return;
  const button = ui.recipientForm.querySelector("button");
  button.disabled = true;
  setDrawerMessage(ui.recipientMessage, "", "");
  const result = await api(`/customers/${state.customerId}/recipients`, {
    method: "POST",
    body: JSON.stringify({
      fullName: ui.recipientName.value,
      countryCode: ui.recipientCountry.value,
      phone: ui.recipientPhone.value.trim() || null,
    }),
  });
  button.disabled = false;
  if (!result.ok) {
    setDrawerMessage(ui.recipientMessage, "error", result.data?.message || "The recipient could not be added.");
    return;
  }
  const created = result.data;
  ui.recipientForm.reset();
  setDrawerMessage(ui.recipientMessage, "ok", `${created.fullName} added. You can send to them now.`);
  setFormMessage("", "");
  await loadCustomer(state.customerId);
  ui.recipient.value = String(created.id);
  refreshSendButton();
}

function setFilter(status, reload = true) {
  state.filter = status;
  ui.filters.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.status === status)));
  if (reload) reloadTransfers();
}

/* ---------- wiring ---------- */

ui.amount.addEventListener("input", () => { state.sendKey = null; updateQuote(); });
ui.form.addEventListener("submit", createTransfer);
ui.recipient.addEventListener("change", () => { state.sendKey = null; refreshSendButton(); });
ui.customerForm.addEventListener("submit", addCustomer);
ui.recipientForm.addEventListener("submit", addRecipient);
ui.more.addEventListener("click", showMore);
ui.customer.addEventListener("change", () => {
  setFormMessage("", "");
  loadCustomer(Number(ui.customer.value));
});
ui.filters.forEach((b) => b.addEventListener("click", () => setFilter(b.dataset.status)));

async function init() {
  rosette.draw(currentU, 0);
  updateQuote();
  checkHealth();

  const customers = await api("/customers");
  if (!customers.ok) {
    setFormMessage("error", customers.data?.message || "Could not load customers.");
    setLedgerMessage("error", "Could not load customers.");
    return;
  }
  state.customers = customers.data;
  if (state.customers.length === 0) {
    ui.customer.replaceChildren(el("option", "", "No customers yet"));
    ui.customer.disabled = true;
    ui.empty.hidden = false;
    ui.empty.textContent = "There are no customers in the database yet. Load sample_data.sql to try the page.";
    return;
  }
  let remembered = null;
  try { remembered = Number(localStorage.getItem("wiremit.customer")); } catch { /* ignore */ }
  const first = state.customers.some((c) => c.id === remembered) ? remembered : state.customers[0].id;
  state.customerId = first;
  fillCustomers();
  await loadCustomer(first);
}

init();
