// =========================================================================
// STATE & TELEMETRY COUNTERS
// =========================================================================
let currentToken = null;
let qrTimeRemaining = 45;
let qrStepTotal = 45;
let qrTimerInterval = null;
let qrExpiresAt = 0;
let isFetchingQR = false;
let ws = null;
let wsReconnectTimer = null;
let availablePrinters = [];
let selectedPrinter = (localStorage.getItem("zeroprint_selected_printer") || "auto").toUpperCase() === "AUTO"
    ? "auto"
    : (localStorage.getItem("zeroprint_selected_printer") || "auto");
let selectedPaymentMethod = localStorage.getItem("zeroprint_payment_method") || "cash";
let latestSuppliesAlerts = [];
let latestPrinterAlerts = [];
let latestRuntimeAlerts = [];
let dismissedAlertSignature = "";
let editingJobId = null;
let autoEditNupFromLandscape = false;
let cachedJobs = [];
const JOB_TTL_SECONDS = 180;

let priceBw = parseFloat(localStorage.getItem("zeroprint_price_bw") ?? "1.50");
let priceColor = parseFloat(localStorage.getItem("zeroprint_price_color") ?? "5.00");
let soundEnabled = localStorage.getItem("zeroprint_sound_enabled") !== "false";
let audioCtx = null;

let sessionPrintedCount = parseInt(sessionStorage.getItem("zeroprint_stat_printed") ?? "0", 10);
let sessionWipedCount = parseInt(sessionStorage.getItem("zeroprint_stat_wiped") ?? "0", 10);

// =========================================================================
// DOM ELEMENTS (Primary Specification IDs + Legacy Alias Sync)
// =========================================================================
const connBadge = document.getElementById("connBadge");
const connText = document.getElementById("connText");
const wsDot = document.getElementById("ws-dot");
const wsStatus = document.getElementById("ws-status");

const priceBwInput = document.getElementById("priceBwInput");
const priceColorInput = document.getElementById("priceColorInput");
const legacyPriceBw = document.getElementById("price-bw");
const legacyPriceColor = document.getElementById("price-color");

const btnSoundToggle = document.getElementById("btnSoundToggle");
const printerSelect = document.getElementById("printerSelect");
const btnRefreshPrinters = document.getElementById("btnRefreshPrinters");
const queuePrinterSelect = document.getElementById("queuePrinterSelect");
const btnQueueRefreshPrinters = document.getElementById("btnQueueRefreshPrinters");
const printerStatusPills = document.getElementById("printerStatusPills");
const paymentMethodSelect = document.getElementById("paymentMethodSelect");

const hardwareAlertBanner = document.getElementById("hardwareAlertBanner");
const hardwareAlertBadge = document.getElementById("hardwareAlertBadge");
const hardwareAlertTitle = document.getElementById("hardwareAlertTitle");
const hardwareAlertList = document.getElementById("hardwareAlertList");
const btnBannerSupplies = document.getElementById("btnBannerSupplies");
const btnDismissAlertBanner = document.getElementById("btnDismissAlertBanner");

const jobEditModal = document.getElementById("jobEditModal");
const editJobSubtitle = document.getElementById("editJobSubtitle");
const editJobCopies = document.getElementById("editJobCopies");
const editJobColor = document.getElementById("editJobColor");
const editJobDuplex = document.getElementById("editJobDuplex");
const editJobPaperSize = document.getElementById("editJobPaperSize");
const editJobOrientation = document.getElementById("editJobOrientation");
const editJobNup = document.getElementById("editJobNup");
const editJobPageRange = document.getElementById("editJobPageRange");
const btnCloseJobEdit = document.getElementById("btnCloseJobEdit");
const btnCancelJobEdit = document.getElementById("btnCancelJobEdit");
const btnSaveJobEdit = document.getElementById("btnSaveJobEdit");

const qrContainer = document.getElementById("qrContainer");
const qrImg = document.getElementById("qr-img");
const qrProgress = document.getElementById("qrProgress");
const qrTimerText = document.getElementById("qrTimerText");
const qrTimerSec = document.getElementById("qr-timer-sec");

const mobileUrlText = document.getElementById("mobile-url-text");
const btnCopyUrl = document.getElementById("btn-copy-url");

const stationUrlLink = document.getElementById("stationUrlLink");
const stationUrlText = document.getElementById("station-url-text");
const btnCopyStationUrl = document.getElementById("btnCopyStationUrl");
const btnOpenStation = document.getElementById("btnOpenStation");

const statPrinted = document.getElementById("statPrinted");
const statWiped = document.getElementById("statWiped");

const queueCountBadge = document.getElementById("queueCountBadge");
const queueBadge = document.getElementById("queue-badge");
const emptyState = document.getElementById("emptyState");
const jobList = document.getElementById("jobList");
const btnRefreshQueue = document.getElementById("btn-refresh-queue");
const toastContainer = document.getElementById("toastContainer");

// Tab & History Navigation Elements
let currentSpoolTab = "queue";
let cachedHistory = [];
const tabBtnQueue = document.getElementById("tab-btn-queue");
const tabBtnHistory = document.getElementById("tab-btn-history");
const viewActiveQueue = document.getElementById("view-active-queue");
const viewHistory = document.getElementById("view-history");
const historyCountBadge = document.getElementById("historyCountBadge");
const historyList = document.getElementById("historyList");
const emptyHistoryState = document.getElementById("emptyHistoryState");
const btnRefreshText = document.getElementById("btn-refresh-text");

// Supplies & Telemetry Modal Elements
const suppliesModal = document.getElementById("suppliesModal");
const btnSuppliesModal = document.getElementById("btnSuppliesModal");
const btnSuppliesClose = document.getElementById("btnSuppliesClose");
const btnSuppliesCancel = document.getElementById("btnSuppliesCancel");
const btnRefreshSupplies = document.getElementById("btnRefreshSupplies");

const btnRefillPaper = document.getElementById("btnRefillPaper");
const btnRefillMono = document.getElementById("btnRefillMono");
const btnRefillColor = document.getElementById("btnRefillColor");
const btnRefillAll = document.getElementById("btnRefillAll");

// Quick Actions & Auto-Pilot Elements
const btnQuickPrintNext = document.getElementById("btn-quick-print-next");
const btnQuickPrintAll = document.getElementById("btn-quick-print-all");
const btnQuickAutopilot60 = document.getElementById("btn-quick-autopilot-60");

const kioskAutopilotBar = document.getElementById("kiosk-autopilot-bar");
const autopilotStatusText = document.getElementById("autopilot-status-text");
const autopilotPrintedCountEl = document.getElementById("autopilot-printed-count");
const btnAutopilotStop = document.getElementById("btn-autopilot-stop");
let draggedJobId = null;
let lastRenderedJobsSignature = null;
let pendingQueueRender = false;
const jobRowPrinters = new Map();
let autopilotTimerId = null;
let autopilotRemainingSeconds = 0;
let autopilotPrintedCount = 0;

// =========================================================================
// XSS PROTECTION HELPER
// =========================================================================
function escapeHtml(str) {
    if (str === null || str === undefined) return "";
    return String(str)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
}

// =========================================================================
// INITIALIZE TELEMETRY & CONTROLS
// =========================================================================
if (isNaN(priceBw) || priceBw < 0) priceBw = 1.50;
if (isNaN(priceColor) || priceColor < 0) priceColor = 5.00;
if (isNaN(sessionPrintedCount) || sessionPrintedCount < 0) sessionPrintedCount = 0;
if (isNaN(sessionWipedCount) || sessionWipedCount < 0) sessionWipedCount = 0;

priceBwInput.value = priceBw.toFixed(2);
priceColorInput.value = priceColor.toFixed(2);
if (legacyPriceBw) legacyPriceBw.value = priceBw.toFixed(2);
if (legacyPriceColor) legacyPriceColor.value = priceColor.toFixed(2);

function updateTelemetryCounters() {
    statPrinted.textContent = String(sessionPrintedCount);
    statWiped.textContent = String(sessionWipedCount);
    sessionStorage.setItem("zeroprint_stat_printed", String(sessionPrintedCount));
    sessionStorage.setItem("zeroprint_stat_wiped", String(sessionWipedCount));
}
updateTelemetryCounters();

function updateSoundButtonUI() {
    if (!btnSoundToggle) return;
    if (soundEnabled) {
        btnSoundToggle.innerHTML = `<svg class="icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>`;
        btnSoundToggle.setAttribute("aria-label", "Ses açık");
        btnSoundToggle.setAttribute("title", "Ses açık — Yeni işlerde sesli uyarı");
        btnSoundToggle.classList.add("active");
        btnSoundToggle.classList.remove("muted");
    } else {
        btnSoundToggle.innerHTML = `<svg class="icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/></svg>`;
        btnSoundToggle.setAttribute("aria-label", "Ses kapalı");
        btnSoundToggle.setAttribute("title", "Ses kapalı — Yeni işlerde sesli uyarı");
        btnSoundToggle.classList.remove("active");
        btnSoundToggle.classList.add("muted");
    }
}
updateSoundButtonUI();

priceBwInput.addEventListener("input", (e) => {
    const val = parseFloat(e.target.value);
    if (!isNaN(val) && val >= 0) {
        priceBw = val;
        if (legacyPriceBw) legacyPriceBw.value = priceBw.toFixed(2);
        localStorage.setItem("zeroprint_price_bw", priceBw.toString());
        renderQueue(cachedJobs);
    }
});

priceColorInput.addEventListener("input", (e) => {
    const val = parseFloat(e.target.value);
    if (!isNaN(val) && val >= 0) {
        priceColor = val;
        if (legacyPriceColor) legacyPriceColor.value = priceColor.toFixed(2);
        localStorage.setItem("zeroprint_price_color", priceColor.toString());
        renderQueue(cachedJobs);
    }
});

// =========================================================================
// WEB AUDIO API CHIME (SYNTHESIZED TWO-TONE)
// =========================================================================
function playNotificationSound() {
    if (!soundEnabled) return;
    try {
        const AudioContextClass = window.AudioContext || window.webkitAudioContext;
        if (!AudioContextClass) return;
        if (!audioCtx) {
            audioCtx = new AudioContextClass();
        }
        if (audioCtx.state === "suspended") {
            audioCtx.resume();
        }

        const now = audioCtx.currentTime;

        // First tone: G5 (783.99 Hz)
        const osc1 = audioCtx.createOscillator();
        const gain1 = audioCtx.createGain();
        osc1.type = "sine";
        osc1.frequency.setValueAtTime(783.99, now);
        gain1.gain.setValueAtTime(0.001, now);
        gain1.gain.exponentialRampToValueAtTime(0.25, now + 0.02);
        gain1.gain.exponentialRampToValueAtTime(0.001, now + 0.35);
        osc1.connect(gain1);
        gain1.connect(audioCtx.destination);
        osc1.start(now);
        osc1.stop(now + 0.36);

        // Second tone: E5 (659.25 Hz)
        const osc2 = audioCtx.createOscillator();
        const gain2 = audioCtx.createGain();
        osc2.type = "sine";
        osc2.frequency.setValueAtTime(659.25, now + 0.22);
        gain2.gain.setValueAtTime(0.001, now + 0.22);
        gain2.gain.exponentialRampToValueAtTime(0.25, now + 0.25);
        gain2.gain.exponentialRampToValueAtTime(0.001, now + 0.75);
        osc2.connect(gain2);
        gain2.connect(audioCtx.destination);
        osc2.start(now + 0.22);
        osc2.stop(now + 0.76);
    } catch (err) {
        console.warn("Audio synthesis error:", err);
    }
}

btnSoundToggle.addEventListener("click", () => {
    soundEnabled = !soundEnabled;
    localStorage.setItem("zeroprint_sound_enabled", soundEnabled ? "true" : "false");
    updateSoundButtonUI();
    if (soundEnabled) {
        playNotificationSound();
        showToast("Sesli bildirim açıldı", "info");
    } else {
        showToast("Sesli bildirim kapatıldı", "info");
    }
});

// =========================================================================
// INDUSTRIAL TOAST NOTIFICATION
// =========================================================================
const AUTO_PRINTER_LABEL = "Akıllı Yönlendirme (Renkli / S-B Otomatik)";
const recentlyPrintedLocally = new Map();

function normalizePrinterValue(val) {
    if (!val || String(val).trim().toUpperCase() === "AUTO") return "auto";
    return String(val);
}

function getSelectedPaymentMethod() {
    if (paymentMethodSelect && paymentMethodSelect.value) {
        return paymentMethodSelect.value;
    }
    return selectedPaymentMethod || "cash";
}

function getKioskToken() {
    return currentToken || localStorage.getItem("zeroprint_kiosk_token") || "kiosk-operator";
}

function markLocallyPrinted(jobId) {
    if (!jobId) return;
    recentlyPrintedLocally.set(String(jobId), Date.now());
    setTimeout(() => recentlyPrintedLocally.delete(String(jobId)), 3000);
}

function wasRecentlyPrintedLocally(jobId) {
    if (!jobId) return false;
    const ts = recentlyPrintedLocally.get(String(jobId));
    return Boolean(ts && Date.now() - ts < 3000);
}

function showToast(message, type = "info") {
    const toast = document.createElement("div");
    toast.className = `toast ${type}`;
    const label = type === "success"
        ? "Başarılı"
        : type === "error"
            ? "Hata"
            : type === "warning"
                ? "Uyarı"
                : "Bilgi";
    toast.innerHTML = `<span class="toast-tag">${label}</span><span>${escapeHtml(message)}</span>`;
    toastContainer.appendChild(toast);
    setTimeout(() => {
        toast.style.opacity = "0";
        setTimeout(() => toast.remove(), 250);
    }, 3800);
}

function formatRoutingToast(prefixLabel, data, fallbackSuffix = "yazdırıldı") {
    if (data && data.printer) {
        const reasonPart = data.routing_reason ? ` (${data.routing_reason})` : "";
        return `${prefixLabel} yazdırıldı → ${data.printer}${reasonPart}`;
    }
    if (data && Array.isArray(data.results) && data.results.length > 0) {
        const routes = [];
        data.results.forEach(r => {
            if (r && r.printer) {
                const desc = r.routing_reason ? `${r.printer} (${r.routing_reason})` : r.printer;
                if (!routes.includes(desc)) routes.push(desc);
            }
        });
        if (routes.length > 0) {
            return `${prefixLabel} yazdırıldı → ${routes.join(" · ")}`;
        }
    }
    if (data && data.routing_reason) {
        return `${prefixLabel} yazdırıldı (${data.routing_reason})`;
    }
    return `${prefixLabel} ${fallbackSuffix}`;
}

// =========================================================================
// LIVE HARDWARE & SUPPLIES ALERTS BANNER
// =========================================================================
function normalizeAlertItem(item, fallbackPrinter = null) {
    if (!item) return null;
    if (typeof item === "string") {
        const msg = item.trim();
        if (!msg) return null;
        return { code: msg, severity: "warning", message: msg, printer: fallbackPrinter || null };
    }
    const rawSev = String(item.severity || item.level || "warning").toLowerCase();
    let severity = "warning";
    if (rawSev === "critical" || rawSev === "error" || rawSev === "danger") {
        severity = "critical";
    } else if (rawSev === "info") {
        severity = "info";
    }
    const message = String(item.message || item.detail || item.code || "Donanım uyarısı").trim();
    const code = String(item.code || message).trim();
    const printer = item.printer ? String(item.printer) : (fallbackPrinter || null);
    return { code, severity, message, printer };
}

function buildMergedAlerts() {
    const combined = [
        ...latestSuppliesAlerts,
        ...latestPrinterAlerts,
        ...latestRuntimeAlerts
    ].filter(Boolean);

    const dedupMap = new Map();
    combined.forEach(alert => {
        const key = `${alert.printer || ""}||${alert.code || alert.message}`;
        const existing = dedupMap.get(key);
        const rank = s => (s === "critical" ? 3 : s === "warning" ? 2 : 1);
        if (!existing || rank(alert.severity) > rank(existing.severity)) {
            dedupMap.set(key, alert);
        }
    });

    const rank = s => (s === "critical" ? 3 : s === "warning" ? 2 : 1);
    return Array.from(dedupMap.values()).sort((a, b) => rank(b.severity) - rank(a.severity));
}

function refreshAlertBanner(forceShow = false) {
    if (!hardwareAlertBanner) return;
    const alerts = buildMergedAlerts();

    if (alerts.length === 0) {
        hardwareAlertBanner.style.display = "none";
        dismissedAlertSignature = "";
        return;
    }

    const signature = alerts.map(a => `${a.severity}:${a.printer || ""}:${a.code || a.message}`).join("||");
    if (forceShow) {
        dismissedAlertSignature = "";
    }
    if (dismissedAlertSignature && dismissedAlertSignature === signature) {
        hardwareAlertBanner.style.display = "none";
        return;
    }

    const hasCritical = alerts.some(a => a.severity === "critical");
    const hasWarning = alerts.some(a => a.severity === "warning");
    const topSeverity = hasCritical ? "critical" : (hasWarning ? "warning" : "info");

    hardwareAlertBanner.className = `hardware-alert-banner severity-${topSeverity}`;
    if (hardwareAlertBadge) {
        hardwareAlertBadge.textContent = topSeverity === "critical" ? "KRİTİK" : (topSeverity === "warning" ? "UYARI" : "BİLGİ");
    }
    if (hardwareAlertTitle) {
        hardwareAlertTitle.textContent = alerts.length === 1
            ? "Canlı donanım / sarf uyarısı"
            : `${alerts.length} aktif donanım / sarf uyarısı`;
    }
    if (hardwareAlertList) {
        hardwareAlertList.innerHTML = alerts.slice(0, 6).map(a => {
            const printerPrefix = a.printer ? `<strong>${escapeHtml(a.printer)}</strong>` : "";
            return `<span class="hardware-alert-chip ${a.severity === "critical" ? "is-critical" : ""}">${printerPrefix}<span>${escapeHtml(a.message)}</span></span>`;
        }).join("");
    }
    hardwareAlertBanner.style.display = "flex";
}

function ingestRuntimeAlerts(alertsInput, forceShow = true) {
    if (!alertsInput) return;
    const list = Array.isArray(alertsInput) ? alertsInput : [alertsInput];
    const normalized = list.map(a => normalizeAlertItem(a)).filter(Boolean);
    if (normalized.length === 0) return;

    const merged = [...latestRuntimeAlerts];
    normalized.forEach(item => {
        const idx = merged.findIndex(x => (x.printer || "") === (item.printer || "") && (x.code || x.message) === (item.code || item.message));
        if (idx >= 0) merged[idx] = item;
        else merged.push(item);
    });
    latestRuntimeAlerts = merged.slice(-10);
    refreshAlertBanner(forceShow);
}

if (btnDismissAlertBanner) {
    btnDismissAlertBanner.addEventListener("click", () => {
        const alerts = buildMergedAlerts();
        dismissedAlertSignature = alerts.map(a => `${a.severity}:${a.printer || ""}:${a.code || a.message}`).join("||");
        if (hardwareAlertBanner) hardwareAlertBanner.style.display = "none";
    });
}

if (btnBannerSupplies) {
    btnBannerSupplies.addEventListener("click", () => {
        openSuppliesModal();
    });
}

// =========================================================================
// PRINTER DISCOVERY & SELECTION (SMART ROUTING + LIVE STATUS PILLS)
// =========================================================================
function findIdlePrinter(printersList) {
    if (!printersList || printersList.length === 0) return "";
    const virtualPatterns = [/microsoft print to pdf/i, /microsoft xps/i, /onenote/i, /fax/i];
    const realPrinters = printersList.filter(p => !virtualPatterns.some(rx => rx.test(p.name)));
    const candidates = realPrinters.length > 0 ? realPrinters : printersList;

    // 1. Ready, online, idle (status === 0), and is_default
    const defReady = candidates.find(p => p.is_online !== false && p.is_ready !== false && p.status === 0 && p.is_default);
    if (defReady) return defReady.name;

    // 2. Ready, online, idle (status === 0 or undefined)
    const anyReady = candidates.find(p => p.is_online !== false && p.is_ready !== false && (p.status === 0 || p.status === undefined));
    if (anyReady) return anyReady.name;

    // 3. is_default
    const defPrinter = candidates.find(p => p.is_default);
    if (defPrinter) return defPrinter.name;

    // 4. first candidate
    return candidates[0].name;
}

function formatPrinterOptionLabel(p) {
    const isOnline = p.is_online !== undefined ? Boolean(p.is_online) : (p.is_ready !== false);
    const stateLabel = !isOnline ? "[Çevrimdışı]" : (p.is_ready === false ? "[Meşgul]" : "[Hazır]");
    const cap = p.supports_color === true ? " - Renkli" : (p.supports_color === false ? " - S/B" : "");
    // Status label is already included in stateLabel
    const defTag = p.is_default ? " (Varsayılan)" : "";
    return `${p.name} ${stateLabel}${cap}${defTag}`;
}

function populatePrinterSelectEl(selectEl, printersList) {
    if (!selectEl) return;
    selectEl.innerHTML = "";
    const optAuto = document.createElement("option");
    optAuto.value = "auto";
    optAuto.textContent = AUTO_PRINTER_LABEL;
    selectEl.appendChild(optAuto);

    printersList.forEach(p => {
        const opt = document.createElement("option");
        opt.value = p.name;
        opt.textContent = formatPrinterOptionLabel(p);
        selectEl.appendChild(opt);
    });
}

function renderPrinterStatusPills(printersList) {
    if (!printerStatusPills) return;
    printerStatusPills.innerHTML = "";

    const autoPill = document.createElement("button");
    autoPill.type = "button";
    autoPill.className = `printer-pill ${selectedPrinter === "auto" ? "active" : ""}`.trim();
    autoPill.title = AUTO_PRINTER_LABEL;
    autoPill.innerHTML = `<span>Akıllı Yönlendirme</span>`;
    autoPill.addEventListener("click", () => setSelectedPrinter("auto"));
    printerStatusPills.appendChild(autoPill);

    (printersList || []).forEach(p => {
        const isOnline = p.is_online !== undefined ? Boolean(p.is_online) : (p.is_ready !== false);
        const dotHtml = `<span class="printer-status-dot ${isOnline ? "online" : "offline"}"></span>`;
        const isColor = p.supports_color === true;
        const capHtml = p.supports_color !== undefined
            ? `<span class="printer-pill-cap ${isColor ? "color" : ""}">${isColor ? "Renkli" : "S/B"}</span>`
            : "";
        const alertsCount = Array.isArray(p.alerts) ? p.alerts.length : 0;
        const alertHtml = alertsCount > 0 ? `<span class="printer-pill-alert">! ${alertsCount}</span>` : "";

        const pill = document.createElement("button");
        pill.type = "button";
        pill.className = `printer-pill ${selectedPrinter === p.name ? "active" : ""} ${!isOnline ? "offline" : ""}`.trim();
        pill.title = `${p.name} (${isOnline ? "Çevrimiçi" : "Çevrimdışı"})`;
        pill.innerHTML = `${dotHtml}<span>${escapeHtml(p.name)}</span>${capHtml}${alertHtml}`;
        pill.addEventListener("click", () => {
            setSelectedPrinter(selectedPrinter === p.name ? "auto" : p.name);
        });
        printerStatusPills.appendChild(pill);
    });
}

function setSelectedPrinter(value) {
    const normalized = normalizePrinterValue(value);
    const exists = normalized === "auto" || availablePrinters.some(p => p.name === normalized);
    selectedPrinter = exists ? normalized : "auto";

    const legacySelect = document.getElementById("printer-select");
    if (printerSelect) printerSelect.value = selectedPrinter;
    if (queuePrinterSelect) queuePrinterSelect.value = selectedPrinter;
    if (legacySelect) legacySelect.value = selectedPrinter;

    localStorage.setItem("zeroprint_selected_printer", selectedPrinter);
    updateSidebarPrinterName();
    renderPrinterStatusPills(availablePrinters);

    if (cachedJobs.length > 0) {
        renderQueue(cachedJobs);
    }
}

async function fetchPrinters() {
    try {
        const res = await fetch(`/api/printers?_=${Date.now()}`, { cache: "no-store" });
        if (!res.ok) throw new Error("Yazıcı listesi alınamadı");
        const printers = await res.json();
        availablePrinters = Array.isArray(printers) ? printers : [];

        const legacySelect = document.getElementById("printer-select");
        if (availablePrinters.length === 0) {
            [printerSelect, queuePrinterSelect, legacySelect].forEach(sel => {
                if (sel) sel.innerHTML = `<option value="auto">${AUTO_PRINTER_LABEL}</option>`;
            });
            selectedPrinter = "auto";
            latestPrinterAlerts = [];
            renderPrinterStatusPills([]);
            updateSidebarPrinterName();
            refreshAlertBanner(false);
            return;
        }

        populatePrinterSelectEl(printerSelect, availablePrinters);
        populatePrinterSelectEl(queuePrinterSelect, availablePrinters);
        populatePrinterSelectEl(legacySelect, availablePrinters);

        // Extract per-printer alerts & offline state for live banner
        const extractedAlerts = [];
        availablePrinters.forEach(p => {
            const isOnline = p.is_online !== undefined ? Boolean(p.is_online) : (p.is_ready !== false);
            const pAlerts = Array.isArray(p.alerts) ? p.alerts : [];
            pAlerts.forEach(al => {
                const norm = normalizeAlertItem(al, p.name);
                if (norm) extractedAlerts.push(norm);
            });
            if (!isOnline && pAlerts.length === 0) {
                extractedAlerts.push({
                    code: "printer_offline",
                    severity: "warning",
                    message: "Yazıcı çevrimdışı",
                    printer: p.name
                });
            }
        });
        latestPrinterAlerts = extractedAlerts;
        refreshAlertBanner(false);

        const savedRaw = localStorage.getItem("zeroprint_selected_printer") || "auto";
        const savedPrinter = normalizePrinterValue(savedRaw);
        const printerExists = savedPrinter !== "auto" && availablePrinters.some(p => p.name === savedPrinter);
        selectedPrinter = printerExists ? savedPrinter : "auto";

        if (printerSelect) printerSelect.value = selectedPrinter;
        if (queuePrinterSelect) queuePrinterSelect.value = selectedPrinter;
        if (legacySelect) legacySelect.value = selectedPrinter;
        localStorage.setItem("zeroprint_selected_printer", selectedPrinter);

        updateSidebarPrinterName();
        renderPrinterStatusPills(availablePrinters);

        if (cachedJobs.length > 0) {
            renderQueue(cachedJobs);
        }
    } catch (err) {
        console.error("Printer discovery error:", err);
        showToast("Yazıcı tarama hatası", "error");
    }
}
const loadPrinters = fetchPrinters;

function updateSidebarPrinterName() {
    const el = document.getElementById("sidebarPrinterName");
    if (!el) return;
    if (selectedPrinter && selectedPrinter !== "auto") {
        el.textContent = selectedPrinter;
    } else {
        const idle = findIdlePrinter(availablePrinters);
        el.textContent = idle ? `Akıllı (${idle})` : "Akıllı Yönlendirme";
    }
}

if (printerSelect) {
    printerSelect.addEventListener("change", (e) => setSelectedPrinter(e.target.value));
}
if (queuePrinterSelect) {
    queuePrinterSelect.addEventListener("change", (e) => setSelectedPrinter(e.target.value));
}
if (paymentMethodSelect) {
    paymentMethodSelect.value = selectedPaymentMethod === "card" ? "card" : "cash";
    paymentMethodSelect.addEventListener("change", (e) => {
        selectedPaymentMethod = e.target.value === "card" ? "card" : "cash";
        localStorage.setItem("zeroprint_payment_method", selectedPaymentMethod);
    });
}
if (btnRefreshPrinters) {
    btnRefreshPrinters.addEventListener("click", async () => {
        await fetchPrinters();
        showToast("Yazıcı listesi güncellendi", "info");
    });
}
if (btnQueueRefreshPrinters) {
    btnQueueRefreshPrinters.addEventListener("click", async () => {
        await fetchPrinters();
        await fetchSupplies();
        showToast("Yazıcı ve sarf durumu yenilendi", "info");
    });
}

// =========================================================================
// DYNAMIC QR & GATEWAY ENDPOINTS (RESILIENT WALL-CLOCK & AUTO RETRY)
// =========================================================================
async function fetchQR(forceRetryOnSameToken = false) {
    if (isFetchingQR) return;
    isFetchingQR = true;
    try {
        const res = await fetch(`/api/kiosk/qr?_=${Date.now()}`, {
            cache: "no-store",
            headers: { "Cache-Control": "no-cache" }
        });
        if (!res.ok) throw new Error("QR alınamadı");
        const prevToken = currentToken;
        const data = await res.json();

        currentToken = data.token;
        qrStepTotal = 45;
        qrTimeRemaining = Math.max(1, Number(data.seconds_remaining) || 45);
        qrExpiresAt = Date.now() + (qrTimeRemaining * 1000);

        const qrSrc = `data:image/png;base64,${data.qr_png_base64}`;
        qrImg.src = qrSrc;
        qrTimerText.textContent = `Yenilenmesine ${qrTimeRemaining} sn`;
        if (qrTimerSec) qrTimerSec.textContent = String(qrTimeRemaining);

        const pct = Math.max(0, Math.min(100, (qrTimeRemaining / qrStepTotal) * 100));
        if (qrProgress) qrProgress.style.width = `${pct}%`;
        const qrTimerFillEl = document.getElementById("qr-timer-fill");
        if (qrTimerFillEl) qrTimerFillEl.style.width = `${pct}%`;

        const mobileUrl = data.mobile_url || `${window.location.origin}/mobile/?t=${currentToken}`;
        mobileUrlText.textContent = mobileUrl;
        mobileUrlText.title = mobileUrl;

        const stationUrl = data.station_url || `${window.location.origin}/station/`;
        stationUrlLink.textContent = stationUrl;
        stationUrlLink.href = stationUrl;
        stationUrlLink.title = stationUrl;
        if (stationUrlText) stationUrlText.textContent = stationUrl;

        lastPublicBaseUrl = data.public_base_url || null;

        if (forceRetryOnSameToken && prevToken && data.token === prevToken) {
            setTimeout(() => fetchQR(false), 450);
        }
    } catch (err) {
        console.error("QR fetch error:", err);
    } finally {
        isFetchingQR = false;
    }
}

// Cloudflare tunnel URL may arrive (or change after a tunnel restart) in the
// middle of a 45s token window. Without this watcher the QR keeps pointing at
// the LAN IP / a dead tunnel until the next token, which phones on mobile data
// cannot reach.
let lastPublicBaseUrl = null;
let tunnelWatchTimer = null;

async function watchTunnelUrl() {
    try {
        const res = await fetch(`/api/kiosk/tunnel?_=${Date.now()}`, { cache: "no-store" });
        if (res.ok) {
            const data = await res.json();
            const current = data.public_base_url || null;
            if (current !== lastPublicBaseUrl) {
                await fetchQR(false);
            }
        }
    } catch (err) {
        console.error("Tunnel watch error:", err);
    } finally {
        // Poll fast while no public URL exists, slower once the tunnel is up.
        const delay = lastPublicBaseUrl ? 10000 : 2000;
        tunnelWatchTimer = setTimeout(watchTunnelUrl, delay);
    }
}

function startQRCountdown() {
    if (!tunnelWatchTimer) tunnelWatchTimer = setTimeout(watchTunnelUrl, 2000);
    if (qrTimerInterval) clearInterval(qrTimerInterval);
    qrTimerInterval = setInterval(() => {
        const rem = Math.max(0, Math.ceil((qrExpiresAt - Date.now()) / 1000));
        qrTimeRemaining = rem;
        if (rem <= 0) {
            fetchQR(true);
        } else {
            qrTimerText.textContent = `Yenilenmesine ${rem} sn`;
            if (qrTimerSec) qrTimerSec.textContent = String(rem);
            const pct = Math.max(0, Math.min(100, (rem / qrStepTotal) * 100));
            if (qrProgress) qrProgress.style.width = `${pct}%`;
            const qrTimerFillEl = document.getElementById("qr-timer-fill");
            if (qrTimerFillEl) qrTimerFillEl.style.width = `${pct}%`;
        }
    }, 500);
}

document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
        fetchQR(false);
    }
});
window.addEventListener("focus", () => {
    fetchQR(false);
});
setInterval(() => fetchQR(false), 15000);

async function copyTextToClipboard(text, successMsg) {
    const value = String(text || "");
    if (!value) return;
    try {
        if (navigator.clipboard && window.isSecureContext) {
            await navigator.clipboard.writeText(value);
            showToast(successMsg, "success");
            return;
        }
    } catch (_) {
        // Fallback below for HTTP LAN origins or restricted clipboard access
    }
    let textarea = null;
    try {
        textarea = document.createElement("textarea");
        textarea.value = value;
        textarea.setAttribute("readonly", "");
        textarea.style.position = "fixed";
        textarea.style.left = "-9999px";
        textarea.style.opacity = "0";
        document.body.appendChild(textarea);
        textarea.select();
        textarea.setSelectionRange(0, textarea.value.length);
        if (document.execCommand("copy")) {
            showToast(successMsg, "success");
        } else {
            showToast("Pano kopyalama başarısız", "warning");
        }
    } catch (_) {
        showToast("Pano kopyalama desteklenmiyor", "warning");
    } finally {
        if (textarea && textarea.parentNode) {
            textarea.parentNode.removeChild(textarea);
        }
    }
}

if (btnCopyUrl) {
    btnCopyUrl.addEventListener("click", () => {
        copyTextToClipboard(mobileUrlText ? mobileUrlText.textContent : "", "Mobil yükleme adresi kopyalandı");
    });
}

if (btnCopyStationUrl) {
    btnCopyStationUrl.addEventListener("click", () => {
        copyTextToClipboard(stationUrlLink ? stationUrlLink.textContent : "", "Müşteri istasyonu adresi kopyalandı");
    });
}

if (btnOpenStation) {
    btnOpenStation.addEventListener("click", () => {
        window.open(stationUrlLink.href || "/station/", "_blank");
    });
}

// =========================================================================
// ACTIVE SPOOLER QUEUE MANAGEMENT
// =========================================================================
async function fetchJobs() {
    try {
        const res = await fetch("/api/jobs");
        if (!res.ok) throw new Error("Kuyruk alınamadı");
        const jobs = await res.json();
        renderQueue(jobs);
    } catch (err) {
        console.error("Queue fetch error:", err);
    }
}

function countPagesInRange(pageRange, totalDocPages) {
    const total = Math.max(1, parseInt(totalDocPages || 1, 10) || 1);
    if (!pageRange) return total;
    const norm = String(pageRange).trim().toLowerCase();
    if (!norm || norm === "all") return total;
    if (norm === "odd") return Math.ceil(total / 2);
    if (norm === "even") return total >= 2 ? Math.floor(total / 2) : total;

    const selected = new Set();
    const parts = norm.replace(/\s+/g, "").split(",");
    for (const part of parts) {
        if (!part) continue;
        if (part.includes("-")) {
            const bounds = part.split("-");
            if (bounds.length !== 2) continue;
            const start = Number(bounds[0]);
            const end = Number(bounds[1]);
            if (!Number.isInteger(start) || !Number.isInteger(end) || start < 1 || end < 1 || start > end) continue;
            const cappedEnd = Math.min(end, total);
            for (let p = start; p <= cappedEnd; p++) {
                selected.add(p);
            }
        } else {
            const p = Number(part);
            if (Number.isInteger(p) && p >= 1 && p <= total) {
                selected.add(p);
            }
        }
    }
    return selected.size > 0 ? selected.size : total;
}

function calculateJobPricing(job) {
    const pagesCount = job.pages || 1;
    const copiesCount = job.copies || 1;
    const nup = parseInt(job.nup || 1, 10);
    const hasBackendBreakdown = (typeof job.color_pages === "number" || typeof job.bw_pages === "number")
        && ((job.color_pages || 0) + (job.bw_pages || 0) > 0);
    const effectiveSelectedPages = (!hasBackendBreakdown && job.page_range && job.page_range !== "all")
        ? countPagesInRange(job.page_range, pagesCount)
        : pagesCount;
    const rawFacesPerCopy = Math.ceil(effectiveSelectedPages / nup);
    const fallbackSheetsPerCopy = job.duplex ? Math.ceil(rawFacesPerCopy / 2) : rawFacesPerCopy;

    let colorPages = 0;
    let bwPages = 0;
    if (hasBackendBreakdown) {
        colorPages = job.color_pages || 0;
        bwPages = job.bw_pages || 0;
    } else if (job.color) {
        colorPages = fallbackSheetsPerCopy;
        bwPages = 0;
    } else {
        colorPages = 0;
        bwPages = fallbackSheetsPerCopy;
    }

    const sheetsPerCopy = colorPages + bwPages;
    const printedSheets = sheetsPerCopy * copiesCount;
    const facesPerCopy = (typeof job.total_faces === "number" && job.total_faces > 0)
        ? job.total_faces
        : (job.duplex ? Math.min(rawFacesPerCopy, sheetsPerCopy * 2) : rawFacesPerCopy);
    const totalFaces = facesPerCopy * copiesCount;

    const paperSize = (job.paper_size || "A4").toUpperCase();
    const orientation = (job.orientation || "auto").toLowerCase();
    const paperMult = (paperSize === "A3") ? 2 : 1;

    const baseColorPrice = (!isNaN(priceColor) && priceColor >= 0) ? priceColor : 5.00;
    const baseMonoPrice = (!isNaN(priceBw) && priceBw >= 0) ? priceBw : 1.50;
    const effectivePriceColor = baseColorPrice * paperMult;
    const effectivePriceBw = baseMonoPrice * paperMult;

    const perCopyCost = (colorPages * effectivePriceColor) + (bwPages * effectivePriceBw);
    const totalPriceNum = perCopyCost * copiesCount;
    const totalPrice = totalPriceNum.toFixed(2);
    const formattedPrice = `₺${totalPrice.replace(".", ",")}`;

    const unitPrice = job.color ? effectivePriceColor : effectivePriceBw;
    let colorSpec = job.color ? "Renkli" : "S/B";
    let isColorJob = Boolean(job.color);
    let formulaHtml = `${printedSheets} &times; ₺${unitPrice.toFixed(2)}`;

    if (job.color && colorPages > 0 && bwPages > 0) {
        colorSpec = `Akıllı Renk: ${colorPages}R + ${bwPages} S/B`;
        formulaHtml = `${colorPages * copiesCount}R×₺${effectivePriceColor.toFixed(2)} + ${bwPages * copiesCount}SB×₺${effectivePriceBw.toFixed(2)}`;
    } else if (job.color && colorPages === 0 && bwPages > 0) {
        colorSpec = `Otomatik S/B (${bwPages})`;
        isColorJob = false;
        formulaHtml = `${printedSheets} &times; ₺${effectivePriceBw.toFixed(2)}`;
    }

    let orientSpec = "";
    if (orientation === "portrait") orientSpec = "Dikey";
    else if (orientation === "landscape") orientSpec = "Yatay";

    const nupSpec = (nup > 1) ? `1 Kağıda ${nup} Syf` : "";
    const duplexSpec = job.duplex ? "Arkalı Önlü" : "Tek Yüz";
    const rangeSpec = job.page_range && job.page_range !== "all"
        ? `Aralık: ${job.page_range}`
        : "Tüm Sayfalar";

    const ageSec = Number(job.age || 0);
    const ttlRemaining = Math.max(0, JOB_TTL_SECONDS - ageSec);
    const ttlClass = ttlRemaining <= 30 ? "critical" : (ttlRemaining <= 60 ? "warn" : "");

    return {
        pagesCount,
        copiesCount,
        nup,
        colorPages,
        bwPages,
        totalColorSheets: colorPages * copiesCount,
        totalBwSheets: bwPages * copiesCount,
        sheetsPerCopy,
        printedSheets,
        totalFaces,
        paperSize,
        orientation,
        orientSpec,
        nupSpec,
        duplexSpec,
        rangeSpec,
        paperMult,
        perCopyCost,
        totalPriceNum,
        totalPrice,
        formattedPrice,
        colorSpec,
        isColorJob,
        formulaHtml,
        ttlRemaining,
        ttlClass
    };
}

function groupQueueItems(jobsList) {
    const entries = [];
    const bundleMap = new Map();
    (jobsList || []).forEach(job => {
        const bId = job && job.bundle_id !== null && job.bundle_id !== undefined ? String(job.bundle_id).trim() : "";
        if (bId) {
            let group = bundleMap.get(bId);
            if (!group) {
                group = { type: "bundle", bundleId: bId, tag: job.tag || "#---", jobs: [] };
                bundleMap.set(bId, group);
                entries.push(group);
            }
            group.jobs.push(job);
        } else {
            entries.push({ type: "single", job });
        }
    });
    return entries;
}

function renderBundleCard(group) {
    const bundleJobs = group.jobs;
    const bundleId = group.bundleId;
    const safeBundleId = escapeHtml(bundleId);
    const safeTag = escapeHtml(group.tag || "#---");
    const isBundleVip = bundleJobs.some(j => Boolean(j.is_vip));

    const pricedList = bundleJobs.map(j => ({ job: j, p: calculateJobPricing(j) }));
    const totalBundlePrice = pricedList.reduce((sum, item) => sum + item.p.totalPriceNum, 0);
    const totalPagesSum = pricedList.reduce((sum, item) => sum + item.p.pagesCount * item.p.copiesCount, 0);
    const totalSheetsSum = pricedList.reduce((sum, item) => sum + item.p.printedSheets, 0);
    const totalColorSum = pricedList.reduce((sum, item) => sum + item.p.totalColorSheets, 0);
    const totalBwSum = pricedList.reduce((sum, item) => sum + item.p.totalBwSheets, 0);
    const minTtlRemaining = pricedList.reduce((min, item) => Math.min(min, item.p.ttlRemaining), JOB_TTL_SECONDS);
    const ttlClass = minTtlRemaining <= 30 ? "critical" : (minTtlRemaining <= 60 ? "warn" : "");

    const colorSummaryParts = [];
    if (totalColorSum > 0) colorSummaryParts.push(`${totalColorSum} renkli`);
    if (totalBwSum > 0) colorSummaryParts.push(`${totalBwSum} S/B`);
    const colorSummary = colorSummaryParts.length > 0 ? colorSummaryParts.join(" + ") : "S/B";

    const card = document.createElement("div");
    card.className = `bundle-card ${isBundleVip ? "vip-row" : ""}`.trim();
    card.id = `bundle-${safeBundleId}`;
    card.setAttribute("data-bundle-id", bundleId);

    const formattedBundlePrice = `₺${totalBundlePrice.toFixed(2).replace(".", ",")}`;

    const filesHtml = pricedList.map(({ job, p }, idx) => {
        const safeJobId = escapeHtml(job.job_id);
        const safeFilename = escapeHtml(job.filename || "belge.pdf");
        const colorBadgeClass = p.isColorJob ? "color" : "";
        const colorBadgeLabel = p.isColorJob ? (p.colorSpec || "Renkli") : (job.color ? p.colorSpec : "Siyah-Beyaz");
        const extraBadges = [];
        if (p.copiesCount > 1) extraBadges.push(`<span class="bundle-file-badge">${p.copiesCount} kopya</span>`);
        if (p.paperSize === "A3") extraBadges.push(`<span class="bundle-file-badge">A3</span>`);
        if (p.nup > 1) extraBadges.push(`<span class="bundle-file-badge">1/${p.nup}</span>`);
        if (job.page_range && job.page_range !== "all") extraBadges.push(`<span class="bundle-file-badge">${escapeHtml(job.page_range)}</span>`);

        return `
            <div class="bundle-file-row" id="job-${safeJobId}" data-job-id="${safeJobId}">
                <div class="bundle-file-info">
                    <span class="bundle-file-index">${idx + 1}.</span>
                    <span class="bundle-file-name" title="${safeFilename}">${safeFilename}</span>
                    <div class="bundle-file-badges">
                        <span class="bundle-file-badge">${p.pagesCount} sayfa (${p.printedSheets} yaprak)</span>
                        <span class="bundle-file-badge ${colorBadgeClass}">${escapeHtml(colorBadgeLabel)}</span>
                        <span class="bundle-file-badge">${escapeHtml(p.duplexSpec)}</span>
                        ${extraBadges.join("")}
                    </div>
                </div>
                <div class="bundle-file-actions">
                    <span class="bundle-file-price" title="${p.formulaHtml}">${p.formattedPrice}</span>
                    <button type="button" class="icon-action-btn btn-edit-job" data-job-id="${safeJobId}" title="Ayarları düzenle" aria-label="Ayarları düzenle">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 20h9"/><path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/></svg>
                    </button>
                    <button type="button" class="btn btn-secondary btn-xs btn-print" data-job-id="${safeJobId}" title="Yalnız bu dosyayı yazdır">
                        Yazdır
                    </button>
                    <button type="button" class="icon-action-btn danger btn-cancel" data-job-id="${safeJobId}" title="Dosyayı paketten çıkar / iptal et" aria-label="Dosyayı iptal et">
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
                    </button>
                </div>
            </div>
        `;
    }).join("");

    card.innerHTML = `
        <div class="bundle-header">
            <div class="bundle-header-left">
                <div class="bundle-title-row">
                    <span class="bundle-tag-pill">${safeTag}</span>
                    <span class="bundle-title">${safeTag} &bull; ${bundleJobs.length} Dosyalık Sepet</span>
                    ${isBundleVip ? '<span class="vip-tag vip-badge">Öncelikli</span>' : ''}
                </div>
                <div class="bundle-meta">
                    <span>${totalPagesSum} sayfa &middot; ${totalSheetsSum} yaprak (${escapeHtml(colorSummary)})</span>
                    <span class="job-ttl ${ttlClass}">Kalan süre ${formatRemainingTime(minTtlRemaining)}</span>
                </div>
            </div>
            <div class="bundle-header-right">
                <span class="bundle-total-price">${formattedBundlePrice}</span>
                <div class="bundle-actions">
                    <button type="button" class="icon-action-btn btn-bundle-vip ${isBundleVip ? 'active' : ''}" data-bundle-id="${safeBundleId}" title="${isBundleVip ? 'Paket önceliğini kaldır' : 'Pakete VIP öncelik ver'}" aria-label="Paket VIP önceliği">
                        <svg viewBox="0 0 24 24" fill="${isBundleVip ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>
                    </button>
                    <button type="button" class="btn btn-accent btn-sm btn-bundle-print" data-bundle-id="${safeBundleId}">
                        Paketi Yazdır &amp; Öde
                    </button>
                    <button type="button" class="btn btn-danger btn-sm btn-bundle-cancel" data-bundle-id="${safeBundleId}">
                        Paketi İptal Et
                    </button>
                </div>
            </div>
        </div>
        <div class="bundle-files-list">
            ${filesHtml}
        </div>
    `;

    const btnBundlePrint = card.querySelector(".btn-bundle-print");
    const btnBundleCancel = card.querySelector(".btn-bundle-cancel");
    const btnBundleVip = card.querySelector(".btn-bundle-vip");

    if (btnBundlePrint) {
        btnBundlePrint.addEventListener("click", () => {
            printBundle(bundleId, group.tag, totalBundlePrice, bundleJobs);
        });
    }
    if (btnBundleCancel) {
        btnBundleCancel.addEventListener("click", () => {
            cancelBundle(bundleId, group.tag);
        });
    }
    if (btnBundleVip) {
        btnBundleVip.addEventListener("click", () => {
            toggleBundleVip(bundleId, isBundleVip);
        });
    }

    card.querySelectorAll(".bundle-file-row").forEach(fileRow => {
        const jId = fileRow.getAttribute("data-job-id");
        const jobObj = bundleJobs.find(j => String(j.job_id) === String(jId));
        if (!jobObj) return;

        const btnEdit = fileRow.querySelector(".btn-edit-job");
        const btnPrintOne = fileRow.querySelector(".btn-print");
        const btnCancelOne = fileRow.querySelector(".btn-cancel");

        if (btnEdit) btnEdit.addEventListener("click", () => openJobEditModal(jobObj));
        if (btnPrintOne) btnPrintOne.addEventListener("click", () => printJob(jobObj.job_id, jobObj.tag));
        if (btnCancelOne) btnCancelOne.addEventListener("click", () => cancelJob(jobObj.job_id));
    });

    return card;
}

function renderSingleJobRow(job) {
    const row = document.createElement("div");
    row.className = `spool-row job-row ${job.is_vip ? "vip-row" : ""}`.trim();
    row.id = `job-${escapeHtml(job.job_id)}`;
    row.setAttribute("data-job-id", job.job_id);
    row.setAttribute("draggable", "true");

    const p = calculateJobPricing(job);
    const safeJobId = escapeHtml(job.job_id);
    const safeTag = escapeHtml(job.tag || "#---");
    const safeFilename = escapeHtml(job.filename || "belge.pdf");

    const printerOptionsHtml = availablePrinters.map(pr => {
        const safePName = escapeHtml(pr.name);
        const isBusy = pr.is_ready === false ? " (Meşgul)" : "";
        return `<option value="${safePName}">${safePName}${isBusy}</option>`;
    }).join("");

    const cleanCode = safeTag.replace(/^#/, "");
    const metaParts = [
        `<span class="job-code">Kod ${cleanCode}</span>`,
        `${p.pagesCount} sayfa`,
        p.isColorJob ? `${p.colorSpec}` : `${p.colorSpec}`
    ];
    if (job.duplex) metaParts.push("çift yüz");
    if (p.copiesCount > 1) metaParts.push(`${p.copiesCount} kopya`);
    if (p.paperSize === "A3") metaParts.push("A3");
    if (p.orientSpec) metaParts.push(p.orientSpec.toLowerCase());

    row.innerHTML = `
        <div class="job-info drag-handle">
            <div class="job-title-line">
                <div class="job-filename" title="${safeFilename}">${safeFilename}</div>
                ${job.is_vip ? '<span class="vip-tag vip-badge">Öncelikli</span>' : ''}
            </div>
            <div class="job-meta">${metaParts.join(" · ")}</div>
        </div>
        <div class="job-ttl ${p.ttlClass}">Kalan süre ${formatRemainingTime(p.ttlRemaining)}</div>
        <div class="job-actions">
            <span class="job-amount" title="${p.formulaHtml}">${p.formattedPrice}</span>
            <select class="job-printer-select" data-job-id="${safeJobId}" title="Bu iş için yazıcı seçin">
                <option value="auto">${escapeHtml(AUTO_PRINTER_LABEL)}</option>
                ${printerOptionsHtml}
            </select>
            <button type="button" class="btn btn-accent btn-print" data-job-id="${safeJobId}" data-job-tag="${safeTag}">
                Yazdır
            </button>
            <div class="job-secondary-actions">
                <button type="button" class="icon-action-btn btn-edit-job" data-job-id="${safeJobId}" title="Ayarları düzenle" aria-label="Ayarları düzenle">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 20h9"/><path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/></svg>
                </button>
                <button type="button" class="icon-action-btn btn-vip ${job.is_vip ? 'active' : ''}" data-job-id="${safeJobId}" title="${job.is_vip ? 'Önceliği kaldır' : 'Öncelik ver'}" aria-label="Öncelik">
                    <svg viewBox="0 0 24 24" fill="${job.is_vip ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>
                </button>
                <button type="button" class="icon-action-btn btn-move-up" data-job-id="${safeJobId}" title="Yukarı taşı" aria-label="Yukarı taşı">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="18 15 12 9 6 15"/></svg>
                </button>
                <button type="button" class="icon-action-btn btn-move-down" data-job-id="${safeJobId}" title="Aşağı taşı" aria-label="Aşağı taşı">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="6 9 12 15 18 9"/></svg>
                </button>
                <button type="button" class="icon-action-btn danger btn-cancel" data-job-id="${safeJobId}" title="İşi iptal et" aria-label="İşi iptal et">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
                </button>
            </div>
        </div>
    `;

    const rowSelect = row.querySelector(".job-printer-select");
    if (rowSelect) {
        const savedRowPrinter = jobRowPrinters.get(String(job.job_id));
        const preferredPrinter = savedRowPrinter !== undefined ? savedRowPrinter : selectedPrinter;
        if (preferredPrinter && preferredPrinter !== "auto" && availablePrinters.some(pr => pr.name === preferredPrinter)) {
            rowSelect.value = preferredPrinter;
        } else {
            rowSelect.value = "auto";
        }
        rowSelect.addEventListener("change", () => {
            jobRowPrinters.set(String(job.job_id), normalizePrinterValue(rowSelect.value));
        });
    }

    const printBtn = row.querySelector(".btn-print");
    const cancelBtn = row.querySelector(".btn-cancel");
    const btnEdit = row.querySelector(".btn-edit-job");
    const btnVip = row.querySelector(".btn-vip");
    const btnMoveUp = row.querySelector(".btn-move-up");
    const btnMoveDown = row.querySelector(".btn-move-down");

    printBtn.addEventListener("click", () => {
        const chosen = rowSelect ? rowSelect.value : selectedPrinter;
        printJob(job.job_id, job.tag, chosen);
    });
    cancelBtn.addEventListener("click", () => cancelJob(job.job_id));
    if (btnEdit) {
        btnEdit.addEventListener("click", (e) => {
            e.stopPropagation();
            openJobEditModal(job);
        });
    }
    if (btnVip) {
        btnVip.addEventListener("click", (e) => {
            e.stopPropagation();
            toggleJobVip(job.job_id, Boolean(job.is_vip));
        });
    }
    if (btnMoveUp) {
        btnMoveUp.addEventListener("click", (e) => {
            e.stopPropagation();
            moveJob(job.job_id, "up");
        });
    }
    if (btnMoveDown) {
        btnMoveDown.addEventListener("click", (e) => {
            e.stopPropagation();
            moveJob(job.job_id, "down");
        });
    }

    row.addEventListener("dragstart", (e) => {
        if (e.target.closest("button, select, input")) {
            e.preventDefault();
            return;
        }
        draggedJobId = job.job_id;
        row.classList.add("dragging");
        e.dataTransfer.effectAllowed = "move";
        e.dataTransfer.setData("text/plain", job.job_id);
    });

    row.addEventListener("dragover", (e) => {
        e.preventDefault();
        e.dataTransfer.dropEffect = "move";
        if (draggedJobId && draggedJobId !== job.job_id) {
            row.classList.add("drag-over");
        }
    });

    row.addEventListener("dragleave", () => {
        row.classList.remove("drag-over");
    });

    row.addEventListener("dragend", () => {
        row.classList.remove("dragging");
        document.querySelectorAll(".spool-row.drag-over").forEach(el => el.classList.remove("drag-over"));
        draggedJobId = null;
        flushDeferredQueueRender();
    });

    row.addEventListener("drop", (e) => {
        e.preventDefault();
        row.classList.remove("drag-over");
        const sourceId = draggedJobId || e.dataTransfer.getData("text/plain");
        const targetId = job.job_id;
        if (!sourceId || sourceId === targetId) return;

        const rows = Array.from(jobList.querySelectorAll("[data-job-id]"));
        const ids = rows.map(r => r.getAttribute("data-job-id")).filter(Boolean);
        const fromIdx = ids.indexOf(sourceId);
        const toIdx = ids.indexOf(targetId);
        if (fromIdx === -1 || toIdx === -1 || fromIdx === toIdx) return;

        ids.splice(fromIdx, 1);
        ids.splice(toIdx, 0, sourceId);

        reorderJobs(ids);
    });

    return row;
}

function buildJobsRenderSignature(jobs) {
    const normalizedJobs = (jobs || []).map(j => ({
        job_id: j.job_id ?? "",
        tag: j.tag ?? "",
        bundle_id: j.bundle_id ?? "",
        filename: j.filename ?? "",
        pages: j.pages ?? 0,
        copies: j.copies ?? 1,
        color: Boolean(j.color),
        duplex: Boolean(j.duplex),
        color_pages: j.color_pages ?? null,
        bw_pages: j.bw_pages ?? null,
        total_faces: j.total_faces ?? null,
        page_range: j.page_range ?? "all",
        paper_size: j.paper_size ?? "A4",
        orientation: j.orientation ?? "auto",
        nup: j.nup ?? 1,
        is_vip: Boolean(j.is_vip),
        order_index: j.order_index ?? null
    }));
    return JSON.stringify({
        priceBw: Number.isFinite(priceBw) ? priceBw : 1.5,
        priceColor: Number.isFinite(priceColor) ? priceColor : 5.0,
        selectedPrinter: selectedPrinter || "auto",
        printers: availablePrinters.map(pr => ({
            name: pr.name,
            ready: pr.is_ready !== false
        })),
        jobs: normalizedJobs
    });
}

function isQueueInteractionActive() {
    if (draggedJobId !== null) return true;
    if (!jobList) return false;
    const activeEl = document.activeElement;
    if (activeEl && jobList.contains(activeEl) && activeEl.matches("select.job-printer-select")) {
        return true;
    }
    return Boolean(jobList.querySelector("select.job-printer-select:focus"));
}

function flushDeferredQueueRender() {
    if (pendingQueueRender && !isQueueInteractionActive()) {
        pendingQueueRender = false;
        renderQueue(cachedJobs);
    }
}

function updateQueueTtlInPlace(jobs) {
    if (!jobList) return;
    const groupedEntries = groupQueueItems(jobs);
    const children = Array.from(jobList.children);
    groupedEntries.forEach(entry => {
        if (entry.type === "bundle") {
            const card = children.find(
                el => el.classList.contains("bundle-card") && el.getAttribute("data-bundle-id") === String(entry.bundleId)
            );
            if (!card) return;
            const minTtlRemaining = entry.jobs.reduce((min, j) => {
                const ageSec = Number(j.age || 0);
                return Math.min(min, Math.max(0, JOB_TTL_SECONDS - ageSec));
            }, JOB_TTL_SECONDS);
            const ttlClass = minTtlRemaining <= 30 ? "critical" : (minTtlRemaining <= 60 ? "warn" : "");
            const ttlEl = card.querySelector(".job-ttl");
            if (ttlEl) {
                ttlEl.className = `job-ttl ${ttlClass}`.trim();
                ttlEl.textContent = `Kalan süre ${formatRemainingTime(minTtlRemaining)}`;
            }
        } else {
            const job = entry.job;
            const row = children.find(
                el => el.classList.contains("job-row") && el.getAttribute("data-job-id") === String(job.job_id)
            );
            if (!row) return;
            const ttlRemaining = Math.max(0, JOB_TTL_SECONDS - Number(job.age || 0));
            const ttlClass = ttlRemaining <= 30 ? "critical" : (ttlRemaining <= 60 ? "warn" : "");
            const ttlEl = row.querySelector(".job-ttl");
            if (ttlEl) {
                ttlEl.className = `job-ttl ${ttlClass}`.trim();
                ttlEl.textContent = `Kalan süre ${formatRemainingTime(ttlRemaining)}`;
            }
        }
    });
}

if (jobList) {
    jobList.addEventListener("focusout", (e) => {
        if (e.target && e.target.matches && e.target.matches("select.job-printer-select")) {
            setTimeout(flushDeferredQueueRender, 0);
        }
    });
}

function renderQueue(jobs) {
    cachedJobs = Array.isArray(jobs) ? jobs : [];

    const activeJobIds = new Set(cachedJobs.map(j => String(j.job_id)));
    for (const storedId of jobRowPrinters.keys()) {
        if (!activeJobIds.has(storedId)) {
            jobRowPrinters.delete(storedId);
        }
    }

    queueCountBadge.textContent = String(cachedJobs.length);
    if (queueBadge) queueBadge.textContent = `${cachedJobs.length} İş`;
    const sidebarQueueBadge = document.getElementById("sidebarQueueBadge");
    if (sidebarQueueBadge) {
        sidebarQueueBadge.textContent = String(cachedJobs.length);
        sidebarQueueBadge.style.display = cachedJobs.length > 0 ? "inline-flex" : "none";
    }

    if (cachedJobs.length === 0) {
        if (isQueueInteractionActive()) {
            pendingQueueRender = true;
            return;
        }
        pendingQueueRender = false;
        lastRenderedJobsSignature = "EMPTY";
        emptyState.style.display = "flex";
        jobList.style.display = "none";
        jobList.innerHTML = "";
        return;
    }

    const nextSignature = buildJobsRenderSignature(cachedJobs);
    if (nextSignature === lastRenderedJobsSignature && jobList.children.length > 0) {
        updateQueueTtlInPlace(cachedJobs);
        return;
    }

    if (isQueueInteractionActive()) {
        pendingQueueRender = true;
        return;
    }

    pendingQueueRender = false;
    lastRenderedJobsSignature = nextSignature;
    emptyState.style.display = "none";
    jobList.style.display = "flex";
    jobList.innerHTML = "";

    const groupedEntries = groupQueueItems(cachedJobs);
    groupedEntries.forEach(entry => {
        if (entry.type === "bundle") {
            jobList.appendChild(renderBundleCard(entry));
        } else {
            jobList.appendChild(renderSingleJobRow(entry.job));
        }
    });
}

function openJobEditModal(job) {
    if (!job || !jobEditModal) return;
    editingJobId = job.job_id;
    autoEditNupFromLandscape = false;
    if (editJobSubtitle) editJobSubtitle.textContent = `${job.tag || "#---"} · ${job.filename || "belge.pdf"}`;
    if (editJobCopies) editJobCopies.value = String(Math.max(1, parseInt(job.copies || 1, 10) || 1));
    if (editJobColor) editJobColor.value = job.color ? "true" : "false";
    if (editJobDuplex) editJobDuplex.value = job.duplex ? "true" : "false";
    if (editJobPaperSize) editJobPaperSize.value = (job.paper_size || "A4").toUpperCase() === "A3" ? "A3" : "A4";
    if (editJobOrientation) editJobOrientation.value = ["portrait", "landscape"].includes((job.orientation || "").toLowerCase()) ? job.orientation.toLowerCase() : "auto";
    if (editJobNup) editJobNup.value = ["1", "2", "4"].includes(String(job.nup || 1)) ? String(job.nup || 1) : "1";
    if (editJobPageRange) editJobPageRange.value = job.page_range && job.page_range !== "all" ? String(job.page_range) : "all";
    jobEditModal.style.display = "flex";
}

function closeJobEditModal() {
    autoEditNupFromLandscape = false;
    editingJobId = null;
    if (jobEditModal) jobEditModal.style.display = "none";
}

async function saveJobEditModal() {
    if (!editingJobId) return;
    const payload = {
        copies: Math.max(1, parseInt(editJobCopies ? editJobCopies.value : "1", 10) || 1),
        color: editJobColor ? editJobColor.value === "true" : false,
        duplex: editJobDuplex ? editJobDuplex.value === "true" : false,
        paper_size: editJobPaperSize ? editJobPaperSize.value : "A4",
        orientation: editJobOrientation ? editJobOrientation.value : "auto",
        nup: parseInt(editJobNup ? editJobNup.value : "1", 10) || 1,
        page_range: (editJobPageRange && editJobPageRange.value.trim()) ? editJobPageRange.value.trim() : "all"
    };

    if (btnSaveJobEdit) {
        btnSaveJobEdit.disabled = true;
        btnSaveJobEdit.textContent = "Kaydediliyor...";
    }
    try {
        const res = await fetch(`/api/kiosk/jobs/${encodeURIComponent(editingJobId)}/settings`, {
            method: "PATCH",
            headers: {
                "Content-Type": "application/json",
                "X-Kiosk-Token": getKioskToken()
            },
            body: JSON.stringify(payload)
        });
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || "Ayarlar güncellenemedi");
        }
        closeJobEditModal();
        showToast("Baskı ayarları güncellendi", "success");
        await fetchJobs();
        await fetchAccountingReport();
    } catch (err) {
        showToast("Güncelleme hatası: " + err.message, "error");
    } finally {
        if (btnSaveJobEdit) {
            btnSaveJobEdit.disabled = false;
            btnSaveJobEdit.textContent = "Değişiklikleri kaydet";
        }
    }
}

if (editJobOrientation) {
    editJobOrientation.addEventListener("change", () => {
        if (editJobOrientation.value === "landscape" && editJobNup && editJobNup.value === "1") {
            editJobNup.value = "2";
            autoEditNupFromLandscape = true;
        } else if ((editJobOrientation.value === "auto" || editJobOrientation.value === "portrait") && autoEditNupFromLandscape && editJobNup && editJobNup.value === "2") {
            editJobNup.value = "1";
            autoEditNupFromLandscape = false;
        }
    });
}
if (editJobNup) {
    editJobNup.addEventListener("change", () => {
        autoEditNupFromLandscape = false;
    });
}
if (btnCloseJobEdit) btnCloseJobEdit.addEventListener("click", closeJobEditModal);
if (btnCancelJobEdit) btnCancelJobEdit.addEventListener("click", closeJobEditModal);
if (btnSaveJobEdit) btnSaveJobEdit.addEventListener("click", saveJobEditModal);
if (jobEditModal) {
    jobEditModal.addEventListener("click", (e) => {
        if (e.target === jobEditModal) closeJobEditModal();
    });
}
const renderJobs = renderQueue;

async function toggleJobVip(jobId, currentVip) {
    const nextVip = !currentVip;
    try {
        const res = await fetch(`/api/kiosk/jobs/${encodeURIComponent(jobId)}/vip`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ is_vip: nextVip })
        });
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || "VIP durumu güncellenemedi");
        }
        showToast(nextVip ? "İş VIP önceliğe alındı" : "VIP önceliği kaldırıldı", "info");
        await fetchJobs();
    } catch (err) {
        showToast("VIP hatası: " + err.message, "error");
    }
}

async function moveJob(jobId, direction) {
    try {
        const res = await fetch(`/api/kiosk/jobs/${encodeURIComponent(jobId)}/move`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ direction })
        });
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || "İş taşınamadı");
        }
        await fetchJobs();
    } catch (err) {
        showToast("Taşıma hatası: " + err.message, "error");
    }
}

async function reorderJobs(jobIds) {
    try {
        const res = await fetch("/api/kiosk/jobs/reorder", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ job_ids: jobIds })
        });
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || "Sıralama uygulanamadı");
        }
        showToast("Kuyruk sırası güncellendi", "info");
        await fetchJobs();
    } catch (err) {
        showToast("Sıralama hatası: " + err.message, "error");
        await fetchJobs();
    }
}

// =========================================================================
// QUICK ACTIONS & AUTO-PILOT TELEMETRY
// =========================================================================
function formatRemainingTime(seconds) {
    const s = Math.max(0, parseInt(seconds, 10) || 0);
    const mm = String(Math.floor(s / 60)).padStart(2, "0");
    const ss = String(s % 60).padStart(2, "0");
    return `${mm}:${ss}`;
}

function updateAutopilotBarUI(active, remainingSec, printedCount) {
    if (!kioskAutopilotBar) return;
    if (active) {
        kioskAutopilotBar.classList.add("active");
        kioskAutopilotBar.style.display = "flex";
        if (autopilotStatusText) {
            autopilotStatusText.textContent = `Seri Baskı Modu Aktif | Kalan: ${formatRemainingTime(remainingSec)} | Otomatik Baskı Devrede`;
        }
        if (autopilotPrintedCountEl) {
            autopilotPrintedCountEl.textContent = String(printedCount ?? 0);
        }
    } else {
        kioskAutopilotBar.classList.remove("active");
        kioskAutopilotBar.style.display = "none";
    }
}

function startAutopilotCountdown(seconds, printedCount = 0) {
    if (autopilotTimerId) {
        clearInterval(autopilotTimerId);
        autopilotTimerId = null;
    }
    autopilotRemainingSeconds = Math.max(0, parseInt(seconds, 10) || 0);
    autopilotPrintedCount = parseInt(printedCount, 10) || 0;
    updateAutopilotBarUI(true, autopilotRemainingSeconds, autopilotPrintedCount);

    autopilotTimerId = setInterval(() => {
        autopilotRemainingSeconds--;
        if (autopilotRemainingSeconds <= 0) {
            stopAutopilotCountdown(false);
            showToast("Seri baskı süresi doldu", "info");
        } else {
            updateAutopilotBarUI(true, autopilotRemainingSeconds, autopilotPrintedCount);
        }
    }, 1000);
}

function stopAutopilotCountdown(hideBar = true) {
    if (autopilotTimerId) {
        clearInterval(autopilotTimerId);
        autopilotTimerId = null;
    }
    autopilotRemainingSeconds = 0;
    if (hideBar) {
        updateAutopilotBarUI(false, 0, autopilotPrintedCount);
    }
}

async function stopAutopilot() {
    try {
        const kioskToken = currentToken || localStorage.getItem("zeroprint_kiosk_token") || "kiosk-operator";
        await fetch("/api/kiosk/autopilot/stop", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "X-Kiosk-Token": kioskToken
            }
        });
    } catch (e) {
        console.error("Autopilot stop request error:", e);
    } finally {
        stopAutopilotCountdown(true);
        showToast("Seri baskı durduruldu", "info");
    }
}

async function checkAutopilotStatus() {
    try {
        const kioskToken = currentToken || localStorage.getItem("zeroprint_kiosk_token") || "kiosk-operator";
        const res = await fetch(`/api/kiosk/autopilot/status?_=${Date.now()}`, {
            headers: {
                "Content-Type": "application/json",
                "X-Kiosk-Token": kioskToken
            },
            cache: "no-store"
        });
        if (res.ok) {
            const data = await res.json();
            if (data && data.is_active && typeof data.remaining_seconds === "number" && data.remaining_seconds > 0) {
                startAutopilotCountdown(data.remaining_seconds, data.auto_printed_count || 0);
            } else if (data && !data.is_active && autopilotRemainingSeconds > 0) {
                stopAutopilotCountdown(true);
            }
        }
    } catch (e) {
        // Background check fail-safe
    }
}

async function printNextInQueue() {
    if (!cachedJobs || cachedJobs.length === 0) {
        showToast("Kuyrukta basılacak iş yok", "info");
        return;
    }
    const entries = groupQueueItems(cachedJobs);
    if (!entries || entries.length === 0) {
        showToast("Kuyrukta basılacak iş yok", "info");
        return;
    }
    const rawPrinter = (queuePrinterSelect && queuePrinterSelect.value) || (printerSelect && printerSelect.value) || selectedPrinter || "auto";
    const targetPrinter = normalizePrinterValue(rawPrinter);

    if (btnQuickPrintNext) btnQuickPrintNext.disabled = true;
    try {
        const firstEntry = entries[0];
        if (firstEntry.type === "bundle") {
            const bundleJobs = firstEntry.jobs || [];
            const totalBundlePrice = bundleJobs.reduce((sum, j) => sum + calculateJobPricing(j).totalPriceNum, 0);
            await window.printBundle(firstEntry.bundleId, firstEntry.tag, totalBundlePrice, bundleJobs);
        } else if (firstEntry.job) {
            await window.printJob(firstEntry.job.job_id, firstEntry.job.tag, targetPrinter);
        }
    } finally {
        if (btnQuickPrintNext) btnQuickPrintNext.disabled = false;
    }
}

async function printAllQueue() {
    if (!cachedJobs || cachedJobs.length === 0) {
        showToast("Kuyrukta basılacak iş yok", "info");
        return;
    }
    const rawPrinter = (queuePrinterSelect && queuePrinterSelect.value) || (printerSelect && printerSelect.value) || selectedPrinter || "auto";
    const targetPrinter = normalizePrinterValue(rawPrinter);
    const jobsSnapshot = [...cachedJobs];

    if (btnQuickPrintAll) btnQuickPrintAll.disabled = true;
    try {
        const batchRes = await fetch("/api/kiosk/jobs/print-batch", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "X-Kiosk-Token": getKioskToken()
            },
            body: JSON.stringify({
                target: "all",
                printer: targetPrinter,
                payment_method: getSelectedPaymentMethod() || "cash",
                unit_price_bw: (!isNaN(priceBw) && priceBw >= 0) ? Number(priceBw) : 1.5,
                unit_price_color: (!isNaN(priceColor) && priceColor >= 0) ? Number(priceColor) : 5.0
            })
        });
        if (!batchRes.ok) {
            const errData = await batchRes.json().catch(() => ({}));
            throw new Error(errData.detail || `Toplu yazdırma hatası (${batchRes.status})`);
        }
        const batchData = await batchRes.json();
        const successCount = batchData.printed_count || 0;
        sessionPrintedCount += successCount;
        sessionWipedCount += successCount;
        updateTelemetryCounters();
        if (successCount > 0) {
            const printedIds = Array.isArray(batchData.job_ids) ? new Set(batchData.job_ids.map(String)) : null;
            const printedJobs = printedIds
                ? jobsSnapshot.filter(j => printedIds.has(String(j.job_id)))
                : jobsSnapshot;
            recordPrintedJobsToPos(printedJobs);
        }
        await fetchJobs();
        await fetchAccountingReport();
        await fetchSupplies();
        await fetchPrinters();
        showToast(`Tüm kuyruk yazdırıldı (${successCount} iş)`, "success");
    } catch (err) {
        showToast(`Toplu yazdırma hatası: ${err.message}`, "error");
    } finally {
        if (btnQuickPrintAll) btnQuickPrintAll.disabled = false;
    }
}

async function startQuickAutopilot(durationMinutes = 60) {
    if (btnQuickAutopilot60) btnQuickAutopilot60.disabled = true;
    try {
        const autoRes = await fetch("/api/kiosk/autopilot/start", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "X-Kiosk-Token": getKioskToken()
            },
            body: JSON.stringify({ duration_minutes: durationMinutes })
        });
        if (!autoRes.ok) {
            const errAuto = await autoRes.json().catch(() => ({}));
            throw new Error(errAuto.detail || `Seri baskı başlatılamadı (${autoRes.status})`);
        }
        const autoData = await autoRes.json().catch(() => ({}));
        const remainingSec = (typeof autoData.remaining_seconds === "number" && autoData.remaining_seconds > 0)
            ? autoData.remaining_seconds
            : (durationMinutes * 60);
        const printedCount = autoData.auto_printed_count || 0;
        startAutopilotCountdown(remainingSec, printedCount);
        showToast(`Seri baskı başlatıldı (${durationMinutes} dakika)`, "success");
    } catch (err) {
        showToast(`Seri baskı hatası: ${err.message}`, "error");
    } finally {
        if (btnQuickAutopilot60) btnQuickAutopilot60.disabled = false;
    }
}

if (btnQuickPrintNext) {
    btnQuickPrintNext.addEventListener("click", () => {
        printNextInQueue();
    });
}

if (btnQuickPrintAll) {
    btnQuickPrintAll.addEventListener("click", () => {
        printAllQueue();
    });
}

if (btnQuickAutopilot60) {
    btnQuickAutopilot60.addEventListener("click", () => {
        startQuickAutopilot(60);
    });
}

if (btnAutopilotStop) {
    btnAutopilotStop.addEventListener("click", () => {
        stopAutopilot();
    });
}

// =========================================================================
// DAILY POS TELEMETRY & PERSISTENCE
// =========================================================================
function getPosKey() {
    const now = new Date();
    const yyyy = now.getFullYear();
    const mm = String(now.getMonth() + 1).padStart(2, "0");
    const dd = String(now.getDate()).padStart(2, "0");
    return `zeroprint_pos_stats_${yyyy}_${mm}_${dd}`;
}

let posStats = { mono_pages: 0, color_pages: 0, ciro: 0.0 };

function loadPosStats() {
    try {
        const raw = localStorage.getItem(getPosKey());
        if (raw) {
            const parsed = JSON.parse(raw);
            posStats.mono_pages = Number(parsed.mono_pages) || 0;
            posStats.color_pages = Number(parsed.color_pages) || 0;
            posStats.ciro = Number(parsed.ciro) || 0.0;
        } else {
            posStats = { mono_pages: 0, color_pages: 0, ciro: 0.0 };
        }
    } catch (e) {
        posStats = { mono_pages: 0, color_pages: 0, ciro: 0.0 };
    }
    renderPosStats();
}

function savePosStats() {
    try {
        localStorage.setItem(getPosKey(), JSON.stringify(posStats));
    } catch (e) {
        console.error("POS stats save error:", e);
    }
}

function renderPosStats() {
    const elMono = document.getElementById("posMono");
    const elColor = document.getElementById("posColor");
    const elRevenue = document.getElementById("posRevenue");
    if (elMono) elMono.textContent = String(posStats.mono_pages);
    if (elColor) elColor.textContent = String(posStats.color_pages);
    if (elRevenue) elRevenue.textContent = `₺${posStats.ciro.toFixed(2).replace(".", ",")}`;
}

function resetPosStats() {
    if (confirm("Günlük kasa sayacı sıfırlansın mı?")) {
        posStats = { mono_pages: 0, color_pages: 0, ciro: 0.0 };
        savePosStats();
        renderPosStats();
        showToast("Günlük kasa sayacı sıfırlandı", "info");
    }
}

const btnResetPos = document.getElementById("btnResetPos");
if (btnResetPos) {
    btnResetPos.addEventListener("click", resetPosStats);
}

// =========================================================================
// PRINT & SHRED ACTIONS (SMART ROUTING + BUNDLE BATCH ACTIONS)
// =========================================================================
function recordPrintedJobsToPos(jobsList) {
    (jobsList || []).forEach(job => {
        const p = calculateJobPricing(job);
        posStats.color_pages += p.totalColorSheets;
        posStats.mono_pages += p.totalBwSheets;
        posStats.ciro += p.totalPriceNum;
    });
    savePosStats();
    renderPosStats();
}

window.printJob = async function(jobId, tag, overridePrinter) {
    const targetPrinter = normalizePrinterValue(overridePrinter || selectedPrinter || "auto");
    const targetJob = cachedJobs.find(j => String(j.job_id) === String(jobId));
    const jobPrice = targetJob ? Number(calculateJobPricing(targetJob).totalPriceNum.toFixed(2)) : undefined;

    const btn = document.querySelector(`#job-${CSS.escape(jobId)} .btn-print`);
    if (btn) {
        btn.disabled = true;
        btn.textContent = "Yazdırılıyor...";
    }

    try {
        markLocallyPrinted(jobId);
        const routeHint = targetPrinter === "auto" ? "Akıllı yönlendirme" : targetPrinter;
        showToast(`${tag || "İş"} yazıcıya gönderiliyor (${routeHint})...`, "info");

        const payload = {
            printer: targetPrinter,
            payment_method: getSelectedPaymentMethod()
        };
        if (typeof jobPrice === "number" && !isNaN(jobPrice)) {
            payload.price = jobPrice;
        }

        const res = await fetch(`/api/kiosk/jobs/${encodeURIComponent(jobId)}/print`, {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "X-Kiosk-Token": getKioskToken()
            },
            body: JSON.stringify(payload)
        });

        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || "Yazdırma hatası");
        }

        const data = await res.json().catch(() => ({}));
        if (Array.isArray(data.alerts) && data.alerts.length > 0) {
            ingestRuntimeAlerts(data.alerts, true);
        }

        sessionPrintedCount++;
        sessionWipedCount++;
        updateTelemetryCounters();
        if (targetJob) recordPrintedJobsToPos([targetJob]);

        const toastMsg = formatRoutingToast(tag || data.tag || "İş", data, "başarıyla yazdırıldı.");
        showToast(toastMsg, "success");

        fetchJobs();
        fetchAccountingReport();
        fetchSupplies();
        fetchPrinters();
    } catch (err) {
        showToast(`Yazdırma hatası: ${err.message}`, "error");
        if (btn) {
            btn.disabled = false;
            btn.textContent = "Yazdır";
        }
    }
};

window.printBundle = async function(bundleId, tag, totalBundlePrice, bundleJobs) {
    const targetPrinter = normalizePrinterValue(selectedPrinter || "auto");
    const paymentMethod = getSelectedPaymentMethod();
    const jobsInBundle = Array.isArray(bundleJobs) && bundleJobs.length > 0
        ? bundleJobs
        : cachedJobs.filter(j => String(j.bundle_id) === String(bundleId));

    const bundleBtn = document.querySelector(`#bundle-${CSS.escape(bundleId)} .btn-bundle-print`);
    if (bundleBtn) {
        bundleBtn.disabled = true;
        bundleBtn.textContent = "Yazdırılıyor...";
    }

    try {
        jobsInBundle.forEach(j => markLocallyPrinted(j.job_id));
        const routeHint = targetPrinter === "auto" ? "Akıllı yönlendirme" : targetPrinter;
        showToast(`${tag || "Paket"} yazıcıya gönderiliyor (${routeHint})...`, "info");

        const res = await fetch(`/api/kiosk/bundles/${encodeURIComponent(bundleId)}/print`, {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "X-Kiosk-Token": getKioskToken()
            },
            body: JSON.stringify({
                printer: targetPrinter,
                price: Number((Number(totalBundlePrice) || 0).toFixed(2)),
                payment_method: paymentMethod
            })
        });

        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || "Paket yazdırma hatası");
        }

        const data = await res.json().catch(() => ({}));
        if (Array.isArray(data.alerts) && data.alerts.length > 0) {
            ingestRuntimeAlerts(data.alerts, true);
        }

        const printedCount = Number(data.printed_count) || jobsInBundle.length || 1;
        sessionPrintedCount += printedCount;
        sessionWipedCount += printedCount;
        updateTelemetryCounters();
        recordPrintedJobsToPos(jobsInBundle);

        const toastMsg = formatRoutingToast(`${tag || "Paket"} (${printedCount} dosya)`, data, "yazdırıldı.");
        showToast(toastMsg, "success");

        fetchJobs();
        fetchAccountingReport();
        fetchSupplies();
        fetchPrinters();
    } catch (err) {
        showToast(`Paket yazdırma hatası: ${err.message}`, "error");
        if (bundleBtn) {
            bundleBtn.disabled = false;
            bundleBtn.textContent = "Paketi Yazdır & Öde";
        }
    }
};

window.cancelBundle = async function(bundleId, tag) {
    try {
        const res = await fetch(`/api/bundles/${encodeURIComponent(bundleId)}`, {
            method: "DELETE",
            headers: { "X-Kiosk-Token": getKioskToken() }
        });
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || "Paket iptal edilemedi");
        }
        const data = await res.json().catch(() => ({}));
        const count = Number(data.cancelled_count) || cachedJobs.filter(j => String(j.bundle_id) === String(bundleId)).length || 1;
        sessionWipedCount += count;
        updateTelemetryCounters();
        showToast(`${tag || "Sepet"} iptal edildi ve listeden kaldırıldı`, "info");
        fetchJobs();
    } catch (err) {
        showToast("Paket iptal hatası: " + err.message, "error");
    }
};

window.toggleBundleVip = async function(bundleId, currentVip) {
    const nextVip = !currentVip;
    try {
        const res = await fetch(`/api/kiosk/bundles/${encodeURIComponent(bundleId)}/vip`, {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "X-Kiosk-Token": getKioskToken()
            },
            body: JSON.stringify({ is_vip: nextVip })
        });
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || "Paket VIP durumu güncellenemedi");
        }
        showToast(nextVip ? "Paket VIP önceliğe alındı" : "Paket VIP önceliği kaldırıldı", "info");
        await fetchJobs();
    } catch (err) {
        showToast("Paket VIP hatası: " + err.message, "error");
    }
};

window.cancelJob = async function(jobId) {
    try {
        const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`, { method: "DELETE" });
        if (res.ok) {
            sessionWipedCount++;
            updateTelemetryCounters();
            showToast("İş iptal edildi ve listeden kaldırıldı", "info");
            fetchJobs();
        }
    } catch (err) {
        showToast("İptal hatası: " + err.message, "error");
    }
};

// =========================================================================
// TAB & PRINT HISTORY LOGIC (RAM-ONLY EPHEMERAL AUDIT TRAIL)
// =========================================================================
function switchSpoolTab(tab) {
    currentSpoolTab = tab;
    if (tab === "history") {
        if (tabBtnHistory) tabBtnHistory.classList.add("active");
        if (tabBtnQueue) tabBtnQueue.classList.remove("active");
        if (viewActiveQueue) viewActiveQueue.style.display = "none";
        if (viewHistory) viewHistory.style.display = "flex";
        if (btnRefreshText) btnRefreshText.textContent = "Geçmişi Yenile";
        fetchHistory(false);
    } else {
        if (tabBtnQueue) tabBtnQueue.classList.add("active");
        if (tabBtnHistory) tabBtnHistory.classList.remove("active");
        if (viewActiveQueue) viewActiveQueue.style.display = "flex";
        if (viewHistory) viewHistory.style.display = "none";
        if (btnRefreshText) btnRefreshText.textContent = "Kuyruğu Yenile";
        fetchJobs();
    }
}

if (tabBtnQueue) {
    tabBtnQueue.addEventListener("click", () => switchSpoolTab("queue"));
}
if (tabBtnHistory) {
    tabBtnHistory.addEventListener("click", () => switchSpoolTab("history"));
}

async function fetchHistory(showToastFeedback = false) {
    try {
        const res = await fetch(`/api/kiosk/history?limit=100&_=${Date.now()}`, {
            cache: "no-store",
            headers: { "Cache-Control": "no-cache" }
        });
        if (!res.ok) return;
        const data = await res.json();
        cachedHistory = Array.isArray(data) ? data : [];

        if (historyCountBadge) {
            historyCountBadge.textContent = cachedHistory.length > 0 ? `· ${cachedHistory.length}` : "";
        }

        renderHistory(cachedHistory);

        if (showToastFeedback) {
            showToast("Baskı geçmişi güncellendi", "info");
        }
    } catch (err) {
        console.error("fetchHistory error:", err);
    }
}

function buildHistoryRow(item) {
    const row = document.createElement("div");
    row.className = "history-row";

    const colTag = document.createElement("div");
    colTag.className = "history-code";
    colTag.textContent = item.tag || "#---";

    const colMode = document.createElement("div");
    colMode.className = "history-type";
    colMode.textContent = item.color_label || "Siyah-Beyaz";

    const colPrinter = document.createElement("div");
    colPrinter.className = "history-printer";
    colPrinter.textContent = item.printer_name || "—";
    colPrinter.title = item.printer_name ? `Yazıcı: ${item.printer_name}` : "Yazıcı bilgisi yok";

    const colSheets = document.createElement("div");
    colSheets.className = "history-sheets";
    const totalSheets = item.total_sheets || 1;
    const pages = item.pages || totalSheets;
    colSheets.textContent = `${totalSheets} yaprak (${pages} sayfa)`;

    const colTime = document.createElement("div");
    colTime.className = "history-time";
    colTime.textContent = [item.date, item.time].filter(Boolean).join(" ");

    const colPrice = document.createElement("div");
    colPrice.className = "history-price";
    colPrice.textContent = `₺${Number(item.price || 0).toFixed(2).replace(".", ",")}`;

    const btnDelete = document.createElement("button");
    btnDelete.type = "button";
    btnDelete.className = "history-delete-btn";
    btnDelete.title = "Geçmişten sil";
    btnDelete.setAttribute("aria-label", "Geçmişten sil");
    btnDelete.textContent = "×";
    btnDelete.addEventListener("click", () => {
        if (item.job_id) {
            deleteHistoryItem(item.job_id);
        }
    });

    row.appendChild(colTag);
    row.appendChild(colMode);
    row.appendChild(colPrinter);
    row.appendChild(colSheets);
    row.appendChild(colTime);
    row.appendChild(colPrice);
    row.appendChild(btnDelete);
    return row;
}

async function deleteHistoryItem(jobId) {
    if (!jobId) return;
    try {
        const res = await fetch(`/api/kiosk/history/${encodeURIComponent(jobId)}`, {
            method: "DELETE",
            cache: "no-store",
        });
        if (!res.ok) throw new Error("Kayıt silinemedi");
        cachedHistory = cachedHistory.filter((item) => item.job_id !== jobId);
        if (historyCountBadge) {
            historyCountBadge.textContent = cachedHistory.length > 0 ? `· ${cachedHistory.length}` : "";
        }
        renderHistory(cachedHistory);
        showToast("Kayıt geçmişten silindi", "info");
    } catch (err) {
        console.error("deleteHistoryItem error:", err);
        showToast(err.message || "Kayıt silinemedi", "error");
    }
}

async function clearAllHistory() {
    if (!cachedHistory || cachedHistory.length === 0) return;
    if (!confirm("Yazdırma geçmişi listesi temizlensin mi?\n\nÖzet ve rapor kayıtları korunacaktır.")) {
        return;
    }
    try {
        const res = await fetch("/api/kiosk/history", {
            method: "DELETE",
            cache: "no-store",
        });
        if (!res.ok) throw new Error("Geçmiş temizlenemedi");
        cachedHistory = [];
        if (historyCountBadge) {
            historyCountBadge.textContent = "";
        }
        renderHistory([]);
        showToast("Yazdırma geçmişi temizlendi", "info");
    } catch (err) {
        console.error("clearAllHistory error:", err);
        showToast(err.message || "Geçmiş temizlenemedi", "error");
    }
}

const btnClearHistory = document.getElementById("btnClearHistory");
if (btnClearHistory) {
    btnClearHistory.addEventListener("click", clearAllHistory);
}
const btnPageHistoryClear = document.getElementById("btnPageHistoryClear");
if (btnPageHistoryClear) {
    btnPageHistoryClear.addEventListener("click", clearAllHistory);
}

function renderHistory(items) {
    const pageHistoryList = document.getElementById("pageHistoryList");
    const pageHistoryEmpty = document.getElementById("pageHistoryEmpty");
    const historyToolbar = document.getElementById("historyToolbar");
    const hasItems = Array.isArray(items) && items.length > 0;

    if (historyToolbar) {
        historyToolbar.style.display = hasItems ? "flex" : "none";
    }
    if (btnPageHistoryClear) {
        btnPageHistoryClear.disabled = !hasItems;
    }

    const populate = (listEl, emptyEl) => {
        if (!listEl || !emptyEl) return;
        if (!hasItems) {
            emptyEl.style.display = "flex";
            listEl.style.display = "none";
            listEl.innerHTML = "";
            return;
        }
        emptyEl.style.display = "none";
        listEl.style.display = "flex";
        listEl.innerHTML = "";
        items.forEach((item) => listEl.appendChild(buildHistoryRow(item)));
    };

    populate(historyList, emptyHistoryState);
    populate(pageHistoryList, pageHistoryEmpty);
}

btnRefreshQueue.addEventListener("click", () => {
    if (currentSpoolTab === "history") {
        fetchHistory(true);
    } else {
        fetchJobs();
        fetchSupplies();
        showToast("Baskı kuyruğu güncellendi", "info");
    }
});

// =========================================================================
// WEBSOCKET REAL-TIME TELEMETRY
// =========================================================================
function handleWsEvent(data) {
    if (!data || typeof data !== "object") return;
    const eventType = data.event;
    if (eventType === "job_added") {
        playNotificationSound();
        const prefix = data.bundle_id ? "Sepete yeni dosya eklendi" : "Yeni iş geldi";
        showToast(`${prefix}: ${data.tag || ""} (${data.filename || "belge"})`, "success");
        fetchJobs();
        fetchAccountingReport();
        fetchHistory();
        fetchSupplies();
        checkAutopilotStatus();
    } else if (eventType === "job_printed") {
        if (!wasRecentlyPrintedLocally(data.job_id) && (data.printer || data.routing_reason)) {
            showToast(formatRoutingToast(data.tag || "İş", data), "success");
        }
        if (Array.isArray(data.alerts) && data.alerts.length > 0) {
            ingestRuntimeAlerts(data.alerts, true);
        }
        fetchJobs();
        fetchAccountingReport();
        fetchHistory();
        fetchSupplies();
        fetchPrinters();
        checkAutopilotStatus();
    } else if (eventType === "job_failed") {
        showToast(`${data.tag || "İş"} yazdırılamadı`, "error");
        fetchJobs();
        fetchAccountingReport();
        fetchHistory();
        fetchSupplies();
        fetchPrinters();
        checkAutopilotStatus();
    } else if (eventType === "printer_alert") {
        const incoming = Array.isArray(data.alerts)
            ? data.alerts
            : (data.alert ? [data.alert] : (data.message ? [data] : []));
        if (incoming.length > 0) {
            ingestRuntimeAlerts(incoming, true);
            const first = normalizeAlertItem(incoming[0]);
            if (first) {
                const toastType = first.severity === "critical" ? "error" : "warning";
                const pPrefix = first.printer ? `[${first.printer}] ` : "";
                showToast(`${pPrefix}${first.message}`, toastType);
            }
        }
        fetchSupplies();
        fetchPrinters();
    } else if (eventType === "bundle_cancelled") {
        showToast(`${data.tag || "Sepet"} iptal edildi`, "info");
        fetchJobs();
        fetchAccountingReport();
        fetchHistory();
        fetchSupplies();
        checkAutopilotStatus();
    } else if (eventType === "job_done" || eventType === "job_cancelled") {
        fetchJobs();
        fetchAccountingReport();
        fetchHistory();
        fetchSupplies();
        checkAutopilotStatus();
    } else if (eventType === "job_reordered" || eventType === "queue_reordered" || eventType === "job_updated" || eventType === "job_settings_updated") {
        fetchJobs();
        fetchAccountingReport();
        fetchSupplies();
    } else if (eventType === "history_cleared") {
        fetchHistory(false);
    } else if (eventType === "daily_closed") {
        fetchClosureBannerStatus();
        fetchAccountingReport(false);
    } else if (eventType && (eventType.startsWith("autopilot_") || eventType.includes("autopilot"))) {
        checkAutopilotStatus();
    }
}

function connectWebSocket() {
    if (wsReconnectTimer) {
        clearTimeout(wsReconnectTimer);
        wsReconnectTimer = null;
    }
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
        return;
    }

    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${protocol}//${window.location.host}/ws/kiosk`;

    ws = new WebSocket(wsUrl);

    ws.onopen = () => {
        if (wsReconnectTimer) {
            clearTimeout(wsReconnectTimer);
            wsReconnectTimer = null;
        }
        connBadge.classList.remove("offline");
        connText.textContent = "Bağlı";
        if (wsDot) wsDot.classList.remove("offline");
        if (wsStatus) wsStatus.textContent = "Canlı Bağlantı";
    };

    ws.onmessage = (event) => {
        try {
            const data = JSON.parse(event.data);
            handleWsEvent(data);
        } catch (e) {
            console.error("WS parse error:", e);
        }
    };

    ws.onclose = () => {
        connBadge.classList.add("offline");
        connText.textContent = "Bağlantı Yok";
        if (wsDot) wsDot.classList.add("offline");
        if (wsStatus) wsStatus.textContent = "Yeniden Bağlanıyor...";
        if (wsReconnectTimer) {
            clearTimeout(wsReconnectTimer);
            wsReconnectTimer = null;
        }
        wsReconnectTimer = setTimeout(connectWebSocket, 2500);
    };

    ws.onerror = (err) => {
        console.error("WebSocket error:", err);
        if (ws && ws.readyState !== WebSocket.CLOSED && ws.readyState !== WebSocket.CLOSING) {
            ws.close();
        }
    };
}
const setupWebSocket = connectWebSocket;

// =========================================================================
// Z-RAPORU & KASA YÖNETİMİ (RAM-ONLY ACCOUNTING INTEGRATION)
// =========================================================================
const btnZReport = document.getElementById("btnZReport");
const zReportModal = document.getElementById("zReportModal");
const btnZReportClose = document.getElementById("btnZReportClose");
const btnZReportCancel = document.getElementById("btnZReportCancel");
const btnPrintZReport = document.getElementById("btnPrintZReport");
const btnExportCsv = document.getElementById("btnExportCsv");

const zRepHeaderTime = document.getElementById("zRepHeaderTime");
const zStatRevenue = document.getElementById("zStatRevenue");
const zStatPaymentBreakdown = document.getElementById("zStatPaymentBreakdown");
const zStatJobs = document.getElementById("zStatJobs");
const zStatSheets = document.getElementById("zStatSheets");
const zStatMonoSheets = document.getElementById("zStatMonoSheets");
const zStatMonoPct = document.getElementById("zStatMonoPct");
const zStatColorSheets = document.getElementById("zStatColorSheets");
const zStatColorPct = document.getElementById("zStatColorPct");
const zRatioFillMono = document.getElementById("zRatioFillMono");
const zRatioFillColor = document.getElementById("zRatioFillColor");
const zChartPeakLabel = document.getElementById("zChartPeakLabel");
const hourlyBarsGrid = document.getElementById("hourlyBarsGrid");
const zReceiptText = document.getElementById("zReceiptText");
const zReportPrintTarget = document.getElementById("zReportPrintTarget");
const zReportPrintPre = document.getElementById("zReportPrintPre");

let cachedAccountingData = null;

async function fetchAccountingReport(openModalAfter = false) {
    try {
        const res = await fetch(`/api/kiosk/accounting/report?_=${Date.now()}`, {
            cache: "no-store",
            headers: { "Cache-Control": "no-cache" }
        });
        if (!res.ok) throw new Error("Muhasebe raporu alınamadı");
        const data = await res.json();
        cachedAccountingData = data;

        // Mini POS Telemetry barını da backend aktif kasa verileriyle senkronize et
        if (data.total_revenue !== undefined) {
            posStats = {
                mono_pages: Number(data.mono_sheets || 0),
                color_pages: Number(data.color_sheets || 0),
                ciro: Number(data.total_revenue || 0),
            };
            savePosStats();
            renderPosStats();
        }

        renderZReportModal(data);

        if (openModalAfter && zReportModal) {
            zReportModal.style.display = "flex";
        }
    } catch (err) {
        console.error("Accounting report fetch error:", err);
    }
}

function renderZReportModal(data) {
    if (!data) return;

    const now = new Date();
    const timeStr = now.toTimeString().split(" ")[0];
    if (zRepHeaderTime) {
        zRepHeaderTime.textContent = `Tarih: ${data.date || now.toISOString().split("T")[0]} • Saat: ${timeStr}`;
    }

    // 1. Ciro
    const rev = Number(data.total_revenue || 0).toFixed(2);
    if (zStatRevenue) zStatRevenue.textContent = `₺${rev}`;

    if (zStatPaymentBreakdown) {
        const pm = data.payment_methods || data.payment_breakdown || {};
        const parts = Object.entries(pm).map(([k, v]) => `${k.toUpperCase()}: ₺${Number(v).toFixed(2)}`);
        zStatPaymentBreakdown.textContent = parts.length > 0 ? parts.join(" | ") : "Nakit: ₺" + rev;
    }

    // 2. Toplam İş
    if (zStatJobs) zStatJobs.textContent = String(data.total_jobs || 0);
    const zStatPrinterBreakdown = document.getElementById("zStatPrinterBreakdown");
    if (zStatPrinterBreakdown) {
        const printerEntries = data.printer_breakdown && typeof data.printer_breakdown === "object"
            ? Object.entries(data.printer_breakdown).filter(([, count]) => Number(count) > 0)
            : [];
        if (printerEntries.length > 0) {
            printerEntries.sort((a, b) => Number(b[1]) - Number(a[1]));
            zStatPrinterBreakdown.textContent = printerEntries
                .map(([name, count]) => `${name}: ${Number(count)}`)
                .join(" · ");
        } else {
            zStatPrinterBreakdown.textContent = "Tamamlanan baskı işleri";
        }
    }

    // 3. Toplam Yaprak & Dağılım
    const totalSheets = Number(data.total_sheets || 0);
    const monoSheets = Number(data.mono_sheets || 0);
    const colorSheets = Number(data.color_sheets || 0);
    const monoPct = Number(data.mono_percent || 0).toFixed(1);
    const colorPct = Number(data.color_percent || 0).toFixed(1);

    if (zStatSheets) zStatSheets.textContent = String(totalSheets);
    if (zStatMonoSheets) zStatMonoSheets.textContent = String(monoSheets);
    if (zStatMonoPct) zStatMonoPct.textContent = monoPct;
    if (zStatColorSheets) zStatColorSheets.textContent = String(colorSheets);
    if (zStatColorPct) zStatColorPct.textContent = colorPct;

    if (zRatioFillMono) zRatioFillMono.style.width = `${monoPct}%`;
    if (zRatioFillColor) zRatioFillColor.style.width = `${colorPct}%`;

    // Saatlik Dağılım Grafiği (00:00 - 23:00)
    if (hourlyBarsGrid && Array.isArray(data.hourly_distribution)) {
        hourlyBarsGrid.innerHTML = "";
        const hours = data.hourly_distribution;
        const maxJobs = Math.max(1, ...hours.map(h => Number(h.jobs || 0)));
        if (zChartPeakLabel) zChartPeakLabel.textContent = `Zirve: ${maxJobs} İş / Saat`;

        hours.forEach(h => {
            const jobsCount = Number(h.jobs || 0);
            const sheetsCount = Number(h.sheets || 0);
            const revCount = Number(h.revenue || 0).toFixed(2);
            const hourStr = String(h.hour).padStart(2, "0") + ":00";

            const col = document.createElement("div");
            col.className = "hourly-bar-col";

            const pctHeight = jobsCount > 0 ? Math.max(8, Math.round((jobsCount / maxJobs) * 100)) : 3;

            col.innerHTML = `
                <div class="hourly-tooltip">${hourStr} &bull; ${jobsCount} İş &bull; ${sheetsCount} Yaprak &bull; ₺${revCount}</div>
                <div class="hourly-bar-fill ${jobsCount === 0 ? 'empty' : ''}" style="height: ${pctHeight}%;"></div>
            `;
            hourlyBarsGrid.appendChild(col);
        });
    }

    // Termal Fiş Önizlemesi
    if (zReceiptText) {
        zReceiptText.textContent = data.receipt_text || "Kasa kaydı henüz oluşmadı.";
    }
}

if (btnZReport) {
    btnZReport.addEventListener("click", () => {
        fetchAccountingReport(true);
    });
}

if (btnZReportClose) {
    btnZReportClose.addEventListener("click", () => {
        if (zReportModal) zReportModal.style.display = "none";
    });
}

if (btnZReportCancel) {
    btnZReportCancel.addEventListener("click", () => {
        if (zReportModal) zReportModal.style.display = "none";
    });
}

if (zReportModal) {
    zReportModal.addEventListener("click", (e) => {
        if (e.target === zReportModal) {
            zReportModal.style.display = "none";
        }
    });
}

if (btnExportCsv) {
    btnExportCsv.addEventListener("click", () => {
        window.location.href = "/api/kiosk/accounting/export?format=csv";
        showToast("Z-Raporu CSV olarak indiriliyor...", "success");
    });
}

if (btnPrintZReport) {
    btnPrintZReport.addEventListener("click", () => {
        const text = cachedAccountingData ? cachedAccountingData.receipt_text : (zReceiptText ? zReceiptText.textContent : "");
        if (zReportPrintPre && zReportPrintTarget) {
            zReportPrintPre.textContent = text;
            const originalTitle = document.title;
            const dateStr = (cachedAccountingData && (cachedAccountingData.date || cachedAccountingData.date_str)) || getTodayIsoLocal();
            const nowTime = new Date().toTimeString().slice(0, 5).replace(":", "-");
            document.title = `Gun-Sonu-Z-Raporu_${dateStr}_${nowTime}`;
            try {
                window.print();
            } finally {
                setTimeout(() => {
                    document.title = originalTitle;
                }, 1000);
            }
        }
    });
}

// =========================================================================
// SARF MALZEME & TELEMETRİ YÖNETİMİ (STEP 7)
// =========================================================================
let snmpConfigPrinters = [];
let snmpConfigSaving = false;

async function fetchSupplies(forceRefresh = false) {
    try {
        const refreshFlag = forceRefresh === true ? "true" : "false";
        const res = await fetch(`/api/kiosk/supplies?refresh=${refreshFlag}&_=${Date.now()}`, {
            headers: { "Cache-Control": "no-cache" }
        });
        if (!res.ok) throw new Error("Sarf malzeme telemetrisi alınamadı");
        const data = await res.json();
        renderSupplies(data);
    } catch (err) {
        console.error("Supplies fetch error:", err);
    }
}

function renderSupplies(data) {
    if (!data) return;

    const paper = data.paper || {};
    const mono = data.toner_mono || {};
    const color = data.toner_color || {};
    const rawStructuredAlerts = Array.isArray(data.alerts) ? data.alerts : [];
    const rawLegacyAlerts = Array.isArray(data.hardware_alerts) ? data.hardware_alerts : [];
    const normalizedSuppliesAlerts = (rawStructuredAlerts.length > 0 ? rawStructuredAlerts : rawLegacyAlerts)
        .map(a => normalizeAlertItem(a))
        .filter(Boolean);

    // Fallback synthesis if backend returns status=warning/critical without explicit alerts array
    if (normalizedSuppliesAlerts.length === 0) {
        if (paper.status === "critical" || paper.status === "warning") {
            normalizedSuppliesAlerts.push({
                code: paper.status === "critical" ? "paper_empty" : "paper_low",
                severity: paper.status,
                message: paper.message || (paper.status === "critical" ? "Kağıt bitti" : "Kağıt azaldı"),
                printer: null
            });
        }
        if (mono.status === "critical" || mono.status === "warning") {
            normalizedSuppliesAlerts.push({
                code: mono.status === "critical" ? "toner_mono_empty" : "toner_mono_low",
                severity: mono.status,
                message: mono.message || (mono.status === "critical" ? "S/B toner bitti" : "S/B toner azaldı"),
                printer: null
            });
        }
        if (color.status === "critical" || color.status === "warning") {
            normalizedSuppliesAlerts.push({
                code: color.status === "critical" ? "toner_color_empty" : "toner_color_low",
                severity: color.status,
                message: color.message || (color.status === "critical" ? "Renkli toner bitti" : "Renkli toner azaldı"),
                printer: null
            });
        }
    }

    latestSuppliesAlerts = normalizedSuppliesAlerts;
    if (Array.isArray(data.printers_health) && data.printers_health.length > 0) {
        const healthPrinters = data.printers_health.map(ph => ({
            name: ph.name || ph.printer || "Yazıcı",
            is_default: Boolean(ph.is_default),
            status: ph.status ?? 0,
            is_ready: ph.is_ready !== undefined ? ph.is_ready : (ph.is_online !== false),
            supports_color: ph.supports_color,
            is_online: ph.is_online !== undefined ? ph.is_online : (ph.is_ready !== false),
            alerts: Array.isArray(ph.alerts) ? ph.alerts : []
        }));
        if (availablePrinters.length === 0) {
            availablePrinters = healthPrinters;
        } else {
            availablePrinters = availablePrinters.map(ap => {
                const match = healthPrinters.find(hp => hp.name === ap.name);
                return match ? { ...ap, ...match } : ap;
            });
        }
        renderPrinterStatusPills(availablePrinters);
    }
    refreshAlertBanner(false);

    const alerts = normalizedSuppliesAlerts;

    // Header Widget Updates
    const hdrPaperPct = document.getElementById("hdrSupplyPaperPct");
    const hdrMonoPct = document.getElementById("hdrSupplyMonoPct");
    const hdrColorPct = document.getElementById("hdrSupplyColorPct");
    const hdrSupplyPaper = document.getElementById("hdrSupplyPaper");
    const hdrSupplyMono = document.getElementById("hdrSupplyMono");
    const hdrSupplyColor = document.getElementById("hdrSupplyColor");
    const hdrSupplyAlarm = document.getElementById("hdrSupplyAlarm");

    if (hdrPaperPct) hdrPaperPct.textContent = `%${paper.percent ?? "--"}`;
    if (hdrMonoPct) hdrMonoPct.textContent = `%${mono.percent ?? "--"}`;
    if (hdrColorPct) hdrColorPct.textContent = `%${color.percent ?? "--"}`;

    const sidebarSupplies = document.getElementById("sidebarSuppliesSummary");
    if (sidebarSupplies) {
        const pPct = paper.percent != null ? `%${Math.round(paper.percent)}` : "--%";
        const mPct = mono.percent != null ? `%${Math.round(mono.percent)}` : "--%";
        sidebarSupplies.textContent = `Kağıt ${pPct} · Toner ${mPct}`;
        sidebarSupplies.classList.remove("is-warning", "is-danger");
        if (paper.status === "critical" || mono.status === "critical" || color.status === "critical") {
            sidebarSupplies.classList.add("is-danger");
        } else if (paper.status === "warning" || mono.status === "warning" || color.status === "warning") {
            sidebarSupplies.classList.add("is-warning");
        }
    }

    const applyChipStatus = (el, status) => {
        if (!el) return;
        el.classList.remove("status-ok", "status-warn", "status-critical");
        if (status === "critical") el.classList.add("status-critical");
        else if (status === "warning") el.classList.add("status-warn");
        else el.classList.add("status-ok");
    };

    applyChipStatus(hdrSupplyPaper, paper.status);
    applyChipStatus(hdrSupplyMono, mono.status);
    applyChipStatus(hdrSupplyColor, color.status);

    // Header Alarm Badge
    let activeAlarmMsg = "";
    let isCriticalAlarm = false;

    if (paper.status === "critical") {
        activeAlarmMsg = `Kritik: ${paper.message || "Kâğıt Bitti"}`;
        isCriticalAlarm = true;
    } else if (mono.status === "critical") {
        activeAlarmMsg = `Kritik: ${mono.message || "Toner Bitti"}`;
        isCriticalAlarm = true;
    } else if (color.status === "critical") {
        activeAlarmMsg = `Kritik: ${color.message || "Renkli Toner Bitti"}`;
        isCriticalAlarm = true;
    } else if (alerts.length > 0) {
        const firstAlert = alerts[0];
        activeAlarmMsg = `Alarm: ${firstAlert.printer ? firstAlert.printer + " - " : ""}${firstAlert.message}`;
        isCriticalAlarm = firstAlert.severity === "critical";
    } else if (paper.status === "warning") {
        activeAlarmMsg = `Uyarı: ${paper.message || "Kâğıt Azalıyor"}`;
    } else if (mono.status === "warning") {
        activeAlarmMsg = `Uyarı: ${mono.message || "Toner Azalıyor"}`;
    } else if (color.status === "warning") {
        activeAlarmMsg = `Uyarı: ${color.message || "Renkli Toner Azalıyor"}`;
    }

    if (hdrSupplyAlarm) {
        if (activeAlarmMsg) {
            hdrSupplyAlarm.textContent = activeAlarmMsg;
            hdrSupplyAlarm.style.display = "inline-flex";
            hdrSupplyAlarm.className = isCriticalAlarm
                ? "supply-alarm-badge critical"
                : "supply-alarm-badge warn";
        } else {
            hdrSupplyAlarm.style.display = "none";
        }
    }

    // Telemetry source badge in modal header
    const telemetryBadge = document.getElementById("suppliesTelemetryBadge");
    if (telemetryBadge) {
        const telemetrySource = data.telemetry_source || "software";
        telemetryBadge.classList.remove("telemetry-snmp", "telemetry-hybrid", "telemetry-software");
        if (telemetrySource === "snmp") {
            telemetryBadge.textContent = "SNMP Canlı";
            telemetryBadge.classList.add("telemetry-snmp");
        } else if (telemetrySource === "hybrid") {
            telemetryBadge.textContent = "Hibrit · SNMP + Sayaç";
            telemetryBadge.classList.add("telemetry-hybrid");
        } else {
            telemetryBadge.textContent = "Yazılımsal Sayaç";
            telemetryBadge.classList.add("telemetry-software");
        }
    }

    const applyCardSourceTag = (el, item) => {
        if (!el) return;
        const isSnmp = Boolean(item && item.source === "snmp");
        el.classList.toggle("is-snmp", isSnmp);
        if (isSnmp) {
            const pName = item.printer_name ? String(item.printer_name).trim() : "";
            el.textContent = pName ? `SNMP Canlı · ${pName}` : "SNMP Canlı";
            el.title = el.textContent;
        } else {
            el.textContent = "Yazılımsal Sayaç";
            el.title = "";
        }
    };

    const applyModalSupplyBadge = (badgeEl, item) => {
        if (!badgeEl) return;
        badgeEl.textContent = (item && item.message) || "Normal";
        badgeEl.className = `status-pill status-${(item && item.status) || "ok"}`;
    };

    const applyRefillButtonState = (btnEl, noteEl, item) => {
        const isSnmp = Boolean(item && item.source === "snmp");
        if (btnEl) {
            btnEl.hidden = isSnmp;
            btnEl.disabled = isSnmp;
        }
        if (noteEl) {
            noteEl.hidden = !isSnmp;
        }
    };

    // Paper card updates
    const modalPaperPctVal = document.getElementById("modalPaperPctVal");
    const modalPaperCapacity = document.getElementById("modalPaperCapacity");
    const modalPaperBar = document.getElementById("modalPaperBar");
    const modalPaperStatusBadge = document.getElementById("modalPaperStatusBadge");
    const modalPaperSource = document.getElementById("modalPaperSource");
    const modalPaperTrays = document.getElementById("modalPaperTrays");

    applyCardSourceTag(modalPaperSource, paper);
    if (modalPaperPctVal) modalPaperPctVal.textContent = `%${paper.percent ?? 0}`;
    if (modalPaperCapacity) modalPaperCapacity.textContent = `${paper.remaining ?? 0} / ${paper.capacity ?? 500} Yaprak`;
    if (modalPaperBar) modalPaperBar.style.width = `${Math.min(100, Math.max(0, paper.percent ?? 0))}%`;
    applyModalSupplyBadge(modalPaperStatusBadge, paper);
    renderPaperTrays(modalPaperTrays, paper.trays);
    applyRefillButtonState(btnRefillPaper, document.getElementById("modalPaperSensorNote"), paper);

    // Mono toner card updates
    const modalMonoPctVal = document.getElementById("modalMonoPctVal");
    const modalMonoCapacity = document.getElementById("modalMonoCapacity");
    const modalMonoBar = document.getElementById("modalMonoBar");
    const modalMonoStatusBadge = document.getElementById("modalMonoStatusBadge");
    const modalMonoSource = document.getElementById("modalMonoSource");

    applyCardSourceTag(modalMonoSource, mono);
    if (modalMonoPctVal) modalMonoPctVal.textContent = `%${mono.percent ?? 0}`;
    if (modalMonoCapacity) {
        if (mono.source === "snmp") {
            const monoFirstCart = Array.isArray(mono.cartridges) && mono.cartridges.length > 0 ? mono.cartridges[0] : null;
            const monoCap = mono.capacity ?? (monoFirstCart ? monoFirstCart.max_capacity : null);
            if (monoCap === 100) {
                const cartName = monoFirstCart && monoFirstCart.name ? String(monoFirstCart.name).trim() : "";
                modalMonoCapacity.textContent = cartName || "Canlı sensör düzeyi";
            } else {
                modalMonoCapacity.textContent = `${mono.remaining ?? 0} / ${monoCap ?? 100}`;
            }
        } else {
            modalMonoCapacity.textContent = `${mono.remaining ?? 0} / ${mono.capacity ?? 2500} Sayfa`;
        }
    }
    if (modalMonoBar) modalMonoBar.style.width = `${Math.min(100, Math.max(0, mono.percent ?? 0))}%`;
    applyModalSupplyBadge(modalMonoStatusBadge, mono);
    applyRefillButtonState(btnRefillMono, document.getElementById("modalMonoSensorNote"), mono);

    // Color toner card updates + CMY breakdown
    const modalColorPctVal = document.getElementById("modalColorPctVal");
    const modalColorCapacity = document.getElementById("modalColorCapacity");
    const modalColorBar = document.getElementById("modalColorBar");
    const modalColorStatusBadge = document.getElementById("modalColorStatusBadge");
    const modalColorSource = document.getElementById("modalColorSource");
    const modalColorCartridges = document.getElementById("modalColorCartridges");

    applyCardSourceTag(modalColorSource, color);
    if (modalColorPctVal) modalColorPctVal.textContent = `%${color.percent ?? 0}`;
    if (modalColorCapacity) {
        if (color.source === "snmp") {
            const colorFirstCart = Array.isArray(color.cartridges) && color.cartridges.length > 0 ? color.cartridges[0] : null;
            const colorCap = color.capacity ?? (colorFirstCart ? colorFirstCart.max_capacity : null);
            if (colorCap === 100) {
                modalColorCapacity.textContent = "Canlı sensör düzeyi";
            } else {
                modalColorCapacity.textContent = `${color.remaining ?? 0} / ${colorCap ?? 100}`;
            }
        } else {
            modalColorCapacity.textContent = `${color.remaining ?? 0} / ${color.capacity ?? 1500} Sayfa`;
        }
    }
    if (modalColorBar) modalColorBar.style.width = `${Math.min(100, Math.max(0, color.percent ?? 0))}%`;
    applyModalSupplyBadge(modalColorStatusBadge, color);
    renderColorCartridges(modalColorCartridges, color.cartridges);
    applyRefillButtonState(btnRefillColor, document.getElementById("modalColorSensorNote"), color);

    // Global refill-all button: hidden/disabled when all 3 supplies come from live SNMP
    const allSnmpSources = [paper, mono, color].every(it => Boolean(it && it.source === "snmp"));
    if (btnRefillAll) {
        btnRefillAll.hidden = allSnmpSources;
        btnRefillAll.disabled = allSnmpSources;
    }

    // Hardware Alerts List
    const hardwareAlertsList = document.getElementById("hardwareAlertsList");
    const hardwareAlertsCount = document.getElementById("hardwareAlertsCount");
    if (hardwareAlertsCount) {
        hardwareAlertsCount.textContent = `${alerts.length} Alarm`;
    }
    if (hardwareAlertsList) {
        if (alerts.length === 0) {
            hardwareAlertsList.innerHTML = `<div class="alert-empty-text">Aktif donanım arızası veya alarmı yok. Yazıcı hazır.</div>`;
        } else {
            hardwareAlertsList.innerHTML = alerts.map(alt => {
                const pLabel = alt.printer ? `[${escapeHtml(alt.printer)}] ` : "";
                const sevClass = alt.severity === "warning" ? "warning" : "critical";
                return `
                    <div class="alert-item-row ${sevClass}">
                        <span class="alert-item-icon">!</span>
                        <span class="alert-item-text">${pLabel}${escapeHtml(alt.message)}</span>
                    </div>
                `;
            }).join("");
        }
    }

    // Timestamp
    const suppliesHeaderTime = document.getElementById("suppliesHeaderTime");
    if (suppliesHeaderTime) {
        suppliesHeaderTime.textContent = `Son Güncelleme: ${new Date().toLocaleTimeString("tr-TR")}`;
    }
}

function renderPaperTrays(containerEl, trays) {
    if (!containerEl) return;
    containerEl.textContent = "";
    if (!Array.isArray(trays) || trays.length === 0) {
        containerEl.hidden = true;
        return;
    }

    containerEl.hidden = false;
    trays.forEach((tray, idx) => {
        const row = document.createElement("div");
        row.className = "supply-tray-row";

        const nameEl = document.createElement("span");
        nameEl.className = "supply-tray-name";
        const baseName = tray && tray.name ? String(tray.name).trim() : `Kaset ${tray && tray.index != null ? tray.index : idx + 1}`;
        const mediaText = tray && tray.media ? ` (${String(tray.media).trim()})` : "";
        nameEl.textContent = `${baseName}${mediaText}`;
        nameEl.title = nameEl.textContent;

        const valEl = document.createElement("span");
        valEl.className = "supply-tray-val";
        const state = tray ? tray.state : "unknown";
        if (state === "exact" && tray.level != null && tray.max_capacity > 0) {
            valEl.textContent = `${tray.level}/${tray.max_capacity}`;
        } else if (state === "exact" && tray.level != null) {
            valEl.textContent = `${tray.level}`;
        } else if (state === "has_paper") {
            valEl.textContent = "Kâğıt var";
        } else if (state === "empty") {
            valEl.textContent = "Boş";
            valEl.classList.add("is-empty");
        } else {
            valEl.textContent = "Bilinmiyor";
        }

        row.appendChild(nameEl);
        row.appendChild(valEl);
        containerEl.appendChild(row);
    });
}

function renderColorCartridges(containerEl, cartridges) {
    if (!containerEl) return;
    containerEl.textContent = "";
    if (!Array.isArray(cartridges) || cartridges.length === 0) {
        containerEl.hidden = true;
        return;
    }

    const channelMeta = {
        cyan: { code: "C", cls: "cmy-cyan", order: 1, fallbackName: "Cyan" },
        magenta: { code: "M", cls: "cmy-magenta", order: 2, fallbackName: "Magenta" },
        yellow: { code: "Y", cls: "cmy-yellow", order: 3, fallbackName: "Yellow" }
    };

    const cmyList = cartridges
        .filter(c => c && channelMeta[String(c.color || "").toLowerCase()])
        .sort((a, b) => channelMeta[String(a.color).toLowerCase()].order - channelMeta[String(b.color).toLowerCase()].order);

    if (cmyList.length === 0) {
        containerEl.hidden = true;
        return;
    }

    containerEl.hidden = false;
    cmyList.forEach(cart => {
        const meta = channelMeta[String(cart.color).toLowerCase()];
        const row = document.createElement("div");
        row.className = "supply-cmy-row";
        row.title = cart.name ? String(cart.name).trim() : meta.fallbackName;

        const labelEl = document.createElement("span");
        labelEl.className = "supply-cmy-label";
        labelEl.textContent = meta.code;

        const trackEl = document.createElement("div");
        trackEl.className = "supply-cmy-track";

        const fillEl = document.createElement("div");
        fillEl.className = `supply-cmy-fill ${meta.cls}`;

        const valEl = document.createElement("span");
        valEl.className = "supply-cmy-val";

        if (cart.percent !== null && cart.percent !== undefined && !Number.isNaN(Number(cart.percent))) {
            const pct = Math.min(100, Math.max(0, Number(cart.percent)));
            fillEl.style.width = `${pct}%`;
            valEl.textContent = `%${Math.round(pct)}`;
        } else if (cart.state === "ok_unknown") {
            fillEl.style.width = "100%";
            valEl.textContent = "Dolu";
        } else if (cart.state === "empty") {
            fillEl.style.width = "0%";
            valEl.textContent = "Boş";
        } else {
            fillEl.style.width = "0%";
            valEl.textContent = "--";
        }

        trackEl.appendChild(fillEl);
        row.appendChild(labelEl);
        row.appendChild(trackEl);
        row.appendChild(valEl);
        containerEl.appendChild(row);
    });
}

function setSnmpConfigStatus(message, kind = "info") {
    const statusEl = document.getElementById("snmpConfigStatus");
    if (!statusEl) return;
    if (!message) {
        statusEl.hidden = true;
        statusEl.textContent = "";
        statusEl.className = "snmp-config-status";
        return;
    }
    statusEl.hidden = false;
    statusEl.textContent = String(message);
    statusEl.className = `snmp-config-status is-${kind}`;
}

function populateSnmpPrinterInputs(printerName) {
    const ipInput = document.getElementById("snmpIpInput");
    const communityInput = document.getElementById("snmpCommunityInput");
    const portMetaEl = document.getElementById("snmpPrinterPortMeta");

    const match = snmpConfigPrinters.find(p => p && p.name === printerName) || null;
    if (!match) {
        if (ipInput) ipInput.value = "";
        if (communityInput) communityInput.value = "public";
        if (portMetaEl) portMetaEl.textContent = "Port: --";
        return;
    }

    const overrideObj = match.override && typeof match.override === "object" ? match.override : null;
    if (ipInput) {
        ipInput.value = (overrideObj && overrideObj.ip) ? overrideObj.ip : (match.ip || "");
    }
    if (communityInput) {
        communityInput.value = (overrideObj && overrideObj.community) ? overrideObj.community : "public";
    }
    if (portMetaEl) {
        const portText = match.port_name ? `Port: ${match.port_name}` : "Port: Bilinmiyor";
        const modeText = (overrideObj && overrideObj.ip)
            ? "Manuel kayıt"
            : (match.ip ? "Otomatik port IP" : "IP tanımlı değil");
        portMetaEl.textContent = `${portText} · ${modeText}`;
    }
}

async function loadSnmpConfig() {
    const printerSelect = document.getElementById("snmpPrinterSelect");
    const btnSave = document.getElementById("btnSaveSnmpConfig");
    const btnClear = document.getElementById("btnClearSnmpConfig");
    if (!printerSelect) return;

    try {
        const res = await fetch(`/api/kiosk/supplies/snmp-config?_=${Date.now()}`, {
            headers: { "Cache-Control": "no-cache" }
        });
        if (!res.ok) throw new Error("SNMP yapılandırması alınamadı");
        const data = await res.json();
        const allPrinters = Array.isArray(data.printers) ? data.printers : [];
        const physicalPrinters = allPrinters.filter(p => p && !p.is_virtual);
        snmpConfigPrinters = physicalPrinters.length > 0 ? physicalPrinters : allPrinters;

        const prevSelection = printerSelect.value;
        printerSelect.textContent = "";

        if (snmpConfigPrinters.length === 0) {
            const emptyOpt = document.createElement("option");
            emptyOpt.value = "";
            emptyOpt.textContent = "Yazıcı bulunamadı";
            printerSelect.appendChild(emptyOpt);
            printerSelect.disabled = true;
            if (btnSave) btnSave.disabled = true;
            if (btnClear) btnClear.disabled = true;
            populateSnmpPrinterInputs("");
            return;
        }

        printerSelect.disabled = false;
        if (btnSave) btnSave.disabled = false;
        if (btnClear) btnClear.disabled = false;

        snmpConfigPrinters.forEach(printer => {
            const opt = document.createElement("option");
            opt.value = printer.name;
            opt.textContent = printer.is_default ? `${printer.name} (Varsayılan)` : printer.name;
            printerSelect.appendChild(opt);
        });

        const hasPrev = prevSelection && snmpConfigPrinters.some(p => p.name === prevSelection);
        const defaultPrinter = snmpConfigPrinters.find(p => p.is_default);
        const targetName = hasPrev
            ? prevSelection
            : (defaultPrinter ? defaultPrinter.name : snmpConfigPrinters[0].name);

        printerSelect.value = targetName;
        populateSnmpPrinterInputs(targetName);
    } catch (err) {
        setSnmpConfigStatus(err.message || "SNMP yazıcı listesi yüklenemedi.", "error");
    }
}

async function submitSnmpConfig(clearIp = false) {
    if (snmpConfigSaving) return;
    const printerSelect = document.getElementById("snmpPrinterSelect");
    const ipInput = document.getElementById("snmpIpInput");
    const communityInput = document.getElementById("snmpCommunityInput");
    const btnSave = document.getElementById("btnSaveSnmpConfig");
    const btnClear = document.getElementById("btnClearSnmpConfig");

    const printerName = printerSelect ? printerSelect.value.trim() : "";
    if (!printerName) {
        setSnmpConfigStatus("Lütfen bir yazıcı seçin.", "error");
        return;
    }

    const rawIp = ipInput ? ipInput.value.trim() : "";
    if (!clearIp && !rawIp) {
        setSnmpConfigStatus("Lütfen geçerli bir IPv4 adresi girin.", "error");
        return;
    }

    const community = (communityInput ? communityInput.value.trim() : "") || "public";
    snmpConfigSaving = true;
    if (btnSave) btnSave.disabled = true;
    if (btnClear) btnClear.disabled = true;
    setSnmpConfigStatus(clearIp ? "IP kaydı kaldırılıyor..." : "Kaydediliyor ve taranıyor...", "info");

    try {
        const res = await fetch("/api/kiosk/supplies/snmp-config", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                printer_name: printerName,
                ip: clearIp ? null : rawIp,
                community,
                enabled: true
            })
        });
        const payload = await res.json().catch(() => ({}));
        if (!res.ok) {
            throw new Error(payload.detail || "SNMP ayarı kaydedilemedi.");
        }

        await loadSnmpConfig();
        await fetchSupplies(true);
        setSnmpConfigStatus(
            clearIp ? "Manuel IP kaydı kaldırıldı." : "SNMP IP ayarı kaydedildi ve canlı veri yenilendi.",
            "success"
        );
    } catch (err) {
        setSnmpConfigStatus(err.message || "SNMP ayarı kaydedilemedi.", "error");
    } finally {
        snmpConfigSaving = false;
        const hasValidPrinter = snmpConfigPrinters.length > 0 && Boolean(printerSelect && printerSelect.value.trim());
        if (btnSave) btnSave.disabled = !hasValidPrinter;
        if (btnClear) btnClear.disabled = !hasValidPrinter;
    }
}

function openSuppliesModal() {
    if (suppliesModal) suppliesModal.style.display = "flex";
    fetchSupplies();
    loadSnmpConfig();
}

async function resetSupplies(item) {
    try {
        const res = await fetch("/api/kiosk/supplies/reset", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ item })
        });
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || "İkmal işlemi başarısız");
        }
        await res.json().catch(() => ({}));
        showToast("Sarf malzeme ikmali kaydedildi", "success");
        await fetchSupplies(false);
    } catch (err) {
        showToast("İkmal hatası: " + err.message, "error");
    }
}

if (btnSuppliesModal) {
    btnSuppliesModal.addEventListener("click", () => {
        openSuppliesModal();
    });
}

if (btnSuppliesClose) {
    btnSuppliesClose.addEventListener("click", () => {
        if (suppliesModal) suppliesModal.style.display = "none";
    });
}

if (btnSuppliesCancel) {
    btnSuppliesCancel.addEventListener("click", () => {
        if (suppliesModal) suppliesModal.style.display = "none";
    });
}

if (suppliesModal) {
    suppliesModal.addEventListener("click", (e) => {
        if (e.target === suppliesModal) {
            suppliesModal.style.display = "none";
        }
    });
}

if (btnRefreshSupplies) {
    btnRefreshSupplies.addEventListener("click", async () => {
        btnRefreshSupplies.disabled = true;
        try {
            await fetchSupplies(true);
            showToast("Kâğıt ve toner seviyeleri güncellendi.", "info");
        } finally {
            btnRefreshSupplies.disabled = false;
        }
    });
}

const snmpConfigSectionEl = document.getElementById("snmpConfigSection");
const snmpConfigSummaryHintEl = document.getElementById("snmpConfigSummaryHint");
const snmpPrinterSelectEl = document.getElementById("snmpPrinterSelect");
const btnSaveSnmpConfigEl = document.getElementById("btnSaveSnmpConfig");
const btnClearSnmpConfigEl = document.getElementById("btnClearSnmpConfig");

if (snmpConfigSectionEl) {
    snmpConfigSectionEl.addEventListener("toggle", () => {
        if (snmpConfigSummaryHintEl) {
            snmpConfigSummaryHintEl.textContent = snmpConfigSectionEl.open ? "Gizle" : "Ayarları aç";
        }
        if (snmpConfigSectionEl.open) {
            setSnmpConfigStatus("", "info");
            loadSnmpConfig();
        }
    });
}

if (snmpPrinterSelectEl) {
    snmpPrinterSelectEl.addEventListener("change", () => {
        setSnmpConfigStatus("", "info");
        populateSnmpPrinterInputs(snmpPrinterSelectEl.value);
    });
}

if (btnSaveSnmpConfigEl) {
    btnSaveSnmpConfigEl.addEventListener("click", () => submitSnmpConfig(false));
}

if (btnClearSnmpConfigEl) {
    btnClearSnmpConfigEl.addEventListener("click", () => submitSnmpConfig(true));
}

if (btnRefillPaper) btnRefillPaper.addEventListener("click", () => resetSupplies("paper"));
if (btnRefillMono) btnRefillMono.addEventListener("click", () => resetSupplies("toner_mono"));
if (btnRefillColor) btnRefillColor.addEventListener("click", () => resetSupplies("toner_color"));
if (btnRefillAll) btnRefillAll.addEventListener("click", () => resetSupplies("all"));

// Header Actions & Settings Dropdown Toggle
const btnHeaderMenu = document.getElementById("btnHeaderMenu");
const headerMenuDropdown = document.getElementById("headerMenuDropdown");
if (btnHeaderMenu && headerMenuDropdown) {
    btnHeaderMenu.addEventListener("click", (e) => {
        e.stopPropagation();
        headerMenuDropdown.classList.toggle("open");
    });
    document.addEventListener("click", (e) => {
        if (!headerMenuDropdown.contains(e.target) && e.target !== btnHeaderMenu) {
            headerMenuDropdown.classList.remove("open");
        }
    });
}

// =========================================================================
// BOOTSTRAP
// =========================================================================
window.addEventListener("DOMContentLoaded", async () => {
    loadPosStats();
    connectWebSocket();
    await Promise.allSettled([
        fetchPrinters(),
        fetchQR().finally(() => startQRCountdown()),
        fetchJobs(),
        fetchAccountingReport(),
        fetchClosureBannerStatus(),
        fetchHistory(),
        fetchSupplies(),
        checkAutopilotStatus(),
    ]);

    // Resilient queue & accounting & supplies sync
    setInterval(fetchJobs, 2000);
    setInterval(fetchHistory, 5000);
    setInterval(fetchAccountingReport, 10000);
    setInterval(fetchClosureBannerStatus, 30000);
    setInterval(() => fetchSupplies(false), 10000);
    setInterval(fetchPrinters, 15000);
    setInterval(checkAutopilotStatus, 5000);

    // Sidebar Navigation
    const pageTitles = {
        queue: "Baskı kuyruğu",
        history: "Geçmiş işler",
        reports: "Özet ve raporlar",
        supplies: "Sarf malzemesi",
        settings: "Ayarlar",
        closure: "Gün sonu kapanışı"
    };
    const pageTitleEl = document.getElementById("pageTitle");
    const closureDateBadgeEl = document.getElementById("closureDateBadge");
    const navItems = document.querySelectorAll(".sidebar-nav .nav-item");
    const pageViews = document.querySelectorAll(".page-view");

    function switchSidebarPage(page, options = {}) {
        navItems.forEach((btn) => {
            btn.classList.toggle("active", btn.dataset.page === page);
        });
        pageViews.forEach((view) => {
            view.hidden = view.id !== `page-${page}`;
        });
        if (pageTitleEl && pageTitles[page]) {
            pageTitleEl.textContent = pageTitles[page];
        }
        if (closureDateBadgeEl && page !== "closure") {
            closureDateBadgeEl.hidden = true;
        }
        if (page === "history") {
            fetchHistory(false);
        }
        if (page === "reports" && !options.skipLoad && typeof window.loadReportsPage === "function") {
            window.loadReportsPage();
        }
        if (page === "closure" && !options.skipLoad) {
            loadClosureStatus(options.targetDate || null);
        }
        const topbarQrToggleBtn = document.getElementById("btnToggleQrPanel");
        if (topbarQrToggleBtn) {
            topbarQrToggleBtn.hidden = page !== "queue";
        }
        if (headerMenuDropdown) {
            headerMenuDropdown.classList.remove("open");
        }
    }
    window.switchSidebarPage = switchSidebarPage;
    if (window.location.hash === "#reports") {
        switchSidebarPage("reports");
    }
    if (window.location.hash === "#closure" && typeof window.openClosurePage === "function") {
        window.openClosurePage();
    }

    navItems.forEach((btn) => {
        btn.addEventListener("click", () => {
            switchSidebarPage(btn.dataset.page || "queue");
        });
    });

    // Collapsible Right QR Panel (persisted in localStorage)
    const QR_PANEL_STORAGE_KEY = "zeroprint_kiosk_qr_collapsed";
    const queueLayout = document.getElementById("queueLayout");
    const queueAsidePanel = document.getElementById("queueAsidePanel");
    const btnToggleQrPanel = document.getElementById("btnToggleQrPanel");
    const btnToggleQrPanelLabel = document.getElementById("btnToggleQrPanelLabel");
    const btnCollapseQrPanel = document.getElementById("btnCollapseQrPanel");

    function applyQrPanelState(collapsed, persist = false) {
        const isCollapsed = Boolean(collapsed);
        if (queueLayout) {
            queueLayout.classList.toggle("qr-collapsed", isCollapsed);
        }
        if (queueAsidePanel) {
            queueAsidePanel.hidden = isCollapsed;
        }
        if (btnToggleQrPanel) {
            btnToggleQrPanel.setAttribute("aria-expanded", String(!isCollapsed));
            btnToggleQrPanel.classList.toggle("is-collapsed", isCollapsed);
            const labelText = isCollapsed ? "Sağdaki QR panelini göster" : "Sağdaki QR panelini gizle";
            btnToggleQrPanel.setAttribute("title", labelText);
            btnToggleQrPanel.setAttribute("aria-label", labelText);
        }
        if (btnToggleQrPanelLabel) {
            btnToggleQrPanelLabel.textContent = isCollapsed ? "QR Göster" : "QR Gizle";
        }
        if (btnCollapseQrPanel) {
            btnCollapseQrPanel.setAttribute("aria-expanded", String(!isCollapsed));
        }
        if (persist) {
            try {
                localStorage.setItem(QR_PANEL_STORAGE_KEY, isCollapsed ? "true" : "false");
            } catch (_) {
                // Ignore storage quota / privacy mode errors
            }
        }
    }

    let initialQrCollapsed = false;
    try {
        initialQrCollapsed = localStorage.getItem(QR_PANEL_STORAGE_KEY) === "true";
    } catch (_) {
        initialQrCollapsed = false;
    }
    applyQrPanelState(initialQrCollapsed, false);

    if (btnToggleQrPanel) {
        btnToggleQrPanel.addEventListener("click", () => {
            const currentlyCollapsed = queueLayout
                ? queueLayout.classList.contains("qr-collapsed")
                : Boolean(queueAsidePanel && queueAsidePanel.hidden);
            applyQrPanelState(!currentlyCollapsed, true);
        });
    }

    if (btnCollapseQrPanel) {
        btnCollapseQrPanel.addEventListener("click", () => {
            applyQrPanelState(true, true);
        });
    }

    // Collapsible Connection Card (closed by default)
    const connectionCard = document.getElementById("connectionCard");
    const btnToggleConnection = document.getElementById("btnToggleConnection");
    const connectionCardBody = document.getElementById("connectionCardBody");
    if (connectionCard && btnToggleConnection && connectionCardBody) {
        btnToggleConnection.addEventListener("click", () => {
            const isOpen = connectionCard.classList.toggle("open");
            btnToggleConnection.setAttribute("aria-expanded", String(isOpen));
            connectionCardBody.hidden = !isOpen;
        });
    }

    // Placeholder & History Page shortcuts
    const btnPlaceholderZReport = document.getElementById("btnPlaceholderZReport");
    if (btnPlaceholderZReport) {
        btnPlaceholderZReport.addEventListener("click", () => openClosurePage());
    }
    const btnPlaceholderSupplies = document.getElementById("btnPlaceholderSupplies");
    if (btnPlaceholderSupplies && btnSuppliesModal) {
        btnPlaceholderSupplies.addEventListener("click", () => btnSuppliesModal.click());
    }
    const btnPageHistoryRefresh = document.getElementById("btnPageHistoryRefresh");
    if (btnPageHistoryRefresh) {
        btnPageHistoryRefresh.addEventListener("click", () => fetchHistory(true));
    }
    const btnPageHistoryZReport = document.getElementById("btnPageHistoryZReport");
    if (btnPageHistoryZReport) {
        btnPageHistoryZReport.addEventListener("click", () => openClosurePage());
    }

    // Close actions dropdown when any item inside it is clicked
    if (headerMenuDropdown) {
        headerMenuDropdown.querySelectorAll(".dropdown-item").forEach((item) => {
            item.addEventListener("click", () => {
                headerMenuDropdown.classList.remove("open");
            });
        });
    }
});


// =========================================================================
// GÜN SONU KAPANIŞI (END-OF-DAY CLOSURE)
// =========================================================================
const closureState = {
    targetDate: null,
    unclosedDate: null,
    data: null,
    isSubmitting: false
};

function getTodayIsoLocal() {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
}

function parseIsoDateLocal(dateStr) {
    if (!dateStr || typeof dateStr !== "string") return new Date();
    const parts = dateStr.trim().split("-");
    if (parts.length !== 3) return new Date();
    const y = Number(parts[0]);
    const m = Number(parts[1]);
    const d = Number(parts[2]);
    if (!y || !m || !d) return new Date();
    return new Date(y, m - 1, d);
}

function formatTrLongDate(dateStr) {
    const dt = parseIsoDateLocal(dateStr);
    return dt.toLocaleDateString("tr-TR", {
        day: "numeric",
        month: "long",
        weekday: "long"
    });
}

function formatTrShortDate(dateStr) {
    const dt = parseIsoDateLocal(dateStr);
    return dt.toLocaleDateString("tr-TR", {
        day: "numeric",
        month: "long"
    });
}

function formatTrCurrency(amount) {
    const num = Number(amount || 0);
    const safe = Number.isFinite(num) ? num : 0;
    return `₺${safe.toLocaleString("tr-TR", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2
    })}`;
}

function formatTrSignedCurrency(amount) {
    const num = Number(amount || 0);
    const safe = Number.isFinite(num) ? num : 0;
    if (Math.abs(safe) < 0.005) return formatTrCurrency(0);
    const sign = safe > 0 ? "+" : "-";
    return `${sign}₺${Math.abs(safe).toLocaleString("tr-TR", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2
    })}`;
}

function parseTrAmount(rawValue) {
    if (rawValue === null || rawValue === undefined) return null;
    let cleaned = String(rawValue).replace(/[₺\s\u00A0]/g, "").trim();
    if (!cleaned) return null;
    if (/[^0-9.,]/.test(cleaned)) return null;

    const hasComma = cleaned.includes(",");
    const hasDot = cleaned.includes(".");

    if (hasComma && hasDot) {
        const lastComma = cleaned.lastIndexOf(",");
        const lastDot = cleaned.lastIndexOf(".");
        if (lastComma > lastDot) {
            cleaned = cleaned.replace(/\./g, "").replace(",", ".");
        } else {
            cleaned = cleaned.replace(/,/g, "");
        }
    } else if (hasComma) {
        const parts = cleaned.split(",");
        if (parts.length > 2) return null;
        cleaned = cleaned.replace(",", ".");
    } else if (hasDot) {
        const parts = cleaned.split(".");
        if (parts.length > 2) {
            cleaned = cleaned.replace(/\./g, "");
        }
    }

    const val = Number(cleaned);
    if (!Number.isFinite(val) || val < 0) return null;
    return Math.round(val * 100) / 100;
}

function formatClosureTime(value) {
    if (!value) return "";
    if (typeof value === "number" && Number.isFinite(value)) {
        const ms = value < 1e12 ? value * 1000 : value;
        return new Date(ms).toLocaleTimeString("tr-TR", {
            hour: "2-digit",
            minute: "2-digit"
        });
    }
    const str = String(value).trim();
    const hhmmMatch = str.match(/(\d{2}:\d{2})(?::\d{2})?$/);
    if (hhmmMatch) return hhmmMatch[1];
    const parsed = new Date(str);
    if (!Number.isNaN(parsed.getTime())) {
        return parsed.toLocaleTimeString("tr-TR", {
            hour: "2-digit",
            minute: "2-digit"
        });
    }
    return str;
}

function normalizeClosurePayload(raw, fallbackDate) {
    const src = (raw && typeof raw === "object")
        ? (raw.closure && typeof raw.closure === "object" ? { ...raw, ...raw.closure } : raw)
        : {};
    const summaryObj = src.summary && typeof src.summary === "object" ? src.summary : {};
    const date = src.date || src.date_str || src.dateStr || fallbackDate || getTodayIsoLocal();
    const completedJobs = Number(
        summaryObj.completed_jobs ?? summaryObj.printed_jobs ??
        src.printed_jobs ?? src.printedJobs ??
        src.completed_jobs ?? src.completedJobs ??
        src.total_jobs ?? src.totalJobs ?? 0
    );
    const bwPages = Number(
        summaryObj.mono_sheets ?? summaryObj.bw_pages ??
        src.mono_sheets ?? src.monoSheets ??
        src.bw_pages ?? src.bwPages ?? src.bw_sheets ?? 0
    );
    const colorPages = Number(
        summaryObj.color_sheets ?? summaryObj.color_pages ??
        src.color_sheets ?? src.colorSheets ??
        src.color_pages ?? src.colorPages ?? 0
    );
    const totalSheets = Number(
        summaryObj.total_sheets ?? src.total_sheets ?? src.totalSheets ?? (bwPages + colorPages)
    );
    const cancelledJobs = Number(
        summaryObj.cancelled_jobs ?? src.cancelled_jobs ?? src.cancelledJobs ?? 0
    );
    const systemRevenue = Number(
        summaryObj.system_revenue ?? summaryObj.total_revenue ??
        src.system_revenue ?? src.systemRevenue ??
        src.total_revenue ?? src.totalRevenue ?? 0
    );
    const cashTotal = Number(summaryObj.cash_total ?? src.cash_total ?? src.cashTotal ?? 0);
    const cardTotal = Number(summaryObj.card_total ?? src.card_total ?? src.cardTotal ?? 0);
    const transferTotal = Number(summaryObj.transfer_total ?? src.transfer_total ?? src.transferTotal ?? 0);
    const closedAt =
        src.closed_at_iso || src.closedAtIso ||
        src.closed_at_str || src.closedAtStr ||
        src.closed_at || src.closedAt || "";
    const closureSeq = src.closure_seq ?? src.closureSeq ?? src.id ?? null;
    const hasClosureObj = Boolean(
        raw && typeof raw === "object" && raw.closure && typeof raw.closure === "object" && Object.keys(raw.closure).length > 0
    );
    const isClosed = Boolean(src.is_closed ?? src.isClosed ?? src.closed ?? hasClosureObj);
    const countedRaw = src.counted_amount ?? src.countedAmount;
    const countedAmount = countedRaw !== undefined && countedRaw !== null ? Number(countedRaw) : null;
    const note = String(src.note ?? "");
    const postClosureJobs = Number(src.after_closure_jobs ?? src.post_closure_jobs ?? src.postClosureJobs ?? 0);
    const unclosedPreviousDate =
        src.unclosed_previous_date ||
        src.unclosedPreviousDate ||
        src.unclosed_date ||
        src.pending_closure_date ||
        null;

    return {
        date,
        completedJobs,
        printedJobs: completedJobs,
        bwPages,
        monoSheets: bwPages,
        colorPages,
        colorSheets: colorPages,
        totalSheets,
        cancelledJobs,
        systemRevenue: Math.round(systemRevenue * 100) / 100,
        totalRevenue: Math.round(systemRevenue * 100) / 100,
        cashTotal: Math.round(cashTotal * 100) / 100,
        cardTotal: Math.round(cardTotal * 100) / 100,
        transferTotal: Math.round(transferTotal * 100) / 100,
        isClosed,
        closedAt,
        closureSeq,
        countedAmount,
        note,
        postClosureJobs,
        unclosedPreviousDate,
        openSummary: raw && typeof raw === "object" && raw.open_summary ? raw.open_summary : null,
        closureCount: Number((raw && typeof raw === "object" ? raw.closure_count : null) ?? src.closure_count ?? 0),
        lastClosure: (raw && typeof raw === "object" && raw.last_closure) ? raw.last_closure : (src.last_closure || null)
    };
}

function renderUnclosedDayBanner(unclosedDate) {
    const banner = document.getElementById("unclosedDayBanner");
    const bannerText = document.getElementById("unclosedDayBannerText");
    if (!banner || !bannerText) return;

    if (unclosedDate) {
        closureState.unclosedDate = unclosedDate;
        bannerText.textContent = `${formatTrShortDate(unclosedDate)} gününün kapanışı yapılmadı.`;
        banner.hidden = false;
    } else {
        closureState.unclosedDate = null;
        banner.hidden = true;
    }
}

let lastKnownTodayIso = getTodayIsoLocal();

async function fetchClosureBannerStatus() {
    try {
        const currentTodayIso = getTodayIsoLocal();
        if (currentTodayIso !== lastKnownTodayIso) {
            lastKnownTodayIso = currentTodayIso;
            posStats = { mono_pages: 0, color_pages: 0, ciro: 0.0 };
            savePosStats();
            renderPosStats();
            fetchAccountingReport(false);
            fetchHistory(false);
            const pageClosureEl = document.getElementById("page-closure");
            if (pageClosureEl && !pageClosureEl.hidden) {
                loadClosureStatus(null);
            }
        }
        const res = await fetch(`/api/kiosk/accounting/closure/status?_=${Date.now()}`, {
            cache: "no-store",
            headers: { "Cache-Control": "no-cache" }
        });
        if (!res.ok) return;
        const data = await res.json();
        const normalized = normalizeClosurePayload(data, null);
        renderUnclosedDayBanner(normalized.unclosedPreviousDate);
    } catch (_) {
        // Arka plan kontrolü sessizce geçilir
    }
}

function buildClosurePrintText(summary, counted, diff, note) {
    const dateLabel = formatTrLongDate(summary.date);
    const closedTime = formatClosureTime(summary.closedAt);
    const lines = [
        "========================================",
        "ZEROPRINT - GUN SONU KAPANIS OZETI",
        "========================================",
        `Tarih            : ${dateLabel} (${summary.date})`,
        closedTime ? `Kapanis saati    : ${closedTime}` : "Durum            : Kapatildi",
        "----------------------------------------",
        `Tamamlanan is    : ${summary.completedJobs}`,
        `S/B sayfa        : ${summary.bwPages}`,
        `Renkli sayfa     : ${summary.colorPages}`,
        `Iptal edilen is  : ${summary.cancelledJobs}`,
        "----------------------------------------",
        `Sistemdeki ciro  : ${formatTrCurrency(summary.systemRevenue)}`,
        `Cekmecedeki tutar: ${formatTrCurrency(counted)}`,
        `Fark             : ${Math.abs(diff) >= 0.005 ? formatTrSignedCurrency(diff) : formatTrCurrency(0)}`
    ];
    if (note && note.trim()) {
        lines.push(`Fark notu        : ${note.trim()}`);
    }
    if (summary.postClosureJobs > 0) {
        lines.push(`Kapanis sonrasi  : ${summary.postClosureJobs} is`);
    }
    lines.push("========================================");
    return lines.join("\n");
}

function updateClosureDiffUI() {
    const inputEl = document.getElementById("closureCountedInput");
    const diffRowEl = document.getElementById("closureDiffRow");
    const diffValEl = document.getElementById("closureDiffValue");
    const noteGroupEl = document.getElementById("closureNoteGroup");
    const errorEl = document.getElementById("closureInlineError");
    const summary = closureState.data;

    if (errorEl) errorEl.hidden = true;
    if (!inputEl || !diffRowEl || !diffValEl || !summary) {
        return { valid: false, counted: null, diff: 0, hasDiff: false };
    }

    const counted = parseTrAmount(inputEl.value);
    if (counted === null) {
        diffValEl.textContent = "—";
        diffRowEl.classList.remove("is-diff-warning");
        if (noteGroupEl && !summary.isClosed) {
            noteGroupEl.hidden = true;
        }
        return { valid: false, counted: null, diff: 0, hasDiff: false };
    }

    const diff = Math.round((counted - summary.systemRevenue) * 100) / 100;
    const hasDiff = Math.abs(diff) >= 0.005;

    diffValEl.textContent = hasDiff ? formatTrSignedCurrency(diff) : formatTrCurrency(0);
    diffRowEl.classList.toggle("is-diff-warning", hasDiff);

    if (noteGroupEl) {
        const shouldShowNote = hasDiff || (summary.isClosed && summary.note.trim() !== "");
        noteGroupEl.hidden = !shouldShowNote;
    }

    return { valid: true, counted, diff, hasDiff };
}

function renderClosurePage(rawData, requestedDate) {
    const summary = normalizeClosurePayload(rawData, requestedDate);
    closureState.data = summary;
    closureState.targetDate = summary.date;

    const dateBadge = document.getElementById("closureDateBadge");
    if (dateBadge) {
        dateBadge.textContent = formatTrLongDate(summary.date);
        dateBadge.hidden = false;
    }

    const elCompleted = document.getElementById("closureCompletedJobs");
    const elBw = document.getElementById("closureBwPages");
    const elColor = document.getElementById("closureColorPages");
    const elCancelled = document.getElementById("closureCancelledJobs");
    const elTotalRev = document.getElementById("closureTotalRevenue");
    const elSystemRev = document.getElementById("closureSystemRevenue");
    const elPostInfo = document.getElementById("closurePostClosureInfo");
    const elPostCount = document.getElementById("closurePostClosureCount");

    if (elCompleted) elCompleted.textContent = summary.completedJobs.toLocaleString("tr-TR");
    if (elBw) elBw.textContent = summary.bwPages.toLocaleString("tr-TR");
    if (elColor) elColor.textContent = summary.colorPages.toLocaleString("tr-TR");
    if (elCancelled) elCancelled.textContent = summary.cancelledJobs.toLocaleString("tr-TR");
    if (elTotalRev) elTotalRev.textContent = formatTrCurrency(summary.systemRevenue);
    if (elSystemRev) elSystemRev.textContent = formatTrCurrency(summary.systemRevenue);

    if (elPostInfo) {
        if (!summary.isClosed && summary.closureCount > 0) {
            const prevTime = summary.lastClosure
                ? formatClosureTime(summary.lastClosure.closed_at_str || summary.lastClosure.closed_at)
                : "";
            const timeNote = prevTime ? ` (son: ${prevTime})` : "";
            elPostInfo.innerHTML = "";
            elPostInfo.appendChild(
                document.createTextNode(
                    `Bugün ${summary.closureCount} kapanış alındı${timeNote}. Bu sayım sonraki açık işlemleri kapsar.`
                )
            );
            elPostInfo.hidden = false;
        } else if (summary.isClosed && summary.postClosureJobs > 0) {
            elPostInfo.innerHTML = "";
            elPostInfo.appendChild(document.createTextNode("Kapanış sonrası iş: "));
            const strongEl = document.createElement("strong");
            strongEl.id = "closurePostClosureCount";
            strongEl.textContent = String(summary.postClosureJobs);
            elPostInfo.appendChild(strongEl);
            elPostInfo.hidden = false;
        } else {
            elPostInfo.hidden = true;
        }
    }

    const inputEl = document.getElementById("closureCountedInput");
    const noteEl = document.getElementById("closureDiffNote");
    const noteGroupEl = document.getElementById("closureNoteGroup");
    const closedBadgeEl = document.getElementById("closureClosedStatus");
    const btnCloseDay = document.getElementById("btnCloseDay");
    const btnPrintClosure = document.getElementById("btnPrintClosure");
    const btnNewClosure = document.getElementById("btnNewClosure");
    const errorEl = document.getElementById("closureInlineError");

    if (errorEl) errorEl.hidden = true;

    if (summary.isClosed) {
        const countedVal = summary.countedAmount !== null ? summary.countedAmount : summary.systemRevenue;
        if (inputEl) {
            inputEl.value = countedVal.toLocaleString("tr-TR", {
                minimumFractionDigits: 2,
                maximumFractionDigits: 2
            });
            inputEl.disabled = true;
        }
        if (noteEl) {
            noteEl.value = summary.note;
            noteEl.disabled = true;
        }
        if (closedBadgeEl) {
            const timeStr = formatClosureTime(summary.closedAt);
            closedBadgeEl.textContent = timeStr ? `Son kapanış (${timeStr})` : "Kapanış alındı";
            closedBadgeEl.hidden = false;
        }
        if (btnCloseDay) btnCloseDay.hidden = true;
        if (btnPrintClosure) btnPrintClosure.hidden = false;
        if (btnNewClosure) btnNewClosure.hidden = false;

        const diffState = updateClosureDiffUI();
        if (noteGroupEl) {
            noteGroupEl.hidden = !(diffState.hasDiff || summary.note.trim() !== "");
        }

        const printPre = document.getElementById("zReportPrintPre");
        if (printPre) {
            printPre.textContent = buildClosurePrintText(summary, countedVal, diffState.diff, summary.note);
        }
    } else {
        if (inputEl) {
            inputEl.value = "";
            inputEl.disabled = false;
        }
        if (noteEl) {
            noteEl.value = "";
            noteEl.disabled = false;
        }
        if (closedBadgeEl) closedBadgeEl.hidden = true;
        if (btnCloseDay) btnCloseDay.hidden = false;
        if (btnPrintClosure) btnPrintClosure.hidden = true;
        if (btnNewClosure) btnNewClosure.hidden = true;
        updateClosureDiffUI();
    }
}

async function loadClosureStatus(targetDate = null) {
    const queryDate = targetDate ? `?date=${encodeURIComponent(targetDate)}&_=${Date.now()}` : `?_=${Date.now()}`;
    try {
        const res = await fetch(`/api/kiosk/accounting/closure/status${queryDate}`, {
            cache: "no-store",
            headers: { "Cache-Control": "no-cache" }
        });
        if (res.ok) {
            const data = await res.json();
            renderClosurePage(data, targetDate);
            if (!targetDate) {
                const normalized = normalizeClosurePayload(data, null);
                renderUnclosedDayBanner(normalized.unclosedPreviousDate);
            }
            return;
        }
    } catch (_) {
        // Fallback below
    }

    // Fallback: mevcut günlük muhasebe raporuyla ekranı doldur
    try {
        const repUrl = targetDate
            ? `/api/kiosk/accounting/report?date=${encodeURIComponent(targetDate)}&_=${Date.now()}`
            : `/api/kiosk/accounting/report?_=${Date.now()}`;
        const repRes = await fetch(repUrl, { cache: "no-store" });
        if (repRes.ok) {
            const repData = await repRes.json();
            renderClosurePage(repData, targetDate);
            return;
        }
    } catch (_) {
        // Ignore
    }

    renderClosurePage(cachedAccountingData || {}, targetDate);
}

function openClosurePage(targetDate = null) {
    if (typeof window.switchSidebarPage === "function") {
        window.switchSidebarPage("closure", { skipLoad: true });
    }
    const effectiveDate = targetDate || getTodayIsoLocal();
    const dateBadge = document.getElementById("closureDateBadge");
    if (dateBadge) {
        dateBadge.textContent = formatTrLongDate(effectiveDate);
        dateBadge.hidden = false;
    }
    loadClosureStatus(targetDate);
}
window.openClosurePage = openClosurePage;

function initClosureHandlers() {
    const btnEndOfDayClosure = document.getElementById("btnEndOfDayClosure");
    if (btnEndOfDayClosure) {
        btnEndOfDayClosure.addEventListener("click", () => openClosurePage());
    }

    const btnUnclosedDayAction = document.getElementById("btnUnclosedDayAction");
    if (btnUnclosedDayAction) {
        btnUnclosedDayAction.addEventListener("click", () => {
            openClosurePage(closureState.unclosedDate);
        });
    }

    const inputEl = document.getElementById("closureCountedInput");
    if (inputEl) {
        inputEl.addEventListener("input", () => {
            updateClosureDiffUI();
        });
    }

    const noteEl = document.getElementById("closureDiffNote");
    if (noteEl) {
        noteEl.addEventListener("input", () => {
            const errorEl = document.getElementById("closureInlineError");
            if (errorEl) errorEl.hidden = true;
        });
    }

    const confirmModal = document.getElementById("closureConfirmModal");
    const btnCloseConfirm = document.getElementById("btnClosureConfirmClose");
    const btnCancelConfirm = document.getElementById("btnClosureConfirmCancel");
    const btnSubmitConfirm = document.getElementById("btnClosureConfirmSubmit");

    function closeConfirmModal() {
        if (confirmModal) confirmModal.style.display = "none";
    }

    if (btnCloseConfirm) btnCloseConfirm.addEventListener("click", closeConfirmModal);
    if (btnCancelConfirm) btnCancelConfirm.addEventListener("click", closeConfirmModal);
    if (confirmModal) {
        confirmModal.addEventListener("click", (e) => {
            if (e.target === confirmModal) closeConfirmModal();
        });
    }

    const btnCloseDay = document.getElementById("btnCloseDay");
    if (btnCloseDay) {
        btnCloseDay.addEventListener("click", () => {
            const summary = closureState.data;
            if (!summary || summary.isClosed) return;

            const errorEl = document.getElementById("closureInlineError");
            const diffState = updateClosureDiffUI();
            if (!diffState.valid) {
                if (errorEl) {
                    errorEl.textContent = "Lütfen çekmecedeki tutarı geçerli bir sayı olarak girin.";
                    errorEl.hidden = false;
                }
                if (inputEl) inputEl.focus();
                return;
            }

            const note = (noteEl ? noteEl.value : "").trim();
            if (diffState.hasDiff && !note) {
                if (errorEl) {
                    errorEl.textContent = "Fark varken fark notu yazmanız zorunludur.";
                    errorEl.hidden = false;
                }
                if (noteEl) noteEl.focus();
                return;
            }

            const elConfirmDate = document.getElementById("closureConfirmDate");
            const elConfirmSys = document.getElementById("closureConfirmSystem");
            const elConfirmCounted = document.getElementById("closureConfirmCounted");
            const elConfirmDiffRow = document.getElementById("closureConfirmDiffRow");
            const elConfirmDiff = document.getElementById("closureConfirmDiff");
            const elConfirmNoteWrap = document.getElementById("closureConfirmNoteWrap");
            const elConfirmNoteText = document.getElementById("closureConfirmNoteText");

            if (elConfirmDate) elConfirmDate.textContent = formatTrLongDate(summary.date);
            if (elConfirmSys) elConfirmSys.textContent = formatTrCurrency(summary.systemRevenue);
            if (elConfirmCounted) elConfirmCounted.textContent = formatTrCurrency(diffState.counted);
            if (elConfirmDiff) {
                elConfirmDiff.textContent = diffState.hasDiff
                    ? formatTrSignedCurrency(diffState.diff)
                    : formatTrCurrency(0);
            }
            if (elConfirmDiffRow) {
                elConfirmDiffRow.classList.toggle("is-diff-warning", diffState.hasDiff);
            }
            if (elConfirmNoteWrap && elConfirmNoteText) {
                if (note) {
                    elConfirmNoteText.textContent = note;
                    elConfirmNoteWrap.hidden = false;
                } else {
                    elConfirmNoteWrap.hidden = true;
                }
            }

            if (confirmModal) confirmModal.style.display = "flex";
        });
    }

    async function fetchAccountingSummary() {
        return await fetchAccountingReport(false);
    }

    function applyClosureState(data, summaryFallback = null) {
        const base = (summaryFallback && typeof summaryFallback === "object")
            ? summaryFallback
            : (closureState.data || {});
        const rawClosure = (data && data.closure && typeof data.closure === "object") ? data.closure : {};
        const prevCount = Number(base.closureCount ?? base.closure_count ?? 0);
        const merged = {
            ...base,
            ...(data && typeof data === "object" ? data : {}),
            ...rawClosure,
            date: (data && data.date) || rawClosure.date_str || rawClosure.date || base.date,
            is_closed: true,
            open_summary: {
                completed_jobs: 0,
                cancelled_jobs: 0,
                error_jobs: 0,
                mono_sheets: 0,
                color_sheets: 0,
                total_sheets: 0,
                system_revenue: 0
            },
            closure_count: prevCount + 1,
            last_closure: Object.keys(rawClosure).length > 0 ? rawClosure : (base.lastClosure || null),
            counted_amount: rawClosure.counted_amount ?? data?.counted_amount ?? base.counted_amount ?? base.countedAmount,
            note: rawClosure.note ?? data?.note ?? base.note ?? "",
            closed_at: rawClosure.closed_at_str || rawClosure.closed_at || data?.closed_at || new Date().toISOString()
        };
        renderClosurePage(merged, merged.date);
        if (data && data.receipt_text) {
            const printPre = document.getElementById("zReportPrintPre");
            if (printPre) printPre.textContent = data.receipt_text;
        }
        return merged;
    }

    async function confirmEndOfDayClosure() {
        if (closureState.isSubmitting) return;
        const summary = closureState.data;
        if (!summary) return;

        const diffState = updateClosureDiffUI();
        if (!diffState.valid) return;
        const note = (noteEl ? noteEl.value : "").trim();

        closureState.isSubmitting = true;
        btnSubmitConfirm.disabled = true;
        btnSubmitConfirm.textContent = "Kapatılıyor...";

        try {
            const res = await fetch("/api/kiosk/accounting/closure", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    date: summary.date,
                    counted_amount: diffState.counted,
                    note
                })
            });

            const data = await res.json().catch(() => ({}));
            if (!res.ok) {
                throw new Error(data.detail || data.message || "Gün sonu kapanışı kaydedilemedi.");
            }

            closeConfirmModal();
            applyClosureState(data, {
                ...summary,
                counted_amount: diffState.counted,
                note
            });

            if (data && data.daily_report && typeof data.daily_report === "object" && !Array.isArray(data.daily_report)) {
                cachedAccountingData = data.daily_report;
                if (data.daily_report.total_revenue !== undefined) {
                    posStats = {
                        mono_pages: Number(data.daily_report.mono_sheets || 0),
                        color_pages: Number(data.daily_report.color_sheets || 0),
                        ciro: Number(data.daily_report.total_revenue || 0),
                    };
                    savePosStats();
                    renderPosStats();
                }
                renderZReportModal(data.daily_report);
            } else {
                await fetchAccountingSummary();
            }

            await fetchClosureBannerStatus();
            showToast("Gün sonu kapanışı tamamlandı.", "success");
        } catch (err) {
            showToast(err.message || "Kapanış işlemi başarısız oldu.", "error");
        } finally {
            closureState.isSubmitting = false;
            btnSubmitConfirm.disabled = false;
            btnSubmitConfirm.textContent = "Onayla ve kapat";
        }
    }

    if (btnSubmitConfirm) {
        btnSubmitConfirm.addEventListener("click", confirmEndOfDayClosure);
    }

    const btnNewClosure = document.getElementById("btnNewClosure");
    if (btnNewClosure) {
        btnNewClosure.addEventListener("click", () => {
            const current = closureState.data;
            if (!current) return;
            const emptyOpenSummary = {
                completed_jobs: 0,
                cancelled_jobs: 0,
                error_jobs: 0,
                mono_sheets: 0,
                color_sheets: 0,
                total_sheets: 0,
                system_revenue: 0
            };
            renderClosurePage(
                {
                    date: current.date,
                    is_closed: false,
                    summary: current.openSummary || emptyOpenSummary,
                    open_summary: current.openSummary || emptyOpenSummary,
                    closure: null,
                    closure_count: current.closureCount || 1,
                    last_closure: current.lastClosure || { closed_at_str: current.closedAt }
                },
                current.date
            );
            const inp = document.getElementById("closureCountedInput");
            if (inp) inp.focus();
        });
    }

    const btnPrintClosure = document.getElementById("btnPrintClosure");
    if (btnPrintClosure) {
        btnPrintClosure.addEventListener("click", () => {
            const summary = closureState.data;
            if (!summary) return;
            const countedVal = summary.countedAmount !== null ? summary.countedAmount : summary.systemRevenue;
            const diff = Math.round((countedVal - summary.systemRevenue) * 100) / 100;
            const printPre = document.getElementById("zReportPrintPre");
            if (printPre) {
                printPre.textContent = buildClosurePrintText(summary, countedVal, diff, summary.note);
            }
            const originalTitle = document.title;
            const dateStr = summary.date || getTodayIsoLocal();
            let timeStr = "";
            if (summary.closedAt) {
                const rawTime = String(summary.closedAt);
                const match = rawTime.match(/(\d{1,2})[:.](\d{2})/);
                if (match) {
                    timeStr = `_${match[1].padStart(2, "0")}-${match[2]}`;
                }
            }
            if (!timeStr) {
                timeStr = `_${new Date().toTimeString().slice(0, 5).replace(":", "-")}`;
            }
            document.title = `Gun-Sonu-Kapanis-Ozeti_${dateStr}${timeStr}`;
            try {
                window.print();
            } finally {
                setTimeout(() => {
                    document.title = originalTitle;
                }, 1000);
            }
        });
    }
}

window.addEventListener("DOMContentLoaded", initClosureHandlers);


// =========================================================================
// ÖZET VE RAPORLAR (REPORTS PAGE)
// =========================================================================
const reportsState = {
    period: "week",
    startDate: "",
    endDate: "",
    data: null,
    closures: [],
    isLoading: false
};

function formatTrDayWeekday(dateStr) {
    const dt = parseIsoDateLocal(dateStr);
    const dayMonth = dt.toLocaleDateString("tr-TR", {
        day: "numeric",
        month: "short"
    });
    const weekday = dt.toLocaleDateString("tr-TR", {
        weekday: "long"
    });
    const capWeekday = weekday.charAt(0).toLocaleUpperCase("tr-TR") + weekday.slice(1);
    return `${dayMonth}, ${capWeekday}`;
}

function formatTrShortWeekday(dateStr) {
    const dt = parseIsoDateLocal(dateStr);
    const shortName = dt.toLocaleDateString("tr-TR", { weekday: "short" }).replace(".", "");
    return shortName.charAt(0).toLocaleUpperCase("tr-TR") + shortName.slice(1);
}

function formatReportsDelta(deltaVal, period) {
    if (deltaVal === null || deltaVal === undefined || Number.isNaN(Number(deltaVal))) {
        return { visible: false, text: "", cls: "" };
    }
    const pct = Math.round(Number(deltaVal));
    if (!Number.isFinite(pct)) {
        return { visible: false, text: "", cls: "" };
    }
    const prefixMap = {
        today: "Düne göre",
        week: "Geçen haftaya göre",
        month: "Geçen aya göre",
        custom: "Önceki döneme göre"
    };
    const prefix = prefixMap[period] || "Önceki döneme göre";
    if (pct > 0) {
        return { visible: true, text: `${prefix} %${pct} artış`, cls: "is-positive" };
    }
    if (pct < 0) {
        return { visible: true, text: `${prefix} %${Math.abs(pct)} azalış`, cls: "is-negative" };
    }
    return { visible: true, text: `${prefix} değişim yok`, cls: "" };
}

function applyReportsDeltaEl(el, deltaVal, period) {
    if (!el) return;
    const info = formatReportsDelta(deltaVal, period);
    el.classList.remove("is-positive", "is-negative");
    if (!info.visible) {
        el.hidden = true;
        el.textContent = "";
        return;
    }
    el.hidden = false;
    el.textContent = info.text;
    if (info.cls) {
        el.classList.add(info.cls);
    }
}

function extractReportsDelta(raw, keyCandidates) {
    const sources = [
        raw?.comparison,
        raw?.deltas,
        raw?.delta,
        raw?.vs_previous,
        raw
    ];
    for (const src of sources) {
        if (!src || typeof src !== "object") continue;
        for (const k of keyCandidates) {
            if (src[k] !== undefined && src[k] !== null) {
                return Number(src[k]);
            }
        }
    }
    return null;
}

function renderReportsDailyChart(dailyItems, period) {
    const container = document.getElementById("repDailyChart");
    const metaEl = document.getElementById("repDailyChartMeta");
    if (!container) return;

    const items = Array.isArray(dailyItems) ? dailyItems : [];
    if (items.length === 0) {
        container.innerHTML = "";
        if (metaEl) metaEl.textContent = "";
        return;
    }

    const normalized = items.map((item) => ({
        date: item.date || item.date_str || "",
        label: item.label || "",
        revenue: Number(item.revenue ?? item.total_revenue ?? item.amount ?? 0) || 0,
        jobs: Number(item.jobs ?? item.job_count ?? item.total_jobs ?? 0) || 0
    }));

    const maxRev = Math.max(...normalized.map((d) => d.revenue), 0);
    if (metaEl) {
        metaEl.textContent = maxRev > 0 ? `En yüksek: ${formatTrCurrency(maxRev)}` : "";
    }

    const useWeekday = period === "week" || normalized.length <= 10;
    const step = normalized.length > 16 ? Math.ceil(normalized.length / 8) : 1;

    container.innerHTML = normalized.map((d, idx) => {
        const pct = maxRev > 0 ? Math.max((d.revenue / maxRev) * 100, d.revenue > 0 ? 4 : 0) : 0;
        const isZero = d.revenue <= 0;
        const isPeak = !isZero && d.revenue === maxRev;
        const fillClass = [
            "reports-bar-fill",
            isZero ? "is-zero" : "",
            isPeak ? "is-peak" : ""
        ].filter(Boolean).join(" ");

        let axisLabel = d.label;
        if (!axisLabel && d.date) {
            if (useWeekday) {
                axisLabel = formatTrShortWeekday(d.date);
            } else if (idx % step === 0 || idx === normalized.length - 1) {
                axisLabel = String(parseIsoDateLocal(d.date).getDate());
            } else {
                axisLabel = "";
            }
        }

        const dateTitle = d.date ? formatTrDayWeekday(d.date) : (d.label || "");
        const titleText = `${dateTitle}: ${formatTrCurrency(d.revenue)} (${d.jobs.toLocaleString("tr-TR")} iş)`;

        return `
            <div class="reports-bar-col" title="${escapeHtml(titleText)}">
                <div class="reports-bar-track">
                    <div class="${fillClass}" style="height: ${pct.toFixed(1)}%;"></div>
                </div>
                <span class="reports-bar-label">${escapeHtml(axisLabel)}</span>
            </div>
        `;
    }).join("");
}

function renderReportsHourlyChart(hourlyItems) {
    const container = document.getElementById("repHourlyChart");
    const metaEl = document.getElementById("repHourlyChartMeta");
    if (!container) return;

    const rawList = Array.isArray(hourlyItems) ? hourlyItems : [];
    const byHour = new Array(24).fill(null).map((_, h) => ({
        hour: h,
        jobs: 0,
        revenue: 0
    }));

    rawList.forEach((item) => {
        const h = Number(item.hour);
        if (Number.isInteger(h) && h >= 0 && h < 24) {
            byHour[h].jobs = Number(item.jobs ?? item.job_count ?? item.count ?? 0) || 0;
            byHour[h].revenue = Number(item.revenue ?? item.total_revenue ?? 0) || 0;
        }
    });

    const maxJobs = Math.max(...byHour.map((h) => h.jobs), 0);
    const peakHour = byHour.find((h) => maxJobs > 0 && h.jobs === maxJobs);
    if (metaEl) {
        metaEl.textContent = peakHour
            ? `En yoğun: ${String(peakHour.hour).padStart(2, "0")}:00 (${peakHour.jobs.toLocaleString("tr-TR")} iş)`
            : "";
    }

    const barsHtml = byHour.map((slot) => {
        const pct = maxJobs > 0 ? Math.max((slot.jobs / maxJobs) * 100, slot.jobs > 0 ? 4 : 0) : 0;
        const isZero = slot.jobs <= 0;
        const isPeak = !isZero && slot.jobs === maxJobs;
        const fillClass = [
            "reports-hourly-fill",
            isZero ? "is-zero" : "",
            isPeak ? "is-peak" : ""
        ].filter(Boolean).join(" ");
        const hLabel = `${String(slot.hour).padStart(2, "0")}:00`;
        const titleText = `${hLabel} – ${String(slot.hour).padStart(2, "0")}:59: ${slot.jobs.toLocaleString("tr-TR")} iş (${formatTrCurrency(slot.revenue)})`;

        return `
            <div class="reports-hourly-col" title="${escapeHtml(titleText)}">
                <div class="${fillClass}" style="height: ${pct.toFixed(1)}%;"></div>
            </div>
        `;
    }).join("");

    const axisHtml = `
        <div class="reports-hourly-axis" aria-hidden="true">
            <span class="reports-hourly-tick" style="grid-column: 9 / span 3;">08:00</span>
            <span class="reports-hourly-tick" style="grid-column: 15 / span 3;">14:00</span>
            <span class="reports-hourly-tick" style="grid-column: 21 / span 3;">20:00</span>
        </div>
    `;

    container.innerHTML = `
        <div class="reports-hourly-bars">${barsHtml}</div>
        ${axisHtml}
    `;
}

function openClosureDetailModal(closure) {
    const modal = document.getElementById("closureDetailModal");
    if (!modal || !closure) return;

    const dateStr = closure.date_str || closure.date || "";
    const systemRev = Number(closure.system_revenue ?? 0) || 0;
    const countedAmt = Number(closure.counted_amount ?? 0) || 0;
    const diff = Number(closure.difference ?? (countedAmt - systemRev)) || 0;
    const hasDiff = Math.abs(diff) >= 0.005;
    const mono = Number(closure.mono_sheets ?? 0) || 0;
    const color = Number(closure.color_sheets ?? 0) || 0;
    const completed = Number(closure.completed_jobs ?? 0) || 0;
    const cancelled = Number(closure.cancelled_jobs ?? 0) || 0;
    const closedTime = closure.closed_at_str || formatClosureTime(closure.closed_at) || "--";
    const note = (closure.note || "").trim();

    const setEl = (id, text) => {
        const el = document.getElementById(id);
        if (el) el.textContent = text;
    };

    setEl("closureDetailDate", dateStr ? formatTrLongDate(dateStr) : "--");
    setEl("closureDetailTime", closedTime);
    setEl("closureDetailCompleted", completed.toLocaleString("tr-TR"));
    setEl("closureDetailCancelled", cancelled.toLocaleString("tr-TR"));
    setEl("closureDetailPages", `${mono.toLocaleString("tr-TR")} / ${color.toLocaleString("tr-TR")}`);
    setEl("closureDetailSystem", formatTrCurrency(systemRev));
    setEl("closureDetailCounted", formatTrCurrency(countedAmt));
    setEl("closureDetailDiff", hasDiff ? formatTrSignedCurrency(diff) : formatTrCurrency(0));

    const diffRow = document.getElementById("closureDetailDiffRow");
    if (diffRow) {
        diffRow.classList.toggle("is-diff-warning", hasDiff);
    }

    const noteWrap = document.getElementById("closureDetailNoteWrap");
    const noteEl = document.getElementById("closureDetailNote");
    if (noteWrap && noteEl) {
        if (note) {
            noteEl.textContent = note;
            noteWrap.hidden = false;
        } else {
            noteEl.textContent = "";
            noteWrap.hidden = true;
        }
    }

    modal.style.display = "flex";
}

function renderReportsClosures(closuresList) {
    const emptyEl = document.getElementById("repClosuresEmpty");
    const wrapEl = document.getElementById("repClosuresTableWrap");
    const tbody = document.getElementById("repClosuresBody");
    if (!tbody) return;

    const list = Array.isArray(closuresList) ? closuresList : [];
    reportsState.closures = list;

    if (list.length === 0) {
        if (emptyEl) emptyEl.hidden = false;
        if (wrapEl) wrapEl.hidden = true;
        tbody.innerHTML = "";
        return;
    }

    if (emptyEl) emptyEl.hidden = true;
    if (wrapEl) wrapEl.hidden = false;

    tbody.innerHTML = list.map((item, idx) => {
        const dateStr = item.date_str || item.date || "";
        const systemRev = Number(item.system_revenue ?? 0) || 0;
        const completed = Number(item.completed_jobs ?? 0) || 0;
        const counted = Number(item.counted_amount ?? 0) || 0;
        const diff = Number(item.difference ?? (counted - systemRev)) || 0;
        const hasDiff = Math.abs(diff) >= 0.005;
        const diffText = hasDiff ? formatTrSignedCurrency(diff) : formatTrCurrency(0);

        const timeStr = formatClosureTime(item.closed_at_str || item.closed_at || "");
        const dateLabel = dateStr
            ? (timeStr ? `${formatTrDayWeekday(dateStr)} · ${timeStr}` : formatTrDayWeekday(dateStr))
            : "--";

        return `
            <tr data-closure-idx="${idx}" tabindex="0" class="${hasDiff ? "is-diff-row" : ""}">
                <td>${escapeHtml(dateLabel)}</td>
                <td class="num-col">${escapeHtml(formatTrCurrency(systemRev))}</td>
                <td class="num-col">${escapeHtml(completed.toLocaleString("tr-TR"))}</td>
                <td class="num-col diff-col">${escapeHtml(diffText)}</td>
            </tr>
        `;
    }).join("");
}

function renderReportsPrinterBreakdown(rawBreakdown, jobCount) {
    const cardEl = document.getElementById("repPrinterBreakdownCard");
    const listEl = document.getElementById("repPrinterBreakdown");
    const metaEl = document.getElementById("repPrinterBreakdownMeta");
    if (!cardEl || !listEl) return;

    if (!jobCount) {
        cardEl.hidden = true;
        listEl.innerHTML = "";
        if (metaEl) metaEl.textContent = "";
        return;
    }

    cardEl.hidden = false;

    let entries = [];
    if (Array.isArray(rawBreakdown)) {
        entries = rawBreakdown
            .map((item) => ({
                printer_name: String((item && (item.printer_name || item.name)) || "Bilinmeyen Yazıcı"),
                jobs: Number((item && (item.jobs ?? item.count)) || 0) || 0
            }))
            .filter((item) => item.jobs > 0);
    } else if (rawBreakdown && typeof rawBreakdown === "object") {
        entries = Object.entries(rawBreakdown)
            .map(([name, count]) => ({
                printer_name: String(name || "Bilinmeyen Yazıcı"),
                jobs: Number(count || 0) || 0
            }))
            .filter((item) => item.jobs > 0);
    }

    entries.sort((a, b) => b.jobs - a.jobs);

    if (entries.length === 0) {
        if (metaEl) metaEl.textContent = "";
        listEl.innerHTML = `<p class="reports-printer-empty">Bu dönemde yazıcı dağılımı kaydı yok.</p>`;
        return;
    }

    const totalJobs = entries.reduce((sum, item) => sum + item.jobs, 0);
    if (metaEl) {
        metaEl.textContent = `${totalJobs.toLocaleString("tr-TR")} iş · ${entries.length} yazıcı`;
    }

    listEl.innerHTML = entries.map((item) => {
        const pct = totalJobs > 0 ? Math.round((item.jobs / totalJobs) * 100) : 0;
        return `
            <div class="reports-printer-row">
                <div class="reports-printer-head">
                    <span class="reports-printer-name" title="${escapeHtml(item.printer_name)}">${escapeHtml(item.printer_name)}</span>
                    <span class="reports-printer-stats">${item.jobs.toLocaleString("tr-TR")} iş (%${pct})</span>
                </div>
                <div class="reports-printer-track">
                    <div class="reports-printer-fill" style="width: ${pct}%;"></div>
                </div>
            </div>
        `;
    }).join("");
}

function renderReportsSummary(raw) {
    const data = raw || {};
    reportsState.data = data;

    const summary = data.summary && typeof data.summary === "object" ? data.summary : data;
    const jobCount = Number(summary.job_count ?? summary.total_jobs ?? summary.completed_jobs ?? 0) || 0;
    const totalRevenue = Number(summary.total_revenue ?? summary.revenue ?? 0) || 0;
    const monoSheets = Number(summary.mono_sheets ?? 0) || 0;
    const colorSheets = Number(summary.color_sheets ?? 0) || 0;
    const avgTicket = Number(
        summary.avg_ticket ?? summary.average_ticket ?? (jobCount > 0 ? totalRevenue / jobCount : 0)
    ) || 0;

    const emptyStateEl = document.getElementById("reportsEmptyState");
    const metricsWrapEl = document.getElementById("reportsMetricsWrap");

    if (jobCount === 0) {
        if (emptyStateEl) emptyStateEl.hidden = false;
        if (metricsWrapEl) metricsWrapEl.hidden = true;
    } else {
        if (emptyStateEl) emptyStateEl.hidden = true;
        if (metricsWrapEl) metricsWrapEl.hidden = false;

        const elRev = document.getElementById("repRevenue");
        const elJobs = document.getElementById("repJobs");
        const elMono = document.getElementById("repMonoSheets");
        const elColorSub = document.getElementById("repColorSub");
        const elAvg = document.getElementById("repAvgTicket");

        if (elRev) elRev.textContent = formatTrCurrency(totalRevenue);
        if (elJobs) elJobs.textContent = jobCount.toLocaleString("tr-TR");
        if (elMono) elMono.textContent = monoSheets.toLocaleString("tr-TR");
        if (elColorSub) elColorSub.textContent = `Renkli sayfa: ${colorSheets.toLocaleString("tr-TR")}`;
        if (elAvg) elAvg.textContent = formatTrCurrency(avgTicket);

        const revDelta = extractReportsDelta(data, ["revenue_change_pct", "revenue_pct", "revenue_delta_pct"]);
        const jobsDelta = extractReportsDelta(data, ["jobs_change_pct", "job_count_pct", "jobs_pct", "jobs_delta_pct"]);
        const avgDelta = extractReportsDelta(data, ["avg_change_pct", "avg_ticket_pct", "avg_delta_pct"]);

        applyReportsDeltaEl(document.getElementById("repRevenueDelta"), revDelta, reportsState.period);
        applyReportsDeltaEl(document.getElementById("repJobsDelta"), jobsDelta, reportsState.period);
        applyReportsDeltaEl(document.getElementById("repAvgDelta"), avgDelta, reportsState.period);

        const dailyItems = data.daily_revenue || data.daily || data.daily_series || data.by_day || [];
        const hourlyItems = data.hourly_density || data.hourly || data.hourly_distribution || data.by_hour || [];
        renderReportsDailyChart(dailyItems, reportsState.period);
        renderReportsHourlyChart(hourlyItems);
    }

    const closuresList = data.closures || data.daily_closures || [];
    renderReportsPrinterBreakdown(data.printer_breakdown, jobCount);
    renderReportsClosures(closuresList);
}

function buildReportsQueryParams() {
    const params = new URLSearchParams();
    params.set("period", reportsState.period || "week");
    if (reportsState.period === "custom") {
        if (reportsState.startDate) params.set("start_date", reportsState.startDate);
        if (reportsState.endDate) params.set("end_date", reportsState.endDate);
    }
    return params;
}

async function loadReportsPage() {
    if (reportsState.isLoading) return;
    reportsState.isLoading = true;

    const params = buildReportsQueryParams();
    params.set("_", String(Date.now()));

    try {
        const res = await fetch(`/api/kiosk/accounting/summary?${params.toString()}`, {
            cache: "no-store",
            headers: { "Cache-Control": "no-cache" }
        });
        if (!res.ok) {
            throw new Error(`HTTP ${res.status}`);
        }
        const data = await res.json();
        renderReportsSummary(data);
    } catch (_) {
        renderReportsSummary({ job_count: 0, closures: [] });
        showToast("Rapor verileri alınamadı.", "error");
    } finally {
        reportsState.isLoading = false;
    }
}
window.loadReportsPage = loadReportsPage;

function initReportsHandlers() {
    const periodTabs = document.getElementById("reportsPeriodTabs");
    const customRangeEl = document.getElementById("reportsCustomRange");
    const startInput = document.getElementById("reportsStartDate");
    const endInput = document.getElementById("reportsEndDate");
    const btnApplyRange = document.getElementById("btnReportsApplyRange");

    const today = getTodayIsoLocal();
    if (startInput && !startInput.value) startInput.value = today;
    if (endInput && !endInput.value) endInput.value = today;
    reportsState.startDate = startInput ? startInput.value : today;
    reportsState.endDate = endInput ? endInput.value : today;

    if (periodTabs) {
        periodTabs.querySelectorAll(".reports-period-tab").forEach((tab) => {
            tab.addEventListener("click", () => {
                const nextPeriod = tab.dataset.period || "week";
                reportsState.period = nextPeriod;

                periodTabs.querySelectorAll(".reports-period-tab").forEach((btn) => {
                    const isActive = btn === tab;
                    btn.classList.toggle("active", isActive);
                    btn.setAttribute("aria-selected", String(isActive));
                });

                if (customRangeEl) {
                    customRangeEl.hidden = nextPeriod !== "custom";
                }

                if (nextPeriod !== "custom") {
                    loadReportsPage();
                }
            });
        });
    }

    if (btnApplyRange) {
        btnApplyRange.addEventListener("click", () => {
            reportsState.startDate = startInput ? startInput.value : "";
            reportsState.endDate = endInput ? endInput.value : "";
            if (!reportsState.startDate || !reportsState.endDate) {
                showToast("Lütfen başlangıç ve bitiş tarihlerini seçin.", "warning");
                return;
            }
            if (reportsState.startDate > reportsState.endDate) {
                showToast("Başlangıç tarihi bitiş tarihinden sonra olamaz.", "warning");
                return;
            }
            loadReportsPage();
        });
    }

    const btnExportCsv = document.getElementById("btnReportsExportCsv");
    if (btnExportCsv) {
        btnExportCsv.addEventListener("click", () => {
            const params = buildReportsQueryParams();
            window.location.href = `/api/kiosk/accounting/summary/export?${params.toString()}`;
        });
    }

    const tbody = document.getElementById("repClosuresBody");
    if (tbody) {
        tbody.addEventListener("click", (e) => {
            const row = e.target.closest("tr[data-closure-idx]");
            if (!row) return;
            const idx = Number(row.dataset.closureIdx);
            const item = reportsState.closures[idx];
            if (item) openClosureDetailModal(item);
        });
        tbody.addEventListener("keydown", (e) => {
            if (e.key !== "Enter" && e.key !== " ") return;
            const row = e.target.closest("tr[data-closure-idx]");
            if (!row) return;
            e.preventDefault();
            const idx = Number(row.dataset.closureIdx);
            const item = reportsState.closures[idx];
            if (item) openClosureDetailModal(item);
        });
    }

    const detailModal = document.getElementById("closureDetailModal");
    const btnDetailClose = document.getElementById("btnClosureDetailClose");
    const btnDetailDone = document.getElementById("btnClosureDetailDone");

    function closeDetailModal() {
        if (detailModal) detailModal.style.display = "none";
    }

    if (btnDetailClose) btnDetailClose.addEventListener("click", closeDetailModal);
    if (btnDetailDone) btnDetailDone.addEventListener("click", closeDetailModal);
    if (detailModal) {
        detailModal.addEventListener("click", (e) => {
            if (e.target === detailModal) closeDetailModal();
        });
    }
}

window.addEventListener("DOMContentLoaded", initReportsHandlers);

// =========================================================================
// THEME MANAGER (Kasa Paneli & Müşteri Ekranı)
// =========================================================================
function initThemeManager() {
    const KIOSK_THEME_KEY = "zeroprint_kiosk_theme";
    const STATION_THEME_KEY = "zeroprint_station_theme";
    const VALID_MODES = ["light", "dark", "system"];
    const mediaQuery = window.matchMedia("(prefers-color-scheme: dark)");

    const kioskControl = document.getElementById("kioskThemeControl");
    const stationControl = document.getElementById("stationThemeControl");

    function normalizeThemeMode(value) {
        return VALID_MODES.includes(value) ? value : "system";
    }

    function resolveThemeMode(mode) {
        if (mode === "system") {
            return mediaQuery.matches ? "dark" : "light";
        }
        return mode;
    }

    function applyKioskTheme(mode) {
        const resolved = resolveThemeMode(mode);
        document.documentElement.setAttribute("data-theme", resolved);
        document.documentElement.style.colorScheme = resolved;
    }

    function updateSegmentedControl(container, activeMode) {
        if (!container) return;
        container.querySelectorAll(".theme-seg-btn").forEach((btn) => {
            const isActive = btn.dataset.themeValue === activeMode;
            btn.classList.toggle("active", isActive);
            btn.setAttribute("aria-pressed", isActive ? "true" : "false");
        });
    }

    function syncStationThemeToServer(mode) {
        fetch("/api/kiosk/config", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ station_theme: mode })
        }).catch(() => {});
    }

    let currentKioskMode = normalizeThemeMode(localStorage.getItem(KIOSK_THEME_KEY));
    const savedStationRaw = localStorage.getItem(STATION_THEME_KEY);
    let currentStationMode = normalizeThemeMode(savedStationRaw);

    applyKioskTheme(currentKioskMode);
    updateSegmentedControl(kioskControl, currentKioskMode);
    updateSegmentedControl(stationControl, currentStationMode);

    if (savedStationRaw && VALID_MODES.includes(savedStationRaw)) {
        syncStationThemeToServer(currentStationMode);
    }

    if (kioskControl) {
        kioskControl.addEventListener("click", (e) => {
            const btn = e.target.closest(".theme-seg-btn");
            if (!btn) return;
            const nextMode = normalizeThemeMode(btn.dataset.themeValue);
            currentKioskMode = nextMode;
            localStorage.setItem(KIOSK_THEME_KEY, nextMode);
            applyKioskTheme(nextMode);
            updateSegmentedControl(kioskControl, nextMode);
        });
    }

    if (stationControl) {
        stationControl.addEventListener("click", (e) => {
            const btn = e.target.closest(".theme-seg-btn");
            if (!btn) return;
            const nextMode = normalizeThemeMode(btn.dataset.themeValue);
            currentStationMode = nextMode;
            localStorage.setItem(STATION_THEME_KEY, nextMode);
            updateSegmentedControl(stationControl, nextMode);
            syncStationThemeToServer(nextMode);
        });
    }

    mediaQuery.addEventListener("change", () => {
        if (currentKioskMode === "system") {
            applyKioskTheme("system");
        }
    });

    requestAnimationFrame(() => {
        document.documentElement.setAttribute("data-theme-ready", "1");
    });
}

window.addEventListener("DOMContentLoaded", initThemeManager);
