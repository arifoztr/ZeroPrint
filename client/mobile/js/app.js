// Pure JS SHA-256 implementation (works everywhere, HTTP & HTTPS)
function sha256Words(ascii) {
    function rightRotate(value, amount) { return (value >>> amount) | (value << (32 - amount)); }
    let i, j;
    const words = [];
    const asciiBitLength = ascii.length * 8;
    const hash = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
    const k = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
        0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
        0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
        0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
        0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
        0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
        0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2
    ];
    words[asciiBitLength >> 5] |= 0x80 << (24 - (asciiBitLength % 32));
    words[(((asciiBitLength + 64) >> 9) << 4) + 15] = asciiBitLength;
    for (i = 0; i < ascii.length; i++) { words[i >> 2] |= ascii.charCodeAt(i) << (24 - ((i % 4) * 8)); }
    const w = new Array(64);
    for (i = 0; i < words.length; i += 16) {
        let a = hash[0], b = hash[1], c = hash[2], d = hash[3];
        let e = hash[4], f = hash[5], g = hash[6], h = hash[7];
        for (j = 0; j < 64; j++) {
            if (j < 16) { w[j] = words[i + j] | 0; }
            else {
                const s0 = rightRotate(w[j - 15], 7) ^ rightRotate(w[j - 15], 18) ^ (w[j - 15] >>> 3);
                const s1 = rightRotate(w[j - 2], 17) ^ rightRotate(w[j - 2], 19) ^ (w[j - 2] >>> 10);
                w[j] = (w[j - 16] + s0 + w[j - 7] + s1) | 0;
            }
            const ch = (e & f) ^ (~e & g);
            const maj = (a & b) ^ (a & c) ^ (b & c);
            const temp1 = (h + (rightRotate(e, 6) ^ rightRotate(e, 11) ^ rightRotate(e, 25)) + ch + k[j] + w[j]) | 0;
            const temp2 = ((rightRotate(a, 2) ^ rightRotate(a, 13) ^ rightRotate(a, 22)) + maj) | 0;
            h = g; g = f; f = e; e = (d + temp1) | 0; d = c; c = b; b = a; a = (temp1 + temp2) | 0;
        }
        hash[0] = (hash[0] + a) | 0; hash[1] = (hash[1] + b) | 0; hash[2] = (hash[2] + c) | 0; hash[3] = (hash[3] + d) | 0;
        hash[4] = (hash[4] + e) | 0; hash[5] = (hash[5] + f) | 0; hash[6] = (hash[6] + g) | 0; hash[7] = (hash[7] + h) | 0;
    }
    return hash;
}

function countLeadingZeroBits(words) {
    let count = 0;
    for (let i = 0; i < words.length; i++) {
        const val = words[i] >>> 0;
        if (val === 0) { count += 32; }
        else { count += Math.clz32(val); break; }
    }
    return count;
}

async function solvePoWAsync(challenge, targetDifficulty) {
    return new Promise((resolve) => {
        let nonce = 0;
        function batch() {
            const limit = nonce + 3000;
            while (nonce < limit) {
                const words = sha256Words(challenge + nonce);
                if (countLeadingZeroBits(words) >= targetDifficulty) {
                    resolve(nonce.toString());
                    return;
                }
                nonce++;
            }
            setTimeout(batch, 0);
        }
        batch();
    });
}

// State
const urlParams = new URLSearchParams(window.location.search);
let token = urlParams.get("t");
let fileEntries = [];
let activeFileIndex = 0;
let selectedFiles = [];
let selectedFile = null;
let copies = 1;
let isColor = false;
let isDuplex = true;
let selectedPaperSize = "A4";
let selectedOrientation = "auto";
let selectedNup = 1;
let countdownTimer = null;

// Active Multi-File Bundle State (Single Queue Tag)
let activeBundleId = null;
let activeBundleTag = null;
let bundleFiles = [];

// CamScanner & Belge Filtresi State
let isImageFile = false;
let selectedImageFilter = "bw_binarize"; // Varsayılan önerilen filtre: S/B Belge Tarama
let selectedRotation = 0;
let selectedCropBox = null; // null veya [left, top, right, bottom]

// Elements
const tokenWarning = document.getElementById("token-warning");
const dropArea = document.getElementById("drop-area");
const fileInput = document.getElementById("file-input");
const fileBadge = document.getElementById("file-badge");
const btnMinus = document.getElementById("btn-minus");
const btnPlus = document.getElementById("btn-plus");
const copiesVal = document.getElementById("copies-val");
const btnColorBw = document.getElementById("btn-color-bw");
const btnColorColor = document.getElementById("btn-color-color");
const btnDuplexSingle = document.getElementById("btn-duplex-single");
const btnDuplexDouble = document.getElementById("btn-duplex-double");
const btnPaperA4 = document.getElementById("btn-paper-a4");
const btnPaperA3 = document.getElementById("btn-paper-a3");
const btnOrientAuto = document.getElementById("btn-orient-auto");
const btnOrientPortrait = document.getElementById("btn-orient-portrait");
const btnOrientLandscape = document.getElementById("btn-orient-landscape");
const btnNup1 = document.getElementById("btn-nup-1");
const btnNup2 = document.getElementById("btn-nup-2");
const btnNup4 = document.getElementById("btn-nup-4");
const pageRangeInput = document.getElementById("page-range-input");
const btnSubmit = document.getElementById("btn-submit");
const defaultSubmitBtnHtml = btnSubmit ? btnSubmit.innerHTML : "Baskıya Gönder";
const uploadView = document.getElementById("upload-view");
const resultView = document.getElementById("result-view");
const tagNumber = document.getElementById("tag-number");
const ttlCountdown = document.getElementById("ttl-countdown");
const btnReset = document.getElementById("btn-reset");
const activeBundleBanner = document.getElementById("active-bundle-banner");
const activeBundleText = document.getElementById("active-bundle-text");
const btnBundleNewOrder = document.getElementById("btn-bundle-new-order");
const fileChipsList = document.getElementById("file-chips-list");
const activeFileBar = document.getElementById("active-file-bar");
const activeFileLabel = document.getElementById("active-file-label");
const btnApplySettingsAll = document.getElementById("btn-apply-settings-all");
const bundleFilesSummary = document.getElementById("bundle-files-summary");
const bundleFilesList = document.getElementById("bundle-files-list");
const btnAddToBundle = document.getElementById("btn-add-to-bundle");
const progressModal = document.getElementById("progress-modal");
const modalStatus = document.getElementById("modal-status");
const modalSub = document.getElementById("modal-sub");

// CamScanner Elements
const camscannerPanel = document.getElementById("camscanner-panel");
const filterButtons = document.querySelectorAll("#filter-toggle-group .toggle-btn");
const btnRotateImg = document.getElementById("btn-rotate-img");
const rotateAngleBadge = document.getElementById("rotate-angle-badge");
const btnCropOpen = document.getElementById("btn-crop-open");
const cropStatusBadge = document.getElementById("crop-status-badge");

// Crop Modal Elements
const cropModal = document.getElementById("crop-modal");
const btnCropClose = document.getElementById("btn-crop-close");
const cropTargetImg = document.getElementById("crop-target-img");
const cropOverlayBox = document.getElementById("crop-overlay-box");
const cropSliderL = document.getElementById("crop-slider-l");
const cropSliderT = document.getElementById("crop-slider-t");
const cropSliderR = document.getElementById("crop-slider-r");
const cropSliderB = document.getElementById("crop-slider-b");
const cropValL = document.getElementById("crop-val-l");
const cropValT = document.getElementById("crop-val-t");
const cropValR = document.getElementById("crop-val-r");
const cropValB = document.getElementById("crop-val-b");
const btnCropReset = document.getElementById("btn-crop-reset");
const btnCropApply = document.getElementById("btn-crop-apply");
const btnPresetFull = document.getElementById("btn-preset-full");
const btnPresetM5 = document.getElementById("btn-preset-m5");
const btnPresetM10 = document.getElementById("btn-preset-m10");

// Preview Elements
let previewDebounceTimer = null;
let previewAbortController = null;
let applyAllFeedbackTimer = null;
const previewSection = document.getElementById("preview-section");
const previewSummaryBadge = document.getElementById("preview-summary-badge");
const previewGallery = document.getElementById("preview-gallery");
const btnRefreshPreview = document.getElementById("btn-refresh-preview");
const previewZoomModal = document.getElementById("preview-zoom-modal");
const zoomImg = document.getElementById("zoom-img");
const zoomCaption = document.getElementById("zoom-caption");
const btnCloseZoom = document.getElementById("btn-close-zoom");

// NLP Elements
const nlpCommandInput = document.getElementById("nlp-command-input");
const btnNlpApply = document.getElementById("btn-nlp-apply");
const nlpClarificationBox = document.getElementById("nlp-clarification-box");
const nlpStatusBadge = document.getElementById("nlp-status-badge");
const nlpEngineBadge = document.getElementById("nlp-engine-badge");
const nlpChips = document.querySelectorAll(".nlp-chip");
let nlpClarifyCandidateIndices = new Set();

// =========================================================================
// Per-File State Helpers
// =========================================================================
function escapeHtml(str) {
    return String(str || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
}

function isImageFileObj(file) {
    return Boolean(file && (
        (file.type && file.type.startsWith("image/")) ||
        /\.(jpe?g|png|webp|bmp|tiff?)$/i.test(file.name)
    ));
}

function createDefaultFileSettings() {
    return {
        color: false,
        duplex: true,
        copies: 1,
        pageRangeMode: "all",
        pageRangeValue: "",
        paperSize: "A4",
        orientation: "auto",
        nup: 1,
        imageFilter: "bw_binarize",
        rotation: 0,
        cropBox: null,
        nlpPrompt: "",
        nlpStatusText: "",
        nlpStatusError: false
    };
}

function getActiveFileEntry() {
    if (!fileEntries || fileEntries.length === 0) return null;
    if (activeFileIndex < 0 || activeFileIndex >= fileEntries.length) {
        activeFileIndex = 0;
    }
    return fileEntries[activeFileIndex];
}

function parsePageRangeState(rawVal) {
    const trimmed = String(rawVal || "").trim();
    const lower = trimmed.toLowerCase();
    if (!trimmed || lower === "all") {
        return { pageRangeMode: "all", pageRangeValue: "" };
    }
    if (lower === "odd" || lower === "even") {
        return { pageRangeMode: lower, pageRangeValue: "" };
    }
    return { pageRangeMode: "custom", pageRangeValue: trimmed };
}

function getEffectivePageRange(settings) {
    if (!settings) return "all";
    if (settings.pageRangeMode === "custom") {
        return (settings.pageRangeValue || "").trim() || "all";
    }
    if (settings.pageRangeMode === "odd" || settings.pageRangeMode === "even") {
        return settings.pageRangeMode;
    }
    return "all";
}

function formatFileSettingsBadge(settings) {
    if (!settings) return "S/B • Çift • 1x";
    const colorLabel = settings.color ? "Renkli" : "S/B";
    const duplexLabel = settings.duplex ? "Çift" : "Tek";
    const copiesLabel = `${settings.copies || 1}x`;
    const parts = [colorLabel, duplexLabel, copiesLabel];
    const rangeVal = getEffectivePageRange(settings);
    if (rangeVal && rangeVal !== "all") {
        if (rangeVal === "odd") parts.push("Tek Syf");
        else if (rangeVal === "even") parts.push("Çift Syf");
        else parts.push(`Syf ${rangeVal}`);
    }
    if (settings.paperSize && settings.paperSize !== "A4") {
        parts.push(settings.paperSize);
    }
    if (settings.nup && settings.nup !== 1) {
        parts.push(`${settings.nup}-up`);
    }
    if (settings.rotation && Number(settings.rotation) !== 0) {
        parts.push(`${settings.rotation}°`);
    }
    return parts.join(" · ");
}

function syncControlsToActiveEntry() {
    const entry = getActiveFileEntry();
    if (!entry) return;
    const s = entry.settings;
    s.color = Boolean(isColor);
    s.duplex = Boolean(isDuplex);
    s.copies = Math.max(1, Math.min(99, parseInt(copies, 10) || 1));
    const rangeState = parsePageRangeState(pageRangeInput ? pageRangeInput.value : "all");
    s.pageRangeMode = rangeState.pageRangeMode;
    s.pageRangeValue = rangeState.pageRangeValue;
    s.paperSize = selectedPaperSize === "A3" ? "A3" : "A4";
    s.orientation = ["auto", "portrait", "landscape"].includes(selectedOrientation) ? selectedOrientation : "auto";
    s.nup = [1, 2, 4].includes(selectedNup) ? selectedNup : 1;
    s.nlpPrompt = nlpCommandInput ? nlpCommandInput.value : (s.nlpPrompt || "");
    if (isImageFileObj(entry.file)) {
        s.imageFilter = selectedImageFilter || "bw_binarize";
        s.rotation = selectedRotation || 0;
        s.cropBox = selectedCropBox ? [...selectedCropBox] : null;
    }
}

function applyEntryToControls(entry) {
    const s = entry ? entry.settings : createDefaultFileSettings();

    copies = Math.max(1, Math.min(99, parseInt(s.copies, 10) || 1));
    if (copiesVal) copiesVal.textContent = String(copies);

    isColor = Boolean(s.color);
    if (btnColorColor) btnColorColor.classList.toggle("active", isColor);
    if (btnColorBw) btnColorBw.classList.toggle("active", !isColor);

    isDuplex = Boolean(s.duplex);
    if (btnDuplexDouble) btnDuplexDouble.classList.toggle("active", isDuplex);
    if (btnDuplexSingle) btnDuplexSingle.classList.toggle("active", !isDuplex);

    selectedPaperSize = s.paperSize === "A3" ? "A3" : "A4";
    if (btnPaperA4) btnPaperA4.classList.toggle("active", selectedPaperSize === "A4");
    if (btnPaperA3) btnPaperA3.classList.toggle("active", selectedPaperSize === "A3");

    selectedOrientation = ["auto", "portrait", "landscape"].includes(s.orientation) ? s.orientation : "auto";
    if (btnOrientAuto) btnOrientAuto.classList.toggle("active", selectedOrientation === "auto");
    if (btnOrientPortrait) btnOrientPortrait.classList.toggle("active", selectedOrientation === "portrait");
    if (btnOrientLandscape) btnOrientLandscape.classList.toggle("active", selectedOrientation === "landscape");

    selectedNup = [1, 2, 4].includes(s.nup) ? s.nup : 1;
    if (btnNup1) btnNup1.classList.toggle("active", selectedNup === 1);
    if (btnNup2) btnNup2.classList.toggle("active", selectedNup === 2);
    if (btnNup4) btnNup4.classList.toggle("active", selectedNup === 4);

    if (pageRangeInput) {
        pageRangeInput.value = s.pageRangeMode === "custom"
            ? (s.pageRangeValue || "")
            : (s.pageRangeMode || "all");
    }
    syncPageRangeQuickBar();

    if (nlpCommandInput) {
        nlpCommandInput.value = s.nlpPrompt || "";
    }
    if (nlpStatusBadge) {
        if (s.nlpStatusText) {
            nlpStatusBadge.textContent = s.nlpStatusText;
            nlpStatusBadge.classList.toggle("error", Boolean(s.nlpStatusError));
            nlpStatusBadge.style.display = "block";
        } else {
            nlpStatusBadge.style.display = "none";
            nlpStatusBadge.textContent = "";
            nlpStatusBadge.classList.remove("error");
        }
    }
    if (nlpEngineBadge) nlpEngineBadge.textContent = "✨ Akıllı Asistan";

    isImageFile = Boolean(entry && isImageFileObj(entry.file));
    if (isImageFile) {
        selectedImageFilter = s.imageFilter || "bw_binarize";
        selectedRotation = s.rotation || 0;
        selectedCropBox = s.cropBox ? [...s.cropBox] : null;
        if (camscannerPanel) camscannerPanel.style.display = "block";
    } else {
        selectedImageFilter = "bw_binarize";
        selectedRotation = 0;
        selectedCropBox = null;
        if (camscannerPanel) camscannerPanel.style.display = "none";
    }

    if (filterButtons) {
        filterButtons.forEach(b => {
            b.classList.toggle("active", (b.dataset.filter || "bw_binarize") === selectedImageFilter);
        });
    }
    if (rotateAngleBadge) rotateAngleBadge.textContent = `${selectedRotation}°`;
    if (cropStatusBadge) cropStatusBadge.textContent = selectedCropBox ? "Kırpıldı" : "Tam";
}

function updateActiveChipBadge() {
    const entry = getActiveFileEntry();
    if (!entry || !fileChipsList) return;
    const activeChip = fileChipsList.querySelector(`.file-chip[data-index="${activeFileIndex}"]`);
    if (activeChip) {
        const metaEl = activeChip.querySelector(".file-chip-meta");
        if (metaEl) metaEl.textContent = formatFileSettingsBadge(entry.settings);
    }
}

function restoreSubmitButton() {
    if (!btnSubmit) return;
    btnSubmit.innerHTML = defaultSubmitBtnHtml;
    btnSubmit.disabled = fileEntries.length === 0;
}

// =========================================================================
// Zoom Modal & Preview
// =========================================================================
function openZoomModal(imgSrc, caption) {
    if (previewZoomModal && zoomImg) {
        zoomImg.src = imgSrc;
        if (zoomCaption) zoomCaption.textContent = caption;
        previewZoomModal.style.display = "flex";
    }
}

if (btnCloseZoom) {
    btnCloseZoom.addEventListener("click", () => {
        if (previewZoomModal) previewZoomModal.style.display = "none";
    });
}
if (previewZoomModal) {
    previewZoomModal.addEventListener("click", (e) => {
        if (e.target === previewZoomModal) {
            previewZoomModal.style.display = "none";
        }
    });
}

async function fetchPreview() {
    const activeEntry = getActiveFileEntry();
    if (!activeEntry) {
        if (previewSection) previewSection.style.display = "none";
        return;
    }

    syncControlsToActiveEntry();
    const targetFile = activeEntry.file;

    if (previewAbortController) {
        previewAbortController.abort();
    }
    previewAbortController = new AbortController();
    const currentSignal = previewAbortController.signal;

    if (previewSection) previewSection.style.display = "block";
    if (previewSummaryBadge) {
        previewSummaryBadge.textContent = fileEntries.length > 1
            ? `${targetFile.name}: Önizleme hazırlanıyor...`
            : "Önizleme hazırlanıyor...";
    }

    try {
        if (token) {
            await refreshMobileTokenIfNeeded();
        }
        if (currentSignal.aborted || getActiveFileEntry()?.file !== targetFile) return;

        const formData = new FormData();
        formData.append("file", targetFile);
        formData.append("token", token || "");
        formData.append("color", isColor);
        formData.append("duplex", isDuplex);
        formData.append("page_range", getEffectivePageRange(activeEntry.settings));
        formData.append("paper_size", selectedPaperSize);
        formData.append("orientation", selectedOrientation);
        formData.append("nup", String(selectedNup));
        formData.append("max_preview_pages", "6");
        if (isImageFile) {
            formData.append("image_filter", selectedImageFilter);
            formData.append("rotation", String(selectedRotation));
            if (selectedCropBox) {
                formData.append("crop_box", JSON.stringify(selectedCropBox));
            }
        }

        const res = await fetch("/api/preview", {
            method: "POST",
            body: formData,
            signal: currentSignal,
        });
        if (currentSignal.aborted || getActiveFileEntry()?.file !== targetFile) return;

        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || "Önizleme alınamadı");
        }

        const data = await res.json();
        if (currentSignal.aborted || getActiveFileEntry()?.file !== targetFile) return;
        const totalDocPages = data.total_document_pages || data.total_sheets;
        const totalSheets = data.total_sheets;
        const totalFaces = data.total_faces || (isDuplex ? totalSheets * 2 : totalSheets);
        const colP = data.color_pages || 0;
        const bwP = data.bw_pages || 0;

        let breakdown = "";
        if (colP > 0 && bwP > 0) {
            breakdown = ` (${colP} Renkli + ${bwP} S/B)`;
        } else if (colP > 0) {
            breakdown = " (Tümü Renkli)";
        } else {
            breakdown = " (Tümü S/B)";
        }

        const filePrefix = fileEntries.length > 1
            ? `[${activeFileIndex + 1}/${fileEntries.length} • ${targetFile.name}] `
            : "";
        const summaryText = `${filePrefix}${totalDocPages} Syf → ${totalSheets} Yaprak${isDuplex ? ` (${totalFaces} Yüz)` : ""}${breakdown}`;
        if (previewSummaryBadge) previewSummaryBadge.textContent = summaryText;

        if (previewGallery) {
            previewGallery.innerHTML = "";
            const previews = data.previews || [];
            if (previews.length === 0) {
                previewGallery.innerHTML = `<div style="font-family:'JetBrains Mono',monospace;font-size:0.75rem;color:var(--text-muted);padding:0.5rem;">Önizleme bulunamadı.</div>`;
            } else {
                previews.forEach((p) => {
                    const card = document.createElement("div");
                    card.className = "preview-card";
                    const faceLabel = isDuplex ? `Yüz ${p.sheet_number} / ${totalFaces}` : `Yaprak ${p.sheet_number} / ${totalSheets}`;
                    card.title = `Büyütmek için dokunun: ${faceLabel}`;
                    card.innerHTML = `
                        <img src="data:image/png;base64,${p.image_base64}" alt="${faceLabel}">
                        <span class="preview-card-label">${faceLabel}</span>
                    `;
                    card.addEventListener("click", () => {
                        openZoomModal(`data:image/png;base64,${p.image_base64}`, faceLabel);
                    });
                    previewGallery.appendChild(card);
                });
            }
        }
    } catch (err) {
        if (err.name === "AbortError") return;
        console.warn("Preview error:", err);
        if (getActiveFileEntry()?.file === targetFile && previewSummaryBadge) {
            previewSummaryBadge.textContent = "Önizleme alınamadı";
        }
    }
}

function schedulePreview() {
    if (previewDebounceTimer) clearTimeout(previewDebounceTimer);
    if (previewAbortController) {
        previewAbortController.abort();
        previewAbortController = null;
    }
    previewDebounceTimer = setTimeout(fetchPreview, 350);
}

if (btnRefreshPreview) {
    btnRefreshPreview.addEventListener("click", fetchPreview);
}

if (!token) {
    tokenWarning.style.display = "block";
}

// Auto-refresh dynamic token periodically if initially provided
async function refreshMobileTokenIfNeeded() {
    if (!token) return;
    try {
        const res = await fetch(`/api/kiosk/qr?_=${Date.now()}`, {
            cache: "no-store",
            headers: { "Cache-Control": "no-cache" }
        });
        if (res.ok) {
            const qrData = await res.json();
            if (qrData && qrData.token) {
                token = qrData.token;
            }
        }
    } catch (err) {
        console.warn("Mobile token refresh error:", err);
    }
}

if (token) {
    setInterval(refreshMobileTokenIfNeeded, 30000);
}

function updateBundleUI() {
    if (activeBundleId && activeBundleTag) {
        if (activeBundleBanner) activeBundleBanner.style.display = "flex";
        if (activeBundleText) {
            activeBundleText.textContent = `Aktif Sepet: ${activeBundleTag} • ${bundleFiles.length} dosya eklendi`;
        }
        if (btnAddToBundle) {
            btnAddToBundle.style.display = "flex";
            btnAddToBundle.textContent = `+ Aynı Sıra Numarasına Dosya Ekle (${activeBundleTag})`;
        }
    } else {
        if (activeBundleBanner) activeBundleBanner.style.display = "none";
        if (btnAddToBundle) btnAddToBundle.style.display = "none";
    }

    if (bundleFilesSummary && bundleFilesList) {
        bundleFilesList.innerHTML = "";
        if (bundleFiles.length > 0) {
            bundleFiles.forEach((item) => {
                const li = document.createElement("li");
                li.className = "bundle-file-item";

                const nameSpan = document.createElement("span");
                nameSpan.className = "bundle-file-name";
                nameSpan.textContent = item.filename;

                const pagesSpan = document.createElement("span");
                pagesSpan.className = "bundle-file-pages";
                pagesSpan.textContent = item.pages > 0 ? `${item.pages} syf` : "Alındı";

                li.appendChild(nameSpan);
                li.appendChild(pagesSpan);
                bundleFilesList.appendChild(li);
            });
            bundleFilesSummary.style.display = "block";
        } else {
            bundleFilesSummary.style.display = "none";
        }
    }
}

// =========================================================================
// File Selection, Chips & Active File Switching
// =========================================================================
dropArea.addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", (e) => {
    if (e.target.files && e.target.files.length > 0) {
        handleFiles(e.target.files);
        e.target.value = "";
    }
});

["dragenter", "dragover"].forEach(name => {
    dropArea.addEventListener(name, (e) => {
        e.preventDefault();
        dropArea.classList.add("dragover");
    });
});

["dragleave", "drop"].forEach(name => {
    dropArea.addEventListener(name, (e) => {
        e.preventDefault();
        dropArea.classList.remove("dragover");
    });
});

dropArea.addEventListener("drop", (e) => {
    if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length > 0) {
        handleFiles(e.dataTransfer.files);
    }
});

function renderFileChips() {
    if (!fileChipsList) return;
    fileChipsList.innerHTML = "";
    fileEntries.forEach((entry, idx) => {
        const file = entry.file;
        const isActive = idx === activeFileIndex;
        const isHighlighted = nlpClarifyCandidateIndices.has(idx);
        const chip = document.createElement("div");
        chip.className = "file-chip" + (isActive ? " active" : "") + (isHighlighted ? " clarify-highlight" : "");
        chip.dataset.index = String(idx);
        chip.setAttribute("role", "tab");
        chip.setAttribute("aria-selected", isActive ? "true" : "false");
        chip.setAttribute("tabindex", "0");

        const sizeMb = (file.size / (1024 * 1024)).toFixed(2);
        const safeName = escapeHtml(file.name);
        const safeBadge = escapeHtml(formatFileSettingsBadge(entry.settings));

        chip.innerHTML = `
            <div class="file-chip-main">
                <div class="file-chip-top">
                    <span class="file-chip-index">#${idx + 1}</span>
                    <span class="file-chip-name" title="${safeName}">${safeName}</span>
                    <span class="file-chip-size">${sizeMb} MB</span>
                </div>
                <span class="file-chip-meta">${safeBadge}</span>
            </div>
            <button type="button" class="file-chip-remove" aria-label="${safeName} dosyasını kaldır">&times;</button>
        `;

        chip.addEventListener("click", () => {
            selectFileEntry(idx);
        });
        chip.addEventListener("keydown", (ev) => {
            if (ev.key === "Enter" || ev.key === " ") {
                ev.preventDefault();
                selectFileEntry(idx);
            }
        });

        const removeBtn = chip.querySelector(".file-chip-remove");
        if (removeBtn) {
            removeBtn.addEventListener("click", (ev) => {
                ev.stopPropagation();
                removeFileEntry(idx);
            });
        }

        fileChipsList.appendChild(chip);
    });
    fileChipsList.style.display = fileEntries.length > 0 ? "flex" : "none";
}

function updateActiveFileBar() {
    const activeEntry = getActiveFileEntry();
    if (!activeFileBar) return;
    if (!activeEntry) {
        activeFileBar.style.display = "none";
        if (btnApplySettingsAll) btnApplySettingsAll.style.display = "none";
        return;
    }
    activeFileBar.style.display = "flex";
    if (activeFileLabel) {
        activeFileLabel.textContent = fileEntries.length > 1
            ? `Düzenlenen (${activeFileIndex + 1}/${fileEntries.length}): ${activeEntry.file.name}`
            : `Düzenlenen: ${activeEntry.file.name}`;
        activeFileLabel.title = activeEntry.file.name;
    }
    if (btnApplySettingsAll) {
        btnApplySettingsAll.style.display = fileEntries.length >= 2 ? "inline-flex" : "none";
    }
}

function selectFileEntry(index) {
    if (index < 0 || index >= fileEntries.length) return;
    if (index === activeFileIndex) return;
    syncControlsToActiveEntry();
    activeFileIndex = index;
    const activeEntry = getActiveFileEntry();
    selectedFile = activeEntry ? activeEntry.file : null;
    applyEntryToControls(activeEntry);
    renderFileChips();
    updateActiveFileBar();
    if (previewDebounceTimer) {
        clearTimeout(previewDebounceTimer);
        previewDebounceTimer = null;
    }
    fetchPreview();
}

function removeFileEntry(index) {
    if (index < 0 || index >= fileEntries.length) return;
    if (typeof clearNlpClarification === "function") {
        clearNlpClarification();
    }
    syncControlsToActiveEntry();
    const wasActive = index === activeFileIndex;
    fileEntries.splice(index, 1);

    if (fileEntries.length === 0) {
        activeFileIndex = 0;
        applyEntryToControls(null);
        syncSelectedFilesUI({ triggerPreview: false });
        return;
    }

    if (index < activeFileIndex) {
        activeFileIndex--;
    } else if (activeFileIndex >= fileEntries.length) {
        activeFileIndex = fileEntries.length - 1;
    }

    const activeEntry = getActiveFileEntry();
    applyEntryToControls(activeEntry);
    syncSelectedFilesUI({ triggerPreview: wasActive, immediatePreview: wasActive });
}

function syncSelectedFilesUI(options = {}) {
    const { triggerPreview = true, immediatePreview = false } = options;
    selectedFiles = fileEntries.map((entry) => entry.file);

    if (fileEntries.length === 0) {
        selectedFile = null;
        isImageFile = false;
        if (camscannerPanel) camscannerPanel.style.display = "none";
        if (fileBadge) {
            fileBadge.style.display = "none";
            fileBadge.textContent = "";
        }
        if (fileChipsList) {
            fileChipsList.style.display = "none";
            fileChipsList.innerHTML = "";
        }
        if (activeFileBar) activeFileBar.style.display = "none";
        if (btnApplySettingsAll) btnApplySettingsAll.style.display = "none";
        if (previewDebounceTimer) clearTimeout(previewDebounceTimer);
        if (previewAbortController) {
            previewAbortController.abort();
            previewAbortController = null;
        }
        if (previewSection) previewSection.style.display = "none";
        if (previewGallery) previewGallery.innerHTML = "";
        btnSubmit.disabled = true;
        return;
    }

    const activeEntry = getActiveFileEntry();
    selectedFile = activeEntry ? activeEntry.file : null;
    const totalBytes = fileEntries.reduce((acc, entry) => acc + entry.file.size, 0);
    const totalMb = (totalBytes / (1024 * 1024)).toFixed(1);

    if (fileEntries.length > 1) {
        fileBadge.textContent = `${fileEntries.length} dosya seçildi (Toplam: ${totalMb} MB)`;
    } else {
        const singleMb = (fileEntries[0].file.size / (1024 * 1024)).toFixed(2);
        fileBadge.textContent = `${fileEntries[0].file.name} (${singleMb} MB)`;
    }
    fileBadge.style.display = "block";

    renderFileChips();
    updateActiveFileBar();

    btnSubmit.disabled = false;
    if (triggerPreview) {
        if (immediatePreview) {
            if (previewDebounceTimer) {
                clearTimeout(previewDebounceTimer);
                previewDebounceTimer = null;
            }
            fetchPreview();
        } else {
            schedulePreview();
        }
    }
}

function handleFiles(files) {
    const incoming = Array.from(files || []);
    if (incoming.length === 0) return;
    const wasEmpty = fileEntries.length === 0;
    if (!wasEmpty) {
        syncControlsToActiveEntry();
    }
    let addedCount = 0;
    incoming.forEach((file) => {
        const exists = fileEntries.some(
            (entry) =>
                entry.file.name === file.name &&
                entry.file.size === file.size &&
                entry.file.lastModified === file.lastModified
        );
        if (!exists) {
            fileEntries.push({
                file,
                settings: createDefaultFileSettings()
            });
            addedCount++;
        }
    });
    if (wasEmpty && fileEntries.length > 0) {
        activeFileIndex = 0;
        applyEntryToControls(fileEntries[0]);
        syncSelectedFilesUI({ triggerPreview: true, immediatePreview: true });
    } else if (addedCount > 0) {
        syncSelectedFilesUI({ triggerPreview: false });
    }
}

if (btnApplySettingsAll) {
    btnApplySettingsAll.addEventListener("click", () => {
        if (fileEntries.length < 2) return;
        syncControlsToActiveEntry();
        const activeEntry = getActiveFileEntry();
        if (!activeEntry) return;
        const src = activeEntry.settings;
        fileEntries.forEach((entry, idx) => {
            if (idx === activeFileIndex) return;
            entry.settings.color = src.color;
            entry.settings.duplex = src.duplex;
            entry.settings.copies = src.copies;
            entry.settings.pageRangeMode = src.pageRangeMode;
            entry.settings.pageRangeValue = src.pageRangeValue;
            entry.settings.paperSize = src.paperSize;
            entry.settings.orientation = src.orientation;
            entry.settings.nup = src.nup;
        });
        renderFileChips();
        btnApplySettingsAll.textContent = "Tümüne Uygulandı";
        if (applyAllFeedbackTimer) clearTimeout(applyAllFeedbackTimer);
        applyAllFeedbackTimer = setTimeout(() => {
            if (btnApplySettingsAll) btnApplySettingsAll.textContent = "Tümüne Uygula";
        }, 1500);
    });
}

// =========================================================================
// Print Control Listeners
// =========================================================================
// Stepper
btnMinus.addEventListener("click", () => {
    if (copies > 1) {
        copies--;
        copiesVal.textContent = copies;
        syncControlsToActiveEntry();
        updateActiveChipBadge();
    }
});
btnPlus.addEventListener("click", () => {
    if (copies < 99) {
        copies++;
        copiesVal.textContent = copies;
        syncControlsToActiveEntry();
        updateActiveChipBadge();
    }
});

// Page range input auto preview & validation (all, odd, even, numeric ranges)
const rangePresetBtns = document.querySelectorAll(".btn-range-preset");

function isValidPageRange(val) {
    const clean = String(val || "").trim().toLowerCase();
    if (!clean || clean === "all" || clean === "odd" || clean === "even") return true;
    return /^\d+(\s*-\s*\d+)?(\s*,\s*\d+(\s*-\s*\d+)?)*$/.test(clean);
}

function syncPageRangeQuickBar() {
    const val = (pageRangeInput.value || "").trim().toLowerCase() || "all";
    if (isValidPageRange(val)) {
        pageRangeInput.classList.remove("input-invalid");
    } else {
        pageRangeInput.classList.add("input-invalid");
    }
    rangePresetBtns.forEach(btn => {
        if (btn.dataset.range === val) btn.classList.add("active");
        else btn.classList.remove("active");
    });
}

rangePresetBtns.forEach(btn => {
    btn.addEventListener("click", () => {
        const targetRange = btn.dataset.range || "all";
        pageRangeInput.value = targetRange;
        syncPageRangeQuickBar();
        syncControlsToActiveEntry();
        updateActiveChipBadge();
        schedulePreview();
    });
});

pageRangeInput.addEventListener("input", () => {
    syncPageRangeQuickBar();
    syncControlsToActiveEntry();
    updateActiveChipBadge();
    schedulePreview();
});

const updatePreview = schedulePreview;
window.updatePreview = schedulePreview;

// =========================================================================
// Doğal Dil Baskı Terminali (NLP Print Console -> POST /api/smart/nlp-parse)
// =========================================================================
function clearNlpClarification() {
    nlpClarifyCandidateIndices.clear();
    if (nlpClarificationBox) {
        nlpClarificationBox.style.display = "none";
        nlpClarificationBox.innerHTML = "";
    }
    if (fileChipsList) {
        fileChipsList.querySelectorAll(".file-chip.clarify-highlight").forEach((el) => {
            el.classList.remove("clarify-highlight");
        });
    }
}

function buildNlpFilesPayload() {
    if (!fileEntries || fileEntries.length === 0) return [];
    return fileEntries.map((entry, idx) => {
        const s = entry.settings || createDefaultFileSettings();
        const isImg = isImageFileObj(entry.file);
        return {
            index: idx,
            id: null,
            filename: entry.file ? entry.file.name : `dosya_${idx + 1}`,
            is_image: isImg,
            current_settings: {
                copies: Math.max(1, Math.min(99, parseInt(s.copies, 10) || 1)),
                color: Boolean(s.color),
                duplex: Boolean(s.duplex),
                page_range: getEffectivePageRange(s),
                orientation: s.orientation || "auto",
                paper_size: s.paperSize === "A3" ? "A3" : "A4",
                nup: [1, 2, 4].includes(Number(s.nup)) ? Number(s.nup) : 1,
                rotation: isImg ? (Number(s.rotation) || 0) : 0,
                image_filter: isImg ? (s.imageFilter || "bw_binarize") : "original"
            }
        };
    });
}

function applySparseSettingsToMobileEntry(entry, delta) {
    if (!entry || !entry.settings || !delta || typeof delta !== "object") return false;
    const s = entry.settings;
    const isImg = isImageFileObj(entry.file);
    let mutated = false;

    if (typeof delta.copies === "number" && !isNaN(delta.copies)) {
        s.copies = Math.max(1, Math.min(99, Math.round(delta.copies)));
        mutated = true;
    }
    if (typeof delta.color === "boolean") {
        s.color = delta.color;
        mutated = true;
    }
    if (typeof delta.duplex === "boolean") {
        s.duplex = delta.duplex;
        mutated = true;
    }
    if (typeof delta.page_range === "string" && delta.page_range.trim()) {
        const rangeState = parsePageRangeState(delta.page_range.trim());
        s.pageRangeMode = rangeState.pageRangeMode;
        s.pageRangeValue = rangeState.pageRangeValue;
        mutated = true;
    }
    if (typeof delta.orientation === "string") {
        const orient = delta.orientation.trim().toLowerCase();
        if (orient === "auto" || orient === "portrait" || orient === "landscape") {
            s.orientation = orient;
            mutated = true;
        }
    }
    if (typeof delta.paper_size === "string") {
        const ps = delta.paper_size.trim().toUpperCase();
        if (ps === "A3" || ps === "A4") {
            s.paperSize = ps;
            mutated = true;
        }
    }
    if (delta.nup !== undefined && delta.nup !== null) {
        const n = parseInt(delta.nup, 10);
        if (n === 1 || n === 2 || n === 4) {
            s.nup = n;
            mutated = true;
        }
    }
    if (isImg && delta.rotation !== undefined && delta.rotation !== null) {
        const rawRot = parseInt(delta.rotation, 10);
        if (!isNaN(rawRot)) {
            const normRot = ((rawRot % 360) + 360) % 360;
            if (normRot === 0 || normRot === 90 || normRot === 180 || normRot === 270) {
                s.rotation = normRot;
                mutated = true;
            }
        }
    }
    if (isImg && typeof delta.image_filter === "string") {
        const flt = delta.image_filter.trim().toLowerCase();
        if (flt === "original" || flt === "bw_binarize" || flt === "grayscale" || flt === "color_enhanced") {
            s.imageFilter = flt;
            mutated = true;
        }
    }
    return mutated;
}

function formatNlpDeltaSummary(delta) {
    if (!delta || typeof delta !== "object") return "Güncellendi";
    const parts = [];
    if (typeof delta.copies === "number" && !isNaN(delta.copies)) {
        parts.push(`${Math.max(1, Math.min(99, Math.round(delta.copies)))} kopya`);
    }
    if (typeof delta.color === "boolean") {
        parts.push(delta.color ? "Renkli" : "S/B");
    }
    if (typeof delta.duplex === "boolean") {
        parts.push(delta.duplex ? "Arkalı Önlü" : "Tek Yüz");
    }
    if (typeof delta.paper_size === "string" && delta.paper_size.trim()) {
        parts.push(delta.paper_size.trim().toUpperCase());
    }
    if (delta.nup !== undefined && delta.nup !== null) {
        const n = parseInt(delta.nup, 10);
        if (n === 1 || n === 2 || n === 4) parts.push(`${n}-up`);
    }
    if (typeof delta.page_range === "string" && delta.page_range.trim()) {
        const r = delta.page_range.trim().toLowerCase();
        if (r === "all") parts.push("Tümü");
        else if (r === "odd") parts.push("Tek Syf");
        else if (r === "even") parts.push("Çift Syf");
        else parts.push(`Syf ${delta.page_range.trim()}`);
    }
    if (typeof delta.orientation === "string" && delta.orientation.trim()) {
        const o = delta.orientation.trim().toLowerCase();
        if (o === "portrait") parts.push("Dikey");
        else if (o === "landscape") parts.push("Yatay");
        else if (o === "auto") parts.push("Otomatik");
    }
    if (delta.rotation !== undefined && delta.rotation !== null) {
        const rot = ((parseInt(delta.rotation, 10) || 0) % 360 + 360) % 360;
        parts.push(`${rot}°`);
    }
    if (typeof delta.image_filter === "string" && delta.image_filter.trim()) {
        const filterMap = {
            original: "Orijinal",
            bw_binarize: "S/B Tarama",
            grayscale: "Gri Ton",
            color_enhanced: "Canlı Renkli"
        };
        const label = filterMap[delta.image_filter.trim().toLowerCase()];
        if (label) parts.push(label);
    }
    return parts.length > 0 ? parts.join(" · ") : "Güncellendi";
}

function showMobileNlpStatusBadge(text, isError = false) {
    if (!nlpStatusBadge) return;
    nlpStatusBadge.classList.toggle("error", Boolean(isError));
    nlpStatusBadge.textContent = text;
    nlpStatusBadge.style.display = "block";
}

function renderNlpClarification(clarification) {
    clearNlpClarification();
    if (!clarification || typeof clarification !== "object") return;
    const candidates = Array.isArray(clarification.candidates) ? clarification.candidates : [];
    candidates.forEach((cand) => {
        const idx = parseInt(cand.index, 10);
        if (!isNaN(idx) && idx >= 0 && idx < fileEntries.length) {
            nlpClarifyCandidateIndices.add(idx);
        }
    });
    renderFileChips();

    if (!nlpClarificationBox) return;
    const messageText = clarification.message || "Birden fazla dosya eşleşti. Hangi dosyayı kastettiniz?";

    const header = document.createElement("div");
    header.className = "nlp-clarification-header";
    header.innerHTML = `
        <div class="nlp-clarification-title">
            <span class="nlp-clarification-tag">[SECIM]</span>
            <span>${escapeHtml(messageText)}</span>
        </div>
        <button type="button" class="nlp-clarification-cancel">İptal</button>
    `;
    const cancelBtn = header.querySelector(".nlp-clarification-cancel");
    if (cancelBtn) {
        cancelBtn.addEventListener("click", () => {
            clearNlpClarification();
            if (nlpStatusBadge) {
                nlpStatusBadge.style.display = "none";
                nlpStatusBadge.textContent = "";
            }
        });
    }

    const candRow = document.createElement("div");
    candRow.className = "nlp-clarification-candidates";
    candidates.forEach((cand) => {
        const candIdx = parseInt(cand.index, 10);
        if (isNaN(candIdx) || candIdx < 0 || candIdx >= fileEntries.length) return;
        const entry = fileEntries[candIdx];
        const candName = cand.filename || (entry.file ? entry.file.name : `Dosya ${candIdx + 1}`);
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "nlp-clarification-btn";
        btn.textContent = `[${candIdx + 1}] ${candName}`;
        btn.addEventListener("click", () => {
            const pendingDelta = (clarification.pending_settings && typeof clarification.pending_settings === "object")
                ? clarification.pending_settings
                : {};
            applySparseSettingsToMobileEntry(entry, pendingDelta);
            clearNlpClarification();
            const statusText = `[NLP v2] #${candIdx + 1} ${candName}: ${formatNlpDeltaSummary(pendingDelta)}`;
            entry.settings.nlpStatusText = statusText;
            entry.settings.nlpStatusError = false;
            if (candIdx !== activeFileIndex) {
                selectFileEntry(candIdx);
            } else {
                applyEntryToControls(entry);
                renderFileChips();
                updateActiveFileBar();
                schedulePreview();
            }
            if (nlpEngineBadge) nlpEngineBadge.textContent = "[NLP v2]";
            showMobileNlpStatusBadge(statusText, false);
        });
        candRow.appendChild(btn);
    });

    nlpClarificationBox.innerHTML = "";
    nlpClarificationBox.appendChild(header);
    nlpClarificationBox.appendChild(candRow);
    nlpClarificationBox.style.display = "flex";
    showMobileNlpStatusBadge("[NLP v2] Hedef dosya seçimi bekleniyor", false);
}

function applyNlpResponse(data, fallbackActiveIndex = activeFileIndex) {
    if (!data || typeof data !== "object") return;

    if (data.ambiguous && data.clarification) {
        renderNlpClarification(data.clarification);
        return;
    }

    clearNlpClarification();

    if (!fileEntries || fileEntries.length === 0) {
        const dummy = { file: null, settings: createDefaultFileSettings() };
        dummy.settings.copies = copies;
        dummy.settings.color = isColor;
        dummy.settings.duplex = isDuplex;
        const rs = parsePageRangeState(pageRangeInput ? pageRangeInput.value : "all");
        dummy.settings.pageRangeMode = rs.pageRangeMode;
        dummy.settings.pageRangeValue = rs.pageRangeValue;
        dummy.settings.paperSize = selectedPaperSize;
        dummy.settings.orientation = selectedOrientation;
        dummy.settings.nup = selectedNup;
        applySparseSettingsToMobileEntry(dummy, data);
        const statusText = `[NLP v2] ${formatNlpDeltaSummary(data)}`;
        dummy.settings.nlpStatusText = statusText;
        applyEntryToControls(dummy);
        if (nlpEngineBadge) nlpEngineBadge.textContent = "[NLP v2]";
        showMobileNlpStatusBadge(statusText, false);
        return;
    }

    const affectedIndices = new Set();
    const opSummaries = [];
    let unmatchedOpsCount = 0;
    let emptySettingsCount = 0;
    const ops = Array.isArray(data.operations) ? data.operations : [];

    if (ops.length > 0) {
        ops.forEach((op) => {
            if (!op || typeof op !== "object") return;
            const delta = (op.settings && typeof op.settings === "object") ? op.settings : {};
            const indices = Array.isArray(op.target_indices)
                ? op.target_indices.map((v) => parseInt(v, 10)).filter((v) => !isNaN(v) && v >= 0 && v < fileEntries.length)
                : [];
            if (indices.length === 0) {
                unmatchedOpsCount++;
                return;
            }
            if (Object.keys(delta).length === 0) {
                emptySettingsCount++;
                return;
            }
            let opApplied = false;
            indices.forEach((idx) => {
                if (applySparseSettingsToMobileEntry(fileEntries[idx], delta)) {
                    affectedIndices.add(idx);
                    opApplied = true;
                }
            });
            if (opApplied) {
                const targetsLabel = indices.map((i) => `#${i + 1}`).join(",");
                opSummaries.push(`${targetsLabel} ${formatNlpDeltaSummary(delta)}`.trim());
            } else {
                emptySettingsCount++;
            }
        });

        if (affectedIndices.size === 0) {
            const errText = unmatchedOpsCount > 0
                ? "[NLP v2] Eşleşen hedef dosya bulunamadı"
                : "[NLP v2] Uygulanacak ayar değişikliği bulunamadı";
            const activeEntry = getActiveFileEntry();
            if (activeEntry) {
                activeEntry.settings.nlpStatusText = errText;
                activeEntry.settings.nlpStatusError = true;
            }
            if (nlpEngineBadge) nlpEngineBadge.textContent = "[NLP v2]";
            showMobileNlpStatusBadge(errText, true);
            return;
        }
    } else {
        const safeIdx = Math.max(0, Math.min(fileEntries.length - 1, fallbackActiveIndex));
        applySparseSettingsToMobileEntry(fileEntries[safeIdx], data);
        affectedIndices.add(safeIdx);
        opSummaries.push(`#${safeIdx + 1} ${formatNlpDeltaSummary(data)}`);
    }

    const activeWasAffected = affectedIndices.has(activeFileIndex);
    const partialNote = unmatchedOpsCount > 0 ? ` (${unmatchedOpsCount} hedef eşleşmedi)` : "";
    const statusText = ops.length > 0
        ? `[NLP v2] ${opSummaries.length} işlem uygulandı: ${opSummaries.join(" · ")}${partialNote}`
        : `[NLP v2] ${opSummaries[0] || formatNlpDeltaSummary(data)}`;

    const activeEntry = getActiveFileEntry();
    if (activeEntry) {
        activeEntry.settings.nlpStatusText = statusText;
        activeEntry.settings.nlpStatusError = false;
    }

    if (activeWasAffected || ops.length === 0) {
        applyEntryToControls(activeEntry);
        renderFileChips();
        updateActiveFileBar();
        if (nlpEngineBadge) nlpEngineBadge.textContent = "[NLP v2]";
        showMobileNlpStatusBadge(statusText, false);
        schedulePreview();
    } else {
        renderFileChips();
        updateActiveFileBar();
        if (nlpEngineBadge) nlpEngineBadge.textContent = "[NLP v2]";
        showMobileNlpStatusBadge(statusText, false);
    }
}

function applyNlpParsedConfig(data) {
    applyNlpResponse(data, activeFileIndex);
}

async function submitNlpPrompt(rawPrompt) {
    syncControlsToActiveEntry();
    const targetEntry = getActiveFileEntry();
    const sentActiveIndex = fileEntries.length > 0 ? activeFileIndex : 0;
    const promptText = String(rawPrompt !== undefined ? rawPrompt : (nlpCommandInput ? nlpCommandInput.value : "")).trim();

    if (!promptText) {
        if (targetEntry) {
            targetEntry.settings.nlpStatusText = "Lütfen bir baskı komutu yazın";
            targetEntry.settings.nlpStatusError = true;
        }
        showMobileNlpStatusBadge("Lütfen bir baskı komutu yazın", true);
        return;
    }

    clearNlpClarification();

    if (targetEntry) {
        targetEntry.settings.nlpPrompt = promptText;
    }

    if (btnNlpApply) {
        btnNlpApply.disabled = true;
        btnNlpApply.textContent = "İşleniyor...";
    }

    try {
        const reqBody = {
            prompt: promptText,
            job_id: null,
            active_index: sentActiveIndex,
            files: buildNlpFilesPayload()
        };

        const res = await fetch("/api/smart/nlp-parse", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(reqBody)
        });

        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || "Komut çözümlenemedi");
        }

        const parsed = await res.json();
        applyNlpResponse(parsed, sentActiveIndex);
    } catch (err) {
        const errMsg = `Komut hatası: ${err.message}`;
        if (targetEntry) {
            targetEntry.settings.nlpStatusText = errMsg;
            targetEntry.settings.nlpStatusError = true;
        }
        if (!targetEntry || targetEntry === getActiveFileEntry()) {
            showMobileNlpStatusBadge(errMsg, true);
        }
    } finally {
        if (btnNlpApply) {
            btnNlpApply.disabled = false;
            btnNlpApply.textContent = "Uygula";
        }
    }
}

if (btnNlpApply) {
    btnNlpApply.addEventListener("click", () => submitNlpPrompt());
}

if (nlpCommandInput) {
    nlpCommandInput.addEventListener("input", () => {
        const activeEntry = getActiveFileEntry();
        if (activeEntry) {
            activeEntry.settings.nlpPrompt = nlpCommandInput.value;
        }
    });
    nlpCommandInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
            e.preventDefault();
            submitNlpPrompt();
        }
    });
}

nlpChips.forEach(chip => {
    chip.addEventListener("click", () => {
        const p = chip.getAttribute("data-prompt") || "";
        if (nlpCommandInput) nlpCommandInput.value = p;
        const activeEntry = getActiveFileEntry();
        if (activeEntry) {
            activeEntry.settings.nlpPrompt = p;
        }
        submitNlpPrompt(p);
    });
});

// Color toggles
btnColorBw.addEventListener("click", () => {
    isColor = false;
    btnColorBw.classList.add("active");
    btnColorColor.classList.remove("active");
    syncControlsToActiveEntry();
    updateActiveChipBadge();
    schedulePreview();
});
btnColorColor.addEventListener("click", () => {
    isColor = true;
    btnColorColor.classList.add("active");
    btnColorBw.classList.remove("active");
    syncControlsToActiveEntry();
    updateActiveChipBadge();
    schedulePreview();
});

// Duplex toggles
btnDuplexSingle.addEventListener("click", () => {
    isDuplex = false;
    btnDuplexSingle.classList.add("active");
    btnDuplexDouble.classList.remove("active");
    syncControlsToActiveEntry();
    updateActiveChipBadge();
    if (typeof schedulePreview === "function") schedulePreview();
});
btnDuplexDouble.addEventListener("click", () => {
    isDuplex = true;
    btnDuplexDouble.classList.add("active");
    btnDuplexSingle.classList.remove("active");
    syncControlsToActiveEntry();
    updateActiveChipBadge();
    if (typeof schedulePreview === "function") schedulePreview();
});

// Paper Size toggles
btnPaperA4.addEventListener("click", () => {
    selectedPaperSize = "A4";
    btnPaperA4.classList.add("active");
    btnPaperA3.classList.remove("active");
    syncControlsToActiveEntry();
    updateActiveChipBadge();
    schedulePreview();
});
btnPaperA3.addEventListener("click", () => {
    selectedPaperSize = "A3";
    btnPaperA3.classList.add("active");
    btnPaperA4.classList.remove("active");
    syncControlsToActiveEntry();
    updateActiveChipBadge();
    schedulePreview();
});

// Orientation toggles
btnOrientAuto.addEventListener("click", () => {
    selectedOrientation = "auto";
    btnOrientAuto.classList.add("active");
    btnOrientPortrait.classList.remove("active");
    btnOrientLandscape.classList.remove("active");
    syncControlsToActiveEntry();
    updateActiveChipBadge();
    schedulePreview();
});
btnOrientPortrait.addEventListener("click", () => {
    selectedOrientation = "portrait";
    btnOrientPortrait.classList.add("active");
    btnOrientAuto.classList.remove("active");
    btnOrientLandscape.classList.remove("active");
    syncControlsToActiveEntry();
    updateActiveChipBadge();
    schedulePreview();
});
btnOrientLandscape.addEventListener("click", () => {
    selectedOrientation = "landscape";
    btnOrientLandscape.classList.add("active");
    btnOrientAuto.classList.remove("active");
    btnOrientPortrait.classList.remove("active");
    syncControlsToActiveEntry();
    updateActiveChipBadge();
    schedulePreview();
});

// Handout N-up toggles
btnNup1.addEventListener("click", () => {
    selectedNup = 1;
    btnNup1.classList.add("active");
    btnNup2.classList.remove("active");
    btnNup4.classList.remove("active");
    syncControlsToActiveEntry();
    updateActiveChipBadge();
    schedulePreview();
});
btnNup2.addEventListener("click", () => {
    selectedNup = 2;
    btnNup2.classList.add("active");
    btnNup1.classList.remove("active");
    btnNup4.classList.remove("active");
    syncControlsToActiveEntry();
    updateActiveChipBadge();
    schedulePreview();
});
btnNup4.addEventListener("click", () => {
    selectedNup = 4;
    btnNup4.classList.add("active");
    btnNup1.classList.remove("active");
    btnNup2.classList.remove("active");
    syncControlsToActiveEntry();
    updateActiveChipBadge();
    schedulePreview();
});

// =========================================================================
// Submit Flow (Independent Per-File Upload under Single Bundle Tag)
// =========================================================================
btnSubmit.addEventListener("click", async () => {
    syncControlsToActiveEntry();
    if (!fileEntries || fileEntries.length === 0) return;

    const total = fileEntries.length;

    btnSubmit.disabled = true;
    progressModal.style.display = "flex";
    modalStatus.textContent = "Belgeniz Hazırlanıyor...";
    modalSub.textContent = "Bağlantı kontrol ediliyor, lütfen bekleyin...";

    try {
        // 1. Ensure fresh dynamic token once if initially provided
        if (token) {
            await refreshMobileTokenIfNeeded();
        }

        modalStatus.textContent = total > 1
            ? `Belgeler Doğrulanıyor (${total} dosya)...`
            : "Belge Doğrulanıyor...";
        modalSub.textContent = "Güvenlik anahtarı doğrulanıyor...";

        // 2. Fetch fresh PoW challenge ONCE and solve PoW ONCE
        const chalRes = await fetch("/api/challenge");
        if (!chalRes.ok) throw new Error("Güvenlik anahtarı alınamadı");
        const chalData = await chalRes.json();

        const nonce = await solvePoWAsync(chalData.challenge, chalData.difficulty || 16);

        const progressLabel = total > 1 ? `Gönderiliyor (${total} dosya)...` : "Gönderiliyor...";
        btnSubmit.textContent = progressLabel;
        modalStatus.textContent = total > 1
            ? `Belgeler Gönderiliyor (${total} dosya)...`
            : "Belge Gönderiliyor...";
        modalSub.textContent = total > 1
            ? `${total} dosya güvenli aktarılıyor...`
            : `${fileEntries[0].file.name} güvenli aktarılıyor`;

        // 3. Upload all files atomically with per-file settings in a single request
        const formData = new FormData();
        for (const entry of fileEntries) {
            formData.append("files", entry.file);
        }

        const fileSettingsPayload = fileEntries.map((entry) => {
            const s = entry.settings;
            const isImg = isImageFileObj(entry.file);
            return {
                copies: s.copies,
                color: s.color,
                duplex: s.duplex,
                page_range: getEffectivePageRange(s),
                paper_size: s.paperSize,
                orientation: s.orientation,
                nup: s.nup,
                image_filter: isImg ? (s.imageFilter || "bw_binarize") : "original",
                rotation: isImg ? (s.rotation || 0) : 0,
                crop_box: (isImg && s.cropBox) ? s.cropBox : null
            };
        });

        const firstEntry = fileEntries[0];
        const firstSettings = firstEntry.settings;
        const firstIsImage = isImageFileObj(firstEntry.file);

        formData.append("file_settings", JSON.stringify(fileSettingsPayload));
        formData.append("token", token || "");
        formData.append("pow_challenge", chalData.challenge);
        formData.append("pow_nonce", nonce);
        formData.append("copies", firstSettings.copies);
        formData.append("color", firstSettings.color);
        formData.append("duplex", firstSettings.duplex);
        formData.append("page_range", getEffectivePageRange(firstSettings));
        formData.append("paper_size", firstSettings.paperSize);
        formData.append("orientation", firstSettings.orientation);
        formData.append("nup", String(firstSettings.nup));
        formData.append("image_filter", firstIsImage ? (firstSettings.imageFilter || "bw_binarize") : "original");
        formData.append("rotation", firstIsImage ? String(firstSettings.rotation || 0) : "0");
        if (firstIsImage && firstSettings.cropBox) {
            formData.append("crop_box", JSON.stringify(firstSettings.cropBox));
        }
        if (activeBundleId) {
            formData.append("bundle_id", activeBundleId);
        }
        formData.append("bundle_mode", "true");

        const upRes = await fetch("/api/upload", {
            method: "POST",
            body: formData
        });

        if (!upRes.ok) {
            const err = await upRes.json().catch(() => ({}));
            throw new Error(err.detail || "Yükleme başarısız");
        }

        const upData = await upRes.json();

        activeBundleId = upData.bundle_id || activeBundleId;
        activeBundleTag = upData.tag || activeBundleTag;

        if (Array.isArray(upData.jobs) && upData.jobs.length > 0) {
            upData.jobs.forEach((j) => {
                bundleFiles.push({
                    filename: j.filename || "",
                    pages: j.pages || 0,
                    colorPages: j.color_pages || 0,
                    bwPages: j.bw_pages || 0,
                    jobId: j.job_id || ""
                });
            });
        } else {
            bundleFiles.push({
                filename: upData.filename || firstEntry.file.name,
                pages: upData.pages || 0,
                colorPages: upData.color_pages || 0,
                bwPages: upData.bw_pages || 0,
                jobId: upData.job_id || ""
            });
        }

        updateBundleUI();
        restoreSubmitButton();

        // Success!
        progressModal.style.display = "none";
        uploadView.style.display = "none";
        resultView.style.display = "block";
        tagNumber.textContent = activeBundleTag || "#---";

        // Start 180s countdown timer
        let remSec = 180;
        if (countdownTimer) clearInterval(countdownTimer);
        countdownTimer = setInterval(() => {
            remSec--;
            if (remSec <= 0) {
                clearInterval(countdownTimer);
                ttlCountdown.textContent = "Süre Doldu";
            } else {
                const m = Math.floor(remSec / 60);
                const s = remSec % 60;
                ttlCountdown.textContent = `${m.toString().padStart(2, '0')}:${s.toString().padStart(2, '0')}`;
            }
        }, 1000);

    } catch (err) {
        progressModal.style.display = "none";
        updateBundleUI();
        restoreSubmitButton();
        alert("Hata: " + err.message);
    }
});

// =========================================================================
// CamScanner & Belge Filtresi Olayları
// =========================================================================
if (filterButtons) {
    filterButtons.forEach(btn => {
        btn.addEventListener("click", () => {
            filterButtons.forEach(b => b.classList.remove("active"));
            btn.classList.add("active");
            selectedImageFilter = btn.dataset.filter || "bw_binarize";
            syncControlsToActiveEntry();
            schedulePreview();
        });
    });
}

if (btnRotateImg) {
    btnRotateImg.addEventListener("click", () => {
        selectedRotation = (selectedRotation + 90) % 360;
        if (rotateAngleBadge) rotateAngleBadge.textContent = `${selectedRotation}°`;
        syncControlsToActiveEntry();
        schedulePreview();
    });
}

function updateCropOverlayUI() {
    if (!cropSliderL || !cropSliderT || !cropSliderR || !cropSliderB || !cropOverlayBox) return;
    const l = parseInt(cropSliderL.value, 10);
    const t = parseInt(cropSliderT.value, 10);
    const r = parseInt(cropSliderR.value, 10);
    const b = parseInt(cropSliderB.value, 10);
    if (cropValL) cropValL.textContent = l;
    if (cropValT) cropValT.textContent = t;
    if (cropValR) cropValR.textContent = r;
    if (cropValB) cropValB.textContent = b;
    cropOverlayBox.style.left = `${l}%`;
    cropOverlayBox.style.top = `${t}%`;
    cropOverlayBox.style.right = `${r}%`;
    cropOverlayBox.style.bottom = `${b}%`;
}

[cropSliderL, cropSliderT, cropSliderR, cropSliderB].forEach(sl => {
    if (sl) sl.addEventListener("input", updateCropOverlayUI);
});

if (btnPresetFull) {
    btnPresetFull.addEventListener("click", () => {
        if (btnPresetFull && btnPresetM5 && btnPresetM10) {
            btnPresetFull.classList.add("active");
            btnPresetM5.classList.remove("active");
            btnPresetM10.classList.remove("active");
        }
        cropSliderL.value = 0; cropSliderT.value = 0;
        cropSliderR.value = 0; cropSliderB.value = 0;
        updateCropOverlayUI();
    });
}
if (btnPresetM5) {
    btnPresetM5.addEventListener("click", () => {
        if (btnPresetFull && btnPresetM5 && btnPresetM10) {
            btnPresetM5.classList.add("active");
            btnPresetFull.classList.remove("active");
            btnPresetM10.classList.remove("active");
        }
        cropSliderL.value = 5; cropSliderT.value = 5;
        cropSliderR.value = 5; cropSliderB.value = 5;
        updateCropOverlayUI();
    });
}
if (btnPresetM10) {
    btnPresetM10.addEventListener("click", () => {
        if (btnPresetFull && btnPresetM5 && btnPresetM10) {
            btnPresetM10.classList.add("active");
            btnPresetFull.classList.remove("active");
            btnPresetM5.classList.remove("active");
        }
        cropSliderL.value = 10; cropSliderT.value = 10;
        cropSliderR.value = 10; cropSliderB.value = 10;
        updateCropOverlayUI();
    });
}

if (btnCropOpen) {
    btnCropOpen.addEventListener("click", () => {
        const activeEntry = getActiveFileEntry();
        if (!activeEntry) return;
        const file = activeEntry.file;
        const box = activeEntry.settings.cropBox;
        const lPct = box ? Math.round(box[0] * 100) : 0;
        const tPct = box ? Math.round(box[1] * 100) : 0;
        const rPct = box ? Math.round((1 - box[2]) * 100) : 0;
        const bPct = box ? Math.round((1 - box[3]) * 100) : 0;
        if (cropSliderL) cropSliderL.value = lPct;
        if (cropSliderT) cropSliderT.value = tPct;
        if (cropSliderR) cropSliderR.value = rPct;
        if (cropSliderB) cropSliderB.value = bPct;
        if (btnPresetFull && btnPresetM5 && btnPresetM10) {
            btnPresetFull.classList.toggle("active", lPct === 0 && tPct === 0 && rPct === 0 && bPct === 0);
            btnPresetM5.classList.toggle("active", lPct === 5 && tPct === 5 && rPct === 5 && bPct === 5);
            btnPresetM10.classList.toggle("active", lPct === 10 && tPct === 10 && rPct === 10 && bPct === 10);
        }

        const reader = new FileReader();
        reader.onload = (e) => {
            if (cropTargetImg) cropTargetImg.src = e.target.result;
            if (cropModal) cropModal.style.display = "flex";
            updateCropOverlayUI();
        };
        reader.readAsDataURL(file);
    });
}

if (btnCropClose) {
    btnCropClose.addEventListener("click", () => {
        if (cropModal) cropModal.style.display = "none";
    });
}

if (btnCropReset) {
    btnCropReset.addEventListener("click", () => {
        if (cropSliderL) cropSliderL.value = 0;
        if (cropSliderT) cropSliderT.value = 0;
        if (cropSliderR) cropSliderR.value = 0;
        if (cropSliderB) cropSliderB.value = 0;
        updateCropOverlayUI();
        selectedCropBox = null;
        if (cropStatusBadge) cropStatusBadge.textContent = "Tam";
        syncControlsToActiveEntry();
        if (cropModal) cropModal.style.display = "none";
        schedulePreview();
    });
}

if (btnCropApply) {
    btnCropApply.addEventListener("click", () => {
        const l = parseInt(cropSliderL.value, 10) / 100;
        const t = parseInt(cropSliderT.value, 10) / 100;
        const r = 1.0 - (parseInt(cropSliderR.value, 10) / 100);
        const b = 1.0 - (parseInt(cropSliderB.value, 10) / 100);

        if (l === 0 && t === 0 && r === 1.0 && b === 1.0) {
            selectedCropBox = null;
            if (cropStatusBadge) cropStatusBadge.textContent = "Tam";
        } else {
            selectedCropBox = [l, t, r, b];
            if (cropStatusBadge) cropStatusBadge.textContent = "Kırpıldı";
        }
        syncControlsToActiveEntry();
        if (cropModal) cropModal.style.display = "none";
        schedulePreview();
    });
}

// =========================================================================
// Reset
// =========================================================================
function resetMobileForm(clearBundle = true) {
    if (typeof clearNlpClarification === "function") {
        clearNlpClarification();
    }
    fileEntries = [];
    activeFileIndex = 0;
    selectedFiles = [];
    selectedFile = null;
    fileInput.value = "";
    fileBadge.style.display = "none";
    fileBadge.textContent = "";
    if (fileChipsList) {
        fileChipsList.style.display = "none";
        fileChipsList.innerHTML = "";
    }
    if (activeFileBar) activeFileBar.style.display = "none";
    if (btnApplySettingsAll) {
        btnApplySettingsAll.style.display = "none";
        btnApplySettingsAll.textContent = "Tümüne Uygula";
    }
    if (applyAllFeedbackTimer) {
        clearTimeout(applyAllFeedbackTimer);
        applyAllFeedbackTimer = null;
    }

    applyEntryToControls(null);
    restoreSubmitButton();

    if (previewDebounceTimer) clearTimeout(previewDebounceTimer);
    if (previewAbortController) {
        previewAbortController.abort();
        previewAbortController = null;
    }
    if (previewSection) previewSection.style.display = "none";
    if (previewGallery) previewGallery.innerHTML = "";
    resultView.style.display = "none";
    uploadView.style.display = "block";
    if (countdownTimer) {
        clearInterval(countdownTimer);
        countdownTimer = null;
    }

    if (clearBundle) {
        activeBundleId = null;
        activeBundleTag = null;
        bundleFiles = [];
    }
    updateBundleUI();
}

btnReset.addEventListener("click", () => resetMobileForm(true));

if (btnBundleNewOrder) {
    btnBundleNewOrder.addEventListener("click", () => resetMobileForm(true));
}

if (btnAddToBundle) {
    btnAddToBundle.addEventListener("click", () => resetMobileForm(false));
}
