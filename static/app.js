const form = document.getElementById("shorten-form");
const urlInput = document.getElementById("target-url");
const aliasInput = document.getElementById("custom-alias");
const expiresSelect = document.getElementById("expires-in");
const submitBtn = document.getElementById("submit-btn");
const errorBox = document.getElementById("error-box");
const resultBox = document.getElementById("result-box");
const shortLinkEl = document.getElementById("short-link");
const copyBtn = document.getElementById("copy-btn");
const resultQrBtn = document.getElementById("result-qr-btn");
const resultStatsBtn = document.getElementById("result-stats-btn");
const searchInput = document.getElementById("search-input");
const tbody = document.getElementById("links-tbody");
const toastEl = document.getElementById("toast");

const statsModal = document.getElementById("stats-modal");
const statsClose = document.getElementById("stats-close");
const statsTitle = document.getElementById("stats-title");
const statsTarget = document.getElementById("stats-target");
const stTotal = document.getElementById("st-total");
const stDays = document.getElementById("st-days");
const stRef = document.getElementById("st-ref");
const referrersList = document.getElementById("referrers-list");
const exportCsvBtn = document.getElementById("export-csv-btn");
const dailyEmpty = document.getElementById("daily-empty");
const deviceEmpty = document.getElementById("device-empty");

const qrModal = document.getElementById("qr-modal");
const qrClose = document.getElementById("qr-close");
const qrTitle = document.getElementById("qr-title");
const qrImage = document.getElementById("qr-image");
const qrDownload = document.getElementById("qr-download");

let lastCreatedCode = null;
let dailyChart = null;
let deviceChart = null;
let toastTimer = null;
let searchTimer = null;

function showToast(message) {
  toastEl.textContent = message;
  toastEl.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toastEl.classList.add("hidden"), 2000);
}

function showError(message) {
  errorBox.textContent = message;
  errorBox.classList.remove("hidden");
}

function clearError() {
  errorBox.textContent = "";
  errorBox.classList.add("hidden");
}

function extractError(data) {
  if (Array.isArray(data?.detail) && data.detail[0]?.msg) {
    return data.detail[0].msg.replace(/^Value error,\s*/i, "");
  }
  return data?.detail || "Something went wrong. Please try again.";
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    showToast("Short link copied!");
  } catch {
    showToast("Copy failed — select and copy manually.");
  }
}

async function loadOverview() {
  const res = await fetch("/api/overview");
  if (!res.ok) return;
  const data = await res.json();
  document.getElementById("kpi-total-links").textContent = data.total_links;
  document.getElementById("kpi-active-links").textContent = data.active_links;
  document.getElementById("kpi-total-clicks").textContent = data.total_clicks;
  document.getElementById("kpi-top-link").textContent = data.top_link_code
    ? `/${data.top_link_code} (${data.top_link_clicks})`
    : "—";
}

function makeButton(label, className, onClick) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = className;
  btn.textContent = label;
  btn.addEventListener("click", onClick);
  return btn;
}

function formatExpiry(expiresAt, isExpired) {
  if (!expiresAt) return "Never";
  if (isExpired) return "Expired";
  const diffMs = new Date(expiresAt).getTime() - Date.now();
  if (diffMs <= 0) return "Expired";
  const diffHours = Math.ceil(diffMs / 3600000);
  if (diffHours < 24) return `${diffHours}h left`;
  const diffDays = Math.ceil(diffHours / 24);
  return `${diffDays}d left`;
}

function renderLinks(links) {
  tbody.textContent = "";
  if (!links.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 5;
    td.className = "empty-state";
    td.textContent = searchInput.value.trim()
      ? "No matching links found."
      : "No links yet. Create your first short link above.";
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }

  for (const link of links) {
    const tr = document.createElement("tr");

    // Short link cell
    const shortTd = document.createElement("td");
    shortTd.className = "short-cell";
    const a = document.createElement("a");
    a.href = link.short_url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.textContent = `/${link.code}`;
    a.addEventListener("click", () => {
      setTimeout(() => {
        loadLinks(searchInput.value);
        loadOverview();
      }, 600);
    });
    shortTd.appendChild(a);

    // Destination cell
    const destTd = document.createElement("td");
    destTd.className = "dest-cell";
    destTd.title = link.target_url;
    destTd.textContent = link.target_url;

    // Clicks cell
    const clicksTd = document.createElement("td");
    const clickBadge = document.createElement("span");
    clickBadge.className = "click-badge";
    clickBadge.textContent = String(link.click_count);
    clicksTd.appendChild(clickBadge);

    // Status cell
    const statusTd = document.createElement("td");
    const statusBadge = document.createElement("span");
    statusBadge.className = `status-badge ${link.is_expired ? "status-expired" : "status-active"}`;
    statusBadge.textContent = link.is_expired ? "Expired" : "Active";
    const expiryMeta = document.createElement("span");
    expiryMeta.className = "expiry-meta";
    expiryMeta.textContent = formatExpiry(link.expires_at, link.is_expired);
    statusTd.append(statusBadge, expiryMeta);

    // Actions cell
    const actionsTd = document.createElement("td");
    const wrap = document.createElement("div");
    wrap.className = "actions-cell";
    wrap.appendChild(makeButton("Copy", "btn-outline btn-sm", () => copyText(link.short_url)));
    wrap.appendChild(makeButton("QR", "btn-outline btn-sm", () => openQrModal(link.code)));
    wrap.appendChild(makeButton("Stats", "btn-outline btn-sm", () => openStatsModal(link.code)));
    wrap.appendChild(makeButton("Delete", "btn-danger-outline", () => deleteLink(link.code)));
    actionsTd.appendChild(wrap);

    tr.append(shortTd, destTd, clicksTd, statusTd, actionsTd);
    tbody.appendChild(tr);
  }
}

async function loadLinks(query = "") {
  const qs = query.trim() ? `?search=${encodeURIComponent(query.trim())}` : "";
  const res = await fetch(`/api/links${qs}`);
  if (!res.ok) return;
  const links = await res.json();
  renderLinks(links);
}

async function deleteLink(code) {
  if (!window.confirm(`Delete short link /${code} and its click history?`)) {
    return;
  }
  const res = await fetch(`/api/links/${encodeURIComponent(code)}`, { method: "DELETE" });
  if (!res.ok) {
    showToast("Could not delete link.");
    return;
  }
  if (lastCreatedCode === code) {
    resultBox.classList.add("hidden");
    lastCreatedCode = null;
  }
  showToast(`Deleted /${code}`);
  await Promise.all([loadLinks(searchInput.value), loadOverview()]);
}

function openQrModal(code) {
  const url = `/api/links/${encodeURIComponent(code)}/qr`;
  qrTitle.textContent = `/${code}`;
  qrImage.src = url;
  qrDownload.href = url;
  qrDownload.download = `snaplink-${code}.png`;
  qrModal.classList.remove("hidden");
}

function renderReferrers(referrers, totalClicks) {
  referrersList.textContent = "";
  if (!referrers.length) {
    const empty = document.createElement("p");
    empty.className = "chart-empty";
    empty.textContent = "No referrer data yet.";
    referrersList.appendChild(empty);
    return;
  }
  for (const item of referrers) {
    const row = document.createElement("div");
    row.className = "ref-row";

    const label = document.createElement("span");
    label.textContent = item.label;

    const track = document.createElement("div");
    track.className = "ref-bar-track";
    const fill = document.createElement("div");
    fill.className = "ref-bar-fill";
    const pct = totalClicks > 0 ? Math.round((item.count / totalClicks) * 100) : 0;
    fill.style.width = `${pct}%`;
    track.appendChild(fill);

    const count = document.createElement("span");
    count.className = "ref-count";
    count.textContent = `${item.count}`;

    row.append(label, track, count);
    referrersList.appendChild(row);
  }
}

async function openStatsModal(code) {
  const res = await fetch(`/api/links/${encodeURIComponent(code)}/stats`);
  if (!res.ok) {
    showToast("Could not load analytics.");
    return;
  }
  const stats = await res.json();

  statsTitle.textContent = `/${stats.code}`;
  statsTarget.textContent = stats.target_url;
  stTotal.textContent = String(stats.total_clicks);
  stDays.textContent = String(stats.active_days);
  stRef.textContent = stats.top_referrer || "—";
  exportCsvBtn.href = `/api/links/${encodeURIComponent(code)}/export`;

  if (dailyChart) dailyChart.destroy();
  if (deviceChart) deviceChart.destroy();

  const dailyCanvas = document.getElementById("daily-chart");
  const deviceCanvas = document.getElementById("device-chart");

  if (stats.daily_clicks.length && window.Chart) {
    dailyEmpty.classList.add("hidden");
    dailyCanvas.classList.remove("hidden");
    dailyChart = new Chart(dailyCanvas, {
      type: "bar",
      data: {
        labels: stats.daily_clicks.map((d) => d.label),
        datasets: [
          {
            label: "Clicks",
            data: stats.daily_clicks.map((d) => d.count),
            backgroundColor: "#2563EB",
            borderRadius: 6,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: { y: { beginAtZero: true, ticks: { precision: 0 } } },
      },
    });
  } else {
    dailyCanvas.classList.add("hidden");
    dailyEmpty.classList.remove("hidden");
  }

  if (stats.devices.length && window.Chart) {
    deviceEmpty.classList.add("hidden");
    deviceCanvas.classList.remove("hidden");
    deviceChart = new Chart(deviceCanvas, {
      type: "doughnut",
      data: {
        labels: stats.devices.map((d) => d.label),
        datasets: [
          {
            data: stats.devices.map((d) => d.count),
            backgroundColor: ["#2563EB", "#D97706", "#047857"],
            borderWidth: 0,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { position: "bottom" } },
      },
    });
  } else {
    deviceCanvas.classList.add("hidden");
    deviceEmpty.classList.remove("hidden");
  }

  renderReferrers(stats.referrers, stats.total_clicks);
  statsModal.classList.remove("hidden");
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearError();

  const targetUrl = urlInput.value.trim();
  const customAlias = aliasInput.value.trim() || null;
  const expiresIn = expiresSelect.value;

  if (!targetUrl) {
    showError("Please enter a destination URL.");
    return;
  }

  submitBtn.disabled = true;
  submitBtn.textContent = "Shortening...";

  try {
    const res = await fetch("/api/links", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        target_url: targetUrl,
        custom_alias: customAlias,
        expires_in: expiresIn,
      }),
    });
    const data = await res.json();

    if (!res.ok) {
      showError(extractError(data));
      return;
    }

    lastCreatedCode = data.code;
    shortLinkEl.href = data.short_url;
    shortLinkEl.textContent = data.short_url;
    resultBox.classList.remove("hidden");
    urlInput.value = "";
    aliasInput.value = "";

    await Promise.all([loadLinks(searchInput.value), loadOverview()]);
  } catch {
    showError("Could not reach the server. Please check if SnapLink is running.");
  } finally {
    submitBtn.disabled = false;
    submitBtn.textContent = "Shorten Link";
  }
});

copyBtn.addEventListener("click", () => copyText(shortLinkEl.href));
resultQrBtn.addEventListener("click", () => lastCreatedCode && openQrModal(lastCreatedCode));
resultStatsBtn.addEventListener("click", () => lastCreatedCode && openStatsModal(lastCreatedCode));

searchInput.addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => loadLinks(searchInput.value), 180);
});

statsClose.addEventListener("click", () => statsModal.classList.add("hidden"));
qrClose.addEventListener("click", () => qrModal.classList.add("hidden"));
statsModal.addEventListener("click", (e) => {
  if (e.target === statsModal) statsModal.classList.add("hidden");
});
qrModal.addEventListener("click", (e) => {
  if (e.target === qrModal) qrModal.classList.add("hidden");
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    statsModal.classList.add("hidden");
    qrModal.classList.add("hidden");
  }
});

Promise.all([loadOverview(), loadLinks()]);
