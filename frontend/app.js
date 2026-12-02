const API = window.APP_CONFIG.API_BASE;
const COLORS = ["#2563eb", "#16a34a", "#f59e0b", "#dc2626", "#9333ea", "#0891b2", "#db2777", "#65a30d"];
const TOKEN_KEY = "ni_token";

const state = { charts: {}, dietColors: {}, page: 1, totalPages: 1, view: "recipes", mode: "login" };
const $ = (id) => document.getElementById(id);
const cap = (s) => (s ? String(s).charAt(0).toUpperCase() + String(s).slice(1) : "");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/* =================== session =================== */
function getToken() { try { return sessionStorage.getItem(TOKEN_KEY); } catch { return null; } }
function setToken(t) { try { t ? sessionStorage.setItem(TOKEN_KEY, t) : sessionStorage.removeItem(TOKEN_KEY); } catch { /* ignore */ } }

class ApiError extends Error { constructor(msg, status) { super(msg); this.status = status; } }

async function api(path, { method = "GET", params, body, auth = true } = {}) {
  const url = new URL(`${API}/${path}`);
  Object.entries(params || {}).forEach(([k, v]) => v !== undefined && v !== null && v !== "" && url.searchParams.set(k, v));
  const headers = { "Content-Type": "application/json" };
  if (auth && getToken()) headers.Authorization = `Bearer ${getToken()}`;
  const t0 = performance.now();
  const res = await fetch(url, { method, headers, body: body ? JSON.stringify(body) : undefined });
  const data = await res.json().catch(() => ({}));
  data._roundTrip = Math.round(performance.now() - t0);
  if (res.status === 401 && auth) { logout("Your session has ended. Please log in again."); throw new ApiError("Please log in.", 401); }
  if (!res.ok) throw new ApiError(data.error || `Request failed (${res.status})`, res.status);
  return data;
}

/* =================== auth screen =================== */
function showAuth(message) {
  $("appView").classList.add("hidden");
  $("authView").classList.remove("hidden");
  showAuthError(message);
}

function showAuthError(msg) {
  $("authError").textContent = msg || "";
  $("authError").classList.toggle("hidden", !msg);
}

function setMode(mode) {
  state.mode = mode;
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === mode));
  const reg = mode === "register";
  $("nameRow").classList.toggle("hidden", !reg);
  $("pwHint").classList.toggle("hidden", !reg);
  $("authSubmit").textContent = reg ? "Create account" : "Log in";
  $("authPassword").autocomplete = reg ? "new-password" : "current-password";
  showAuthError("");
}

document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => setMode(t.dataset.tab)));

$("authForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("authSubmit");
  btn.disabled = true;
  showAuthError("");
  try {
    const body = { email: $("authEmail").value, password: $("authPassword").value };
    if (state.mode === "register") body.name = $("authName").value;
    const data = await api(state.mode === "register" ? "auth/register" : "auth/login", { method: "POST", body, auth: false });
    setToken(data.token);
    $("authPassword").value = "";
    await enterDashboard(data.user);
  } catch (err) {
    showAuthError(err.message);
  } finally {
    btn.disabled = false;
  }
});

$("githubBtn").addEventListener("click", () => { window.location.href = `${API}/auth/github/login`; });

function logout(message) {
  setToken(null);
  Object.values(state.charts).forEach((c) => c.destroy());
  state.charts = {};
  showAuth(message);
}
$("logoutBtn").addEventListener("click", () => logout(""));

/* =================== dashboard =================== */
async function enterDashboard(user) {
  $("userName").textContent = user.name || user.login || user.email || "User";
  $("userAvatar").classList.toggle("hidden", !user.avatar_url);
  if (user.avatar_url) $("userAvatar").src = user.avatar_url;
  $("authView").classList.add("hidden");
  $("appView").classList.remove("hidden");
  await run(async () => {
    const st = await loadStatus();
    await Promise.all([loadCharts(), searchRecipes(1)]);
    return st;
  });
}

function setRequestMeta(data, label) {
  const m = data.metadata || {};
  $("metaExec").textContent = `${m.execution_time_ms ?? "–"} ms`;
  $("metaServed").textContent = `${label || m.served_from || ""} · round-trip ${data._roundTrip} ms${m.cosmos_request_units ? ` · ${m.cosmos_request_units} RU` : ""}`;
}

async function loadStatus() {
  const st = await api("status");
  $("metaRecords").textContent = (st.clean_rows ?? 0).toLocaleString();
  $("metaRaw").textContent = `${(st.raw_rows ?? 0).toLocaleString()} rows in the uploaded file`;
  $("metaComputed").textContent = st.last_processed_at ? new Date(st.last_processed_at).toLocaleString() : "Not yet";
  $("metaRun").textContent = `Processing run #${st.processing_runs ?? 0} · file version ${st.source_fingerprint ?? "–"}`;
  $("metaProc").textContent = `Cleaning ${st.cleaning_ms ?? "–"} ms · Calculation ${st.calculation_ms ?? "–"} ms`;
  if (!Object.keys(state.dietColors).length && st.diet_types) {
    st.diet_types.forEach((t, i) => (state.dietColors[t] = COLORS[i % COLORS.length]));
    const opts = st.diet_types.map((t) => `<option value="${esc(t)}">${esc(cap(t))}</option>`).join("");
    $("chartDiet").innerHTML = `<option value="all">All Diet Types</option>${opts}`;
    $("fDiet").innerHTML = `<option value="all">All Diet Types</option>${opts}`;
    $("fCuisine").innerHTML = `<option value="all">All Cuisines</option>` +
      (st.cuisines || []).map((c) => `<option value="${esc(c)}">${esc(cap(c))}</option>`).join("");
  }
  return st;
}

const colorFor = (diet) => state.dietColors[diet] || "#6b7280";

function drawChart(id, config) {
  if (state.charts[id]) state.charts[id].destroy();
  state.charts[id] = new Chart($(id), config);
}

async function loadCharts() {
  const d = await api("insights", { params: { diet: $("chartDiet").value } });
  setRequestMeta(d);
  drawChart("barChart", {
    type: "bar",
    data: {
      labels: d.bar_chart.labels.map(cap),
      datasets: [
        { label: "Protein (g)", data: d.bar_chart.protein, backgroundColor: "#2563eb" },
        { label: "Carbs (g)", data: d.bar_chart.carbs, backgroundColor: "#16a34a" },
        { label: "Fat (g)", data: d.bar_chart.fat, backgroundColor: "#f59e0b" },
      ],
    },
    options: { maintainAspectRatio: false, plugins: { legend: { labels: { boxWidth: 12 } } } },
  });
  const byDiet = {};
  d.scatter_plot.forEach((p) => (byDiet[p.diet] ||= []).push({ x: p.protein, y: p.carbs }));
  const p98 = (vals) => { const s = [...vals].sort((a, b) => a - b); return Math.ceil(s[Math.floor(s.length * 0.98)] || 0); };
  drawChart("scatterChart", {
    type: "scatter",
    data: { datasets: Object.entries(byDiet).map(([diet, pts]) => ({ label: cap(diet), data: pts, backgroundColor: colorFor(diet) + "99", pointRadius: 3 })) },
    options: {
      maintainAspectRatio: false,
      plugins: { legend: { labels: { boxWidth: 10 } } },
      scales: {
        x: { min: 0, max: p98(d.scatter_plot.map((p) => p.protein)) || undefined, title: { display: true, text: "Protein (g)" } },
        y: { min: 0, max: p98(d.scatter_plot.map((p) => p.carbs)) || undefined, title: { display: true, text: "Carbs (g) – axes cut at 98th pct" } },
      },
    },
  });
  drawChart("pieChart", {
    type: "pie",
    data: { labels: d.pie_chart.labels.map(cap), datasets: [{ data: d.pie_chart.values, backgroundColor: d.pie_chart.labels.map(colorFor) }] },
    options: { maintainAspectRatio: false, plugins: { legend: { position: "right", labels: { boxWidth: 12 } } } },
  });
  const { labels, matrix } = d.heatmap;
  const color = (v) => (v >= 0 ? `rgba(37,99,235,${0.12 + Math.min(Math.abs(v), 1) * 0.88})` : `rgba(220,38,38,${0.12 + Math.min(Math.abs(v), 1) * 0.88})`);
  let html = `<div></div>${labels.map((l) => `<div class="hm-label">${l}</div>`).join("")}`;
  matrix.forEach((row, i) => {
    html += `<div class="hm-label">${labels[i]}</div>`;
    row.forEach((v) => { html += `<div class="hm-cell" style="background:${color(v)};color:${Math.abs(v) > 0.5 ? "#fff" : "#111"}">${v.toFixed(2)}</div>`; });
  });
  $("heatmap").innerHTML = html + `<div class="hm-legend"><span>−1</span><span>Pearson r</span><span>+1</span></div>`;
  return d;
}

/* ---------- recipe search + pagination ---------- */
function highlight(text, q) {
  let out = esc(text);
  (q || "").trim().split(/\s+/).filter(Boolean).forEach((w) => {
    const safe = esc(w).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    out = out.replace(new RegExp(`(${safe})`, "gi"), "<mark>$1</mark>");
  });
  return out;
}

async function searchRecipes(page = 1) {
  state.view = "recipes";
  const q = $("q").value.trim();
  const d = await api("recipes", {
    params: { q, diet: $("fDiet").value, cuisine: $("fCuisine").value, sort: $("fSort").value, page, page_size: $("fSize").value },
  });
  setRequestMeta(d);
  state.page = d.page;
  state.totalPages = d.total_pages;
  if (!d.total_records) {
    $("results").innerHTML = `<p class="muted">No recipes match your search. Try another keyword or filter.</p>`;
    $("pagination").innerHTML = "";
    return d;
  }
  const from = (d.page - 1) * d.page_size + 1;
  const to = from + d.recipes.length - 1;
  const rows = d.recipes.map((r) => `<tr><td>${highlight(r.Recipe_name, q)}</td><td>${esc(cap(r.Diet_type))}</td><td>${highlight(cap(r.Cuisine_type), q)}</td><td>${r.Protein}</td><td>${r.Carbs}</td><td>${r.Fat}</td></tr>`).join("");
  $("results").innerHTML = `
    <p class="muted">${d.total_records.toLocaleString()} recipe${d.total_records === 1 ? "" : "s"}${q ? ` matching “${esc(q)}”` : ""} · showing ${from}–${to}</p>
    <table><thead><tr><th>Recipe</th><th>Diet</th><th>Cuisine</th><th>Protein (g)</th><th>Carbs (g)</th><th>Fat (g)</th></tr></thead><tbody>${rows}</tbody></table>`;
  renderPagination();
  return d;
}

function renderPagination() {
  const { page, totalPages } = state;
  const b = (label, target, opts = {}) => `<button data-page="${target}" class="${opts.active ? "active" : ""}" ${opts.disabled ? "disabled" : ""}>${label}</button>`;
  const pages = new Set([1, totalPages, page - 2, page - 1, page, page + 1, page + 2].filter((p) => p >= 1 && p <= totalPages));
  let html = `<div class="page-info">Page ${page} of ${totalPages.toLocaleString()}</div>`;
  html += b("« First", 1, { disabled: page <= 1 }) + b("Previous", page - 1, { disabled: page <= 1 });
  let last = 0;
  [...pages].sort((a, c) => a - c).forEach((p) => {
    if (p - last > 1) html += `<span class="gap">…</span>`;
    html += b(p.toLocaleString(), p, { active: p === page });
    last = p;
  });
  html += b("Next", page + 1, { disabled: page >= totalPages }) + b("Last »", totalPages, { disabled: page >= totalPages });
  $("pagination").innerHTML = html;
}

$("pagination").addEventListener("click", (e) => {
  const p = Number(e.target.dataset.page);
  if (p) run(() => searchRecipes(p));
});
$("searchForm").addEventListener("submit", (e) => { e.preventDefault(); run(() => searchRecipes(1)); });
["fDiet", "fCuisine", "fSort", "fSize"].forEach((id) => $(id).addEventListener("change", () => run(() => searchRecipes(1))));
$("resetBtn").addEventListener("click", () => {
  $("q").value = ""; $("fDiet").value = "all"; $("fCuisine").value = "all"; $("fSort").value = ""; $("fSize").value = "10";
  run(() => searchRecipes(1));
});
$("chartDiet").addEventListener("change", () => run(loadCharts));

/* ---------- API buttons ---------- */
async function showInsights() {
  state.view = "insights";
  const d = await api("insights", { params: { diet: $("chartDiet").value } });
  setRequestMeta(d);
  const rows = d.bar_chart.labels.map((l, i) => `<tr><td>${esc(cap(l))}</td><td>${d.bar_chart.protein[i]}</td><td>${d.bar_chart.carbs[i]}</td><td>${d.bar_chart.fat[i]}</td><td>${d.pie_chart.values[d.pie_chart.labels.indexOf(l)] ?? "–"}</td></tr>`).join("");
  const top = d.top_protein_recipes.map((r) => `<li><b>${esc(cap(r.Diet_type))}:</b> ${esc(r.Recipe_name)} (${Number(r.Protein).toFixed(1)} g protein)</li>`).join("");
  $("results").innerHTML = `<p class="muted">Average macronutrients by diet type (g per recipe) · precomputed in run #${d.metadata.processing_run}</p>
    <table><thead><tr><th>Diet</th><th>Protein</th><th>Carbs</th><th>Fat</th><th>Recipes</th></tr></thead><tbody>${rows}</tbody></table>
    <p class="muted" style="margin-top:14px">Highest-protein recipe per diet</p><ul>${top}</ul>`;
  $("pagination").innerHTML = "";
}

async function showClusters() {
  state.view = "clusters";
  const d = await api("clusters", { params: { diet: $("chartDiet").value } });
  setRequestMeta(d);
  const cards = d.clusters.map((c) => `<div class="cluster"><h4>Cluster ${c.cluster}: ${esc(c.label)}</h4>
      <div>${c.size.toLocaleString()} recipes</div>
      <div class="muted">Centroid – P ${c.centroid.protein} g · C ${c.centroid.carbs} g · F ${c.centroid.fat} g</div>
      <div class="muted">${Object.entries(c.diet_mix).map(([k, v]) => `${esc(cap(k))} ${v}`).join(" · ")}</div></div>`).join("");
  $("results").innerHTML = `<p class="muted">K-means (k = ${d.k}) on standardised protein/carbs/fat · precomputed in run #${d.metadata.processing_run}</p><div class="cluster-grid">${cards}</div>`;
  $("pagination").innerHTML = "";
}

async function showStatus() {
  state.view = "status";
  const st = await loadStatus();
  const rows = (st.history || []).map((h) => `<tr><td>#${h.run}</td><td>${new Date(h.at).toLocaleString()}</td><td><code>${esc(h.fingerprint)}</code></td><td>${h.raw_rows.toLocaleString()}</td><td>${h.clean_rows.toLocaleString()}</td><td>${h.cleaning_ms} ms</td><td>${h.calculation_ms} ms</td></tr>`).join("");
  $("results").innerHTML = `<p class="muted">Every time All_Diets.csv changes, the blob trigger cleans the data and calculates the results once. Dashboard requests only read the stored results.
      Uploads with identical content skipped: ${st.skipped_unchanged || 0}.</p>
    <table class="history"><thead><tr><th>Run</th><th>Processed at</th><th>File version</th><th>Rows uploaded</th><th>Rows after cleaning</th><th>Cleaning</th><th>Calculation</th></tr></thead><tbody>${rows}</tbody></table>`;
  $("pagination").innerHTML = "";
}

$("btnInsights").addEventListener("click", (e) => run(showInsights, e.currentTarget));
$("btnRecipes").addEventListener("click", (e) => run(() => searchRecipes(1), e.currentTarget));
$("btnClusters").addEventListener("click", (e) => run(showClusters, e.currentTarget));
$("btnStatus").addEventListener("click", (e) => run(showStatus, e.currentTarget));

async function run(fn, button) {
  if (button) button.disabled = true;
  try { return await fn(); } catch (err) {
    if (err.status !== 401) $("results").innerHTML = `<p class="error">${esc(err.message)}</p>`;
  } finally { if (button) button.disabled = false; }
}

/* =================== start =================== */
(async function init() {
  // returning from GitHub: the API redirects to /#token=... or /#error=...
  const hash = new URLSearchParams(window.location.hash.slice(1));
  if (hash.get("token")) setToken(hash.get("token"));
  const hashError = hash.get("error");
  if (window.location.hash) history.replaceState(null, "", window.location.pathname);

  if (!getToken()) return showAuth(hashError);
  try {
    const { user } = await api("auth/me");
    await enterDashboard(user);
  } catch (err) {
    if (err.status !== 401) showAuth(err.message);
  }
})();
