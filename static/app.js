const eurFormatter = new Intl.NumberFormat("es-ES", {
  style: "currency",
  currency: "EUR",
  minimumFractionDigits: 2,
});

function fmtEur(val) {
  return eurFormatter.format(Number(val || 0));
}

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

const state = {
  month: new Date().toISOString().slice(0, 7),
  view: "dashboard",
  categories: [],
  classifierRules: [],
  dashboard: null,
  transactions: [],
  insights: null,
  txModalType: "expense",
  txCategoryManual: false,
  txTypeManual: false,
  txRecurringManual: false,
  quickCategoryManual: false,
  quickParsed: null,
  simCuts: {},
  syncVersion: null,
  syncInFlight: false,
};

async function api(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.error || "Error al comunicarse con el servidor");
  }
  return data;
}

function showToast(message, isError = false) {
  const container = document.getElementById("toast-container");
  const el = document.createElement("div");
  el.className = `toast${isError ? " error" : ""}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => el.remove(), 3400);
}

function shiftMonth(monthStr, delta) {
  const [y, m] = monthStr.split("-").map(Number);
  const d = new Date(y, m - 1 + delta, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

function setMonth(monthStr) {
  state.month = monthStr;
  document.getElementById("month-input").value = monthStr;
  refreshCurrentView();
}

function switchView(view) {
  state.view = view;
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === view);
  });
  document.querySelectorAll(".view").forEach((sec) => {
    sec.classList.toggle("active", sec.id === `view-${view}`);
  });
  const titles = {
    dashboard: "Resumen mensual",
    transactions: "Movimientos",
    savings: "Ahorro inteligente",
    budgets: "Presupuestos y Metas",
  };
  document.getElementById("page-title").textContent = titles[view] || "ControlWallet";
  refreshCurrentView();
}

function normalizeText(str) {
  return String(str || "")
    .toLowerCase()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function escapeRegExp(str) {
  return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function parseAmountToken(token) {
  let cleaned = String(token || "").replace(/€|eur/gi, "").trim();
  if (cleaned.includes(",") && cleaned.includes(".")) {
    if (cleaned.lastIndexOf(",") > cleaned.lastIndexOf(".")) {
      cleaned = cleaned.replaceAll(".", "").replace(",", ".");
    } else {
      cleaned = cleaned.replaceAll(",", "");
    }
  } else if (cleaned.includes(",")) {
    cleaned = cleaned.replace(",", ".");
  }
  const val = Math.round(parseFloat(cleaned) * 100) / 100;
  return Number.isFinite(val) && val > 0 ? val : null;
}

function classifyTextLocal(text, forcedType = null) {
  const norm = normalizeText(text);
  let best = null;
  let bestLen = -1;

  for (const rule of state.classifierRules) {
    if (forcedType && rule.type !== forcedType) continue;
    for (const kw of rule.keywords) {
      const normKw = normalizeText(kw);
      if (!normKw) continue;
      const rx = new RegExp(`(?:^|[^a-z0-9])${escapeRegExp(normKw)}(?:$|[^a-z0-9])`);
      if (rx.test(norm) && kw.length > bestLen) {
        bestLen = kw.length;
        best = { ...rule, matchedKeyword: kw };
      }
    }
  }

  if (best) {
    const cat = state.categories.find(
      (c) => c.type === best.type && c.name.toLowerCase() === best.category_name.toLowerCase()
    );
    if (cat) {
      return {
        type: best.type,
        category_id: cat.id,
        category_name: cat.name,
        category_icon: cat.icon,
        is_recurring: Boolean(best.is_recurring),
        matched_keyword: best.matchedKeyword,
        confidence: "high",
      };
    }
  }

  const txType = forcedType === "income" ? "income" : "expense";
  const fallbackName = txType === "income" ? "otros ingresos" : "otros gastos";
  const fallback =
    state.categories.find((c) => c.type === txType && c.name.toLowerCase() === fallbackName) ||
    state.categories.find((c) => c.type === txType) ||
    state.categories[0];

  return {
    type: txType,
    category_id: fallback ? fallback.id : null,
    category_name: fallback ? fallback.name : "Otros",
    category_icon: fallback ? fallback.icon : "📦",
    is_recurring: false,
    matched_keyword: null,
    confidence: "low",
  };
}

function parseQuickEntryLocal(rawText) {
  const text = String(rawText || "").replace(/\s+/g, " ").trim();
  if (!text) return null;

  let amount = null;
  let product = text;

  const currRx = /(?:€\s*(\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)|(\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)\s*(?:€|euros?|eur)\b)/i;
  const mCurr = text.match(currRx);
  if (mCurr) {
    amount = parseAmountToken(mCurr[1] || mCurr[2]);
    if (amount !== null) {
      product = (text.slice(0, mCurr.index) + " " + text.slice(mCurr.index + mCurr[0].length)).trim();
    }
  } else {
    const mEnd = text.match(/(?:^|\s)(\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)\s*$/);
    if (mEnd) {
      amount = parseAmountToken(mEnd[1]);
      if (amount !== null) {
        product = text.slice(0, mEnd.index).trim();
      }
    } else {
      const mStart = text.match(/^(\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)\s+(.+)$/);
      if (mStart) {
        amount = parseAmountToken(mStart[1]);
        if (amount !== null) {
          product = mStart[2].trim();
        }
      }
    }
  }

  product = product
    .replace(/^(?:en|de|por)\s+/i, "")
    .replace(/\s+(?:en|de|por)$/i, "")
    .replace(/\s+/g, " ")
    .replace(/^[\s–—.,-]+|[\s–—.,-]+$/g, "");

  let forcedType = null;
  const normFull = normalizeText(text);
  if (/(?:^|[^a-z])(ingreso|ingresado|cobrado|cobre|me pagaron|nomina)(?:$|[^a-z])/.test(normFull)) {
    forcedType = "income";
    product = product.replace(/^(?:ingreso|ingresado|cobrado)\s+/i, "").trim();
  } else if (/(?:^|[^a-z])(gasto|gaste|pague|compra)(?:$|[^a-z])/.test(normFull)) {
    forcedType = "expense";
  }

  if (!product) product = "Movimiento rápido";
  const productClean = product.charAt(0).toUpperCase() + product.slice(1);
  const cls = classifyTextLocal(productClean, forcedType);
  return { amount, product: productClean, ...cls };
}

async function loadCategories() {
  const catData = await api("/api/categories");
  state.categories = catData.categories || [];
  if (!state.classifierRules.length) {
    try {
      const rulesData = await api("/api/classifier-rules");
      state.classifierRules = rulesData.rules || [];
    } catch {
      if (!state.serverOutdatedWarned) {
        state.serverOutdatedWarned = true;
        showToast("Reinicia ControlWallet.bat para activar las últimas funciones del servidor", true);
      }
    }
  }
  populateCategorySelects();
}

function populateCategorySelects() {
  const filterCat = document.getElementById("filter-category");
  const currentFilter = filterCat.value;
  filterCat.innerHTML = `<option value="">Todas las categorías</option>` +
    state.categories
      .map((c) => `<option value="${c.id}">${escapeHtml(c.icon)} ${escapeHtml(c.name)}</option>`)
      .join("");
  filterCat.value = currentFilter;

  const budgetCat = document.getElementById("budget-category");
  budgetCat.innerHTML = state.categories
    .filter((c) => c.type === "expense" && c.bucket !== "savings")
    .map((c) => `<option value="${c.id}">${escapeHtml(c.icon)} ${escapeHtml(c.name)}</option>`)
    .join("");

  populateTxModalCategories();
}

function populateTxModalCategories(selectedId = null) {
  const sel = document.getElementById("tx-category");
  const filtered = state.categories.filter((c) => c.type === state.txModalType);
  sel.innerHTML = filtered
    .map((c) => `<option value="${c.id}">${escapeHtml(c.icon)} ${escapeHtml(c.name)}</option>`)
    .join("");
  if (selectedId && filtered.some((c) => String(c.id) === String(selectedId))) {
    sel.value = String(selectedId);
  }
}

async function refreshCurrentView() {
  try {
    if (state.view === "dashboard") await loadDashboard();
    else if (state.view === "transactions") await loadTransactions();
    else if (state.view === "savings") await loadSavings();
    else if (state.view === "budgets") await loadBudgetsAndGoals();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function loadDashboard() {
  const data = await api(`/api/dashboard?month=${encodeURIComponent(state.month)}`);
  state.dashboard = data;
  document.getElementById("empty-banner").classList.toggle("hidden", data.has_any_data);

  const s = data.summary;
  document.getElementById("kpi-income").textContent = fmtEur(s.income);
  document.getElementById("kpi-expenses").textContent = fmtEur(s.expenses);

  const netEl = document.getElementById("kpi-net");
  netEl.textContent = fmtEur(s.net_saved);
  netEl.className = `kpi-value ${s.net_saved >= 0 ? "positive" : "negative"}`;

  const rateEl = document.getElementById("kpi-rate");
  rateEl.textContent = `${s.savings_rate.toFixed(1)}%`;
  rateEl.className = `kpi-value ${s.savings_rate >= 20 ? "positive" : s.savings_rate > 0 ? "" : "negative"}`;
  const bar = document.getElementById("kpi-rate-bar");
  bar.style.width = `${Math.max(0, Math.min(100, (s.savings_rate / 20) * 100))}%`;
  bar.className = `progress-fill ${s.savings_rate >= 20 ? "ok" : s.savings_rate >= 10 ? "warning" : "exceeded"}`;

  document.getElementById("kpi-income-delta").textContent = formatDelta(s.income_delta_pct, true);
  document.getElementById("kpi-expenses-delta").textContent = formatDelta(s.expenses_delta_pct, false);

  renderForecastCard(data.forecast);
  renderTrendChart(data.trend);
  renderCategoryDonut(data.category_breakdown, s.expenses);
  renderDashboardRecent(data.recent_transactions);
  renderDashboardBudgets(data.budgets, data.goals);
}

function renderForecastCard(f) {
  const card = document.getElementById("forecast-card");
  if (!f || !f.is_current_month) {
    card.classList.add("hidden");
    return;
  }
  card.classList.remove("hidden");
  document.getElementById("forecast-subtitle").textContent =
    `Calculado según tus fijos y el ritmo de los ${f.days_elapsed} días transcurridos del mes.`;
  document.getElementById("forecast-days-badge").textContent =
    `Quedan ${f.days_remaining} días`;

  const daily20 = document.getElementById("forecast-daily-20");
  daily20.textContent = `${fmtEur(f.daily_allowance_20pct)}/día`;
  daily20.className = `forecast-val ${f.daily_allowance_20pct > 0 ? "positive" : "warning"}`;
  document.getElementById("forecast-daily-be").textContent =
    `Tope sin déficit: ${fmtEur(f.daily_allowance_breakeven)}/día`;

  document.getElementById("forecast-var-avg").textContent = `${fmtEur(f.daily_variable_avg)}/día`;
  document.getElementById("forecast-fixed-total").textContent =
    `Fijos registrados: ${fmtEur(f.fixed_expenses)}`;

  const projSave = document.getElementById("forecast-proj-save");
  projSave.textContent = `${f.projected_savings >= 0 ? "+" : ""}${fmtEur(f.projected_savings)}`;
  projSave.className = `forecast-val ${f.projected_savings >= 0 ? "positive" : "negative"}`;
  document.getElementById("forecast-proj-exp").textContent =
    `Gasto proyectado: ${fmtEur(f.projected_expenses)}`;
}

function formatDelta(delta, higherIsGood) {
  if (delta === null || delta === undefined) return "Sin datos del mes anterior";
  const sign = delta > 0 ? "+" : "";
  const verb = delta >= 0 ? "más" : "menos";
  return `${sign}${delta.toFixed(1)}% (${verb} que el mes anterior)`;
}

function renderTrendChart(trend) {
  const box = document.getElementById("chart-trend");
  const maxVal = Math.max(100, ...trend.flatMap((d) => [d.income, d.expenses]));
  const width = 540;
  const height = 220;
  const padL = 48;
  const padB = 30;
  const padT = 16;
  const plotW = width - padL - 12;
  const plotH = height - padT - padB;
  const groupW = plotW / trend.length;
  const barW = Math.min(20, groupW * 0.28);

  const gridLines = [0, 0.5, 1].map((frac) => {
    const y = padT + plotH * (1 - frac);
    const val = Math.round(maxVal * frac);
    return `
      <line x1="${padL}" y1="${y}" x2="${width - 10}" y2="${y}" stroke="var(--border)" stroke-dasharray="3 3" />
      <text x="${padL - 8}" y="${y + 4}" text-anchor="end" font-size="10" fill="var(--muted)">${val}€</text>
    `;
  }).join("");

  const bars = trend.map((d, idx) => {
    const cx = padL + idx * groupW + groupW / 2;
    const hInc = (d.income / maxVal) * plotH;
    const hExp = (d.expenses / maxVal) * plotH;
    const yInc = padT + plotH - hInc;
    const yExp = padT + plotH - hExp;
    return `
      <g>
        <rect x="${cx - barW - 2}" y="${yInc}" width="${barW}" height="${hInc}" rx="4" fill="var(--positive)">
          <title>${escapeHtml(d.label)} — Ingresos: ${fmtEur(d.income)}</title>
        </rect>
        <rect x="${cx + 2}" y="${yExp}" width="${barW}" height="${hExp}" rx="4" fill="var(--negative)">
          <title>${escapeHtml(d.label)} — Gastos: ${fmtEur(d.expenses)}</title>
        </rect>
        <text x="${cx}" y="${height - 8}" text-anchor="middle" font-size="11" fill="var(--muted)">${escapeHtml(d.label)}</text>
      </g>
    `;
  }).join("");

  box.innerHTML = `<svg viewBox="0 0 ${width} ${height}" width="100%" height="220">${gridLines}${bars}</svg>`;
}

function renderCategoryDonut(items, totalExpenses) {
  const container = document.getElementById("chart-categories");
  document.getElementById("donut-total-label").textContent = fmtEur(totalExpenses);

  if (!items.length || totalExpenses <= 0) {
    container.innerHTML = `<p class="muted">No hay gastos registrados este mes.</p>`;
    return;
  }

  const radius = 58;
  const circumference = 2 * Math.PI * radius;
  let offset = 0;

  const slices = items.map((item) => {
    const fraction = item.total / totalExpenses;
    const dash = fraction * circumference;
    const circle = `
      <circle
        cx="80" cy="80" r="${radius}"
        fill="transparent"
        stroke="${escapeHtml(item.color)}"
        stroke-width="22"
        stroke-dasharray="${dash} ${circumference - dash}"
        stroke-dashoffset="${-offset}"
      >
        <title>${escapeHtml(item.name)}: ${fmtEur(item.total)} (${item.percentage}%)</title>
      </circle>
    `;
    offset += dash;
    return circle;
  }).join("");

  const legend = items.slice(0, 6).map((item) => `
    <div class="donut-legend-item">
      <div class="donut-legend-left">
        <span class="dot" style="background:${escapeHtml(item.color)}"></span>
        <span class="donut-legend-name">${escapeHtml(item.icon)} ${escapeHtml(item.name)}</span>
      </div>
      <strong>${fmtEur(item.total)} <span class="muted">(${item.percentage}%)</span></strong>
    </div>
  `).join("");

  container.innerHTML = `
    <svg viewBox="0 0 160 160" width="160" height="160">
      <g transform="rotate(-90 80 80)">${slices}</g>
      <text x="80" y="77" text-anchor="middle" font-size="11" fill="var(--muted)">Total</text>
      <text x="80" y="95" text-anchor="middle" font-size="13" font-weight="700" fill="var(--text)">${fmtEur(totalExpenses)}</text>
    </svg>
    <div class="donut-legend">${legend}</div>
  `;
}

function renderDashboardRecent(items) {
  const el = document.getElementById("dashboard-recent");
  if (!items.length) {
    el.innerHTML = `<p class="muted">Aún no hay movimientos en este mes.</p>`;
    return;
  }
  el.innerHTML = items.map((tx) => `
    <div class="recent-item">
      <div class="recent-left">
        <span>${escapeHtml(tx.category_icon)}</span>
        <div>
          <strong>${escapeHtml(tx.description)}</strong>
          <div class="muted small-text">${escapeHtml(tx.category_name)} · ${escapeHtml(tx.date)}</div>
        </div>
      </div>
      <strong class="${tx.type === "income" ? "positive" : "negative"}">
        ${tx.type === "income" ? "+" : "-"}${fmtEur(tx.amount)}
      </strong>
    </div>
  `).join("");
}

function renderDashboardBudgets(budgets, goals) {
  const el = document.getElementById("dashboard-budgets");
  const blocks = [];

  budgets.slice(0, 3).forEach((b) => {
    blocks.push(`
      <div>
        <div class="rule-row-head">
          <span>${escapeHtml(b.category_icon)} ${escapeHtml(b.category_name)}</span>
          <span>${fmtEur(b.spent)} / ${fmtEur(b.monthly_limit)}</span>
        </div>
        <div class="progress-track compact">
          <div class="progress-fill ${b.status}" style="width:${Math.min(100, b.percentage)}%"></div>
        </div>
      </div>
    `);
  });

  goals.slice(0, 2).forEach((g) => {
    blocks.push(`
      <div>
        <div class="rule-row-head">
          <span>🎯 ${escapeHtml(g.name)}</span>
          <span>${fmtEur(g.current_amount)} / ${fmtEur(g.target_amount)} (${g.percentage}%)</span>
        </div>
        <div class="progress-track compact">
          <div class="progress-fill ok" style="width:${g.percentage}%"></div>
        </div>
      </div>
    `);
  });

  el.innerHTML = blocks.length
    ? blocks.join("")
    : `<p class="muted">Configura presupuestos por categoría o metas de ahorro para hacer seguimiento aquí.</p>`;
}

async function loadTransactions() {
  const params = new URLSearchParams();
  if (!document.getElementById("filter-all-months").checked) {
    params.set("month", state.month);
  }
  const type = document.getElementById("filter-type").value;
  const cat = document.getElementById("filter-category").value;
  const search = document.getElementById("filter-search").value.trim();
  const recurring = document.getElementById("filter-recurring").checked;

  if (type) params.set("type", type);
  if (cat) params.set("category_id", cat);
  if (search) params.set("search", search);
  if (recurring) params.set("recurring", "true");

  const data = await api(`/api/transactions?${params.toString()}`);
  state.transactions = data.transactions || [];
  renderTransactionsTable();
}

function renderTransactionsTable() {
  const tbody = document.getElementById("transactions-tbody");
  if (!state.transactions.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="muted" style="text-align:center;padding:28px;">No se encontraron movimientos con estos filtros.</td></tr>`;
    return;
  }

  tbody.innerHTML = state.transactions.map((tx) => `
    <tr>
      <td>${escapeHtml(tx.date)}</td>
      <td>
        <span class="cat-pill">${escapeHtml(tx.category_icon)} ${escapeHtml(tx.category_name)}</span>
      </td>
      <td>
        <strong>${escapeHtml(tx.description)}</strong>
        ${tx.is_recurring ? '<span class="badge">Recurrente</span>' : ""}
        ${tx.notes ? `<div class="muted small-text">${escapeHtml(tx.notes)}</div>` : ""}
      </td>
      <td class="muted">${escapeHtml(tx.payment_method)}</td>
      <td class="right">
        <strong class="${tx.type === "income" ? "positive" : "negative"}">
          ${tx.type === "income" ? "+" : "-"}${fmtEur(tx.amount)}
        </strong>
      </td>
      <td class="right">
        <button class="icon-btn" title="Editar" onclick="openEditTx(${tx.id})">✏️</button>
        <button class="icon-btn" title="Eliminar" onclick="removeTx(${tx.id})">🗑️</button>
      </td>
    </tr>
  `).join("");
}

async function loadSavings() {
  const threshold = document.getElementById("hormiga-threshold").value || "15";
  const data = await api(`/api/savings-insights?month=${encodeURIComponent(state.month)}&threshold=${encodeURIComponent(threshold)}`);
  state.insights = data;

  document.getElementById("potential-monthly").textContent = `${fmtEur(data.potential_monthly_savings)}/mes`;
  document.getElementById("potential-annual").textContent = `${fmtEur(data.potential_annual_savings)} al año`;

  renderRule503020(data.rule_50_30_20);
  renderOpportunities(data.opportunities);
  renderSimulator(data.simulator_categories, data.summary);
  renderHormiga(data.gastos_hormiga);
  renderRecurring(data.recurring);
}

function renderRule503020(rule) {
  const el = document.getElementById("rule-503020");
  const rows = [
    { key: "needs", label: "Necesidades (objetivo 50%)", data: rule.needs, invert: true },
    { key: "wants", label: "Caprichos / Estilo de vida (objetivo 30%)", data: rule.wants, invert: true },
    { key: "savings", label: "Ahorro real (objetivo 20%)", data: rule.savings, invert: false },
  ];

  el.innerHTML = rows.map((r) => {
    const pct = r.data.percentage;
    const target = r.data.target_pct;
    let status = "ok";
    if (r.invert && pct > target) status = pct > target + 10 ? "exceeded" : "warning";
    if (!r.invert && pct < target) status = pct < 10 ? "exceeded" : "warning";
    return `
      <div>
        <div class="rule-row-head">
          <span>${r.label}</span>
          <strong>${fmtEur(r.data.amount)} (${pct.toFixed(1)}%)</strong>
        </div>
        <div class="progress-track">
          <div class="progress-fill ${status}" style="width:${Math.min(100, pct)}%"></div>
        </div>
        ${rule.has_income ? `<div class="muted small-text">Referencia ideal: ${fmtEur(r.data.ideal_amount)}</div>` : ""}
      </div>
    `;
  }).join("");
}

function renderOpportunities(list) {
  const el = document.getElementById("opportunities-list");
  if (!list.length) {
    el.innerHTML = `<p class="muted">¡Buen trabajo! No se detectan fugas claras este mes o aún faltan más movimientos para analizar.</p>`;
    return;
  }
  el.innerHTML = list.map((op) => `
    <div class="opportunity-card">
      <div class="opportunity-top">
        <strong>${escapeHtml(op.title)}</strong>
        <span class="badge ${escapeHtml(op.priority)}">${escapeHtml(op.tag)}</span>
      </div>
      <div class="muted small-text">${escapeHtml(op.description)}</div>
      <div class="positive"><strong>+${fmtEur(op.monthly_savings)}/mes</strong> · ${fmtEur(op.annual_savings)}/año</div>
    </div>
  `).join("");
}

function renderSimulator(categories, summary) {
  const grid = document.getElementById("simulator-sliders");
  if (!categories.length) {
    grid.innerHTML = `<p class="muted">Registra gastos este mes para simular recortes por categoría.</p>`;
    updateSimulatorTotals(categories, summary);
    return;
  }

  categories.forEach((cat) => {
    if (state.simCuts[cat.category_id] === undefined) {
      state.simCuts[cat.category_id] = cat.suggested_cut_pct;
    }
  });

  grid.innerHTML = categories.map((cat) => {
    const cut = state.simCuts[cat.category_id] ?? 0;
    const saved = (cat.monthly_spent * cut) / 100;
    return `
      <div class="sim-item">
        <div class="sim-item-head">
          <span>${escapeHtml(cat.icon)} ${escapeHtml(cat.name)}</span>
          <span class="positive" id="sim-val-${cat.category_id}">+${fmtEur(saved)}/mes</span>
        </div>
        <input type="range" min="0" max="50" step="5" value="${cut}" data-sim-cat="${cat.category_id}">
        <div class="sim-item-foot">
          <span>Gasto actual: ${fmtEur(cat.monthly_spent)}</span>
          <span id="sim-pct-${cat.category_id}">Recorte: ${cut}%</span>
        </div>
      </div>
    `;
  }).join("");

  grid.querySelectorAll("input[data-sim-cat]").forEach((slider) => {
    slider.addEventListener("input", (e) => {
      const cid = Number(e.target.dataset.simCat);
      state.simCuts[cid] = Number(e.target.value);
      const cat = categories.find((c) => c.category_id === cid);
      const saved = (cat.monthly_spent * state.simCuts[cid]) / 100;
      document.getElementById(`sim-val-${cid}`).textContent = `+${fmtEur(saved)}/mes`;
      document.getElementById(`sim-pct-${cid}`).textContent = `Recorte: ${state.simCuts[cid]}%`;
      updateSimulatorTotals(categories, summary);
    });
  });

  updateSimulatorTotals(categories, summary);
}

function updateSimulatorTotals(categories, summary) {
  const extraMonthly = categories.reduce((acc, cat) => {
    const cut = state.simCuts[cat.category_id] || 0;
    return acc + (cat.monthly_spent * cut) / 100;
  }, 0);
  const income = summary.income || 0;
  const newSaved = summary.net_saved + extraMonthly;
  const newRate = income > 0 ? (newSaved / income) * 100 : 0;

  document.getElementById("sim-monthly-total").textContent = fmtEur(extraMonthly);
  document.getElementById("sim-annual-total").textContent = fmtEur(extraMonthly * 12);
  document.getElementById("sim-new-rate").textContent = `${newRate.toFixed(1)}%`;
}

function renderHormiga(h) {
  const el = document.getElementById("hormiga-panel");
  if (!h.count) {
    el.innerHTML = `<p class="muted">No hay gastos pequeños por debajo de ${fmtEur(h.threshold)} este mes.</p>`;
    return;
  }
  const itemsHtml = h.items.slice(0, 6).map((item) => `
    <div class="recent-item">
      <div class="recent-left">
        <span>${escapeHtml(item.category_icon)}</span>
        <div>
          <strong>${escapeHtml(item.description)}</strong>
          <div class="muted small-text">${escapeHtml(item.date)}</div>
        </div>
      </div>
      <strong>${fmtEur(item.amount)}</strong>
    </div>
  `).join("");

  el.innerHTML = `
    <p>
      <strong>${h.count} compras pequeñas</strong> suman <strong class="negative">${fmtEur(h.total)}</strong> este mes
      (proyección anual: <strong>${fmtEur(h.annual_projection)}</strong>).
    </p>
    <div class="recent-list">${itemsHtml}</div>
  `;
}

function renderRecurring(r) {
  const el = document.getElementById("recurring-panel");
  document.getElementById("recurring-total-badge").textContent = `${fmtEur(r.total_monthly)}/mes`;
  if (!r.items.length) {
    el.innerHTML = `<p class="muted">Marca tus suscripciones o recibos como "recurrentes" para verlos aquí.</p>`;
    return;
  }
  const rows = r.items.map((item) => `
    <div class="recent-item">
      <div class="recent-left">
        <span>${escapeHtml(item.category_icon)}</span>
        <div>
          <strong>${escapeHtml(item.description)}</strong>
          <div class="muted small-text">${escapeHtml(item.category_name)}</div>
        </div>
      </div>
      <strong>${fmtEur(item.amount)}</strong>
    </div>
  `).join("");

  el.innerHTML = `
    <p class="muted small-text">
      Compromiso fijo mensual: <strong>${fmtEur(r.total_monthly)}</strong> (${fmtEur(r.total_annual)}/año).
    </p>
    <div class="recent-list">${rows}</div>
  `;
}

async function loadBudgetsAndGoals() {
  const [budgetsRes, goalsRes] = await Promise.all([
    api(`/api/budgets?month=${encodeURIComponent(state.month)}`),
    api("/api/goals"),
  ]);
  renderBudgetsList(budgetsRes.budgets || []);
  renderGoalsList(goalsRes.goals || []);
}

function renderBudgetsList(budgets) {
  const el = document.getElementById("budgets-list");
  if (!budgets.length) {
    el.innerHTML = `<p class="muted">Aún no has creado ningún presupuesto mensual.</p>`;
    return;
  }
  el.innerHTML = budgets.map((b) => `
    <div class="budget-card">
      <div class="budget-top">
        <strong>${escapeHtml(b.category_icon)} ${escapeHtml(b.category_name)}</strong>
        <div>
          <span class="${b.status === "exceeded" ? "negative" : ""}">${fmtEur(b.spent)} / ${fmtEur(b.monthly_limit)}</span>
          <button class="icon-btn" title="Eliminar" onclick="removeBudget(${b.id})">🗑️</button>
        </div>
      </div>
      <div class="progress-track">
        <div class="progress-fill ${b.status}" style="width:${Math.min(100, b.percentage)}%"></div>
      </div>
      <div class="muted small-text">
        ${b.remaining >= 0 ? `Te quedan ${fmtEur(b.remaining)}` : `Excedido en ${fmtEur(Math.abs(b.remaining))}`} (${b.percentage}%)
      </div>
    </div>
  `).join("");
}

function renderGoalsList(goals) {
  const el = document.getElementById("goals-list");
  if (!goals.length) {
    el.innerHTML = `<p class="muted">Crea tu primera meta de ahorro (ej. fondo de emergencia o viaje).</p>`;
    return;
  }
  el.innerHTML = goals.map((g) => `
    <div class="goal-card">
      <div class="budget-top">
        <strong>🎯 ${escapeHtml(g.name)}</strong>
        <div>
          <span>${fmtEur(g.current_amount)} / ${fmtEur(g.target_amount)}</span>
          <button class="icon-btn" title="Eliminar meta" onclick="removeGoal(${g.id})">🗑️</button>
        </div>
      </div>
      <div class="progress-track">
        <div class="progress-fill ok" style="width:${g.percentage}%"></div>
      </div>
      <div class="muted small-text">
        Progreso: ${g.percentage}% · Falta: ${fmtEur(g.remaining)}
        ${g.deadline ? ` · Fecha objetivo: ${escapeHtml(g.deadline)}` : ""}
      </div>
      <div class="goal-contrib">
        <input type="number" step="0.01" min="1" placeholder="€ a aportar" id="contrib-input-${g.id}">
        <button class="btn btn-secondary btn-sm" onclick="contributeGoal(${g.id})">+ Aportar</button>
      </div>
    </div>
  `).join("");
}

function openNewTxModal() {
  document.getElementById("tx-modal-title").textContent = "Nuevo movimiento";
  document.getElementById("tx-id").value = "";
  document.getElementById("tx-amount").value = "";
  delete document.getElementById("tx-amount").dataset.autofilled;
  document.getElementById("tx-date").value = new Date().toISOString().slice(0, 10);
  document.getElementById("tx-description").value = "";
  document.getElementById("tx-notes").value = "";
  document.getElementById("tx-recurring").checked = false;
  document.getElementById("tx-method").value = "Tarjeta";
  document.getElementById("tx-auto-hint").classList.add("hidden");
  state.txCategoryManual = false;
  state.txTypeManual = false;
  state.txRecurringManual = false;
  setTxModalType("expense");
  document.getElementById("tx-modal").classList.remove("hidden");
  document.getElementById("tx-description").focus();
}

window.openEditTx = function openEditTx(txId) {
  const tx = state.transactions.find((t) => t.id === txId);
  if (!tx) return;
  document.getElementById("tx-modal-title").textContent = "Editar movimiento";
  document.getElementById("tx-id").value = String(tx.id);
  state.txCategoryManual = true;
  state.txTypeManual = true;
  state.txRecurringManual = true;
  setTxModalType(tx.type, tx.category_id);
  document.getElementById("tx-amount").value = String(tx.amount);
  document.getElementById("tx-date").value = tx.date;
  document.getElementById("tx-description").value = tx.description;
  document.getElementById("tx-notes").value = tx.notes || "";
  document.getElementById("tx-method").value = tx.payment_method || "Tarjeta";
  document.getElementById("tx-recurring").checked = Boolean(tx.is_recurring);
  document.getElementById("tx-auto-hint").classList.add("hidden");
  document.getElementById("tx-modal").classList.remove("hidden");
};

window.removeTx = async function removeTx(txId) {
  try {
    await api(`/api/transactions/${txId}`, { method: "DELETE" });
    showToast("Movimiento eliminado");
    refreshCurrentView();
  } catch (err) {
    showToast(err.message, true);
  }
};

window.removeBudget = async function removeBudget(budgetId) {
  try {
    await api(`/api/budgets/${budgetId}`, { method: "DELETE" });
    showToast("Presupuesto eliminado");
    loadBudgetsAndGoals();
  } catch (err) {
    showToast(err.message, true);
  }
};

window.removeGoal = async function removeGoal(goalId) {
  try {
    await api(`/api/goals/${goalId}`, { method: "DELETE" });
    showToast("Meta eliminada");
    loadBudgetsAndGoals();
  } catch (err) {
    showToast(err.message, true);
  }
};

window.contributeGoal = async function contributeGoal(goalId) {
  const input = document.getElementById(`contrib-input-${goalId}`);
  const amount = Number(input.value);
  if (!amount || amount <= 0) {
    showToast("Introduce un importe positivo para aportar", true);
    return;
  }
  try {
    await api(`/api/goals/${goalId}/contribute`, {
      method: "POST",
      body: JSON.stringify({ amount }),
    });
    showToast(`Aportados ${fmtEur(amount)} a tu meta`);
    loadBudgetsAndGoals();
  } catch (err) {
    showToast(err.message, true);
  }
};

function setTxModalType(type, categoryId = null) {
  state.txModalType = type;
  document.querySelectorAll(".seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.txType === type);
  });
  populateTxModalCategories(categoryId);
}

function closeTxModal() {
  document.getElementById("tx-modal").classList.add("hidden");
}

function openCategoriesModal() {
  renderCategoriesManager();
  document.getElementById("cat-modal").classList.remove("hidden");
}

function renderCategoriesManager() {
  const container = document.getElementById("categories-manager-list");
  const bucketLabels = {
    needs: "Necesidad (50%)",
    wants: "Capricho (30%)",
    savings: "Ahorro (20%)",
    income: "Ingreso",
  };
  container.innerHTML = state.categories.map((c) => `
    <div class="cat-manager-row">
      <div class="recent-left">
        <span class="dot" style="background:${escapeHtml(c.color)}"></span>
        <span>${escapeHtml(c.icon)} <strong>${escapeHtml(c.name)}</strong></span>
        <span class="badge">${escapeHtml(bucketLabels[c.bucket] || c.bucket)}</span>
      </div>
      <button class="icon-btn" title="Eliminar categoría" onclick="removeCategory(${c.id})">🗑️</button>
    </div>
  `).join("");
}

window.removeCategory = async function removeCategory(catId) {
  try {
    await api(`/api/categories/${catId}`, { method: "DELETE" });
    showToast("Categoría eliminada");
    await loadCategories();
    renderCategoriesManager();
    refreshCurrentView();
  } catch (err) {
    showToast(err.message, true);
  }
};

function initTheme() {
  const saved = localStorage.getItem("cw-theme") || "light";
  document.documentElement.setAttribute("data-theme", saved);
}

function toggleTheme() {
  const current = document.documentElement.getAttribute("data-theme") || "light";
  const next = current === "dark" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", next);
  localStorage.setItem("cw-theme", next);
}

async function handleLoadDemo() {
  try {
    await api("/api/demo-data", { method: "POST" });
    showToast("Datos de ejemplo cargados");
    refreshCurrentView();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function handleResetData() {
  try {
    await api("/api/reset-data", { method: "POST" });
    showToast("Datos eliminados");
    refreshCurrentView();
  } catch (err) {
    showToast(err.message, true);
  }
}

function setupEvents() {
  document.getElementById("month-input").value = state.month;
  document.getElementById("month-input").addEventListener("change", (e) => {
    if (e.target.value) setMonth(e.target.value);
  });
  document.getElementById("btn-prev-month").addEventListener("click", () => setMonth(shiftMonth(state.month, -1)));
  document.getElementById("btn-next-month").addEventListener("click", () => setMonth(shiftMonth(state.month, 1)));

  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });
  document.querySelectorAll("[data-jump]").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.jump));
  });

  document.getElementById("btn-new-tx").addEventListener("click", openNewTxModal);
  document.getElementById("btn-empty-add").addEventListener("click", openNewTxModal);
  document.getElementById("btn-empty-demo").addEventListener("click", handleLoadDemo);
  document.getElementById("btn-categories").addEventListener("click", openCategoriesModal);
  document.getElementById("btn-backup-db").addEventListener("click", () => {
    window.location.href = "/api/backup.db";
  });
  document.getElementById("btn-demo-data").addEventListener("click", handleLoadDemo);
  document.getElementById("btn-reset-data").addEventListener("click", handleResetData);
  document.getElementById("btn-theme").addEventListener("click", toggleTheme);

  document.getElementById("cat-modal-close").addEventListener("click", () => {
    document.getElementById("cat-modal").classList.add("hidden");
  });
  document.getElementById("cat-type").addEventListener("change", (e) => {
    const bucketSel = document.getElementById("cat-bucket");
    if (e.target.value === "income") {
      bucketSel.innerHTML = `<option value="income">Ingreso</option>`;
    } else {
      bucketSel.innerHTML = `
        <option value="needs">Necesidad (50%)</option>
        <option value="wants" selected>Capricho (30%)</option>
        <option value="savings">Ahorro (20%)</option>
      `;
    }
  });
  document.getElementById("form-category").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/categories", {
        method: "POST",
        body: JSON.stringify({
          name: document.getElementById("cat-name").value.trim(),
          type: document.getElementById("cat-type").value,
          bucket: document.getElementById("cat-bucket").value,
          icon: document.getElementById("cat-icon").value.trim() || "🏷️",
          color: document.getElementById("cat-color").value,
        }),
      });
      document.getElementById("cat-name").value = "";
      showToast("Categoría creada");
      await loadCategories();
      renderCategoriesManager();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("tx-modal-close").addEventListener("click", closeTxModal);
  document.getElementById("tx-modal-cancel").addEventListener("click", closeTxModal);
  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.txTypeManual = true;
      state.txCategoryManual = false;
      setTxModalType(btn.dataset.txType);
    });
  });

  document.getElementById("tx-category").addEventListener("change", () => {
    state.txCategoryManual = true;
  });
  document.getElementById("tx-recurring").addEventListener("change", () => {
    state.txRecurringManual = true;
  });

  document.getElementById("tx-description").addEventListener("input", (e) => {
    if (document.getElementById("tx-id").value) return;
    const raw = e.target.value;
    const hintEl = document.getElementById("tx-auto-hint");
    if (!raw.trim()) {
      hintEl.classList.add("hidden");
      return;
    }
    const parsed = parseQuickEntryLocal(raw);
    if (!parsed) return;

    if (!state.txTypeManual && parsed.confidence === "high" && parsed.type !== state.txModalType) {
      setTxModalType(parsed.type, parsed.category_id);
    } else if (!state.txCategoryManual && parsed.category_id) {
      document.getElementById("tx-category").value = String(parsed.category_id);
    }
    if (!state.txRecurringManual) {
      document.getElementById("tx-recurring").checked = Boolean(parsed.is_recurring);
    }

    const amountInput = document.getElementById("tx-amount");
    if (parsed.amount !== null && !amountInput.matches(":focus") && (!amountInput.value || amountInput.dataset.autofilled === "1")) {
      amountInput.value = String(parsed.amount);
      amountInput.dataset.autofilled = "1";
    }

    const parts = [`${parsed.category_icon} ${parsed.category_name}`];
    if (parsed.product && parsed.product.toLowerCase() !== raw.trim().toLowerCase()) {
      parts.push(`Producto: ${parsed.product}`);
    }
    if (parsed.amount !== null) {
      parts.push(`Importe: ${fmtEur(parsed.amount)}`);
    }
    hintEl.textContent = `✨ Detectado: ${parts.join(" · ")}`;
    hintEl.classList.remove("hidden");
  });

  document.getElementById("tx-amount").addEventListener("input", (e) => {
    delete e.target.dataset.autofilled;
  });

  // Quick Smart Entry bar on Dashboard
  const quickInput = document.getElementById("quick-entry-input");
  const quickCatSel = document.getElementById("quick-prev-category");
  quickCatSel.addEventListener("change", () => {
    state.quickCategoryManual = true;
  });

  quickInput.addEventListener("input", () => {
    const raw = quickInput.value;
    const preview = document.getElementById("quick-entry-preview");
    if (raw.trim().length < 2) {
      preview.classList.add("hidden");
      state.quickParsed = null;
      state.quickCategoryManual = false;
      return;
    }
    const parsed = parseQuickEntryLocal(raw);
    state.quickParsed = parsed;
    preview.classList.remove("hidden");

    document.getElementById("quick-prev-product").textContent = parsed.product;
    const amtEl = document.getElementById("quick-prev-amount");
    if (parsed.amount !== null) {
      amtEl.textContent = `${parsed.type === "income" ? "+" : "-"}${fmtEur(parsed.amount)}`;
      amtEl.className = parsed.type === "income" ? "positive" : "negative";
    } else {
      amtEl.textContent = "Falta importe";
      amtEl.className = "warning";
    }

    const typeBadge = document.getElementById("quick-prev-type");
    typeBadge.textContent = parsed.type === "income" ? "Ingreso" : "Gasto";
    typeBadge.className = `badge ${parsed.type === "income" ? "" : "alta"}`;

    document.getElementById("quick-prev-rec").classList.toggle("hidden", !parsed.is_recurring);

    const sameTypeCats = state.categories.filter((c) => c.type === parsed.type);
    const prevManualVal = state.quickCategoryManual ? quickCatSel.value : null;
    quickCatSel.innerHTML = sameTypeCats
      .map((c) => `<option value="${c.id}">${escapeHtml(c.icon)} ${escapeHtml(c.name)}</option>`)
      .join("");
    if (prevManualVal && sameTypeCats.some((c) => String(c.id) === prevManualVal)) {
      quickCatSel.value = prevManualVal;
    } else if (parsed.category_id) {
      quickCatSel.value = String(parsed.category_id);
      state.quickCategoryManual = false;
    }
  });

  document.getElementById("form-quick-entry").addEventListener("submit", async (e) => {
    e.preventDefault();
    const raw = quickInput.value.trim();
    if (!raw) return;
    const parsed = parseQuickEntryLocal(raw);
    if (!parsed || parsed.amount === null) {
      showToast("Incluye también el importe (ej. «Café 2,50» o «Mercadona 42»)", true);
      quickInput.focus();
      return;
    }
    const chosenCatId = Number(quickCatSel.value || parsed.category_id);
    const chosenCat = state.categories.find((c) => c.id === chosenCatId);
    try {
      await api("/api/transactions", {
        method: "POST",
        body: JSON.stringify({
          type: parsed.type,
          amount: parsed.amount,
          category_id: chosenCatId,
          description: parsed.product,
          date: new Date().toISOString().slice(0, 10),
          is_recurring: parsed.is_recurring,
          payment_method: parsed.type === "income" ? "Transferencia" : "Tarjeta",
          notes: "",
        }),
      });
      quickInput.value = "";
      document.getElementById("quick-entry-preview").classList.add("hidden");
      state.quickParsed = null;
      state.quickCategoryManual = false;
      const catLabel = chosenCat ? `${chosenCat.icon} ${chosenCat.name}` : parsed.category_name;
      showToast(`Añadido: ${parsed.product} (${fmtEur(parsed.amount)}) → ${catLabel}`);
      refreshCurrentView();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("form-tx").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = document.getElementById("tx-id").value;
    let descValue = document.getElementById("tx-description").value.trim();
    if (!id && document.getElementById("tx-amount").dataset.autofilled === "1") {
      const parsed = parseQuickEntryLocal(descValue);
      if (parsed && parsed.product) descValue = parsed.product;
    }
    const payload = {
      type: state.txModalType,
      amount: Number(document.getElementById("tx-amount").value),
      category_id: Number(document.getElementById("tx-category").value),
      date: document.getElementById("tx-date").value,
      description: descValue,
      notes: document.getElementById("tx-notes").value.trim(),
      payment_method: document.getElementById("tx-method").value,
      is_recurring: document.getElementById("tx-recurring").checked,
    };
    try {
      if (id) {
        await api(`/api/transactions/${id}`, { method: "PUT", body: JSON.stringify(payload) });
        showToast("Movimiento actualizado");
      } else {
        await api("/api/transactions", { method: "POST", body: JSON.stringify(payload) });
        showToast("Movimiento guardado");
      }
      closeTxModal();
      refreshCurrentView();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  ["filter-type", "filter-category", "filter-recurring", "filter-all-months"].forEach((id) => {
    document.getElementById(id).addEventListener("change", loadTransactions);
  });
  document.getElementById("filter-search").addEventListener("input", loadTransactions);
  document.getElementById("hormiga-threshold").addEventListener("change", loadSavings);

  document.getElementById("btn-clone-recurring").addEventListener("click", async () => {
    try {
      const res = await api("/api/recurring/clone", {
        method: "POST",
        body: JSON.stringify({ month: state.month }),
      });
      if (res.cloned > 0) {
        showToast(`Copiados ${res.cloned} movimientos fijos desde ${res.source_month}`);
      } else if (res.skipped > 0) {
        showToast(`Los ${res.skipped} movimientos fijos de ${res.source_month} ya estaban en este mes`);
      } else {
        showToast(`No había movimientos recurrentes en ${res.source_month}`);
      }
      refreshCurrentView();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("btn-export-csv").addEventListener("click", () => {
    const allMonths = document.getElementById("filter-all-months").checked;
    const query = allMonths ? "" : `?month=${encodeURIComponent(state.month)}`;
    window.location.href = `/api/export.csv${query}`;
  });

  document.getElementById("input-import-csv").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    try {
      const text = await file.text();
      const res = await api("/api/import.csv", {
        method: "POST",
        body: JSON.stringify({ csv: text }),
      });
      const autoNote = res.auto_categorized ? ` (${res.auto_categorized} autoclasificados)` : "";
      const errNote = res.error_count ? ` · ${res.error_count} filas omitidas` : "";
      showToast(`Importados ${res.imported} movimientos${autoNote}${errNote}`);
      loadTransactions();
    } catch (err) {
      showToast(err.message, true);
    } finally {
      e.target.value = "";
    }
  });

  document.getElementById("form-budget").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/budgets", {
        method: "POST",
        body: JSON.stringify({
          category_id: Number(document.getElementById("budget-category").value),
          monthly_limit: Number(document.getElementById("budget-limit").value),
        }),
      });
      document.getElementById("budget-limit").value = "";
      showToast("Presupuesto guardado");
      loadBudgetsAndGoals();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("form-goal").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/goals", {
        method: "POST",
        body: JSON.stringify({
          name: document.getElementById("goal-name").value.trim(),
          target_amount: Number(document.getElementById("goal-target").value),
          current_amount: Number(document.getElementById("goal-current").value || 0),
          deadline: document.getElementById("goal-deadline").value,
        }),
      });
      e.target.reset();
      showToast("Meta de ahorro creada");
      loadBudgetsAndGoals();
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

async function syncVersionNow() {
  try {
    const data = await api("/api/sync");
    state.syncVersion = data.version;
  } catch {
    // Ignore transient sync errors
  }
}

async function checkForRemoteChanges() {
  if (state.syncInFlight || document.visibilityState === "hidden") return;
  state.syncInFlight = true;
  try {
    const data = await api("/api/sync");
    if (state.syncVersion === null) {
      state.syncVersion = data.version;
      return;
    }
    if (data.version !== state.syncVersion) {
      state.syncVersion = data.version;
      await loadCategories();
      await refreshCurrentView();
    }
  } catch {
    // Server may be restarting; retry on next tick
  } finally {
    state.syncInFlight = false;
  }
}

(async function bootstrap() {
  initTheme();
  setupEvents();
  try {
    await loadCategories();
    await loadDashboard();
    await syncVersionNow();
  } catch (err) {
    showToast(err.message, true);
  }
  setInterval(checkForRemoteChanges, 1000);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") checkForRemoteChanges();
  });
  window.addEventListener("focus", checkForRemoteChanges);
})();
