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
let availablePrinters = [];
let selectedPrinter = "AUTO";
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

// Operator NLP Command Console & Auto-Pilot Elements
const nlpTargetJobSelect = document.getElementById("nlp-target-job-select");
const nlpCommandInput = document.getElementById("nlp-command-input");
const btnNlpApply = document.getElementById("btn-nlp-apply");
const nlpStatusBadge = document.getElementById("nlp-status-badge");
const nlpEngineBadge = document.getElementById("nlp-engine-badge");
const nlpChips = document.querySelectorAll("#nlp-terminal-panel .nlp-chip");

const kioskAutopilotBar = document.getElementById("kiosk-autopilot-bar");
const autopilotStatusText = document.getElementById("autopilot-status-text");
const autopilotPrintedCountEl = document.getElementById("autopilot-printed-count");
const btnAutopilotStop = document.getElementById("btn-autopilot-stop");

let selectedNlpJobId = "AUTO";
let draggedJobId = null;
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
function showToast(message, type = "info") {
    const toast = document.createElement("div");
    toast.className = `toast ${type}`;
    const label = type === "success" ? "Başarılı" : type === "error" ? "Hata" : "Bilgi";
    toast.innerHTML = `<span class="toast-tag">${label}</span><span>${escapeHtml(message)}</span>`;
    toastContainer.appendChild(toast);
    setTimeout(() => {
        toast.style.opacity = "0";
        setTimeout(() => toast.remove(), 250);
    }, 3500);
}

// =========================================================================
// PRINTER DISCOVERY & SELECTION (AUTOMATIC IDLE + MANUAL SELECTOR)
// =========================================================================
function findIdlePrinter(printersList) {
    if (!printersList || printersList.length === 0) return "";
    const virtualPatterns = [/microsoft print to pdf/i, /microsoft xps/i, /onenote/i, /fax/i];
    const realPrinters = printersList.filter(p => !virtualPatterns.some(rx => rx.test(p.name)));
    const candidates = realPrinters.length > 0 ? realPrinters : printersList;

    // 1. Ready, idle (status === 0), and is_default
    const defReady = candidates.find(p => p.is_ready !== false && p.status === 0 && p.is_default);
    if (defReady) return defReady.name;

    // 2. Ready, idle (status === 0 or undefined)
    const anyReady = candidates.find(p => p.is_ready !== false && (p.status === 0 || p.status === undefined));
    if (anyReady) return anyReady.name;

    // 3. is_default
    const defPrinter = candidates.find(p => p.is_default);
    if (defPrinter) return defPrinter.name;

    // 4. first candidate
    return candidates[0].name;
}

async function fetchPrinters() {
    try {
        const res = await fetch(`/api/printers?_=${Date.now()}`, { cache: "no-store" });
        if (!res.ok) throw new Error("Yazıcı listesi alınamadı");
        const printers = await res.json();
        availablePrinters = Array.isArray(printers) ? printers : [];
        printerSelect.innerHTML = "";

        const legacySelect = document.getElementById("printer-select");
        if (legacySelect) legacySelect.innerHTML = "";

        if (availablePrinters.length === 0) {
            printerSelect.innerHTML = `<option value="AUTO">Yazıcı Bulunamadı</option>`;
            if (legacySelect) legacySelect.innerHTML = `<option value="AUTO">Yazıcı Bulunamadı</option>`;
            selectedPrinter = "AUTO";
            return;
        }

        const idleName = findIdlePrinter(availablePrinters);
        const autoOptText = `Otomatik (Boş: ${idleName || "Yazıcı"})`;

        const optAuto = document.createElement("option");
        optAuto.value = "AUTO";
        optAuto.textContent = autoOptText;
        printerSelect.appendChild(optAuto);
        if (legacySelect) {
            const legAuto = document.createElement("option");
            legAuto.value = "AUTO";
            legAuto.textContent = autoOptText;
            legacySelect.appendChild(legAuto);
        }

        availablePrinters.forEach(p => {
            const statusTag = p.is_ready === false ? " (Meşgul)" : " (Hazır)";
            const defTag = p.is_default ? " *" : "";
            const label = `${p.name}${statusTag}${defTag}`;

            const opt = document.createElement("option");
            opt.value = p.name;
            opt.textContent = label;
            printerSelect.appendChild(opt);

            if (legacySelect) {
                const legOpt = document.createElement("option");
                legOpt.value = p.name;
                legOpt.textContent = label;
                legacySelect.appendChild(legOpt);
            }
        });

        const savedPrinter = localStorage.getItem("zeroprint_selected_printer") || "AUTO";
        const printerExists = savedPrinter !== "AUTO" && availablePrinters.some(p => p.name === savedPrinter);

        if (printerExists) {
            selectedPrinter = savedPrinter;
        } else {
            selectedPrinter = "AUTO";
        }

        printerSelect.value = selectedPrinter;
        if (legacySelect) legacySelect.value = selectedPrinter;
        localStorage.setItem("zeroprint_selected_printer", selectedPrinter);
        updateSidebarPrinterName();

        // Re-render queue rows so per-job printer selectors stay in sync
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
    if (selectedPrinter && selectedPrinter !== "AUTO") {
        el.textContent = selectedPrinter;
    } else {
        const idle = findIdlePrinter(availablePrinters);
        el.textContent = idle || (availablePrinters[0] ? availablePrinters[0].name : "Yazıcı bulunamadı");
    }
}

printerSelect.addEventListener("change", (e) => {
    selectedPrinter = e.target.value;
    const legacySelect = document.getElementById("printer-select");
    if (legacySelect) legacySelect.value = selectedPrinter;
    localStorage.setItem("zeroprint_selected_printer", e.target.value);
    updateSidebarPrinterName();
    if (cachedJobs.length > 0) {
        renderQueue(cachedJobs);
    }
});

btnRefreshPrinters.addEventListener("click", async () => {
    await fetchPrinters();
    showToast("Yazıcı listesi güncellendi", "info");
});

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

btnCopyUrl.addEventListener("click", () => {
    navigator.clipboard.writeText(mobileUrlText.textContent);
    showToast("Mobil yükleme adresi kopyalandı", "success");
});

btnCopyStationUrl.addEventListener("click", () => {
    navigator.clipboard.writeText(stationUrlLink.textContent);
    showToast("Müşteri istasyonu adresi kopyalandı", "success");
});

btnOpenStation.addEventListener("click", () => {
    window.open(stationUrlLink.href || "/station/", "_blank");
});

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

function syncNlpTargetSelector(jobsList) {
    if (!nlpTargetJobSelect) return;
    const currentVal = selectedNlpJobId || nlpTargetJobSelect.value || "AUTO";
    nlpTargetJobSelect.innerHTML = "";

    const autoOpt = document.createElement("option");
    autoOpt.value = "AUTO";
    autoOpt.textContent = "Sıradaki iş";
    nlpTargetJobSelect.appendChild(autoOpt);

    if (Array.isArray(jobsList)) {
        jobsList.forEach(j => {
            const opt = document.createElement("option");
            opt.value = j.job_id;
            const pagesInfo = j.pages ? ` (${j.pages} Sayfa)` : "";
            opt.textContent = `${j.tag || "#---"} — ${j.filename || "belge.pdf"}${pagesInfo}`;
            nlpTargetJobSelect.appendChild(opt);
        });
    }

    const exists = currentVal !== "AUTO" && Array.isArray(jobsList) && jobsList.some(j => String(j.job_id) === String(currentVal));
    selectedNlpJobId = exists ? currentVal : "AUTO";
    nlpTargetJobSelect.value = selectedNlpJobId;
}

function selectNlpTargetJob(jobId, focusInput = true) {
    selectedNlpJobId = jobId || "AUTO";
    if (nlpTargetJobSelect) {
        nlpTargetJobSelect.value = selectedNlpJobId;
    }
    document.querySelectorAll(".spool-row").forEach(r => {
        const rId = r.getAttribute("data-job-id");
        const isSelected = selectedNlpJobId !== "AUTO" && String(rId) === String(selectedNlpJobId);
        r.classList.toggle("nlp-target-selected", isSelected);
        const btn = r.querySelector(".btn-nlp-target");
        if (btn) btn.classList.toggle("active", isSelected);
    });
    if (focusInput && nlpCommandInput) {
        nlpCommandInput.focus();
    }
}

function renderQueue(jobs) {
    cachedJobs = Array.isArray(jobs) ? jobs : [];
    queueCountBadge.textContent = String(cachedJobs.length);
    if (queueBadge) queueBadge.textContent = `${cachedJobs.length} İş`;
    const sidebarQueueBadge = document.getElementById("sidebarQueueBadge");
    if (sidebarQueueBadge) {
        sidebarQueueBadge.textContent = String(cachedJobs.length);
        sidebarQueueBadge.style.display = cachedJobs.length > 0 ? "inline-flex" : "none";
    }
    syncNlpTargetSelector(cachedJobs);

    if (cachedJobs.length === 0) {
        emptyState.style.display = "flex";
        jobList.style.display = "none";
        jobList.innerHTML = "";
        return;
    }

    emptyState.style.display = "none";
    jobList.style.display = "flex";
    jobList.innerHTML = "";

    const idlePrinterName = findIdlePrinter(availablePrinters);

    cachedJobs.forEach(job => {
        const isNlpTargeted = selectedNlpJobId !== "AUTO" && String(selectedNlpJobId) === String(job.job_id);
        const row = document.createElement("div");
        row.className = `spool-row job-row ${job.is_vip ? "vip-row" : ""} ${isNlpTargeted ? "nlp-target-selected" : ""}`.trim();
        row.id = `job-${escapeHtml(job.job_id)}`;
        row.setAttribute("data-job-id", job.job_id);
        row.setAttribute("draggable", "true");

        const pagesCount = job.pages || 1;
        const copiesCount = job.copies || 1;
        const pagesLabel = job.pages ? `${pagesCount} Syf` : "Belirsiz";

        const nup = parseInt(job.nup || 1, 10);
        const rawFacesPerCopy = Math.ceil(pagesCount / nup);
        const fallbackSheetsPerCopy = job.duplex ? Math.ceil(rawFacesPerCopy / 2) : rawFacesPerCopy;

        const hasBackendBreakdown = (typeof job.color_pages === "number" || typeof job.bw_pages === "number") && ((job.color_pages || 0) + (job.bw_pages || 0) > 0);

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

        const effectivePriceColor = priceColor * paperMult;
        const effectivePriceBw = priceBw * paperMult;

        const perCopyCost = (colorPages * effectivePriceColor) + (bwPages * effectivePriceBw);
        const totalPrice = (perCopyCost * copiesCount).toFixed(2);

        const unitPrice = job.color ? effectivePriceColor : effectivePriceBw;
        let colorSpec = job.color ? "Renkli" : "S/B";
        let colorChipClass = job.color ? "cmyk" : "mono";
        let formulaHtml = `${printedSheets} &times; ₺${unitPrice.toFixed(2)}`;

        if (job.color && colorPages > 0 && bwPages > 0) {
            colorSpec = `Akıllı Renk: ${colorPages} Renkli + ${bwPages} S/B`;
            colorChipClass = "cmyk";
            formulaHtml = `${colorPages * copiesCount}R×₺${effectivePriceColor.toFixed(2)} + ${bwPages * copiesCount}SB×₺${effectivePriceBw.toFixed(2)}`;
        } else if (job.color && colorPages === 0 && bwPages > 0) {
            colorSpec = `Otomatik S/B: ${bwPages} S/B`;
            colorChipClass = "mono";
            formulaHtml = `${printedSheets} &times; ₺${effectivePriceBw.toFixed(2)}`;
        }

        const paperSpec = (paperSize === "A3") ? "A3 (2×)" : "A4";
        let orientSpec = "";
        if (orientation === "portrait") {
            orientSpec = "Dikey";
        } else if (orientation === "landscape") {
            orientSpec = "Yatay";
        }
        const nupSpec = (nup > 1) ? `1 Kağıda ${nup} Syf` : "";

        const duplexSpec = job.duplex ? "Arkalı Önlü" : "Tek Yüz";
        const rangeSpec = job.page_range && job.page_range !== "all"
            ? `Aralık: ${escapeHtml(job.page_range)}`
            : "Tüm Sayfalar";

        const ageSec = Number(job.age || 0);
        const ttlRemaining = Math.max(0, JOB_TTL_SECONDS - ageSec);
        let ttlClass = "";
        if (ttlRemaining <= 30) {
            ttlClass = "critical";
        } else if (ttlRemaining <= 60) {
            ttlClass = "warn";
        }

        const safeJobId = escapeHtml(job.job_id);
        const safeTag = escapeHtml(job.tag || "#---");
        const safeFilename = escapeHtml(job.filename || "belge.pdf");

        const printerOptionsHtml = availablePrinters.map(p => {
            const safePName = escapeHtml(p.name);
            const isBusy = p.is_ready === false ? " (Meşgul)" : "";
            return `<option value="${safePName}">${safePName}${isBusy}</option>`;
        }).join("");

        const cleanCode = safeTag.replace(/^#/, "");
        const metaParts = [
            `<span class="job-code">Kod ${cleanCode}</span>`,
            `${pagesCount} sayfa`,
            colorSpec
        ];
        if (job.duplex) metaParts.push("çift yüz");
        if (copiesCount > 1) metaParts.push(`${copiesCount} kopya`);
        if (paperSize === "A3") metaParts.push("A3");
        if (orientSpec) metaParts.push(orientSpec.toLowerCase());
        const formattedPrice = `₺${totalPrice.replace(".", ",")}`;

        row.innerHTML = `
            <div class="job-info drag-handle">
                <div class="job-title-line">
                    <div class="job-filename" title="${safeFilename}">${safeFilename}</div>
                    ${job.is_vip ? '<span class="vip-tag vip-badge">Öncelikli</span>' : ''}
                </div>
                <div class="job-meta">${metaParts.join(" · ")}</div>
            </div>
            <div class="job-ttl ${ttlClass}">Kalan süre ${formatRemainingTime(ttlRemaining)}</div>
            <div class="job-actions">
                <span class="job-amount" title="${formulaHtml}">${formattedPrice}</span>
                <select class="job-printer-select" data-job-id="${safeJobId}" title="Bu iş için yazıcı seçin">
                    <option value="AUTO">Otomatik (${escapeHtml(idlePrinterName || "Boş Yazıcı")})</option>
                    ${printerOptionsHtml}
                </select>
                <button type="button" class="btn btn-accent btn-print" data-job-id="${safeJobId}" data-job-tag="${safeTag}">
                    Yazdır
                </button>
                <div class="job-secondary-actions">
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
            if (selectedPrinter && selectedPrinter !== "AUTO" && availablePrinters.some(p => p.name === selectedPrinter)) {
                rowSelect.value = selectedPrinter;
            } else {
                rowSelect.value = "AUTO";
            }
        }

        const printBtn = row.querySelector(".btn-print");
        const cancelBtn = row.querySelector(".btn-cancel");
        const btnVip = row.querySelector(".btn-vip");
        const btnNlpTarget = row.querySelector(".btn-nlp-target");
        const btnMoveUp = row.querySelector(".btn-move-up");
        const btnMoveDown = row.querySelector(".btn-move-down");

        printBtn.addEventListener("click", () => {
            const chosen = rowSelect ? rowSelect.value : "AUTO";
            printJob(job.job_id, job.tag, chosen);
        });
        cancelBtn.addEventListener("click", () => cancelJob(job.job_id));

        if (btnNlpTarget) {
            btnNlpTarget.addEventListener("click", (e) => {
                e.stopPropagation();
                const nextId = (selectedNlpJobId === job.job_id) ? "AUTO" : job.job_id;
                selectNlpTargetJob(nextId, true);
                showToast(nextId === "AUTO" ? "Komut hedefi: Otomatik (Sıradaki İş)" : `Komut hedefi seçildi: ${job.tag}`, "info");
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

        // HTML5 Drag and Drop Handlers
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
        });

        row.addEventListener("drop", (e) => {
            e.preventDefault();
            row.classList.remove("drag-over");
            const sourceId = draggedJobId || e.dataTransfer.getData("text/plain");
            const targetId = job.job_id;
            if (!sourceId || sourceId === targetId) return;

            const rows = Array.from(jobList.querySelectorAll(".spool-row"));
            const ids = rows.map(r => r.getAttribute("data-job-id")).filter(Boolean);
            const fromIdx = ids.indexOf(sourceId);
            const toIdx = ids.indexOf(targetId);
            if (fromIdx === -1 || toIdx === -1 || fromIdx === toIdx) return;

            ids.splice(fromIdx, 1);
            ids.splice(toIdx, 0, sourceId);

            reorderJobs(ids);
        });

        jobList.appendChild(row);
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
// OPERATOR NLP PRINT TERMINAL & AUTO-PILOT TELEMETRY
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
            if (nlpStatusBadge) {
                nlpStatusBadge.textContent = "Seri baskı süresi doldu (Otomatik baskı kapandı)";
                nlpStatusBadge.className = "kiosk-nlp-status visible";
                nlpStatusBadge.style.display = "block";
            }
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
        if (nlpStatusBadge) {
            nlpStatusBadge.textContent = "Seri baskı durduruldu";
            nlpStatusBadge.className = "kiosk-nlp-status visible";
            nlpStatusBadge.style.display = "block";
        }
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

function formatKioskNlpSummary(parsed, targetTag) {
    const copiesNum = Math.max(1, parseInt(parsed.copies ?? 1, 10) || 1);
    const colorLabel = parsed.color ? "Renkli" : "S/B";
    const duplexLabel = parsed.duplex ? "Arkalı Önlü" : "Tek Yüz";
    const rawRange = String(parsed.page_range || "all").trim().toLowerCase();
    let rangeLabel = "Tümü";
    if (rawRange === "odd") rangeLabel = "Tek Sayfalar";
    else if (rawRange === "even") rangeLabel = "Çift Sayfalar";
    else if (rawRange && rawRange !== "all") rangeLabel = rawRange;

    const rawOrient = String(parsed.orientation || "portrait").toLowerCase();
    let orientLabel = "Dikey";
    if (rawOrient === "landscape") orientLabel = "Yatay";
    else if (rawOrient === "auto") orientLabel = "Otomatik";

    const srcLabel = parsed.source === "ollama" ? "Ollama LLM" : "Kural Motoru";
    const tagPrefix = targetTag ? `Hedef: ${targetTag} • ` : "";
    return `${tagPrefix}${copiesNum} Kopya • ${colorLabel} • ${duplexLabel} • Sayfa: ${rangeLabel} • ${orientLabel} (${srcLabel})`;
}

async function submitKioskNlpCommand(rawPrompt) {
    const promptText = String(rawPrompt ?? (nlpCommandInput ? nlpCommandInput.value : "")).trim();
    if (!promptText) {
        if (nlpStatusBadge) {
            nlpStatusBadge.textContent = "Lütfen yazdırma tercihinizi yazın.";
            nlpStatusBadge.className = "kiosk-nlp-status visible error";
            nlpStatusBadge.style.display = "block";
        }
        if (nlpCommandInput) nlpCommandInput.focus();
        return;
    }

    let targetJob = null;
    if (selectedNlpJobId && selectedNlpJobId !== "AUTO") {
        targetJob = cachedJobs.find(j => String(j.job_id) === String(selectedNlpJobId));
    }
    if (!targetJob && cachedJobs.length > 0) {
        targetJob = cachedJobs[0];
    }

    if (btnNlpApply) {
        btnNlpApply.disabled = true;
        btnNlpApply.textContent = "İşleniyor...";
    }

    try {
        // Step 1: Parse Turkish natural language prompt via POST /api/smart/nlp-parse
        const parseRes = await fetch("/api/smart/nlp-parse", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ prompt: promptText })
        });

        if (!parseRes.ok) {
            const errData = await parseRes.json().catch(() => ({}));
            throw new Error(errData.detail || `NLP ayrıştırma hatası (${parseRes.status})`);
        }

        const parsed = await parseRes.json();

        if (nlpEngineBadge) {
            nlpEngineBadge.textContent = "✨ Hızlı Komut";
        }

        const kioskToken = currentToken || localStorage.getItem("zeroprint_kiosk_token") || "kiosk-operator";

        // Resolve NLP action (start_autopilot, stop_autopilot, print_job, set_settings)
        let action = parsed.action;
        if (!action) {
            const pLow = promptText.toLowerCase();
            if ((pLow.includes("otopilot") || pLow.includes("seri baskı") || pLow.includes("seri baski")) && (pLow.includes("durdur") || pLow.includes("kapat") || pLow.includes("iptal") || pLow.includes("bitir") || pLow.includes("sonlandır") || pLow.includes("sonlandir"))) {
                action = "stop_autopilot";
            } else if (pLow.includes("otopilot") || pLow.includes("seri baskı") || pLow.includes("seri baski")) {
                action = "start_autopilot";
                const m = pLow.match(/(\d+)\s*(?:saat|dakika|dk)/);
                if (m) {
                    const num = parseInt(m[1], 10) || 1;
                    parsed.duration_minutes = pLow.includes("saat") ? (num * 60) : num;
                } else {
                    parsed.duration_minutes = 60;
                }
            } else if (pLow.includes("yazdır") || pLow.includes("yazdir") || pLow.includes("bas")) {
                action = "print_job";
                if (pLow.includes("tüm") || pLow.includes("tum") || pLow.includes("hepsini") || pLow.includes("kuyruğu") || pLow.includes("kuyrugu")) {
                    parsed.target = "all";
                } else if (pLow.includes("sıradaki") || pLow.includes("siradaki") || pLow.includes("ilk")) {
                    parsed.target = "next";
                } else {
                    parsed.target = "next";
                }
            } else {
                action = "set_settings";
            }
        }

        // =============================================================
        // ACTION 1: START AUTOPILOT
        // =============================================================
        if (action === "start_autopilot") {
            const durationMin = parseInt(parsed.duration_minutes, 10) || 60;
            const autoRes = await fetch("/api/kiosk/autopilot/start", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-Kiosk-Token": kioskToken
                },
                body: JSON.stringify({ duration_minutes: durationMin })
            });
            if (!autoRes.ok) {
                const errAuto = await autoRes.json().catch(() => ({}));
                throw new Error(errAuto.detail || `Otopilot başlatılamadı (${autoRes.status})`);
            }
            const autoData = await autoRes.json().catch(() => ({}));
            const remainingSec = (typeof autoData.remaining_seconds === "number" && autoData.remaining_seconds > 0)
                ? autoData.remaining_seconds
                : (durationMin * 60);
            const printedCount = autoData.auto_printed_count || 0;
            startAutopilotCountdown(remainingSec, printedCount);

            if (nlpStatusBadge) {
                nlpStatusBadge.textContent = `Seri baskı başlatıldı: ${durationMin} dakika boyunca gelen tüm işler otomatik basılacak`;
                nlpStatusBadge.className = "kiosk-nlp-status visible";
                nlpStatusBadge.style.display = "block";
            }
            showToast(`Seri baskı başlatıldı (${durationMin} dakika)`, "success");
            return;
        }

        // =============================================================
        // ACTION 2: STOP AUTOPILOT
        // =============================================================
        if (action === "stop_autopilot") {
            const stopRes = await fetch("/api/kiosk/autopilot/stop", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-Kiosk-Token": kioskToken
                }
            });
            if (!stopRes.ok) {
                const errStop = await stopRes.json().catch(() => ({}));
                throw new Error(errStop.detail || `Otopilot durdurulamadı (${stopRes.status})`);
            }
            stopAutopilotCountdown(true);
            if (nlpStatusBadge) {
                nlpStatusBadge.textContent = "Seri baskı durduruldu";
                nlpStatusBadge.className = "kiosk-nlp-status visible";
                nlpStatusBadge.style.display = "block";
            }
            showToast("Seri baskı durduruldu", "info");
            return;
        }

        // =============================================================
        // ACTION 3: PRINT QUEUE JOB(S)
        // =============================================================
        if (action === "print_job") {
            let targetPrinter = printerSelect ? printerSelect.value : "AUTO";
            if (!targetPrinter || targetPrinter === "AUTO") {
                targetPrinter = findIdlePrinter(availablePrinters) || "AUTO";
            }

            if (parsed.target === "all") {
                if (!cachedJobs || cachedJobs.length === 0) {
                    if (nlpStatusBadge) {
                        nlpStatusBadge.textContent = "Kuyrukta basılacak iş yok";
                        nlpStatusBadge.className = "kiosk-nlp-status visible error";
                        nlpStatusBadge.style.display = "block";
                    }
                    showToast("Kuyrukta basılacak iş yok", "info");
                    return;
                }

                const batchRes = await fetch("/api/kiosk/jobs/print-batch", {
                    method: "POST",
                    headers: {
                        "Content-Type": "application/json",
                        "X-Kiosk-Token": kioskToken
                    },
                    body: JSON.stringify({ target: "all", printer: targetPrinter })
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
                await fetchJobs();
                await fetchAccountingReport();
                if (nlpStatusBadge) {
                    nlpStatusBadge.textContent = `Belge Yazıcıya Gönderildi (${successCount} İş)`;
                    nlpStatusBadge.className = "kiosk-nlp-status visible";
                    nlpStatusBadge.style.display = "block";
                }
                showToast(`Tüm kuyruk yazdırıldı (${successCount} iş)`, "success");
                return;
            }

            if (parsed.target === "next" || parsed.target === "first") {
                if (!cachedJobs || cachedJobs.length === 0) {
                    if (nlpStatusBadge) {
                        nlpStatusBadge.textContent = "Kuyrukta basılacak iş yok";
                        nlpStatusBadge.className = "kiosk-nlp-status visible error";
                        nlpStatusBadge.style.display = "block";
                    }
                    showToast("Kuyrukta basılacak iş yok", "info");
                    return;
                }
                const target = cachedJobs[0];
                const res = await fetch(`/api/kiosk/jobs/${encodeURIComponent(target.job_id)}/print`, {
                    method: "POST",
                    headers: {
                        "Content-Type": "application/json",
                        "X-Kiosk-Token": kioskToken
                    },
                    body: JSON.stringify({ printer: targetPrinter })
                });
                if (!res.ok) {
                    const err = await res.json().catch(() => ({}));
                    throw new Error(err.detail || `Yazdırma hatası (${res.status})`);
                }
                sessionPrintedCount++;
                sessionWipedCount++;
                updateTelemetryCounters();
                await fetchJobs();
                await fetchAccountingReport();
                if (nlpStatusBadge) {
                    nlpStatusBadge.textContent = "Belge Yazıcıya Gönderildi";
                    nlpStatusBadge.className = "kiosk-nlp-status visible";
                    nlpStatusBadge.style.display = "block";
                }
                showToast(`${target.tag || "Sıradaki iş"} yazıcıya gönderildi`, "success");
                return;
            }

            if (parsed.target === "job_id") {
                const targetId = parsed.job_id || parsed.target_job_id || selectedNlpJobId;
                const target = (cachedJobs || []).find(j => String(j.job_id) === String(targetId)) || (cachedJobs && cachedJobs[0]);
                if (!target) {
                    if (nlpStatusBadge) {
                        nlpStatusBadge.textContent = "Hedef iş bulunamadı";
                        nlpStatusBadge.className = "kiosk-nlp-status visible error";
                        nlpStatusBadge.style.display = "block";
                    }
                    showToast("Hedef iş bulunamadı", "error");
                    return;
                }
                const res = await fetch(`/api/kiosk/jobs/${encodeURIComponent(target.job_id)}/print`, {
                    method: "POST",
                    headers: {
                        "Content-Type": "application/json",
                        "X-Kiosk-Token": kioskToken
                    },
                    body: JSON.stringify({ printer: targetPrinter })
                });
                if (!res.ok) {
                    const err = await res.json().catch(() => ({}));
                    throw new Error(err.detail || `Yazdırma hatası (${res.status})`);
                }
                sessionPrintedCount++;
                sessionWipedCount++;
                updateTelemetryCounters();
                await fetchJobs();
                await fetchAccountingReport();
                if (nlpStatusBadge) {
                    nlpStatusBadge.textContent = "Belge Yazıcıya Gönderildi";
                    nlpStatusBadge.className = "kiosk-nlp-status visible";
                    nlpStatusBadge.style.display = "block";
                }
                showToast(`${target.tag || "İş"} yazıcıya gönderildi`, "success");
                return;
            }

            // Default single job print
            if (!cachedJobs || cachedJobs.length === 0) {
                if (nlpStatusBadge) {
                    nlpStatusBadge.textContent = "Kuyrukta basılacak iş yok";
                    nlpStatusBadge.className = "kiosk-nlp-status visible error";
                    nlpStatusBadge.style.display = "block";
                }
                showToast("Kuyrukta basılacak iş yok", "info");
                return;
            }
            const target = (selectedNlpJobId && selectedNlpJobId !== "AUTO")
                ? (cachedJobs.find(j => String(j.job_id) === String(selectedNlpJobId)) || cachedJobs[0])
                : cachedJobs[0];
            const res = await fetch(`/api/kiosk/jobs/${encodeURIComponent(target.job_id)}/print`, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-Kiosk-Token": kioskToken
                },
                body: JSON.stringify({ printer: targetPrinter })
            });
            if (!res.ok) {
                const err = await res.json().catch(() => ({}));
                throw new Error(err.detail || `Yazdırma hatası (${res.status})`);
            }
            sessionPrintedCount++;
            sessionWipedCount++;
            updateTelemetryCounters();
            await fetchJobs();
            await fetchAccountingReport();
            if (nlpStatusBadge) {
                nlpStatusBadge.textContent = "Belge Yazıcıya Gönderildi";
                nlpStatusBadge.className = "kiosk-nlp-status visible";
                nlpStatusBadge.style.display = "block";
            }
            showToast(`${target.tag || "İş"} yazıcıya gönderildi`, "success");
            return;
        }

        // =============================================================
        // ACTION 4: SET SETTINGS (EXISTING BEHAVIOR)
        // =============================================================
        if (!targetJob) {
            const previewSummary = formatKioskNlpSummary(parsed, "Kuyruk Boş");
            if (nlpStatusBadge) {
                nlpStatusBadge.textContent = `Ayrıştırıldı: ${previewSummary} — Kuyrukta aktif iş yok`;
                nlpStatusBadge.className = "kiosk-nlp-status visible";
                nlpStatusBadge.style.display = "block";
            }
            showToast("Komut ayrıştırıldı ancak kuyrukta uygulanacak iş yok", "info");
            return;
        }

        const patchPayload = {
            copies: Math.max(1, parseInt(parsed.copies ?? 1, 10) || 1),
            color: Boolean(parsed.color),
            duplex: Boolean(parsed.duplex),
            page_range: String(parsed.page_range || "all").trim(),
            orientation: String(parsed.orientation || "portrait").toLowerCase()
        };

        const patchRes = await fetch(`/api/kiosk/jobs/${encodeURIComponent(targetJob.job_id)}/settings`, {
            method: "PATCH",
            headers: {
                "Content-Type": "application/json",
                "X-Kiosk-Token": kioskToken
            },
            body: JSON.stringify(patchPayload)
        });

        if (!patchRes.ok) {
            const errPatch = await patchRes.json().catch(() => ({}));
            throw new Error(errPatch.detail || `İş ayarları güncellenemedi (${patchRes.status})`);
        }

        const summaryText = formatKioskNlpSummary(parsed, targetJob.tag || "#---");
        if (nlpStatusBadge) {
            nlpStatusBadge.textContent = `Uygulandı: ${summaryText}`;
            nlpStatusBadge.className = "kiosk-nlp-status visible";
            nlpStatusBadge.style.display = "block";
        }

        showToast(`${targetJob.tag || "İş"} ayarları güncellendi: ${summaryText}`, "success");
        await fetchJobs();
        await fetchAccountingReport();
    } catch (err) {
        if (nlpStatusBadge) {
            nlpStatusBadge.textContent = `Komut hatası: ${err.message || "Bilinmeyen hata"}`;
            nlpStatusBadge.className = "kiosk-nlp-status visible error";
            nlpStatusBadge.style.display = "block";
        }
        showToast(`NLP Komut Hatası: ${err.message}`, "error");
    } finally {
        if (btnNlpApply) {
            btnNlpApply.disabled = false;
            btnNlpApply.textContent = "Uygula";
        }
    }
}

if (btnAutopilotStop) {
    btnAutopilotStop.addEventListener("click", () => {
        stopAutopilot();
    });
}

if (nlpTargetJobSelect) {
    nlpTargetJobSelect.addEventListener("change", (e) => {
        selectNlpTargetJob(e.target.value, false);
    });
}

if (btnNlpApply) {
    btnNlpApply.addEventListener("click", () => {
        submitKioskNlpCommand();
    });
}

if (nlpCommandInput) {
    nlpCommandInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
            e.preventDefault();
            submitKioskNlpCommand();
        }
    });
}

if (nlpChips && nlpChips.length > 0) {
    nlpChips.forEach(chip => {
        chip.addEventListener("click", () => {
            const cmd = chip.getAttribute("data-prompt") || chip.getAttribute("data-nlp-cmd") || chip.textContent.trim();
            if (nlpCommandInput) {
                nlpCommandInput.value = cmd;
            }
            submitKioskNlpCommand(cmd);
        });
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
// PRINT & SHRED ACTIONS (AUTO IDLE DETECTION OR MANUAL OVERRIDE)
// =========================================================================
window.printJob = async function(jobId, tag, overridePrinter) {
    let chosen = overridePrinter || selectedPrinter || "AUTO";
    let targetPrinter = chosen;

    if (chosen === "AUTO") {
        try {
            const res = await fetch(`/api/printers?_=${Date.now()}`, { cache: "no-store" });
            if (res.ok) {
                const prs = await res.json();
                if (Array.isArray(prs) && prs.length > 0) {
                    availablePrinters = prs;
                }
            }
        } catch (e) {
            // silently handle offline printer check
        }
        targetPrinter = findIdlePrinter(availablePrinters) || "AUTO";
    }

    if (!targetPrinter || (targetPrinter === "AUTO" && availablePrinters.length === 0)) {
        showToast("Lütfen önce hedef yazıcı seçin", "error");
        return;
    }

    const targetJob = cachedJobs.find(j => String(j.job_id) === String(jobId));

    const btn = document.querySelector(`#job-${CSS.escape(jobId)} .btn-print`);
    if (btn) {
        btn.disabled = true;
        btn.textContent = "Yazdırılıyor...";
    }

    try {
        showToast(`${tag} yazıcıya gönderiliyor (${targetPrinter})...`, "info");
        const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/print`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ printer: targetPrinter })
        });

        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || "Yazdırma hatası");
        }

        sessionPrintedCount++;
        sessionWipedCount++;
        updateTelemetryCounters();

        // Update Mini POS telemetry
        const jobPages = (targetJob && targetJob.pages) ? targetJob.pages : 1;
        const jobCopies = (targetJob && targetJob.copies) ? targetJob.copies : 1;
        const jobNup = parseInt((targetJob && targetJob.nup) || 1, 10);
        const jobFaces = (targetJob && typeof targetJob.total_faces === "number" && targetJob.total_faces > 0)
            ? targetJob.total_faces
            : Math.ceil(jobPages / jobNup);

        const paperMult = (targetJob && (targetJob.paper_size || "").toUpperCase() === "A3") ? 2 : 1;
        const baseColorPrice = (!isNaN(priceColor) && priceColor >= 0) ? priceColor : 5.00;
        const baseMonoPrice = (!isNaN(priceBw) && priceBw >= 0) ? priceBw : 1.50;
        const colorPrice = baseColorPrice * paperMult;
        const monoPrice = baseMonoPrice * paperMult;

        let jobColorPages = 0;
        let jobBwPages = 0;

        if (targetJob) {
            const hasSmartBreakdown = (typeof targetJob.color_pages === "number" || typeof targetJob.bw_pages === "number") && ((targetJob.color_pages || 0) + (targetJob.bw_pages || 0) > 0);
            const fallbackSheets = targetJob.duplex ? Math.ceil(jobFaces / 2) : jobFaces;

            if (hasSmartBreakdown) {
                jobColorPages = targetJob.color_pages || 0;
                jobBwPages = targetJob.bw_pages || 0;
            } else if (targetJob.color) {
                jobColorPages = fallbackSheets;
                jobBwPages = 0;
            } else {
                jobColorPages = 0;
                jobBwPages = fallbackSheets;
            }
        } else {
            jobBwPages = jobPages;
        }

        const totalColorSheets = jobColorPages * jobCopies;
        const totalBwSheets = jobBwPages * jobCopies;

        posStats.color_pages += totalColorSheets;
        posStats.mono_pages += totalBwSheets;
        posStats.ciro += (totalColorSheets * colorPrice) + (totalBwSheets * monoPrice);
        savePosStats();
        renderPosStats();

        showToast(`${tag} başarıyla yazdırıldı.`, "success");
        fetchJobs();
        fetchAccountingReport();
        fetchSupplies();
    } catch (err) {
        showToast(`Yazdırma hatası: ${err.message}`, "error");
        if (btn) {
            btn.disabled = false;
            btn.textContent = "Yazdır";
        }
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

    row.appendChild(colTag);
    row.appendChild(colMode);
    row.appendChild(colSheets);
    row.appendChild(colTime);
    row.appendChild(colPrice);
    return row;
}

function renderHistory(items) {
    const pageHistoryList = document.getElementById("pageHistoryList");
    const pageHistoryEmpty = document.getElementById("pageHistoryEmpty");

    const populate = (listEl, emptyEl) => {
        if (!listEl || !emptyEl) return;
        if (!items || items.length === 0) {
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
function connectWebSocket() {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${protocol}//${window.location.host}/ws/kiosk`;

    ws = new WebSocket(wsUrl);

    ws.onopen = () => {
        connBadge.classList.remove("offline");
        connText.textContent = "Bağlı";
        if (wsDot) wsDot.classList.remove("offline");
        if (wsStatus) wsStatus.textContent = "Canlı Bağlantı";
    };

    ws.onmessage = (event) => {
        try {
            const data = JSON.parse(event.data);
            if (data.event === "job_added") {
                playNotificationSound();
                showToast(`Yeni iş geldi: ${data.tag} (${data.filename})`, "success");
                fetchJobs();
                fetchAccountingReport();
                fetchHistory();
                fetchSupplies();
                checkAutopilotStatus();
            } else if (data.event === "job_done" || data.event === "job_cancelled") {
                fetchJobs();
                fetchAccountingReport();
                fetchHistory();
                fetchSupplies();
                checkAutopilotStatus();
            } else if (data.event === "job_reordered" || data.event === "job_updated" || data.event === "job_settings_updated") {
                fetchJobs();
                fetchAccountingReport();
                fetchSupplies();
            } else if (data.event && (data.event.startsWith("autopilot_") || data.event.includes("autopilot"))) {
                checkAutopilotStatus();
            }
        } catch (e) {
            console.error("WS parse error:", e);
        }
    };

    ws.onclose = () => {
        connBadge.classList.add("offline");
        connText.textContent = "Bağlantı Yok";
        if (wsDot) wsDot.classList.add("offline");
        if (wsStatus) wsStatus.textContent = "Yeniden Bağlanıyor...";
        setTimeout(connectWebSocket, 3000);
    };

    ws.onerror = (err) => {
        console.error("WebSocket error:", err);
        ws.close();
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

        // Mini POS Telemetry barını da backend RAM verileriyle senkronize et
        if (data.total_revenue !== undefined) {
            const elMono = document.getElementById("posMono");
            const elColor = document.getElementById("posColor");
            const elRevenue = document.getElementById("posRevenue");
            if (elMono) elMono.textContent = String(data.mono_sheets || 0);
            if (elColor) elColor.textContent = String(data.color_sheets || 0);
            if (elRevenue) elRevenue.textContent = `₺${Number(data.total_revenue || 0).toFixed(2).replace(".", ",")}`;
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
        const pb = data.payment_breakdown || {};
        const parts = Object.entries(pb).map(([k, v]) => `${k.toUpperCase()}: ₺${Number(v).toFixed(2)}`);
        zStatPaymentBreakdown.textContent = parts.length > 0 ? parts.join(" | ") : "Nakit: ₺" + rev;
    }

    // 2. Toplam İş
    if (zStatJobs) zStatJobs.textContent = String(data.total_jobs || 0);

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
            window.print();
        }
    });
}

// =========================================================================
// SARF MALZEME & TELEMETRİ YÖNETİMİ (STEP 7)
// =========================================================================
async function fetchSupplies() {
    try {
        const res = await fetch(`/api/kiosk/supplies?_=${Date.now()}`, {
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
    const alerts = Array.isArray(data.hardware_alerts) ? data.hardware_alerts : [];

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
        const pPct = paper.percent !== undefined ? `%${Math.round(paper.percent)}` : "--%";
        const mPct = mono.percent !== undefined ? `%${Math.round(mono.percent)}` : "--%";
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
        activeAlarmMsg = `Alarm: ${alerts[0]}`;
        isCriticalAlarm = true;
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

    // Modal elements updates
    const modalPaperPctVal = document.getElementById("modalPaperPctVal");
    const modalPaperCapacity = document.getElementById("modalPaperCapacity");
    const modalPaperBar = document.getElementById("modalPaperBar");
    const modalPaperStatusBadge = document.getElementById("modalPaperStatusBadge");

    if (modalPaperPctVal) modalPaperPctVal.textContent = `%${paper.percent ?? 0}`;
    if (modalPaperCapacity) modalPaperCapacity.textContent = `${paper.remaining ?? 0} / ${paper.capacity ?? 500} Yaprak`;
    if (modalPaperBar) modalPaperBar.style.width = `${Math.min(100, Math.max(0, paper.percent ?? 0))}%`;
    if (modalPaperStatusBadge) {
        modalPaperStatusBadge.textContent = paper.message || "Normal";
        modalPaperStatusBadge.className = `tech-spec-tag status-${paper.status || 'ok'}`;
    }

    const modalMonoPctVal = document.getElementById("modalMonoPctVal");
    const modalMonoCapacity = document.getElementById("modalMonoCapacity");
    const modalMonoBar = document.getElementById("modalMonoBar");
    const modalMonoStatusBadge = document.getElementById("modalMonoStatusBadge");

    if (modalMonoPctVal) modalMonoPctVal.textContent = `%${mono.percent ?? 0}`;
    if (modalMonoCapacity) modalMonoCapacity.textContent = `${mono.remaining ?? 0} / ${mono.capacity ?? 2500} Sayfa`;
    if (modalMonoBar) modalMonoBar.style.width = `${Math.min(100, Math.max(0, mono.percent ?? 0))}%`;
    if (modalMonoStatusBadge) {
        modalMonoStatusBadge.textContent = mono.message || "Normal";
        modalMonoStatusBadge.className = `tech-spec-tag status-${mono.status || 'ok'}`;
    }

    const modalColorPctVal = document.getElementById("modalColorPctVal");
    const modalColorCapacity = document.getElementById("modalColorCapacity");
    const modalColorBar = document.getElementById("modalColorBar");
    const modalColorStatusBadge = document.getElementById("modalColorStatusBadge");

    if (modalColorPctVal) modalColorPctVal.textContent = `%${color.percent ?? 0}`;
    if (modalColorCapacity) modalColorCapacity.textContent = `${color.remaining ?? 0} / ${color.capacity ?? 1500} Sayfa`;
    if (modalColorBar) modalColorBar.style.width = `${Math.min(100, Math.max(0, color.percent ?? 0))}%`;
    if (modalColorStatusBadge) {
        modalColorStatusBadge.textContent = color.message || "Normal";
        modalColorStatusBadge.className = `tech-spec-tag status-${color.status || 'ok'}`;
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
            hardwareAlertsList.innerHTML = alerts.map(alt => `
                <div class="alert-item-row">
                    <span class="alert-item-icon">!</span>
                    <span class="alert-item-text">${escapeHtml(alt)}</span>
                </div>
            `).join("");
        }
    }

    // Timestamp
    const suppliesHeaderTime = document.getElementById("suppliesHeaderTime");
    if (suppliesHeaderTime) {
        suppliesHeaderTime.textContent = `Son Güncelleme: ${new Date().toLocaleTimeString("tr-TR")}`;
    }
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
        const data = await res.json();
        showToast("Sarf malzeme ikmali kaydedildi", "success");
        if (data && data.supplies) {
            renderSupplies(data.supplies);
        } else {
            await fetchSupplies();
        }
    } catch (err) {
        showToast("İkmal hatası: " + err.message, "error");
    }
}

if (btnSuppliesModal) {
    btnSuppliesModal.addEventListener("click", () => {
        if (suppliesModal) suppliesModal.style.display = "flex";
        fetchSupplies();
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
    btnRefreshSupplies.addEventListener("click", () => {
        fetchSupplies();
        showToast("Kâğıt ve toner seviyeleri güncellendi.", "info");
    });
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
    await fetchPrinters();
    await fetchQR();
    startQRCountdown();
    await fetchJobs();
    await fetchAccountingReport();
    await fetchHistory();
    await fetchSupplies();
    await checkAutopilotStatus();
    connectWebSocket();

    // Resilient queue & accounting & supplies sync
    setInterval(fetchJobs, 2000);
    setInterval(fetchHistory, 5000);
    setInterval(fetchAccountingReport, 10000);
    setInterval(fetchSupplies, 10000);
    setInterval(checkAutopilotStatus, 5000);

    // Sidebar Navigation
    const pageTitles = {
        queue: "Baskı kuyruğu",
        history: "Geçmiş işler",
        reports: "Özet ve raporlar",
        supplies: "Sarf malzemesi",
        settings: "Ayarlar"
    };
    const pageTitleEl = document.getElementById("pageTitle");
    const navItems = document.querySelectorAll(".sidebar-nav .nav-item");
    const pageViews = document.querySelectorAll(".page-view");

    function switchSidebarPage(page) {
        navItems.forEach((btn) => {
            btn.classList.toggle("active", btn.dataset.page === page);
        });
        pageViews.forEach((view) => {
            view.hidden = view.id !== `page-${page}`;
        });
        if (pageTitleEl && pageTitles[page]) {
            pageTitleEl.textContent = pageTitles[page];
        }
        if (page === "history") {
            fetchHistory(false);
        }
        if (headerMenuDropdown) {
            headerMenuDropdown.classList.remove("open");
        }
    }

    navItems.forEach((btn) => {
        btn.addEventListener("click", () => {
            switchSidebarPage(btn.dataset.page || "queue");
        });
    });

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

    // Command Bar: Ctrl+K shortcut & chip reveal on focus
    const nlpPanel = document.getElementById("nlp-terminal-panel");
    if (nlpPanel && nlpCommandInput) {
        nlpCommandInput.addEventListener("focus", () => {
            nlpPanel.classList.add("expanded");
        });
        document.addEventListener("click", (e) => {
            if (!nlpPanel.contains(e.target)) {
                nlpPanel.classList.remove("expanded");
            }
        });
        document.addEventListener("keydown", (e) => {
            if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
                e.preventDefault();
                switchSidebarPage("queue");
                nlpPanel.classList.add("expanded");
                nlpCommandInput.focus();
                nlpCommandInput.select();
            }
        });
    }

    // Placeholder & History Page shortcuts
    const btnPlaceholderZReport = document.getElementById("btnPlaceholderZReport");
    if (btnPlaceholderZReport && btnZReport) {
        btnPlaceholderZReport.addEventListener("click", () => btnZReport.click());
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
    if (btnPageHistoryZReport && btnZReport) {
        btnPageHistoryZReport.addEventListener("click", () => btnZReport.click());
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
