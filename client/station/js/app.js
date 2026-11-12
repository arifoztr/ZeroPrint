// Saf JS SHA-256 & Proof-of-Work Çözücü (HTTP ve HTTPS her ortamda çalışır)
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
    for (i = 0; i < words.length; i += 16) {
        const w = new Array(64);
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
            const s0 = rightRotate(a, 2) ^ rightRotate(a, 13) ^ rightRotate(a, 22);
            const temp1 = (h + (rightRotate(e, 6) ^ rightRotate(e, 11) ^ rightRotate(e, 25)) + ch + k[j] + w[j]) | 0;
            const temp2 = (s0 + maj) | 0;
            h = g; g = f; f = e; e = (d + temp1) | 0;
            d = c; c = b; b = a; a = (temp1 + temp2) | 0;
        }
        hash[0] = (hash[0] + a) | 0; hash[1] = (hash[1] + b) | 0; hash[2] = (hash[2] + c) | 0; hash[3] = (hash[3] + d) | 0;
        hash[4] = (hash[4] + e) | 0; hash[5] = (hash[5] + f) | 0; hash[6] = (hash[6] + g) | 0; hash[7] = (hash[7] + h) | 0;
    }
    return hash;
}

function countLeadingZeroBits(words) {
    let total = 0;
    for (let i = 0; i < words.length; i++) {
        const val = words[i] >>> 0;
        if (val === 0) {
            total += 32;
        } else {
            total += Math.clz32(val);
            break;
        }
    }
    return total;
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
let currentToken = null;
let qrTimeRemaining = 45;
let qrStepTotal = 45;
let qrTimerInterval = null;
let qrExpiresAt = 0;
let isFetchingQR = false;

// Dosya Bazlı Bağımsız Ayar State (fileEntries + activeFileIndex)
let fileEntries = [];
let activeFileIndex = 0;
let copies = 1;
let isColor = false;
let isDuplex = true;
let selectedPaperSize = "A4";
let selectedOrientation = "auto";
let selectedNup = 1;
let autoResetTimer = null;
let isCustomRangeMode = false;
let applyAllFeedbackTimer = null;

// Aktif Sepet (Çoklu Dosya / Tek Sıra Numarası) State
let activeBundleId = null;
let activeBundleTag = null;
let bundleFiles = [];

// CamScanner & Belge Filtresi State (Aktif Dosya İçin)
let isImageFile = false;
let selectedImageFilter = "original";
let selectedRotation = 0;
let selectedCropBox = null;

// Elements
const qrImg = document.getElementById("qr-img");
const qrTimerFill = document.getElementById("qr-timer-fill");
const qrTimerSec = document.getElementById("qr-timer-sec");
const dropArea = document.getElementById("drop-area");
const fileInput = document.getElementById("file-input");
const fileBadge = document.getElementById("file-badge");
const fileSelectedRow = document.getElementById("file-selected-row");
const btnRemoveFile = document.getElementById("btn-remove-file");
const settingsPlaceholder = document.getElementById("settings-placeholder");
const settingsWorkspace = document.getElementById("settings-workspace");
const selectionSummary = document.getElementById("selection-summary");
const selectionHint = document.getElementById("selection-hint");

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
const pageRangeCustomWrap = document.getElementById("page-range-custom-wrap");
const btnRangeCustom = document.getElementById("btn-range-custom");
const btnSubmit = document.getElementById("btn-submit");
const defaultSubmitBtnHtml = btnSubmit ? btnSubmit.innerHTML : "Kasaya gönder";
const uploadView = document.getElementById("upload-view");
const resultView = document.getElementById("result-view");
const tagNumber = document.getElementById("tag-number");
const resetCountdown = document.getElementById("reset-countdown");
const btnReset = document.getElementById("btn-reset");
const headerBundleBadge = document.getElementById("header-bundle-badge");
const activeBundleBanner = document.getElementById("active-bundle-banner");
const activeBundleText = document.getElementById("active-bundle-text");
const btnBundleNewCustomer = document.getElementById("btn-bundle-new-customer");
const btnAddMoreFiles = document.getElementById("btn-add-more-files");
const fileChipsList = document.getElementById("file-chips-list");
const activeFileBanner = document.getElementById("active-file-banner");
const activeFileBannerText = document.getElementById("active-file-banner-text");
const applyAllFeedback = document.getElementById("apply-all-feedback");
const btnApplySettingsAll = document.getElementById("btn-apply-settings-all");
const bundleFilesSummary = document.getElementById("bundle-files-summary");
const bundleFilesList = document.getElementById("bundle-files-list");
const btnAddToBundle = document.getElementById("btn-add-to-bundle");
const progressModal = document.getElementById("progress-modal");
const modalStatus = document.getElementById("modal-status");
const modalSub = document.getElementById("modal-sub");

// CamScanner & Belge Filtresi Elements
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

// Live Visual Preview Elements
let previewDebounceTimer = null;
let previewAbortController = null;
const previewSection = document.getElementById("preview-section");
const previewSummaryBadge = document.getElementById("preview-summary-badge");
const previewGallery = document.getElementById("preview-gallery");
const btnRefreshPreview = document.getElementById("btn-refresh-preview");
const previewZoomModal = document.getElementById("preview-zoom-modal");
const zoomImg = document.getElementById("zoom-img");
const zoomCaption = document.getElementById("zoom-caption");
const btnCloseZoom = document.getElementById("btn-close-zoom");

// Doğal Dil Baskı Komut Çubuğu Elements
const nlpCommandInput = document.getElementById("nlp-command-input");
const btnNlpApply = document.getElementById("btn-nlp-apply");
const nlpClarificationBox = document.getElementById("nlp-clarification-box");
const nlpStatusBadge = document.getElementById("nlp-status-badge");
const nlpChips = document.querySelectorAll(".nlp-chip");
let nlpClarifyCandidateIndices = new Set();

function escapeHtml(str) {
    return String(str)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
}

function createDefaultSettings() {
    return {
        color: false,
        duplex: true,
        copies: 1,
        pageRangeMode: "all",
        pageRangeValue: "",
        paperSize: "A4",
        orientation: "auto",
        nup: 1,
        imageFilter: "original",
        rotation: 0,
        cropBox: null,
        nlpPrompt: "",
        nlpStatusText: "",
        nlpStatusError: false
    };
}

function isFileImage(file) {
    if (!file) return false;
    const lowerName = (file.name || "").toLowerCase();
    return (file.type && file.type.startsWith("image/")) ||
        lowerName.endsWith(".png") ||
        lowerName.endsWith(".jpg") ||
        lowerName.endsWith(".jpeg");
}

function getActiveEntry() {
    if (!fileEntries || fileEntries.length === 0) return null;
    if (activeFileIndex < 0 || activeFileIndex >= fileEntries.length) {
        activeFileIndex = 0;
    }
    return fileEntries[activeFileIndex] || null;
}

function getEffectivePageRange(settings) {
    if (!settings) return "all";
    if (settings.pageRangeMode === "custom") {
        return (settings.pageRangeValue || "").trim() || "all";
    }
    return settings.pageRangeMode || "all";
}

function formatChipSettingsBadge(settings) {
    const colorText = settings.color ? "Renkli" : "S/B";
    const duplexText = settings.duplex ? "Çift" : "Tek";
    const copiesText = `${settings.copies}x`;
    const parts = [colorText, duplexText, copiesText];
    const rangeVal = getEffectivePageRange(settings);
    if (rangeVal && rangeVal !== "all") {
        if (rangeVal === "odd") parts.push("Tek Syf");
        else if (rangeVal === "even") parts.push("Çift Syf");
        else parts.push(`Syf ${rangeVal}`);
    }
    if (settings.paperSize === "A3") {
        parts.push("A3");
    }
    if (settings.nup && settings.nup !== 1) {
        parts.push(`${settings.nup}-up`);
    }
    if (settings.rotation && Number(settings.rotation) !== 0) {
        parts.push(`${settings.rotation}°`);
    }
    if (settings.imageFilter && settings.imageFilter !== "original") {
        const filterNames = {
            bw_binarize: "S/B Tarama",
            grayscale: "Gri",
            color_enhanced: "Canlı"
        };
        if (filterNames[settings.imageFilter]) {
            parts.push(filterNames[settings.imageFilter]);
        }
    }
    return parts.join(" · ");
}

function saveActiveEntrySettings() {
    const entry = getActiveEntry();
    if (!entry) return;
    const s = entry.settings;
    s.color = isColor;
    s.duplex = isDuplex;
    s.copies = copies;
    if (isCustomRangeMode) {
        s.pageRangeMode = "custom";
        s.pageRangeValue = (pageRangeInput ? pageRangeInput.value : "").trim();
    } else {
        const val = (pageRangeInput ? pageRangeInput.value : "all").trim().toLowerCase();
        s.pageRangeMode = (val === "odd" || val === "even") ? val : "all";
        s.pageRangeValue = "";
    }
    s.paperSize = selectedPaperSize;
    s.orientation = selectedOrientation;
    s.nup = selectedNup;
    s.imageFilter = selectedImageFilter;
    s.rotation = selectedRotation;
    s.cropBox = selectedCropBox ? [...selectedCropBox] : null;
    if (nlpCommandInput) {
        s.nlpPrompt = nlpCommandInput.value;
    }
    if (nlpStatusBadge) {
        s.nlpStatusText = nlpStatusBadge.style.display === "block" ? nlpStatusBadge.textContent : "";
        s.nlpStatusError = nlpStatusBadge.classList.contains("error");
    }
}

function loadActiveEntrySettings() {
    const entry = getActiveEntry();
    if (!entry) return;
    const s = entry.settings;

    copies = s.copies;
    copiesVal.textContent = String(copies);

    isColor = Boolean(s.color);
    btnColorColor.classList.toggle("active", isColor);
    btnColorBw.classList.toggle("active", !isColor);

    isDuplex = Boolean(s.duplex);
    btnDuplexDouble.classList.toggle("active", isDuplex);
    btnDuplexSingle.classList.toggle("active", !isDuplex);

    selectedPaperSize = s.paperSize === "A3" ? "A3" : "A4";
    btnPaperA4.classList.toggle("active", selectedPaperSize === "A4");
    btnPaperA3.classList.toggle("active", selectedPaperSize === "A3");

    selectedOrientation = (s.orientation === "portrait" || s.orientation === "landscape") ? s.orientation : "auto";
    btnOrientAuto.classList.toggle("active", selectedOrientation === "auto");
    btnOrientPortrait.classList.toggle("active", selectedOrientation === "portrait");
    btnOrientLandscape.classList.toggle("active", selectedOrientation === "landscape");

    selectedNup = (s.nup === 2 || s.nup === 4) ? s.nup : 1;
    btnNup1.classList.toggle("active", selectedNup === 1);
    btnNup2.classList.toggle("active", selectedNup === 2);
    btnNup4.classList.toggle("active", selectedNup === 4);

    if (s.pageRangeMode === "custom") {
        pageRangeInput.value = s.pageRangeValue || "";
        syncPageRangeQuickBar(true);
    } else {
        pageRangeInput.value = s.pageRangeMode || "all";
        syncPageRangeQuickBar(false);
    }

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

    isImageFile = isFileImage(entry.file);
    selectedImageFilter = s.imageFilter || "original";
    selectedRotation = Number(s.rotation) || 0;
    selectedCropBox = s.cropBox ? [...s.cropBox] : null;

    if (camscannerPanel) {
        camscannerPanel.style.display = isImageFile ? "flex" : "none";
    }
    if (filterButtons) {
        filterButtons.forEach((b) => {
            b.classList.toggle("active", (b.dataset.filter || "original") === selectedImageFilter);
        });
    }
    if (rotateAngleBadge) {
        rotateAngleBadge.textContent = `${selectedRotation}°`;
    }
    if (cropStatusBadge) {
        cropStatusBadge.textContent = selectedCropBox ? "Kırpıldı" : "Tam";
    }
}

function updateActiveChipSummary() {
    if (!fileChipsList) return;
    const entry = getActiveEntry();
    if (!entry) return;
    const chipEl = fileChipsList.querySelector(`.file-chip[data-index="${activeFileIndex}"]`);
    if (!chipEl) return;
    const badgeEl = chipEl.querySelector(".file-chip-settings");
    if (badgeEl) {
        badgeEl.textContent = formatChipSettingsBadge(entry.settings);
    }
}

function updateActiveFileBanner() {
    if (!activeFileBanner) return;
    const entry = getActiveEntry();
    if (!entry) {
        activeFileBanner.style.display = "none";
        return;
    }
    activeFileBanner.style.display = "flex";
    if (activeFileBannerText) {
        activeFileBannerText.innerHTML = `Düzenlenen dosya: <strong>${escapeHtml(entry.file.name)}</strong>`;
    }
    if (btnApplySettingsAll) {
        btnApplySettingsAll.style.display = fileEntries.length >= 2 ? "inline-flex" : "none";
    }
}

function renderFileChips() {
    if (!fileChipsList) return;
    fileChipsList.innerHTML = "";
    fileEntries.forEach((entry, idx) => {
        const chip = document.createElement("div");
        const isHighlighted = nlpClarifyCandidateIndices.has(idx);
        chip.className = "file-chip" + (idx === activeFileIndex ? " active" : "") + (isHighlighted ? " clarify-highlight" : "");
        chip.setAttribute("data-index", String(idx));
        chip.setAttribute("role", "tab");
        chip.setAttribute("aria-selected", idx === activeFileIndex ? "true" : "false");
        chip.tabIndex = 0;

        const sizeMb = (entry.file.size / (1024 * 1024)).toFixed(2);
        const settingsSummary = formatChipSettingsBadge(entry.settings);

        chip.innerHTML = `
            <span class="file-chip-index">#${idx + 1}</span>
            <span class="file-chip-name">${escapeHtml(entry.file.name)}</span>
            <span class="file-chip-size">${sizeMb} MB</span>
            <span class="file-chip-settings">${escapeHtml(settingsSummary)}</span>
        `;

        const removeBtn = document.createElement("button");
        removeBtn.type = "button";
        removeBtn.className = "file-chip-remove";
        removeBtn.setAttribute("aria-label", `${entry.file.name} dosyasını kaldır`);
        removeBtn.textContent = "×";
        removeBtn.addEventListener("click", (e) => {
            e.stopPropagation();
            removeFileEntry(idx);
        });

        chip.addEventListener("click", () => selectFileEntry(idx));
        chip.addEventListener("keydown", (e) => {
            if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                selectFileEntry(idx);
            }
        });

        chip.appendChild(removeBtn);
        fileChipsList.appendChild(chip);
    });
    fileChipsList.style.display = fileEntries.length > 0 ? "flex" : "none";
}

function selectFileEntry(idx) {
    if (idx < 0 || idx >= fileEntries.length) return;
    if (idx === activeFileIndex) return;
    saveActiveEntrySettings();
    activeFileIndex = idx;
    loadActiveEntrySettings();
    renderFileChips();
    updateActiveFileBanner();
    updateSelectionSummary();
    fetchPreview();
}

function removeFileEntry(idx) {
    if (idx < 0 || idx >= fileEntries.length) return;
    if (typeof clearNlpClarification === "function") {
        clearNlpClarification();
    }
    if (idx === activeFileIndex) {
        fileEntries.splice(idx, 1);
        if (fileEntries.length === 0) {
            resetStationForm(false);
            return;
        }
        activeFileIndex = Math.min(idx, fileEntries.length - 1);
        loadActiveEntrySettings();
    } else {
        saveActiveEntrySettings();
        fileEntries.splice(idx, 1);
        if (idx < activeFileIndex) {
            activeFileIndex--;
        }
    }
    syncSelectedFilesUI(true);
}

function onActiveSettingsMutated(triggerPreview = true) {
    saveActiveEntrySettings();
    updateActiveChipSummary();
    updateSelectionSummary();
    if (triggerPreview) {
        schedulePreview();
    }
}

function updateBundleUI() {
    const fileCount = bundleFiles.length;
    if (activeBundleId && activeBundleTag) {
        if (headerBundleBadge) {
            headerBundleBadge.textContent = `Sepet: ${activeBundleTag} (${fileCount} dosya)`;
            headerBundleBadge.style.display = "inline-flex";
        }
        if (activeBundleBanner) activeBundleBanner.style.display = "flex";
        if (activeBundleText) {
            activeBundleText.textContent = `Sepet: ${activeBundleTag} (${fileCount} dosya) • Aynı sıra numarasına belge ekleniyor`;
        }
        if (btnAddToBundle) {
            btnAddToBundle.style.display = "inline-flex";
            btnAddToBundle.style.alignItems = "center";
            btnAddToBundle.style.justifyContent = "center";
            btnAddToBundle.textContent = `+ Aynı Sıra Numarasına Dosya Ekle (${activeBundleTag})`;
        }
    } else {
        if (headerBundleBadge) headerBundleBadge.style.display = "none";
        if (activeBundleBanner) activeBundleBanner.style.display = "none";
        if (btnAddToBundle) btnAddToBundle.style.display = "none";
    }

    if (bundleFilesSummary && bundleFilesList) {
        bundleFilesList.innerHTML = "";
        if (fileCount > 0) {
            bundleFiles.forEach((item) => {
                const li = document.createElement("li");
                li.className = "bundle-file-item";

                const nameSpan = document.createElement("span");
                nameSpan.className = "bundle-file-name";
                nameSpan.textContent = item.filename;

                const pagesSpan = document.createElement("span");
                pagesSpan.className = "bundle-file-pages";
                pagesSpan.textContent = item.pages > 0 ? `${item.pages} sayfa` : "Alındı";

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

function updateSelectionSummary() {
    if (!selectionSummary || !selectionHint) return;
    const activeEntry = getActiveEntry();
    if (!fileEntries || fileEntries.length === 0 || !activeEntry) {
        selectionSummary.textContent = activeBundleTag
            ? `Sepet: ${activeBundleTag} (${bundleFiles.length} dosya)`
            : "Henüz belge seçilmedi";
        selectionHint.textContent = activeBundleTag
            ? `${activeBundleTag} sıra numarasına eklemek için belge seçin`
            : "Önce bir belge seçin";
        return;
    }

    const colorLabel = isColor ? "Renkli" : "Siyah/Beyaz";
    const duplexLabel = isDuplex ? "Arkalı Önlü" : "Tek Yüz";
    selectionSummary.textContent = fileEntries.length > 1
        ? `${activeEntry.file.name}: ${colorLabel} · ${duplexLabel} · ${selectedPaperSize} · ${copies} kopya`
        : `${colorLabel} · ${duplexLabel} · ${selectedPaperSize} · ${copies} kopya`;
    const baseHint = fileEntries.length > 1
        ? `${fileEntries.length} dosya gönderime hazır (her biri kendi ayarlarıyla)`
        : `${activeEntry.file.name} gönderime hazır`;
    selectionHint.textContent = activeBundleTag
        ? `${baseHint} • Sepet: ${activeBundleTag}`
        : baseHint;
}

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
    const entry = getActiveEntry();
    if (!entry) {
        if (previewSection) previewSection.style.display = "none";
        return;
    }

    if (previewDebounceTimer) {
        clearTimeout(previewDebounceTimer);
        previewDebounceTimer = null;
    }
    if (previewAbortController) {
        previewAbortController.abort();
    }
    previewAbortController = new AbortController();
    const currentSignal = previewAbortController.signal;
    const requestEntry = entry;
    const s = entry.settings;

    if (previewSection) previewSection.style.display = "flex";
    if (previewSummaryBadge) {
        previewSummaryBadge.textContent = fileEntries.length > 1
            ? `${entry.file.name}: Önizleme hazırlanıyor...`
            : "Önizleme hazırlanıyor...";
    }

    try {
        if (!currentToken) {
            await fetchQR();
        }
        if (currentSignal.aborted || getActiveEntry() !== requestEntry) return;

        const entryIsImage = isFileImage(entry.file);
        isColor = Boolean(s.color);
        isDuplex = Boolean(s.duplex);
        selectedImageFilter = s.imageFilter || "original";
        selectedRotation = Number(s.rotation) || 0;
        selectedCropBox = s.cropBox ? [...s.cropBox] : null;

        const formData = new FormData();
        formData.append("file", entry.file);
        formData.append("token", currentToken || "");
        formData.append("color", isColor);
        formData.append("duplex", isDuplex);
        formData.append("page_range", getEffectivePageRange(s));
        formData.append("paper_size", s.paperSize);
        formData.append("orientation", s.orientation);
        formData.append("nup", String(s.nup));
        formData.append("max_preview_pages", "6");
        if (entryIsImage) {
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
        if (currentSignal.aborted || getActiveEntry() !== requestEntry) return;

        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || "Önizleme alınamadı");
        }

        const data = await res.json();
        if (currentSignal.aborted || getActiveEntry() !== requestEntry) return;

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

        const coreSummary = `${totalDocPages} Sayfa -> ${totalSheets} Yaprak${isDuplex ? ` (${totalFaces} Yüz)` : ""}${breakdown}`;
        const summaryText = fileEntries.length > 1 ? `${entry.file.name}: ${coreSummary}` : coreSummary;
        if (previewSummaryBadge) previewSummaryBadge.textContent = summaryText;

        if (previewGallery) {
            previewGallery.innerHTML = "";
            const previews = data.previews || [];
            if (previews.length === 0) {
                previewGallery.innerHTML = `<div style="font-size:15px;color:var(--text-muted);padding:8px;">Önizleme bulunamadı.</div>`;
            } else {
                previews.forEach((p) => {
                    const card = document.createElement("div");
                    card.className = "preview-card";
                    const faceLabel = isDuplex ? `Yüz ${p.sheet_number} / ${totalFaces}` : `Yaprak ${p.sheet_number} / ${totalSheets}`;
                    card.title = `Büyütmek için tıklayın: ${faceLabel}`;
                    card.innerHTML = `
                        <img src="data:image/png;base64,${p.image_base64}" alt="${faceLabel}">
                        <span class="preview-card-label">${faceLabel}</span>
                    `;
                    card.addEventListener("click", () => {
                        openZoomModal(`data:image/png;base64,${p.image_base64}`, `${entry.file.name} — ${faceLabel}`);
                    });
                    previewGallery.appendChild(card);
                });
            }
        }
    } catch (err) {
        if (err.name === "AbortError") return;
        console.warn("Preview error:", err);
        if (previewSummaryBadge) {
            previewSummaryBadge.textContent = fileEntries.length > 1
                ? `${entry.file.name}: Önizleme alınamadı`
                : "Önizleme alınamadı";
        }
    }
}

function schedulePreview() {
    if (previewDebounceTimer) clearTimeout(previewDebounceTimer);
    if (previewAbortController) {
        previewAbortController.abort();
    }
    previewDebounceTimer = setTimeout(() => {
        fetchPreview();
    }, 300);
}

function updatePreview() {
    schedulePreview();
}

if (btnRefreshPreview) {
    btnRefreshPreview.addEventListener("click", fetchPreview);
}

// Canlı QR ve Token Çekme (Resilient Wall-Clock & Auto Sync)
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

        qrImg.src = `data:image/png;base64,${data.qr_png_base64}`;
        qrTimerSec.textContent = qrTimeRemaining;
        const pct = Math.max(0, Math.min(100, (qrTimeRemaining / qrStepTotal) * 100));
        if (qrTimerFill) qrTimerFill.style.width = pct + "%";

        if (forceRetryOnSameToken && prevToken && data.token === prevToken) {
            setTimeout(() => fetchQR(false), 450);
        }
    } catch (err) {
        console.error("QR yenileme hatası:", err);
    } finally {
        isFetchingQR = false;
    }
}

function startQRCountdown() {
    if (qrTimerInterval) clearInterval(qrTimerInterval);
    qrTimerInterval = setInterval(() => {
        const rem = Math.max(0, Math.ceil((qrExpiresAt - Date.now()) / 1000));
        qrTimeRemaining = rem;
        if (rem <= 0) {
            fetchQR(true);
        } else {
            qrTimerSec.textContent = rem;
            const pct = Math.max(0, Math.min(100, (rem / qrStepTotal) * 100));
            if (qrTimerFill) qrTimerFill.style.width = pct + "%";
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

// Dosya Seçimi & Sürükle-Bırak
dropArea.addEventListener("click", () => fileInput.click());
dropArea.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        fileInput.click();
    }
});

fileInput.addEventListener("change", (e) => {
    if (e.target.files && e.target.files.length > 0) {
        handleFiles(e.target.files);
        e.target.value = "";
    }
});

if (btnAddMoreFiles) {
    btnAddMoreFiles.addEventListener("click", () => fileInput.click());
}

["dragenter", "dragover"].forEach(name => {
    dropArea.addEventListener(name, (e) => {
        e.preventDefault();
        e.stopPropagation();
        dropArea.classList.add("dragover");
    });
});

["dragleave", "drop"].forEach(name => {
    dropArea.addEventListener(name, (e) => {
        e.preventDefault();
        e.stopPropagation();
        dropArea.classList.remove("dragover");
    });
});

dropArea.addEventListener("drop", (e) => {
    const dt = e.dataTransfer;
    if (dt && dt.files && dt.files.length > 0) {
        handleFiles(dt.files);
    }
});

function syncSelectedFilesUI(immediatePreview = false) {
    if (!fileEntries || fileEntries.length === 0) {
        resetStationForm(false);
        return;
    }

    if (activeFileIndex < 0 || activeFileIndex >= fileEntries.length) {
        activeFileIndex = 0;
    }

    let totalBytes = 0;
    fileEntries.forEach((entry) => {
        totalBytes += entry.file.size;
    });
    const totalMb = (totalBytes / (1024 * 1024)).toFixed(2);

    if (fileEntries.length > 1) {
        fileBadge.textContent = `${fileEntries.length} dosya seçildi (Toplam: ${totalMb} MB)`;
    } else {
        const singleMb = (fileEntries[0].file.size / (1024 * 1024)).toFixed(2);
        fileBadge.textContent = `${fileEntries[0].file.name} (${singleMb} MB)`;
    }

    renderFileChips();
    updateActiveFileBanner();

    dropArea.style.display = "none";
    if (settingsPlaceholder) settingsPlaceholder.style.display = "none";
    if (fileSelectedRow) fileSelectedRow.style.display = "flex";
    if (settingsWorkspace) settingsWorkspace.style.display = "flex";

    btnSubmit.disabled = false;
    updateSelectionSummary();
    if (immediatePreview) {
        fetchPreview();
    } else {
        schedulePreview();
    }
}

function handleFiles(files) {
    const incoming = Array.from(files || []);
    if (incoming.length === 0) return;

    const prevLength = fileEntries.length;
    if (prevLength > 0) {
        saveActiveEntrySettings();
    }

    let addedCount = 0;
    incoming.forEach((file) => {
        const exists = fileEntries.some(
            (existing) =>
                existing.file.name === file.name &&
                existing.file.size === file.size &&
                existing.file.lastModified === file.lastModified
        );
        if (!exists) {
            fileEntries.push({
                file,
                settings: createDefaultSettings()
            });
            addedCount++;
        }
    });

    if (addedCount > 0) {
        activeFileIndex = prevLength;
    }
    loadActiveEntrySettings();
    syncSelectedFilesUI(true);
}

if (btnRemoveFile) {
    btnRemoveFile.addEventListener("click", () => resetStationForm(false));
}

if (btnApplySettingsAll) {
    btnApplySettingsAll.addEventListener("click", () => {
        const activeEntry = getActiveEntry();
        if (!activeEntry || fileEntries.length < 2) return;
        saveActiveEntrySettings();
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
        if (applyAllFeedback) {
            applyAllFeedback.style.display = "inline";
            if (applyAllFeedbackTimer) clearTimeout(applyAllFeedbackTimer);
            applyAllFeedbackTimer = setTimeout(() => {
                applyAllFeedback.style.display = "none";
            }, 2200);
        }
    });
}

// Form Kontrolleri
btnMinus.addEventListener("click", () => {
    if (copies > 1) {
        copies--;
        copiesVal.textContent = copies;
        onActiveSettingsMutated(false);
    }
});
btnPlus.addEventListener("click", () => {
    if (copies < 99) {
        copies++;
        copiesVal.textContent = copies;
        onActiveSettingsMutated(false);
    }
});

btnColorBw.addEventListener("click", () => {
    isColor = false;
    btnColorBw.classList.add("active");
    btnColorColor.classList.remove("active");
    onActiveSettingsMutated(true);
});
btnColorColor.addEventListener("click", () => {
    isColor = true;
    btnColorColor.classList.add("active");
    btnColorBw.classList.remove("active");
    onActiveSettingsMutated(true);
});

btnDuplexSingle.addEventListener("click", () => {
    isDuplex = false;
    btnDuplexSingle.classList.add("active");
    btnDuplexDouble.classList.remove("active");
    onActiveSettingsMutated(true);
});
btnDuplexDouble.addEventListener("click", () => {
    isDuplex = true;
    btnDuplexDouble.classList.add("active");
    btnDuplexSingle.classList.remove("active");
    onActiveSettingsMutated(true);
});

btnPaperA4.addEventListener("click", () => {
    selectedPaperSize = "A4";
    btnPaperA4.classList.add("active");
    btnPaperA3.classList.remove("active");
    onActiveSettingsMutated(true);
});
btnPaperA3.addEventListener("click", () => {
    selectedPaperSize = "A3";
    btnPaperA3.classList.add("active");
    btnPaperA4.classList.remove("active");
    onActiveSettingsMutated(true);
});

btnOrientAuto.addEventListener("click", () => {
    selectedOrientation = "auto";
    btnOrientAuto.classList.add("active");
    btnOrientPortrait.classList.remove("active");
    btnOrientLandscape.classList.remove("active");
    onActiveSettingsMutated(true);
});
btnOrientPortrait.addEventListener("click", () => {
    selectedOrientation = "portrait";
    btnOrientPortrait.classList.add("active");
    btnOrientAuto.classList.remove("active");
    btnOrientLandscape.classList.remove("active");
    onActiveSettingsMutated(true);
});
btnOrientLandscape.addEventListener("click", () => {
    selectedOrientation = "landscape";
    btnOrientLandscape.classList.add("active");
    btnOrientAuto.classList.remove("active");
    btnOrientPortrait.classList.remove("active");
    onActiveSettingsMutated(true);
});

btnNup1.addEventListener("click", () => {
    selectedNup = 1;
    btnNup1.classList.add("active");
    btnNup2.classList.remove("active");
    btnNup4.classList.remove("active");
    onActiveSettingsMutated(true);
});
btnNup2.addEventListener("click", () => {
    selectedNup = 2;
    btnNup2.classList.add("active");
    btnNup1.classList.remove("active");
    btnNup4.classList.remove("active");
    onActiveSettingsMutated(true);
});
btnNup4.addEventListener("click", () => {
    selectedNup = 4;
    btnNup4.classList.add("active");
    btnNup1.classList.remove("active");
    btnNup2.classList.remove("active");
    onActiveSettingsMutated(true);
});

function validatePageRange(val) {
    if (!val || val.trim().toLowerCase() === "all" || val.trim().toLowerCase() === "odd" || val.trim().toLowerCase() === "even") {
        return true;
    }
    const clean = val.replace(/\s+/g, "");
    return /^(\d+(-\d+)?)(,\d+(-\d+)?)*$/.test(clean);
}

function syncPageRangeQuickBar(forceCustom = false) {
    const val = (pageRangeInput.value || "").trim().toLowerCase();
    const isPreset = !forceCustom && (val === "all" || val === "odd" || val === "even");
    isCustomRangeMode = !isPreset;

    const valid = validatePageRange(val);
    if (valid) {
        pageRangeInput.classList.remove("input-invalid");
    } else {
        pageRangeInput.classList.add("input-invalid");
    }

    if (pageRangeCustomWrap) {
        pageRangeCustomWrap.style.display = isCustomRangeMode ? "block" : "none";
    }

    document.querySelectorAll(".btn-range-preset").forEach(btn => {
        if (isCustomRangeMode) {
            btn.classList.toggle("active", btn.dataset.range === "custom");
        } else {
            btn.classList.toggle("active", btn.dataset.range === val);
        }
    });
}

pageRangeInput.addEventListener("input", () => {
    syncPageRangeQuickBar(true);
    onActiveSettingsMutated(true);
});

document.querySelectorAll(".btn-range-preset").forEach(btn => {
    btn.addEventListener("click", () => {
        const range = btn.dataset.range;
        if (range === "custom") {
            const current = (pageRangeInput.value || "").trim().toLowerCase();
            if (current === "all" || current === "odd" || current === "even") {
                pageRangeInput.value = "";
            }
            syncPageRangeQuickBar(true);
            onActiveSettingsMutated(false);
            pageRangeInput.focus();
        } else {
            pageRangeInput.value = range;
            syncPageRangeQuickBar(false);
            onActiveSettingsMutated(true);
        }
    });
});

// =========================================================================
// Doğal Dil Baskı Komut Çubuğu (Aktif Dosya Bazlı)
// =========================================================================
if (nlpCommandInput) {
    nlpCommandInput.addEventListener("input", () => {
        const entry = getActiveEntry();
        if (entry) {
            entry.settings.nlpPrompt = nlpCommandInput.value;
        }
    });
}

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
        const s = entry.settings || createDefaultSettings();
        const isImg = isFileImage(entry.file);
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
                image_filter: isImg ? (s.imageFilter || "original") : "original"
            }
        };
    });
}

function applySparseSettingsToEntry(entry, delta) {
    if (!entry || !entry.settings || !delta || typeof delta !== "object") return false;
    const s = entry.settings;
    const isImg = isFileImage(entry.file);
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
        const rawRange = delta.page_range.trim();
        const lowerRange = rawRange.toLowerCase();
        if (lowerRange === "all" || lowerRange === "odd" || lowerRange === "even") {
            s.pageRangeMode = lowerRange;
            s.pageRangeValue = "";
        } else {
            s.pageRangeMode = "custom";
            s.pageRangeValue = rawRange;
        }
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
        else if (r === "odd") parts.push("Tek sayfalar");
        else if (r === "even") parts.push("Çift sayfalar");
        else parts.push(`Sayfa ${delta.page_range.trim()}`);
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
            bw_binarize: "S/B Belge",
            grayscale: "Gri Ton",
            color_enhanced: "Canlı Renkli"
        };
        const label = filterMap[delta.image_filter.trim().toLowerCase()];
        if (label) parts.push(label);
    }
    return parts.length > 0 ? parts.join(" · ") : "Güncellendi";
}

function showNlpStatusBadge(text, isError = false) {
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
            applySparseSettingsToEntry(entry, pendingDelta);
            clearNlpClarification();
            const statusText = `[NLP v2] #${candIdx + 1} ${candName}: ${formatNlpDeltaSummary(pendingDelta)}`;
            entry.settings.nlpStatusText = statusText;
            entry.settings.nlpStatusError = false;
            if (candIdx !== activeFileIndex) {
                selectFileEntry(candIdx);
            } else {
                loadActiveEntrySettings();
                renderFileChips();
                updateSelectionSummary();
                schedulePreview();
            }
            showNlpStatusBadge(statusText, false);
        });
        candRow.appendChild(btn);
    });

    nlpClarificationBox.innerHTML = "";
    nlpClarificationBox.appendChild(header);
    nlpClarificationBox.appendChild(candRow);
    nlpClarificationBox.style.display = "flex";
    showNlpStatusBadge("[NLP v2] Hedef dosya seçimi bekleniyor", false);
}

function applyNlpResponse(data, fallbackActiveIndex = activeFileIndex) {
    if (!data || typeof data !== "object") return;

    if (data.ambiguous && data.clarification) {
        renderNlpClarification(data.clarification);
        return;
    }

    clearNlpClarification();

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
                if (applySparseSettingsToEntry(fileEntries[idx], delta)) {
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
            const activeEntry = getActiveEntry();
            if (activeEntry) {
                activeEntry.settings.nlpStatusText = errText;
                activeEntry.settings.nlpStatusError = true;
            }
            showNlpStatusBadge(errText, true);
            return;
        }
    } else if (fileEntries.length > 0) {
        const safeIdx = Math.max(0, Math.min(fileEntries.length - 1, fallbackActiveIndex));
        applySparseSettingsToEntry(fileEntries[safeIdx], data);
        affectedIndices.add(safeIdx);
        opSummaries.push(`#${safeIdx + 1} ${formatNlpDeltaSummary(data)}`);
    }

    const activeWasAffected = affectedIndices.has(activeFileIndex);
    const partialNote = unmatchedOpsCount > 0 ? ` (${unmatchedOpsCount} hedef eşleşmedi)` : "";
    const statusText = ops.length > 0
        ? `[NLP v2] ${opSummaries.length} işlem uygulandı: ${opSummaries.join(" · ")}${partialNote}`
        : `[NLP v2] ${opSummaries[0] || formatNlpDeltaSummary(data)}`;

    const activeEntry = getActiveEntry();
    if (activeEntry) {
        activeEntry.settings.nlpStatusText = statusText;
        activeEntry.settings.nlpStatusError = false;
    }

    if (activeWasAffected || ops.length === 0) {
        loadActiveEntrySettings();
        renderFileChips();
        updateSelectionSummary();
        schedulePreview();
    } else {
        renderFileChips();
        updateSelectionSummary();
        showNlpStatusBadge(statusText, false);
    }
}

function applyNlpParsedConfig(data) {
    applyNlpResponse(data, activeFileIndex);
}

async function submitNlpPrompt(rawPrompt) {
    const promptText = String(rawPrompt !== undefined ? rawPrompt : (nlpCommandInput ? nlpCommandInput.value : "")).trim();
    saveActiveEntrySettings();
    const targetEntry = getActiveEntry();
    const sentActiveIndex = fileEntries.length > 0 ? activeFileIndex : 0;

    if (!promptText) {
        showNlpStatusBadge("Lütfen bir baskı komutu yazın.", true);
        saveActiveEntrySettings();
        return;
    }

    clearNlpClarification();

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
        if (getActiveEntry() === targetEntry) {
            showNlpStatusBadge(`Komut hatası: ${err.message}`, true);
            saveActiveEntrySettings();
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
        const entry = getActiveEntry();
        if (entry) entry.settings.nlpPrompt = p;
        submitNlpPrompt(p);
    });
});

function resetStationForm(clearBundle = true) {
    if (autoResetTimer) {
        clearInterval(autoResetTimer);
        autoResetTimer = null;
    }
    if (applyAllFeedbackTimer) {
        clearTimeout(applyAllFeedbackTimer);
        applyAllFeedbackTimer = null;
    }
    if (applyAllFeedback) applyAllFeedback.style.display = "none";
    if (previewDebounceTimer) clearTimeout(previewDebounceTimer);
    if (previewAbortController) {
        previewAbortController.abort();
        previewAbortController = null;
    }
    if (previewSection) previewSection.style.display = "none";
    if (previewGallery) previewGallery.innerHTML = "";
    fileEntries = [];
    activeFileIndex = 0;
    fileInput.value = "";
    if (fileBadge) fileBadge.textContent = "";
    if (fileChipsList) {
        fileChipsList.style.display = "none";
        fileChipsList.innerHTML = "";
    }
    if (activeFileBanner) activeFileBanner.style.display = "none";

    dropArea.style.display = "flex";
    if (settingsPlaceholder) settingsPlaceholder.style.display = "block";
    if (fileSelectedRow) fileSelectedRow.style.display = "none";
    if (settingsWorkspace) settingsWorkspace.style.display = "none";

    copies = 1;
    copiesVal.textContent = "1";
    isColor = false;
    btnColorBw.classList.add("active");
    btnColorColor.classList.remove("active");
    isDuplex = true;
    btnDuplexDouble.classList.add("active");
    btnDuplexSingle.classList.remove("active");
    selectedPaperSize = "A4";
    btnPaperA4.classList.add("active");
    btnPaperA3.classList.remove("active");
    selectedOrientation = "auto";
    btnOrientAuto.classList.add("active");
    btnOrientPortrait.classList.remove("active");
    btnOrientLandscape.classList.remove("active");
    selectedNup = 1;
    btnNup1.classList.add("active");
    btnNup2.classList.remove("active");
    btnNup4.classList.remove("active");
    pageRangeInput.value = "all";
    syncPageRangeQuickBar(false);

    if (nlpCommandInput) nlpCommandInput.value = "";
    clearNlpClarification();
    if (nlpStatusBadge) {
        nlpStatusBadge.style.display = "none";
        nlpStatusBadge.textContent = "";
        nlpStatusBadge.classList.remove("error");
    }
    btnSubmit.innerHTML = defaultSubmitBtnHtml;
    btnSubmit.disabled = true;

    // CamScanner Sıfırla
    isImageFile = false;
    selectedImageFilter = "original";
    selectedRotation = 0;
    selectedCropBox = null;
    if (rotateAngleBadge) rotateAngleBadge.textContent = "0°";
    if (cropStatusBadge) cropStatusBadge.textContent = "Tam";
    if (camscannerPanel) camscannerPanel.style.display = "none";
    if (filterButtons) {
        filterButtons.forEach(b => {
            if (b.dataset.filter === "original") b.classList.add("active");
            else b.classList.remove("active");
        });
    }

    if (clearBundle) {
        activeBundleId = null;
        activeBundleTag = null;
        bundleFiles = [];
    }
    updateBundleUI();

    resultView.style.display = "none";
    uploadView.style.display = "flex";
    updateSelectionSummary();
}

btnReset.addEventListener("click", () => resetStationForm(true));

if (btnBundleNewCustomer) {
    btnBundleNewCustomer.addEventListener("click", () => resetStationForm(true));
}

if (btnAddToBundle) {
    btnAddToBundle.addEventListener("click", () => {
        if (autoResetTimer) {
            clearInterval(autoResetTimer);
            autoResetTimer = null;
        }
        resetStationForm(false);
    });
}

// =========================================================================
// CamScanner & Belge Filtresi Olayları (Aktif Dosya Bazlı)
// =========================================================================
if (filterButtons) {
    filterButtons.forEach(btn => {
        btn.addEventListener("click", () => {
            filterButtons.forEach(b => b.classList.remove("active"));
            btn.classList.add("active");
            selectedImageFilter = btn.dataset.filter || "original";
            onActiveSettingsMutated(true);
        });
    });
}

if (btnRotateImg) {
    btnRotateImg.addEventListener("click", () => {
        selectedRotation = (selectedRotation + 90) % 360;
        if (rotateAngleBadge) rotateAngleBadge.textContent = `${selectedRotation}°`;
        onActiveSettingsMutated(true);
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
        const entry = getActiveEntry();
        if (!entry) return;
        const file = entry.file;
        const box = entry.settings.cropBox;
        const lPct = box ? Math.round(box[0] * 100) : 0;
        const tPct = box ? Math.round(box[1] * 100) : 0;
        const rPct = box ? Math.round((1.0 - box[2]) * 100) : 0;
        const bPct = box ? Math.round((1.0 - box[3]) * 100) : 0;

        if (cropSliderL) cropSliderL.value = lPct;
        if (cropSliderT) cropSliderT.value = tPct;
        if (cropSliderR) cropSliderR.value = rPct;
        if (cropSliderB) cropSliderB.value = bPct;

        if (btnPresetFull && btnPresetM5 && btnPresetM10) {
            const isFull = lPct === 0 && tPct === 0 && rPct === 0 && bPct === 0;
            const isM5 = lPct === 5 && tPct === 5 && rPct === 5 && bPct === 5;
            const isM10 = lPct === 10 && tPct === 10 && rPct === 10 && bPct === 10;
            btnPresetFull.classList.toggle("active", isFull);
            btnPresetM5.classList.toggle("active", isM5);
            btnPresetM10.classList.toggle("active", isM10);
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
        if (cropModal) cropModal.style.display = "none";
        onActiveSettingsMutated(true);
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
        if (cropModal) cropModal.style.display = "none";
        onActiveSettingsMutated(true);
    });
}

// Kasaya Gönder (Tüm Dosyaları Bağımsız Ayarlarıyla Tek Atomik POST /api/upload İsteğinde İlet)
btnSubmit.addEventListener("click", async () => {
    if (!fileEntries || fileEntries.length === 0) return;
    saveActiveEntrySettings();

    btnSubmit.disabled = true;
    progressModal.style.display = "flex";
    modalStatus.textContent = "Bağlantı kuruluyor...";
    modalSub.textContent = "Güvenlik kontrolü yapılıyor, lütfen bekleyin...";

    const totalCount = fileEntries.length;

    try {
        // 1. Güncel QR Token'ı tek seferde al
        const qrRes = await fetch(`/api/kiosk/qr?_=${Date.now()}`, {
            cache: "no-store",
            headers: { "Cache-Control": "no-cache" }
        });
        if (!qrRes.ok) throw new Error("Sunucu oturum anahtarı alınamadı");
        const qrData = await qrRes.json();
        const freshToken = qrData.token;

        // 2. Tek PoW challenge al ve çöz
        btnSubmit.textContent = totalCount > 1 ? `Doğrulanıyor (${totalCount} dosya)...` : "Doğrulanıyor...";
        modalStatus.textContent = totalCount > 1
            ? `Belgeler doğrulanıyor (${totalCount} dosya)...`
            : "Belge doğrulanıyor...";
        modalSub.textContent = "Güvenlik anahtarı hesaplanıyor, lütfen bekleyin...";

        const chalRes = await fetch("/api/challenge");
        if (!chalRes.ok) throw new Error("Güvenlik anahtarı alınamadı");
        const chalData = await chalRes.json();
        const nonce = await solvePoWAsync(chalData.challenge, chalData.difficulty || 16);

        btnSubmit.textContent = totalCount > 1 ? `Gönderiliyor (${totalCount} dosya)...` : "Gönderiliyor...";
        modalStatus.textContent = totalCount > 1
            ? `Belgeler gönderiliyor (${totalCount} dosya)...`
            : "Belge gönderiliyor...";
        modalSub.textContent = totalCount > 1
            ? `${totalCount} dosya güvenli aktarılıyor...`
            : fileEntries[0].file.name;

        // 3. Tek FormData içinde tüm dosyaları ve file_settings JSON'ını gönder
        const formData = new FormData();
        for (const entry of fileEntries) {
            formData.append("files", entry.file);
        }

        const fileSettingsPayload = fileEntries.map((entry) => {
            const s = entry.settings;
            const isImg = isFileImage(entry.file);
            return {
                copies: s.copies,
                color: s.color,
                duplex: s.duplex,
                page_range: getEffectivePageRange(s),
                paper_size: s.paperSize,
                orientation: s.orientation,
                nup: s.nup,
                image_filter: isImg ? (s.imageFilter || "original") : "original",
                rotation: isImg ? (s.rotation || 0) : 0,
                crop_box: (isImg && s.cropBox) ? s.cropBox : null
            };
        });

        const firstEntry = fileEntries[0];
        const firstSettings = firstEntry.settings;
        const firstIsImage = isFileImage(firstEntry.file);

        formData.append("file_settings", JSON.stringify(fileSettingsPayload));
        formData.append("token", freshToken);
        formData.append("pow_challenge", chalData.challenge);
        formData.append("pow_nonce", nonce);
        formData.append("copies", firstSettings.copies);
        formData.append("color", firstSettings.color);
        formData.append("duplex", firstSettings.duplex);
        formData.append("page_range", getEffectivePageRange(firstSettings));
        formData.append("paper_size", firstSettings.paperSize);
        formData.append("orientation", firstSettings.orientation);
        formData.append("nup", String(firstSettings.nup));
        formData.append("image_filter", firstIsImage ? (firstSettings.imageFilter || "original") : "original");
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
            throw new Error(err.detail || "Belge gönderimi başarısız oldu");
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
        btnSubmit.innerHTML = defaultSubmitBtnHtml;
        btnSubmit.disabled = false;

        progressModal.style.display = "none";
        uploadView.style.display = "none";
        resultView.style.display = "flex";
        tagNumber.textContent = activeBundleTag || "#---";

        // 15 saniye sonra bir sonraki müşteri için otomatik sıfırla
        let rem = 15;
        resetCountdown.textContent = rem;
        if (autoResetTimer) clearInterval(autoResetTimer);
        autoResetTimer = setInterval(() => {
            rem--;
            resetCountdown.textContent = rem;
            if (rem <= 0) {
                resetStationForm(true);
            }
        }, 1000);

    } catch (err) {
        btnSubmit.innerHTML = defaultSubmitBtnHtml;
        btnSubmit.disabled = fileEntries.length === 0;
        progressModal.style.display = "none";
        alert("Hata: " + err.message);
    }
});

window.addEventListener("DOMContentLoaded", async () => {
    updateBundleUI();
    updateSelectionSummary();
    await fetchQR();
    startQRCountdown();
});
