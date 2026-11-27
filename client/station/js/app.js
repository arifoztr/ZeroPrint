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
let autoNupFromLandscape = false;
let autoResetTimer = null;

// Canlı Sıra Durumu Takip State (Sadece bellek içi, kalıcı depolama yok)
let activeStatusToken = null;
let jobStatusWs = null;
let jobStatusWsReconnectTimer = null;
let jobStatusPollTimer = null;
let jobStatusWsRetries = 0;
let jobStatusLastTerminal = false;
let jobStatusGeneration = 0;
const JOB_STATUS_POLL_INTERVAL_MS = 3500;
const JOB_STATUS_WS_RECONNECT_MS = 3000;
const JOB_STATUS_WS_MAX_RETRIES = 6;
const TERMINAL_JOB_STATUSES = new Set(["completed", "cancelled", "failed", "expired"]);
let autoResetAt = 0;
let activeCropObjectUrl = null;
let isCustomRangeMode = false;
let applyAllFeedbackTimer = null;

// Aktif Sepet (Çoklu Dosya / Tek Sıra Numarası) State
let activeBundleId = null;
let activeBundleTag = null;
let bundleFiles = [];

// CamScanner & Belge Filtresi State (Aktif Dosya İçin)
let isImageFile = false;
let selectedImageFilter = "original";
let userSelectedImageFilter = false;
let selectedRotation = 0;
let selectedCropBox = null;

// ID Card 2-in-1 Mode State
let isIdCardStaging = false;
let pendingIdBackFile = null;
let pendingIdBackRotation = 0;
let pendingIdBackCropBox = null;
let cropTargetSide = "front";
let activeFrontThumbUrl = null;
let activeFrontThumbFile = null;
let activeBackThumbUrl = null;
let activeBackThumbFile = null;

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
const liveQueuePanel = document.getElementById("live-queue-panel");
const liveQueueStepper = document.getElementById("live-queue-stepper");
const liveStatusDot = document.getElementById("live-status-dot");
const liveStatusLabel = document.getElementById("live-status-label");
const liveStatusMeta = document.getElementById("live-status-meta");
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
const camscannerHint = document.getElementById("camscanner-hint");
const camscannerActions = document.getElementById("camscanner-actions");
const filterButtons = document.querySelectorAll("#filter-toggle-group .toggle-btn");
const btnRotateImg = document.getElementById("btn-rotate-img");
const rotateAngleBadge = document.getElementById("rotate-angle-badge");
const btnCropOpen = document.getElementById("btn-crop-open");
const cropStatusBadge = document.getElementById("crop-status-badge");

// ID Card 2-in-1 Elements
const btnIdCardMode = document.getElementById("btn-id-card-mode");
const btnAddIdCard = document.getElementById("btn-add-id-card");
const idCardPanel = document.getElementById("id-card-panel");
const btnIdCardCancel = document.getElementById("btn-id-card-cancel");
const idCardNotice = document.getElementById("id-card-notice");
const idCardLockedSpec = document.getElementById("id-card-locked-spec");
const idFrontSlot = document.getElementById("id-front-slot");
const idFrontInput = document.getElementById("id-front-input");
const idFrontThumb = document.getElementById("id-front-thumb");
const idFrontPlaceholder = document.getElementById("id-front-placeholder");
const idFrontStatus = document.getElementById("id-front-status");
const btnIdFrontPick = document.getElementById("btn-id-front-pick");
const btnIdFrontRotate = document.getElementById("btn-id-front-rotate");
const idFrontAngle = document.getElementById("id-front-angle");
const btnIdFrontCrop = document.getElementById("btn-id-front-crop");
const idFrontCropBadge = document.getElementById("id-front-crop-badge");
const idBackSlot = document.getElementById("id-back-slot");
const idBackInput = document.getElementById("id-back-input");
const idBackThumb = document.getElementById("id-back-thumb");
const idBackPlaceholder = document.getElementById("id-back-placeholder");
const idBackStatus = document.getElementById("id-back-status");
const btnIdBackPick = document.getElementById("btn-id-back-pick");
const btnIdBackRotate = document.getElementById("btn-id-back-rotate");
const idBackAngle = document.getElementById("id-back-angle");
const btnIdBackCrop = document.getElementById("btn-id-back-crop");
const idBackCropBadge = document.getElementById("id-back-crop-badge");
const btnIdBackClear = document.getElementById("btn-id-back-clear");
const groupDuplex = btnDuplexSingle ? btnDuplexSingle.closest(".form-group") : null;
const groupPaperSize = btnPaperA4 ? btnPaperA4.closest(".form-group") : null;
const groupPageRange = pageRangeInput ? pageRangeInput.closest(".form-group") : null;
const groupOrientation = btnOrientAuto ? btnOrientAuto.closest(".form-group") : null;
const groupNup = btnNup1 ? btnNup1.closest(".form-group") : null;

// Crop Modal Elements
const cropModal = document.getElementById("crop-modal");
const cropModalTitle = document.getElementById("crop-modal-title");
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

// Encrypted PDF Password Elements
const pdfPasswordPanel = document.getElementById("pdf-password-panel");
const pdfPasswordStatus = document.getElementById("pdf-password-status");
const pdfPasswordMessage = document.getElementById("pdf-password-message");
const pdfPasswordInput = document.getElementById("pdf-password-input");
const btnTogglePdfPassword = document.getElementById("btn-toggle-pdf-password");
const btnUnlockPdfPassword = document.getElementById("btn-unlock-pdf-password");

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
        userSelectedImageFilter: false,
        rotation: 0,
        cropBox: null,
        backRotation: 0,
        backCropBox: null,
        password: "",
        requiresPassword: false,
        passwordUnlocked: false,
        passwordError: ""
    };
}

function generateIdCardGroupId() {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
        return crypto.randomUUID();
    }
    return `idcard_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
}

function getEntryDisplayName(entry) {
    if (!entry) return "";
    if (entry.isIdCard) {
        return entry.backFile ? "Kimlik Fotokopisi (Ön+Arka)" : "Kimlik Fotokopisi (Ön Yüz)";
    }
    return entry.file ? entry.file.name : "";
}

function getEntryTotalSizeBytes(entry) {
    if (!entry) return 0;
    let total = entry.file ? entry.file.size : 0;
    if (entry.isIdCard && entry.backFile) {
        total += entry.backFile.size;
    }
    return total;
}

function revokeIdThumbUrls(side = "both") {
    if (side === "front" || side === "both") {
        if (idFrontThumb) {
            idFrontThumb.src = "";
            idFrontThumb.style.display = "none";
            idFrontThumb.style.transform = "";
        }
        if (activeFrontThumbUrl) {
            try { URL.revokeObjectURL(activeFrontThumbUrl); } catch (e) {}
            activeFrontThumbUrl = null;
        }
        activeFrontThumbFile = null;
    }
    if (side === "back" || side === "both") {
        if (idBackThumb) {
            idBackThumb.src = "";
            idBackThumb.style.display = "none";
            idBackThumb.style.transform = "";
        }
        if (activeBackThumbUrl) {
            try { URL.revokeObjectURL(activeBackThumbUrl); } catch (e) {}
            activeBackThumbUrl = null;
        }
        activeBackThumbFile = null;
    }
}

function syncIdThumbSlot(side, file, rotation, cropBox) {
    const isFront = side === "front";
    const slotEl = isFront ? idFrontSlot : idBackSlot;
    const thumbEl = isFront ? idFrontThumb : idBackThumb;
    const placeholderEl = isFront ? idFrontPlaceholder : idBackPlaceholder;
    const statusEl = isFront ? idFrontStatus : idBackStatus;
    const rotateBtn = isFront ? btnIdFrontRotate : btnIdBackRotate;
    const cropBtn = isFront ? btnIdFrontCrop : btnIdBackCrop;
    const angleEl = isFront ? idFrontAngle : idBackAngle;
    const cropBadgeEl = isFront ? idFrontCropBadge : idBackCropBadge;
    const pickBtn = isFront ? btnIdFrontPick : btnIdBackPick;
    const clearBtn = isFront ? null : btnIdBackClear;

    if (slotEl) slotEl.classList.toggle("has-file", Boolean(file));
    if (rotateBtn) rotateBtn.disabled = !file;
    if (cropBtn) cropBtn.disabled = !file;
    if (clearBtn) clearBtn.style.display = file ? "inline-flex" : "none";
    if (pickBtn) {
        pickBtn.textContent = isFront
            ? (file ? "Ön Yüzü Değiştir" : "Ön Yüz Seç")
            : (file ? "Arka Yüzü Değiştir" : "Arka Yüz Seç");
    }
    if (angleEl) angleEl.textContent = `${Number(rotation) || 0}°`;
    if (cropBadgeEl) cropBadgeEl.textContent = cropBox ? "Kırpıldı" : "Tam";

    if (!file) {
        revokeIdThumbUrls(side);
        if (placeholderEl) placeholderEl.style.display = "flex";
        if (statusEl) statusEl.textContent = isFront ? "Seçilmedi" : "İsteğe bağlı / Seçilmedi";
        return;
    }

    if (placeholderEl) placeholderEl.style.display = "none";
    if (statusEl) {
        statusEl.textContent = file.name;
        statusEl.title = file.name;
    }

    const currentFile = isFront ? activeFrontThumbFile : activeBackThumbFile;
    if (currentFile !== file) {
        revokeIdThumbUrls(side);
        if (typeof URL !== "undefined" && typeof URL.createObjectURL === "function") {
            const objUrl = URL.createObjectURL(file);
            if (isFront) {
                activeFrontThumbUrl = objUrl;
                activeFrontThumbFile = file;
            } else {
                activeBackThumbUrl = objUrl;
                activeBackThumbFile = file;
            }
            if (thumbEl) {
                thumbEl.src = objUrl;
                thumbEl.style.display = "block";
            }
        }
    } else if (thumbEl) {
        thumbEl.style.display = "block";
    }
    if (thumbEl) {
        const rot = Number(rotation) || 0;
        thumbEl.style.transform = rot ? `rotate(${rot}deg)` : "";
    }
}

function setIdCardNotice(message, isError = false) {
    if (!idCardNotice) return;
    if (!message) {
        idCardNotice.style.display = "none";
        idCardNotice.textContent = "";
        idCardNotice.classList.remove("is-error");
        return;
    }
    idCardNotice.textContent = message;
    idCardNotice.classList.toggle("is-error", Boolean(isError));
    idCardNotice.style.display = "block";
}

function syncIdCardPrintControlsUI(isIdCardActive) {
    const hideDisplay = isIdCardActive ? "none" : "";
    [groupDuplex, groupPaperSize, groupPageRange, groupOrientation, groupNup].forEach((el) => {
        if (el) el.style.display = hideDisplay;
    });
    if (idCardLockedSpec) {
        idCardLockedSpec.style.display = isIdCardActive ? "flex" : "none";
    }
    if (camscannerActions) {
        camscannerActions.style.display = isIdCardActive ? "none" : "grid";
    }
    if (camscannerHint) {
        camscannerHint.textContent = isIdCardActive ? "Kimlik Modu (Ön & Arka)" : "Önerilen: S/B Belge";
    }
}

function syncIdCardPanelUI() {
    const activeEntry = getActiveEntry();
    const activeIsIdCard = Boolean(activeEntry && activeEntry.isIdCard);
    const showPanel = Boolean(isIdCardStaging || activeIsIdCard);

    if (btnIdCardMode) {
        btnIdCardMode.classList.toggle("is-active", showPanel);
    }
    if (settingsPlaceholder && fileEntries.length === 0) {
        settingsPlaceholder.style.display = isIdCardStaging ? "none" : "block";
    }
    if (!idCardPanel) return;

    if (!showPanel) {
        idCardPanel.style.display = "none";
        setIdCardNotice("");
        revokeIdThumbUrls("both");
        return;
    }

    idCardPanel.style.display = "flex";
    if (btnIdCardCancel) {
        btnIdCardCancel.style.display = isIdCardStaging ? "inline-flex" : "none";
    }

    if (isIdCardStaging) {
        syncIdThumbSlot("front", null, 0, null);
        syncIdThumbSlot("back", pendingIdBackFile, pendingIdBackRotation, pendingIdBackCropBox);
        if (pendingIdBackFile) {
            setIdCardNotice("Arka yüz seçildi. Devam etmek için lütfen kimliğin ön yüzünü de seçin.", false);
        } else {
            setIdCardNotice("");
        }
    } else if (activeEntry && activeEntry.isIdCard) {
        setIdCardNotice("");
        const s = activeEntry.settings;
        syncIdThumbSlot("front", activeEntry.file, s.rotation || 0, s.cropBox || null);
        syncIdThumbSlot("back", activeEntry.backFile || null, s.backRotation || 0, s.backCropBox || null);
    }
}

function createIdCardEntry(frontFile, backFile = null, backRotation = 0, backCropBox = null) {
    const settings = createDefaultSettings();
    settings.duplex = false;
    settings.paperSize = "A4";
    settings.orientation = "portrait";
    settings.nup = 1;
    settings.pageRangeMode = "all";
    settings.pageRangeValue = "";
    settings.imageFilter = "bw_binarize";
    settings.userSelectedImageFilter = false;
    settings.rotation = 0;
    settings.cropBox = null;
    settings.backRotation = Number(backRotation) || 0;
    settings.backCropBox = backCropBox ? [...backCropBox] : null;
    return {
        file: frontFile,
        backFile: backFile || null,
        isIdCard: true,
        idCardGroup: generateIdCardGroupId(),
        settings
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

function wipeEntryPdfPassword(entry) {
    if (!entry || !entry.settings) return;
    entry.settings.password = "";
    entry.settings.requiresPassword = false;
    entry.settings.passwordUnlocked = false;
    entry.settings.passwordError = "";
}

function wipeAllPdfPasswords() {
    if (Array.isArray(fileEntries)) {
        fileEntries.forEach(wipeEntryPdfPassword);
    }
    if (pdfPasswordInput) {
        pdfPasswordInput.value = "";
        pdfPasswordInput.type = "password";
    }
    if (btnTogglePdfPassword) {
        btnTogglePdfPassword.textContent = "Göster";
    }
    if (pdfPasswordPanel) {
        pdfPasswordPanel.style.display = "none";
        pdfPasswordPanel.classList.remove("is-error");
    }
    if (pdfPasswordMessage) {
        pdfPasswordMessage.textContent = "Bu PDF şifreli — açmak için parolasını girin";
    }
    if (pdfPasswordStatus) {
        pdfPasswordStatus.textContent = "Kilitli";
    }
}

function syncPasswordPanelUI(entry, options = {}) {
    const { focusInput = false, selectInput = false, isError = false } = options;
    if (!pdfPasswordPanel) return;

    const s = entry && entry.settings ? entry.settings : null;
    const shouldShow = Boolean(s && s.requiresPassword && !s.passwordUnlocked);

    if (!shouldShow) {
        pdfPasswordPanel.style.display = "none";
        pdfPasswordPanel.classList.remove("is-error");
        if (pdfPasswordInput) {
            pdfPasswordInput.value = "";
            pdfPasswordInput.type = "password";
        }
        if (btnTogglePdfPassword) {
            btnTogglePdfPassword.textContent = "Göster";
        }
        if (pdfPasswordMessage) {
            pdfPasswordMessage.textContent = "Bu PDF şifreli — açmak için parolasını girin";
        }
        if (pdfPasswordStatus) {
            pdfPasswordStatus.textContent = "Kilitli";
        }
        return;
    }

    const isErrState = Boolean(
        isError || (s.passwordError && /hatalı|yanlış|boş|geçersiz/i.test(s.passwordError))
    );
    pdfPasswordPanel.style.display = "flex";
    pdfPasswordPanel.classList.toggle("is-error", isErrState);
    if (pdfPasswordStatus) {
        pdfPasswordStatus.textContent = isErrState ? "Hatalı Parola" : "Kilitli";
    }
    if (pdfPasswordMessage) {
        pdfPasswordMessage.textContent = s.passwordError
            ? s.passwordError
            : "Bu PDF şifreli — açmak için parolasını girin";
    }
    if (pdfPasswordInput) {
        pdfPasswordInput.value = s.password || "";
        pdfPasswordInput.type = "password";
    }
    if (btnTogglePdfPassword) {
        btnTogglePdfPassword.textContent = "Göster";
    }
    if (focusInput && pdfPasswordInput) {
        setTimeout(() => {
            pdfPasswordInput.focus();
            if (selectInput) pdfPasswordInput.select();
        }, 30);
    }
}

async function unlockActivePdfPassword() {
    const entry = getActiveEntry();
    if (!entry) return;
    const entered = pdfPasswordInput ? pdfPasswordInput.value : "";
    if (!entered) {
        entry.settings.requiresPassword = true;
        entry.settings.passwordUnlocked = false;
        entry.settings.passwordError = "Lütfen PDF parolasını girin.";
        syncPasswordPanelUI(entry, { focusInput: true, isError: true });
        if (pdfPasswordStatus) pdfPasswordStatus.textContent = "Parola Gerekli";
        return;
    }

    entry.settings.password = entered;
    entry.settings.passwordError = "";
    if (btnUnlockPdfPassword) {
        btnUnlockPdfPassword.disabled = true;
        btnUnlockPdfPassword.textContent = "Açılıyor...";
    }
    try {
        await fetchPreview();
    } finally {
        if (btnUnlockPdfPassword) {
            btnUnlockPdfPassword.disabled = false;
            btnUnlockPdfPassword.textContent = "Kilidi Aç";
        }
    }
}

if (btnTogglePdfPassword && pdfPasswordInput) {
    btnTogglePdfPassword.addEventListener("click", () => {
        const hidden = pdfPasswordInput.type === "password";
        pdfPasswordInput.type = hidden ? "text" : "password";
        btnTogglePdfPassword.textContent = hidden ? "Gizle" : "Göster";
        pdfPasswordInput.focus();
    });
}

if (btnUnlockPdfPassword) {
    btnUnlockPdfPassword.addEventListener("click", unlockActivePdfPassword);
}

if (pdfPasswordInput) {
    pdfPasswordInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
            e.preventDefault();
            e.stopPropagation();
            unlockActivePdfPassword();
        }
    });
    pdfPasswordInput.addEventListener("input", () => {
        const entry = getActiveEntry();
        if (entry && entry.settings) {
            entry.settings.password = pdfPasswordInput.value;
            if (pdfPasswordPanel && pdfPasswordPanel.classList.contains("is-error")) {
                pdfPasswordPanel.classList.remove("is-error");
                if (pdfPasswordStatus) pdfPasswordStatus.textContent = "Kilitli";
            }
        }
    });
}

function getEffectivePageRange(settings) {
    if (!settings) return "all";
    if (settings.pageRangeMode === "custom") {
        return (settings.pageRangeValue || "").trim() || "all";
    }
    return settings.pageRangeMode || "all";
}

function formatChipSettingsBadge(settings, entry = null) {
    if (entry && entry.isIdCard) {
        const colorText = settings.color ? "Renkli" : "S/B";
        const copiesText = `${settings.copies}x`;
        return `${colorText} · Tek · ${copiesText} · A4 Dikey`;
    }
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
    s.copies = copies;
    if (entry.isIdCard) {
        s.duplex = false;
        s.pageRangeMode = "all";
        s.pageRangeValue = "";
        s.paperSize = "A4";
        s.orientation = "portrait";
        s.nup = 1;
        s.imageFilter = selectedImageFilter || "bw_binarize";
        s.userSelectedImageFilter = Boolean(userSelectedImageFilter);
        return;
    }
    s.duplex = isDuplex;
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
    s.userSelectedImageFilter = Boolean(userSelectedImageFilter);
    s.rotation = selectedRotation;
    s.cropBox = selectedCropBox ? [...selectedCropBox] : null;
}

function setOrientationSelection(orientation) {
    selectedOrientation = (orientation === "portrait" || orientation === "landscape") ? orientation : "auto";
    if (btnOrientAuto) btnOrientAuto.classList.toggle("active", selectedOrientation === "auto");
    if (btnOrientPortrait) btnOrientPortrait.classList.toggle("active", selectedOrientation === "portrait");
    if (btnOrientLandscape) btnOrientLandscape.classList.toggle("active", selectedOrientation === "landscape");
}

function setNupSelection(nup) {
    selectedNup = (nup === 2 || nup === 4) ? nup : 1;
    if (btnNup1) btnNup1.classList.toggle("active", selectedNup === 1);
    if (btnNup2) btnNup2.classList.toggle("active", selectedNup === 2);
    if (btnNup4) btnNup4.classList.toggle("active", selectedNup === 4);
}

function handleOrientationChange(orientation) {
    setOrientationSelection(orientation);
    if (selectedOrientation === "landscape") {
        if (selectedNup === 1) {
            setNupSelection(2);
            autoNupFromLandscape = true;
        }
    } else if (autoNupFromLandscape && selectedNup === 2) {
        setNupSelection(1);
        autoNupFromLandscape = false;
    } else {
        autoNupFromLandscape = false;
    }
    onActiveSettingsMutated(true);
}

function handleNupChange(nup) {
    autoNupFromLandscape = false;
    setNupSelection(nup);
    onActiveSettingsMutated(true);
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

    autoNupFromLandscape = false;
    setOrientationSelection(s.orientation);
    setNupSelection(s.nup);

    if (s.pageRangeMode === "custom") {
        pageRangeInput.value = s.pageRangeValue || "";
        syncPageRangeQuickBar(true);
    } else {
        pageRangeInput.value = s.pageRangeMode || "all";
        syncPageRangeQuickBar(false);
    }

    isImageFile = Boolean(entry.isIdCard || isFileImage(entry.file));
    selectedImageFilter = s.imageFilter || (entry.isIdCard ? "bw_binarize" : "original");
    userSelectedImageFilter = Boolean(s.userSelectedImageFilter);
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
    syncIdCardPrintControlsUI(Boolean(entry.isIdCard));
    syncIdCardPanelUI();
    syncPasswordPanelUI(entry);
}

function updateActiveChipSummary() {
    if (!fileChipsList) return;
    const entry = getActiveEntry();
    if (!entry) return;
    const chipEl = fileChipsList.querySelector(`.file-chip[data-index="${activeFileIndex}"]`);
    if (!chipEl) return;
    const badgeEl = chipEl.querySelector(".file-chip-settings");
    if (badgeEl) {
        badgeEl.textContent = formatChipSettingsBadge(entry.settings, entry);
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
        activeFileBannerText.innerHTML = `Düzenlenen dosya: <strong>${escapeHtml(getEntryDisplayName(entry))}</strong>`;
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
        chip.className = "file-chip" + (idx === activeFileIndex ? " active" : "");
        chip.setAttribute("data-index", String(idx));
        chip.setAttribute("role", "tab");
        chip.setAttribute("aria-selected", idx === activeFileIndex ? "true" : "false");
        chip.tabIndex = 0;

        const displayName = getEntryDisplayName(entry);
        const sizeMb = (getEntryTotalSizeBytes(entry) / (1024 * 1024)).toFixed(2);
        const settingsSummary = formatChipSettingsBadge(entry.settings, entry);
        const idBadgeHtml = entry.isIdCard ? `<span class="file-chip-id-badge">[KİMLİK]</span>` : "";
        let lockBadgeHtml = "";
        if (entry.settings && entry.settings.requiresPassword) {
            lockBadgeHtml = entry.settings.passwordUnlocked
                ? `<span class="file-chip-lock is-unlocked">[AÇIK]</span>`
                : `<span class="file-chip-lock is-locked">[ŞİFRELİ]</span>`;
        }

        chip.innerHTML = `
            <span class="file-chip-index">#${idx + 1}</span>
            <span class="file-chip-name">${escapeHtml(displayName)}</span>
            ${idBadgeHtml}
            ${lockBadgeHtml}
            <span class="file-chip-size">${sizeMb} MB</span>
            <span class="file-chip-settings">${escapeHtml(settingsSummary)}</span>
        `;

        const removeBtn = document.createElement("button");
        removeBtn.type = "button";
        removeBtn.className = "file-chip-remove";
        removeBtn.setAttribute("aria-label", `${displayName} dosyasını kaldır`);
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
    const wasStaging = isIdCardStaging;
    if (isIdCardStaging) {
        isIdCardStaging = false;
        pendingIdBackFile = null;
        pendingIdBackRotation = 0;
        pendingIdBackCropBox = null;
        revokeIdThumbUrls("back");
        if (idFrontInput) idFrontInput.value = "";
        if (idBackInput) idBackInput.value = "";
    }
    if (idx === activeFileIndex) {
        if (wasStaging) {
            loadActiveEntrySettings();
            renderFileChips();
            updateActiveFileBanner();
            updateSelectionSummary();
            if (btnSubmit) btnSubmit.disabled = fileEntries.length === 0;
            schedulePreview();
        }
        return;
    }
    if (!wasStaging) {
        saveActiveEntrySettings();
    }
    activeFileIndex = idx;
    loadActiveEntrySettings();
    renderFileChips();
    updateActiveFileBanner();
    updateSelectionSummary();
    if (btnSubmit) btnSubmit.disabled = fileEntries.length === 0;
    fetchPreview();
}

function removeFileEntry(idx) {
    if (idx < 0 || idx >= fileEntries.length) return;
    if (idx === activeFileIndex) {
        wipeEntryPdfPassword(fileEntries[idx]);
        fileEntries.splice(idx, 1);
        if (fileEntries.length === 0) {
            resetStationForm(false);
            return;
        }
        activeFileIndex = Math.min(idx, fileEntries.length - 1);
        loadActiveEntrySettings();
    } else {
        saveActiveEntrySettings();
        wipeEntryPdfPassword(fileEntries[idx]);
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
        if (isIdCardStaging) {
            selectionSummary.textContent = pendingIdBackFile
                ? "Kimlik Fotokopisi (Ön yüz bekleniyor)"
                : "Kimlik Fotokopisi Modu";
            selectionHint.textContent = pendingIdBackFile
                ? "Lütfen kimliğin en az ön yüzünü seçin"
                : "Ön yüz fotoğrafını seçin (arka yüz isteğe bağlı)";
            return;
        }
        selectionSummary.textContent = activeBundleTag
            ? `Sepet: ${activeBundleTag} (${bundleFiles.length} dosya)`
            : "Henüz belge seçilmedi";
        selectionHint.textContent = activeBundleTag
            ? `${activeBundleTag} sıra numarasına eklemek için belge seçin`
            : "Önce bir belge seçin";
        return;
    }

    const activeName = getEntryDisplayName(activeEntry);
    const colorLabel = isColor ? "Renkli" : "Siyah/Beyaz";
    const layoutLabel = activeEntry.isIdCard
        ? "Tek Yüz · A4 Dikey"
        : `${isDuplex ? "Arkalı Önlü" : "Tek Yüz"} · ${selectedPaperSize}`;
    selectionSummary.textContent = fileEntries.length > 1
        ? `${activeName}: ${colorLabel} · ${layoutLabel} · ${copies} kopya`
        : `${colorLabel} · ${layoutLabel} · ${copies} kopya`;
    const baseHint = fileEntries.length > 1
        ? `${fileEntries.length} dosya gönderime hazır (her biri kendi ayarlarıyla)`
        : `${activeName} gönderime hazır`;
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
    const targetFile = entry.file;
    const targetBackFile = entry.backFile || null;
    const displayName = getEntryDisplayName(entry);
    const s = entry.settings;
    const effectiveRange = getEffectivePageRange(s);
    if (!entry.isIdCard && !validatePageRange(effectiveRange)) {
        if (previewSection) previewSection.style.display = "flex";
        if (previewSummaryBadge) previewSummaryBadge.textContent = "Geçersiz sayfa aralığı (ör. 1-5, 8)";
        if (previewGallery) previewGallery.innerHTML = "";
        return;
    }

    if (previewSection) previewSection.style.display = "flex";
    if (previewSummaryBadge) {
        previewSummaryBadge.textContent = fileEntries.length > 1
            ? `${displayName}: Önizleme hazırlanıyor...`
            : "Önizleme hazırlanıyor...";
    }

    try {
        if (!currentToken) {
            await fetchQR();
        }
        if (
            currentSignal.aborted ||
            getActiveEntry() !== requestEntry ||
            requestEntry.file !== targetFile ||
            (requestEntry.backFile || null) !== targetBackFile
        ) return;

        const entryIsImage = isFileImage(entry.file);
        isColor = Boolean(s.color);
        isDuplex = entry.isIdCard ? false : Boolean(s.duplex);
        selectedImageFilter = s.imageFilter || (entry.isIdCard ? "bw_binarize" : "original");
        selectedRotation = Number(s.rotation) || 0;
        selectedCropBox = s.cropBox ? [...s.cropBox] : null;

        const formData = new FormData();
        formData.append("file", targetFile);
        formData.append("token", currentToken || "");
        if (entry.isIdCard) {
            formData.append("layout_mode", "id_card_2in1");
            formData.append("color", isColor);
            formData.append("duplex", "false");
            formData.append("page_range", "all");
            formData.append("paper_size", "A4");
            formData.append("orientation", "portrait");
            formData.append("nup", "1");
            formData.append("max_preview_pages", "6");
            formData.append("image_filter", selectedImageFilter);
            formData.append("rotation", String(selectedRotation));
            if (selectedCropBox) {
                formData.append("crop_box", JSON.stringify(selectedCropBox));
            }
            if (targetBackFile) {
                formData.append("back_file", targetBackFile);
                formData.append("back_rotation", String(s.backRotation || 0));
                if (s.backCropBox) {
                    formData.append("back_crop_box", JSON.stringify(s.backCropBox));
                }
            }
        } else {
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
            if (s.password) {
                formData.append("password", s.password);
            }
        }

        const res = await fetch("/api/preview", {
            method: "POST",
            body: formData,
            signal: currentSignal,
        });
        if (
            currentSignal.aborted ||
            getActiveEntry() !== requestEntry ||
            requestEntry.file !== targetFile ||
            (requestEntry.backFile || null) !== targetBackFile
        ) return;

        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            if (
                res.status === 422 &&
                (err.error_code === "PDF_PASSWORD_REQUIRED" || err.error_code === "PDF_INVALID_PASSWORD")
            ) {
                const isInvalidPwd = err.error_code === "PDF_INVALID_PASSWORD";
                s.requiresPassword = true;
                s.passwordUnlocked = false;
                s.passwordError = err.detail || (
                    isInvalidPwd
                        ? "Girilen PDF parolası hatalı. Lütfen kontrol edip tekrar deneyin."
                        : "Bu PDF şifreli. Açmak için parolasını girin."
                );
                syncPasswordPanelUI(requestEntry, {
                    focusInput: true,
                    selectInput: isInvalidPwd,
                    isError: isInvalidPwd
                });
                renderFileChips();
                if (previewSection) previewSection.style.display = "flex";
                if (previewSummaryBadge) {
                    previewSummaryBadge.textContent = fileEntries.length > 1
                        ? `${entry.file.name}: Parola doğrulaması gerekli`
                        : "Parola doğrulaması gerekli";
                }
                if (previewGallery) {
                    previewGallery.innerHTML = `<div class="preview-locked-note">Önizleme için yukarıdaki alandan PDF parolasını girin.</div>`;
                }
                return;
            }
            throw new Error(err.detail || "Önizleme alınamadı");
        }

        const data = await res.json();
        if (currentSignal.aborted || getActiveEntry() !== requestEntry || requestEntry.file !== targetFile || (requestEntry.backFile || null) !== targetBackFile) return;

        const hadLockState = Boolean(s.requiresPassword || s.password);
        if (s.password) {
            s.requiresPassword = true;
            s.passwordUnlocked = true;
            s.passwordError = "";
        } else {
            s.requiresPassword = false;
            s.passwordUnlocked = false;
            s.passwordError = "";
        }
        syncPasswordPanelUI(requestEntry);
        if (hadLockState) {
            renderFileChips();
        }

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
        const summaryText = fileEntries.length > 1 ? `${displayName}: ${coreSummary}` : coreSummary;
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
                        openZoomModal(`data:image/png;base64,${p.image_base64}`, `${displayName} — ${faceLabel}`);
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
                ? `${displayName}: Önizleme alınamadı`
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
        if (data.station_theme) {
            applyStationTheme(data.station_theme);
        }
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
        checkAutoResetDeadline();
    }
});
window.addEventListener("focus", () => {
    fetchQR(false);
    checkAutoResetDeadline();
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
        totalBytes += getEntryTotalSizeBytes(entry);
    });
    const totalMb = (totalBytes / (1024 * 1024)).toFixed(2);

    if (fileEntries.length > 1) {
        fileBadge.textContent = `${fileEntries.length} dosya seçildi (Toplam: ${totalMb} MB)`;
    } else {
        const singleMb = (getEntryTotalSizeBytes(fileEntries[0]) / (1024 * 1024)).toFixed(2);
        fileBadge.textContent = `${getEntryDisplayName(fileEntries[0])} (${singleMb} MB)`;
    }

    renderFileChips();
    updateActiveFileBanner();

    dropArea.style.display = "none";
    if (btnIdCardMode) btnIdCardMode.style.display = "none";
    if (settingsPlaceholder) settingsPlaceholder.style.display = "none";
    if (fileSelectedRow) fileSelectedRow.style.display = "flex";
    if (settingsWorkspace) settingsWorkspace.style.display = "flex";
    syncIdCardPanelUI();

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

    if (isIdCardStaging) {
        isIdCardStaging = false;
        pendingIdBackFile = null;
        pendingIdBackRotation = 0;
        pendingIdBackCropBox = null;
        revokeIdThumbUrls("back");
    }

    const prevLength = fileEntries.length;
    if (prevLength > 0) {
        saveActiveEntrySettings();
    }

    let addedCount = 0;
    incoming.forEach((file) => {
        const exists = fileEntries.some(
            (existing) =>
                !existing.isIdCard &&
                existing.file.name === file.name &&
                existing.file.size === file.size &&
                existing.file.lastModified === file.lastModified
        );
        if (!exists) {
            fileEntries.push({
                file,
                isIdCard: false,
                backFile: null,
                idCardGroup: null,
                settings: createDefaultSettings()
            });
            addedCount++;
        }
    });

    if (addedCount > 0) {
        userSelectedImageFilter = false;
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
            entry.settings.copies = src.copies;
            if (entry.isIdCard || activeEntry.isIdCard) return;
            entry.settings.duplex = src.duplex;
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
    const activeBwEntry = getActiveEntry();
    if (!userSelectedImageFilter && activeBwEntry && activeBwEntry.isIdCard && (selectedImageFilter === "original" || selectedImageFilter === "color_enhanced")) {
        selectedImageFilter = "bw_binarize";
        if (filterButtons) {
            filterButtons.forEach((b) => {
                b.classList.toggle("active", (b.dataset.filter || "original") === selectedImageFilter);
            });
        }
    }
    onActiveSettingsMutated(true);
});
btnColorColor.addEventListener("click", () => {
    isColor = true;
    btnColorColor.classList.add("active");
    btnColorBw.classList.remove("active");
    if (!userSelectedImageFilter && selectedImageFilter === "bw_binarize") {
        selectedImageFilter = "original";
        if (filterButtons) {
            filterButtons.forEach((b) => {
                b.classList.toggle("active", (b.dataset.filter || "original") === selectedImageFilter);
            });
        }
    }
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

btnOrientAuto.addEventListener("click", () => handleOrientationChange("auto"));
btnOrientPortrait.addEventListener("click", () => handleOrientationChange("portrait"));
btnOrientLandscape.addEventListener("click", () => handleOrientationChange("landscape"));

btnNup1.addEventListener("click", () => handleNupChange(1));
btnNup2.addEventListener("click", () => handleNupChange(2));
btnNup4.addEventListener("click", () => handleNupChange(4));

function validatePageRange(val) {
    if (!val || val.trim().toLowerCase() === "all" || val.trim().toLowerCase() === "odd" || val.trim().toLowerCase() === "even") {
        return true;
    }
    const clean = val.replace(/\s+/g, "");
    if (!/^(\d+(-\d+)?)(,\d+(-\d+)?)*$/.test(clean)) {
        return false;
    }
    const parts = clean.split(",");
    for (const part of parts) {
        if (part.includes("-")) {
            const [start, end] = part.split("-");
            if (!(Number(start) >= 1 && Number(end) >= 1 && Number(start) <= Number(end))) {
                return false;
            }
        } else if (!(Number(part) >= 1)) {
            return false;
        }
    }
    return true;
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

function checkAutoResetDeadline() {
    if (!autoResetAt) return;
    const rem = Math.max(0, Math.ceil((autoResetAt - Date.now()) / 1000));
    if (resetCountdown) resetCountdown.textContent = rem;
    if (Date.now() >= autoResetAt || rem <= 0) {
        resetStationForm(true);
    }
}

function revokeCropObjectUrl() {
    if (activeCropObjectUrl) {
        try {
            URL.revokeObjectURL(activeCropObjectUrl);
        } catch (e) {}
        activeCropObjectUrl = null;
    }
}

function closeCropModal() {
    if (cropModal) cropModal.style.display = "none";
    if (cropTargetImg) cropTargetImg.src = "";
    cropTargetSide = "front";
    revokeCropObjectUrl();
}

// =========================================================================
// Canlı Sıra Durumu Takibi (WebSocket + HTTP Fallback)
// =========================================================================
function stopJobStatusPolling() {
    if (jobStatusPollTimer) {
        clearInterval(jobStatusPollTimer);
        jobStatusPollTimer = null;
    }
}

function stopJobStatusTracking(resetUi = true) {
    jobStatusGeneration++;
    activeStatusToken = null;
    if (jobStatusWsReconnectTimer) {
        clearTimeout(jobStatusWsReconnectTimer);
        jobStatusWsReconnectTimer = null;
    }
    stopJobStatusPolling();
    if (jobStatusWs) {
        jobStatusWs.onopen = null;
        jobStatusWs.onmessage = null;
        jobStatusWs.onerror = null;
        jobStatusWs.onclose = null;
        try {
            jobStatusWs.close();
        } catch (e) {}
        jobStatusWs = null;
    }
    jobStatusWsRetries = 0;

    if (resetUi) {
        jobStatusLastTerminal = false;
        if (liveQueuePanel) {
            liveQueuePanel.style.display = "none";
            liveQueuePanel.classList.remove("is-queued", "is-printing", "is-completed", "is-error");
        }
        if (liveQueueStepper) {
            liveQueueStepper.querySelectorAll(".live-step").forEach((stepEl) => {
                stepEl.classList.remove("is-active", "is-done", "is-error");
            });
        }
        if (liveStatusLabel) {
            liveStatusLabel.textContent = "Sıra durumu bağlanıyor...";
        }
        if (liveStatusMeta) {
            liveStatusMeta.textContent = "";
        }
    }
}

function renderJobStatusSnapshot(snapshot) {
    if (!liveQueuePanel || !snapshot || typeof snapshot !== "object") return;

    const status = String(snapshot.status || "queued").toLowerCase();
    liveQueuePanel.style.display = "flex";
    liveQueuePanel.classList.remove("is-queued", "is-printing", "is-completed", "is-error");

    const stepQueued = liveQueueStepper ? liveQueueStepper.querySelector('[data-step="queued"]') : null;
    const stepPrinting = liveQueueStepper ? liveQueueStepper.querySelector('[data-step="printing"]') : null;
    const stepCompleted = liveQueueStepper ? liveQueueStepper.querySelector('[data-step="completed"]') : null;
    [stepQueued, stepPrinting, stepCompleted].forEach((el) => {
        if (el) el.classList.remove("is-active", "is-done", "is-error");
    });

    let fallbackLabel = "Sırada Bekliyor";
    if (status === "queued") {
        liveQueuePanel.classList.add("is-queued");
        if (stepQueued) stepQueued.classList.add("is-active");
        fallbackLabel = "Sırada Bekliyor";
    } else if (status === "printing") {
        liveQueuePanel.classList.add("is-printing");
        if (stepQueued) stepQueued.classList.add("is-done");
        if (stepPrinting) stepPrinting.classList.add("is-active");
        fallbackLabel = "Yazdırılıyor";
    } else if (status === "completed") {
        liveQueuePanel.classList.add("is-completed");
        if (stepQueued) stepQueued.classList.add("is-done");
        if (stepPrinting) stepPrinting.classList.add("is-done");
        if (stepCompleted) stepCompleted.classList.add("is-active");
        fallbackLabel = "Hazır — Kasadan teslim alabilirsiniz";
    } else {
        liveQueuePanel.classList.add("is-error");
        if (stepQueued) stepQueued.classList.add("is-error");
        if (status === "cancelled") fallbackLabel = "Sipariş İptal Edildi";
        else if (status === "expired") fallbackLabel = "Süre Doldu";
        else fallbackLabel = "Baskı Hatası Oluştu";
    }

    if (liveStatusLabel) {
        liveStatusLabel.textContent = snapshot.label_tr ? String(snapshot.label_tr) : fallbackLabel;
    }

    if (liveStatusMeta) {
        const aheadCount = Number(snapshot.ahead_count);
        const queuePosition = Number(snapshot.queue_position);
        const totalFiles = Number(snapshot.total_files) || 1;
        const printedFiles = Number(snapshot.printed_files) || 0;

        if (status === "queued") {
            if (aheadCount === 0) {
                liveStatusMeta.textContent = "Sıranız geldi, operatör onayı bekleniyor";
            } else if (Number.isFinite(queuePosition) && queuePosition > 0) {
                liveStatusMeta.textContent = `Tahmini sıra: ${queuePosition}. sırada`;
            } else {
                liveStatusMeta.textContent = "Sırada bekleniyor";
            }
        } else if (status === "printing") {
            if (totalFiles > 1) {
                liveStatusMeta.textContent = `${printedFiles} / ${totalFiles} dosya tamamlandı`;
            } else {
                liveStatusMeta.textContent = "Yazıcıya aktarıldı, lütfen kasaya yaklaşın";
            }
        } else if (status === "completed") {
            liveStatusMeta.textContent = "Çıktınız hazır — belgeniz bellekten kalıcı olarak silindi";
        } else {
            liveStatusMeta.textContent = "Yeni yükleme yapabilir veya görevliye danışabilirsiniz";
        }
    }

    if (TERMINAL_JOB_STATUSES.has(status)) {
        jobStatusLastTerminal = true;
        stopJobStatusTracking(false);
        activeBundleId = null;
        activeBundleTag = null;
        updateBundleUI();
    }
}

async function fetchJobStatusOnce(expectedGen = jobStatusGeneration) {
    if (expectedGen !== jobStatusGeneration || !activeStatusToken || jobStatusLastTerminal) {
        return;
    }
    const tokenSnapshot = activeStatusToken;
    try {
        const res = await fetch(`/api/public/job-status?token=${encodeURIComponent(tokenSnapshot)}`, {
            cache: "no-store"
        });
        if (expectedGen !== jobStatusGeneration || !activeStatusToken || jobStatusLastTerminal) {
            return;
        }
        if (res.status === 404) {
            renderJobStatusSnapshot({
                status: "expired",
                label_tr: "Süre Doldu — Belge Bellekten Silindi"
            });
            return;
        }
        if (!res.ok) return;
        const data = await res.json();
        if (expectedGen !== jobStatusGeneration || !activeStatusToken || jobStatusLastTerminal) {
            return;
        }
        renderJobStatusSnapshot(data);
    } catch (e) {
        // Sessizce sonraki yoklamayı bekle
    }
}

function startJobStatusPolling(gen) {
    if (gen !== jobStatusGeneration || jobStatusLastTerminal || !activeStatusToken) return;
    fetchJobStatusOnce(gen);
    if (jobStatusPollTimer) return;
    jobStatusPollTimer = setInterval(() => {
        fetchJobStatusOnce(gen);
    }, JOB_STATUS_POLL_INTERVAL_MS);
}

function scheduleJobStatusWsReconnect(gen) {
    if (gen !== jobStatusGeneration || jobStatusLastTerminal || !activeStatusToken) return;
    if (jobStatusWsReconnectTimer) return;
    if (jobStatusWsRetries >= JOB_STATUS_WS_MAX_RETRIES) return;
    jobStatusWsRetries++;
    jobStatusWsReconnectTimer = setTimeout(() => {
        jobStatusWsReconnectTimer = null;
        connectJobStatusWs(gen);
    }, JOB_STATUS_WS_RECONNECT_MS);
}

function connectJobStatusWs(gen) {
    if (gen !== jobStatusGeneration || !activeStatusToken || jobStatusLastTerminal) return;
    if (typeof WebSocket === "undefined") {
        startJobStatusPolling(gen);
        return;
    }
    if (jobStatusWs) {
        jobStatusWs.onopen = null;
        jobStatusWs.onmessage = null;
        jobStatusWs.onerror = null;
        jobStatusWs.onclose = null;
        try {
            jobStatusWs.close();
        } catch (e) {}
        jobStatusWs = null;
    }

    const wsProtocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${wsProtocol}//${window.location.host}/ws/job-status?token=${encodeURIComponent(activeStatusToken)}`;

    let ws = null;
    try {
        ws = new WebSocket(wsUrl);
    } catch (e) {
        startJobStatusPolling(gen);
        scheduleJobStatusWsReconnect(gen);
        return;
    }

    jobStatusWs = ws;

    ws.onopen = () => {
        if (gen !== jobStatusGeneration || jobStatusWs !== ws) {
            try { ws.close(); } catch (e) {}
            return;
        }
        jobStatusWsRetries = 0;
        stopJobStatusPolling();
    };

    ws.onmessage = (event) => {
        if (gen !== jobStatusGeneration || jobStatusWs !== ws) return;
        try {
            const payload = JSON.parse(event.data);
            if (payload && (payload.type === "job_status" || payload.status)) {
                renderJobStatusSnapshot(payload);
            }
        } catch (e) {
            // Geçersiz çerçeveyi yoksay
        }
    };

    ws.onerror = () => {
        if (gen !== jobStatusGeneration || jobStatusWs !== ws) return;
        if (!jobStatusLastTerminal && activeStatusToken) {
            startJobStatusPolling(gen);
        }
    };

    ws.onclose = () => {
        if (gen !== jobStatusGeneration || jobStatusWs !== ws) return;
        jobStatusWs = null;
        if (jobStatusLastTerminal || !activeStatusToken) return;
        startJobStatusPolling(gen);
        scheduleJobStatusWsReconnect(gen);
    };
}

function startJobStatusTracking(statusToken) {
    stopJobStatusTracking(true);
    if (!statusToken || typeof statusToken !== "string") return;

    const gen = ++jobStatusGeneration;
    activeStatusToken = statusToken;
    jobStatusLastTerminal = false;
    jobStatusWsRetries = 0;

    if (liveQueuePanel) {
        liveQueuePanel.style.display = "flex";
        liveQueuePanel.classList.remove("is-printing", "is-completed", "is-error");
        liveQueuePanel.classList.add("is-queued");
    }
    if (liveQueueStepper) {
        liveQueueStepper.querySelectorAll(".live-step").forEach((stepEl) => {
            stepEl.classList.remove("is-active", "is-done", "is-error");
            if (stepEl.dataset.step === "queued") {
                stepEl.classList.add("is-active");
            }
        });
    }
    if (liveStatusLabel) {
        liveStatusLabel.textContent = "Sıra durumu bağlanıyor...";
    }
    if (liveStatusMeta) {
        liveStatusMeta.textContent = "Canlı sıra bağlantısı kuruluyor";
    }

    connectJobStatusWs(gen);
}

document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && activeStatusToken && !jobStatusLastTerminal) {
        const gen = jobStatusGeneration;
        fetchJobStatusOnce(gen);
        if (!jobStatusWs && !jobStatusWsReconnectTimer && jobStatusWsRetries < JOB_STATUS_WS_MAX_RETRIES) {
            connectJobStatusWs(gen);
        }
    }
});

function resetStationForm(clearBundle = true) {
    stopJobStatusTracking(true);
    autoResetAt = 0;
    if (autoResetTimer) {
        clearInterval(autoResetTimer);
        autoResetTimer = null;
    }
    closeCropModal();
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
    wipeAllPdfPasswords();
    revokeIdThumbUrls("both");
    isIdCardStaging = false;
    pendingIdBackFile = null;
    pendingIdBackRotation = 0;
    pendingIdBackCropBox = null;
    cropTargetSide = "front";
    fileEntries = [];
    activeFileIndex = 0;
    fileInput.value = "";
    if (idFrontInput) idFrontInput.value = "";
    if (idBackInput) idBackInput.value = "";
    if (fileBadge) fileBadge.textContent = "";
    if (fileChipsList) {
        fileChipsList.style.display = "none";
        fileChipsList.innerHTML = "";
    }
    if (activeFileBanner) activeFileBanner.style.display = "none";

    dropArea.style.display = "flex";
    if (btnIdCardMode) btnIdCardMode.style.display = "flex";
    if (settingsPlaceholder) settingsPlaceholder.style.display = "block";
    syncIdCardPrintControlsUI(false);
    syncIdCardPanelUI();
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
    autoNupFromLandscape = false;
    setOrientationSelection("auto");
    setNupSelection(1);
    pageRangeInput.value = "all";
    syncPageRangeQuickBar(false);

    btnSubmit.innerHTML = defaultSubmitBtnHtml;
    btnSubmit.disabled = true;

    // CamScanner Sıfırla
    isImageFile = false;
    selectedImageFilter = "original";
    userSelectedImageFilter = false;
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
        autoResetAt = 0;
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
            userSelectedImageFilter = true;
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

function openCropModalForSide(side = "front") {
    const entry = getActiveEntry();
    let file = null;
    let box = null;

    if (side === "back") {
        if (isIdCardStaging && pendingIdBackFile) {
            file = pendingIdBackFile;
            box = pendingIdBackCropBox;
        } else if (entry && entry.isIdCard && entry.backFile) {
            file = entry.backFile;
            box = entry.settings.backCropBox;
        }
    } else {
        if (!entry || !entry.file) return;
        file = entry.file;
        box = entry.settings.cropBox;
    }

    if (!file) return;
    cropTargetSide = side === "back" ? "back" : "front";

    if (cropModalTitle) {
        if (side === "back") {
            cropModalTitle.textContent = "Kimlik arka yüz kırpma";
        } else if (entry && entry.isIdCard) {
            cropModalTitle.textContent = "Kimlik ön yüz kırpma";
        } else {
            cropModalTitle.textContent = "Kenar kırpma";
        }
    }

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

    revokeCropObjectUrl();
    if (typeof URL !== "undefined" && typeof URL.createObjectURL === "function") {
        activeCropObjectUrl = URL.createObjectURL(file);
        if (cropTargetImg) cropTargetImg.src = activeCropObjectUrl;
        if (cropModal) cropModal.style.display = "flex";
        updateCropOverlayUI();
    } else {
        const reader = new FileReader();
        reader.onload = (e) => {
            if (cropTargetImg) cropTargetImg.src = e.target.result;
            if (cropModal) cropModal.style.display = "flex";
            updateCropOverlayUI();
        };
        reader.readAsDataURL(file);
    }
}

function applyCropResult(newBox) {
    const entry = getActiveEntry();
    if (cropTargetSide === "back") {
        if (isIdCardStaging && pendingIdBackFile) {
            pendingIdBackCropBox = newBox;
            syncIdCardPanelUI();
            closeCropModal();
            return;
        }
        if (entry && entry.isIdCard) {
            entry.settings.backCropBox = newBox;
            syncIdCardPanelUI();
            closeCropModal();
            schedulePreview();
            return;
        }
    } else {
        selectedCropBox = newBox;
        if (entry && entry.settings) {
            entry.settings.cropBox = newBox ? [...newBox] : null;
        }
        if (cropStatusBadge) cropStatusBadge.textContent = newBox ? "Kırpıldı" : "Tam";
        syncIdCardPanelUI();
        closeCropModal();
        onActiveSettingsMutated(true);
    }
}

if (btnCropOpen) {
    btnCropOpen.addEventListener("click", () => openCropModalForSide("front"));
}

if (btnCropClose) {
    btnCropClose.addEventListener("click", () => {
        closeCropModal();
    });
}

if (btnCropReset) {
    btnCropReset.addEventListener("click", () => {
        if (cropSliderL) cropSliderL.value = 0;
        if (cropSliderT) cropSliderT.value = 0;
        if (cropSliderR) cropSliderR.value = 0;
        if (cropSliderB) cropSliderB.value = 0;
        updateCropOverlayUI();
        applyCropResult(null);
    });
}

if (btnCropApply) {
    btnCropApply.addEventListener("click", () => {
        const l = parseInt(cropSliderL.value, 10) / 100;
        const t = parseInt(cropSliderT.value, 10) / 100;
        const r = 1.0 - (parseInt(cropSliderR.value, 10) / 100);
        const b = 1.0 - (parseInt(cropSliderB.value, 10) / 100);
        const newBox = (l === 0 && t === 0 && r === 1.0 && b === 1.0) ? null : [l, t, r, b];
        applyCropResult(newBox);
    });
}

// =========================================================================
// Kimlik Fotokopisi (Ön + Arka Tek Sayfa) Olayları
// =========================================================================
function enterIdCardStagingMode() {
    if (fileEntries.length > 0) {
        saveActiveEntrySettings();
    }
    isIdCardStaging = true;
    pendingIdBackFile = null;
    pendingIdBackRotation = 0;
    pendingIdBackCropBox = null;
    if (idFrontInput) idFrontInput.value = "";
    if (idBackInput) idBackInput.value = "";
    if (camscannerPanel) camscannerPanel.style.display = "none";
    syncIdCardPrintControlsUI(true);
    syncIdCardPanelUI();
    updateSelectionSummary();
    if (idCardPanel && typeof idCardPanel.scrollIntoView === "function") {
        idCardPanel.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
}

if (btnIdCardMode) {
    btnIdCardMode.addEventListener("click", enterIdCardStagingMode);
}

if (btnAddIdCard) {
    btnAddIdCard.addEventListener("click", enterIdCardStagingMode);
}

if (btnIdCardCancel) {
    btnIdCardCancel.addEventListener("click", () => {
        isIdCardStaging = false;
        pendingIdBackFile = null;
        pendingIdBackRotation = 0;
        pendingIdBackCropBox = null;
        revokeIdThumbUrls("back");
        if (idFrontInput) idFrontInput.value = "";
        if (idBackInput) idBackInput.value = "";
        if (fileEntries.length > 0) {
            loadActiveEntrySettings();
            syncSelectedFilesUI(false);
        } else {
            syncIdCardPrintControlsUI(false);
            syncIdCardPanelUI();
            updateSelectionSummary();
            if (btnSubmit) btnSubmit.disabled = true;
        }
    });
}

if (btnIdFrontPick && idFrontInput) {
    btnIdFrontPick.addEventListener("click", () => idFrontInput.click());
}

if (btnIdBackPick && idBackInput) {
    btnIdBackPick.addEventListener("click", () => idBackInput.click());
}

if (idFrontInput) {
    idFrontInput.addEventListener("change", (e) => {
        const file = e.target.files && e.target.files[0];
        e.target.value = "";
        if (!file) return;
        if (!isFileImage(file)) {
            alert("Lütfen JPG veya PNG formatında bir kimlik fotoğrafı seçin.");
            return;
        }
        const activeEntry = getActiveEntry();
        if (isIdCardStaging || !activeEntry || !activeEntry.isIdCard) {
            const newEntry = createIdCardEntry(
                file,
                pendingIdBackFile,
                pendingIdBackRotation,
                pendingIdBackCropBox
            );
            isIdCardStaging = false;
            pendingIdBackFile = null;
            pendingIdBackRotation = 0;
            pendingIdBackCropBox = null;
            fileEntries.push(newEntry);
            activeFileIndex = fileEntries.length - 1;
            userSelectedImageFilter = false;
            loadActiveEntrySettings();
            syncSelectedFilesUI(true);
        } else {
            activeEntry.file = file;
            activeEntry.settings.rotation = 0;
            activeEntry.settings.cropBox = null;
            selectedRotation = 0;
            selectedCropBox = null;
            loadActiveEntrySettings();
            syncSelectedFilesUI(true);
        }
    });
}

if (idBackInput) {
    idBackInput.addEventListener("change", (e) => {
        const file = e.target.files && e.target.files[0];
        e.target.value = "";
        if (!file) return;
        if (!isFileImage(file)) {
            alert("Lütfen JPG veya PNG formatında bir kimlik fotoğrafı seçin.");
            return;
        }
        const activeEntry = getActiveEntry();
        if (isIdCardStaging || !activeEntry || !activeEntry.isIdCard) {
            isIdCardStaging = true;
            pendingIdBackFile = file;
            pendingIdBackRotation = 0;
            pendingIdBackCropBox = null;
            syncIdCardPrintControlsUI(true);
            syncIdCardPanelUI();
            updateSelectionSummary();
            if (btnSubmit) {
                btnSubmit.disabled = fileEntries.length === 0 && !pendingIdBackFile;
            }
        } else {
            activeEntry.backFile = file;
            activeEntry.settings.backRotation = 0;
            activeEntry.settings.backCropBox = null;
            syncIdCardPanelUI();
            renderFileChips();
            updateActiveFileBanner();
            updateSelectionSummary();
            fetchPreview();
        }
    });
}

if (btnIdFrontRotate) {
    btnIdFrontRotate.addEventListener("click", () => {
        const entry = getActiveEntry();
        if (!entry || !entry.isIdCard) return;
        entry.settings.rotation = ((entry.settings.rotation || 0) + 90) % 360;
        selectedRotation = entry.settings.rotation;
        if (rotateAngleBadge) rotateAngleBadge.textContent = `${selectedRotation}°`;
        syncIdCardPanelUI();
        schedulePreview();
    });
}

if (btnIdBackRotate) {
    btnIdBackRotate.addEventListener("click", () => {
        if (isIdCardStaging && pendingIdBackFile) {
            pendingIdBackRotation = (pendingIdBackRotation + 90) % 360;
            syncIdCardPanelUI();
            return;
        }
        const entry = getActiveEntry();
        if (!entry || !entry.isIdCard || !entry.backFile) return;
        entry.settings.backRotation = ((entry.settings.backRotation || 0) + 90) % 360;
        syncIdCardPanelUI();
        schedulePreview();
    });
}

if (btnIdFrontCrop) {
    btnIdFrontCrop.addEventListener("click", () => openCropModalForSide("front"));
}

if (btnIdBackCrop) {
    btnIdBackCrop.addEventListener("click", () => openCropModalForSide("back"));
}

if (btnIdBackClear) {
    btnIdBackClear.addEventListener("click", () => {
        if (isIdCardStaging) {
            pendingIdBackFile = null;
            pendingIdBackRotation = 0;
            pendingIdBackCropBox = null;
            revokeIdThumbUrls("back");
            if (idBackInput) idBackInput.value = "";
            syncIdCardPanelUI();
            updateSelectionSummary();
            if (btnSubmit) btnSubmit.disabled = fileEntries.length === 0;
            return;
        }
        const entry = getActiveEntry();
        if (!entry || !entry.isIdCard) return;
        entry.backFile = null;
        entry.settings.backRotation = 0;
        entry.settings.backCropBox = null;
        revokeIdThumbUrls("back");
        if (idBackInput) idBackInput.value = "";
        syncIdCardPanelUI();
        renderFileChips();
        updateActiveFileBanner();
        updateSelectionSummary();
        fetchPreview();
    });
}

// Kasaya Gönder (Tüm Dosyaları Bağımsız Ayarlarıyla Tek Atomik POST /api/upload İsteğinde İlet)
btnSubmit.addEventListener("click", async () => {
    if (isIdCardStaging) {
        setIdCardNotice("Lütfen kimliğin en az ön yüzünü seçin veya kimlik modundan vazgeçin.", true);
        alert("Lütfen kimliğin en az ön yüzünü seçin veya kimlik modundan vazgeçin.");
        if (btnIdFrontPick) btnIdFrontPick.focus();
        return;
    }
    saveActiveEntrySettings();
    if (!fileEntries || fileEntries.length === 0) return;

    const invalidEntry = fileEntries.find((entry) => !entry.isIdCard && !validatePageRange(getEffectivePageRange(entry.settings)));
    if (invalidEntry) {
        if (pageRangeInput) pageRangeInput.classList.add("input-invalid");
        alert(`Geçersiz sayfa aralığı (${invalidEntry.file.name}): Sayfa numaraları en az 1 olmalı ve aralık başlangıcı bitişten büyük olmamalıdır (ör. 1-5, 8).`);
        return;
    }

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
        const freshToken = qrData.token || currentToken || "";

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
            : getEntryDisplayName(fileEntries[0]);

        // 3. Tek FormData içinde tüm dosyaları ve file_settings JSON'ını gönder
        const formData = new FormData();
        const fileSettingsPayload = [];
        const uploadIndexToEntryIndex = [];

        fileEntries.forEach((entry, entryIdx) => {
            const s = entry.settings;
            if (entry.isIdCard) {
                formData.append("files", entry.file);
                uploadIndexToEntryIndex.push(entryIdx);
                fileSettingsPayload.push({
                    color: Boolean(s.color),
                    copies: s.copies,
                    duplex: false,
                    page_range: "",
                    paper_size: "A4",
                    orientation: "portrait",
                    nup: 1,
                    image_filter: s.imageFilter || "bw_binarize",
                    rotation: s.rotation || 0,
                    crop_box: s.cropBox || null,
                    layout_mode: "id_card_2in1",
                    id_card_group: entry.idCardGroup,
                    id_card_side: "front"
                });
                if (entry.backFile) {
                    formData.append("files", entry.backFile);
                    uploadIndexToEntryIndex.push(entryIdx);
                    fileSettingsPayload.push({
                        color: Boolean(s.color),
                        copies: s.copies,
                        duplex: false,
                        page_range: "",
                        paper_size: "A4",
                        orientation: "portrait",
                        nup: 1,
                        image_filter: s.imageFilter || "bw_binarize",
                        rotation: s.backRotation || 0,
                        crop_box: s.backCropBox || null,
                        layout_mode: "id_card_2in1",
                        id_card_group: entry.idCardGroup,
                        id_card_side: "back"
                    });
                }
            } else {
                const isImg = isFileImage(entry.file);
                formData.append("files", entry.file);
                uploadIndexToEntryIndex.push(entryIdx);
                fileSettingsPayload.push({
                    copies: s.copies,
                    color: Boolean(s.color),
                    duplex: Boolean(s.duplex),
                    page_range: getEffectivePageRange(s),
                    paper_size: s.paperSize,
                    orientation: s.orientation,
                    nup: s.nup,
                    image_filter: isImg ? (s.imageFilter || "original") : "original",
                    rotation: isImg ? (s.rotation || 0) : 0,
                    crop_box: (isImg && s.cropBox) ? s.cropBox : null,
                    password: s.password || undefined
                });
            }
        });

        const firstEntry = fileEntries[0];
        const firstDisplayName = getEntryDisplayName(firstEntry);
        const firstSettings = firstEntry.settings;
        const firstIsImage = isFileImage(firstEntry.file);

        formData.append("file_settings", JSON.stringify(fileSettingsPayload));
        formData.append("token", freshToken);
        formData.append("pow_challenge", chalData.challenge);
        formData.append("pow_nonce", nonce);
        formData.append("copies", firstSettings.copies);
        formData.append("color", Boolean(firstSettings.color));
        formData.append("duplex", firstEntry.isIdCard ? false : firstSettings.duplex);
        formData.append("page_range", firstEntry.isIdCard ? "all" : getEffectivePageRange(firstSettings));
        formData.append("paper_size", firstEntry.isIdCard ? "A4" : firstSettings.paperSize);
        formData.append("orientation", firstEntry.isIdCard ? "portrait" : firstSettings.orientation);
        formData.append("nup", firstEntry.isIdCard ? "1" : String(firstSettings.nup));
        formData.append("image_filter", (firstEntry.isIdCard || firstIsImage) ? (firstSettings.imageFilter || "bw_binarize") : "original");
        formData.append("rotation", (firstEntry.isIdCard || firstIsImage) ? String(firstSettings.rotation || 0) : "0");
        if ((firstEntry.isIdCard || firstIsImage) && firstSettings.cropBox) {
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
            if (
                upRes.status === 422 &&
                (err.error_code === "PDF_PASSWORD_REQUIRED" || err.error_code === "PDF_INVALID_PASSWORD")
            ) {
                progressModal.style.display = "none";
                updateBundleUI();
                btnSubmit.innerHTML = defaultSubmitBtnHtml;
                btnSubmit.disabled = fileEntries.length === 0;
                const rawIdx = err.file_index;
                const mappedIdx = (typeof rawIdx === "number" && rawIdx >= 0 && rawIdx < uploadIndexToEntryIndex.length)
                    ? uploadIndexToEntryIndex[rawIdx]
                    : activeFileIndex;
                const targetIdx = (mappedIdx >= 0 && mappedIdx < fileEntries.length)
                    ? mappedIdx
                    : activeFileIndex;
                if (targetIdx !== activeFileIndex) {
                    activeFileIndex = targetIdx;
                    loadActiveEntrySettings();
                    updateActiveFileBanner();
                    updateSelectionSummary();
                }
                const targetEntry = getActiveEntry();
                if (targetEntry) {
                    const isInvalidPwd = err.error_code === "PDF_INVALID_PASSWORD";
                    targetEntry.settings.requiresPassword = true;
                    targetEntry.settings.passwordUnlocked = false;
                    targetEntry.settings.passwordError = err.detail || (
                        isInvalidPwd
                            ? "Girilen PDF parolası hatalı. Lütfen kontrol edip tekrar deneyin."
                            : "Bu PDF şifreli. Açmak için parolasını girin."
                    );
                    renderFileChips();
                    syncPasswordPanelUI(targetEntry, {
                        focusInput: true,
                        selectInput: isInvalidPwd,
                        isError: isInvalidPwd
                    });
                    if (previewSection) previewSection.style.display = "flex";
                    if (previewSummaryBadge) {
                        previewSummaryBadge.textContent = fileEntries.length > 1
                            ? `${targetEntry.file.name}: Parola doğrulaması gerekli`
                            : "Parola doğrulaması gerekli";
                    }
                    if (previewGallery) {
                        previewGallery.innerHTML = `<div class="preview-locked-note">Önizleme ve yükleme için yukarıdaki alandan PDF parolasını girin.</div>`;
                    }
                }
                return;
            }
            throw new Error(err.detail || "Belge gönderimi başarısız oldu");
        }

        const upData = await upRes.json();
        wipeAllPdfPasswords();
        revokeIdThumbUrls("both");
        isIdCardStaging = false;
        pendingIdBackFile = null;
        pendingIdBackRotation = 0;
        pendingIdBackCropBox = null;
        if (fileInput) fileInput.value = "";
        if (idFrontInput) idFrontInput.value = "";
        if (idBackInput) idBackInput.value = "";
        fileEntries = [];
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
                filename: upData.filename || firstDisplayName,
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

        if (upData && upData.status_token) {
            startJobStatusTracking(upData.status_token);
        } else {
            stopJobStatusTracking(true);
        }

        // 15 saniye sonra bir sonraki müşteri için otomatik sıfırla (duvar saati tabanlı)
        autoResetAt = Date.now() + 15000;
        if (resetCountdown) resetCountdown.textContent = "15";
        if (autoResetTimer) clearInterval(autoResetTimer);
        autoResetTimer = setInterval(checkAutoResetDeadline, 500);

    } catch (err) {
        btnSubmit.innerHTML = defaultSubmitBtnHtml;
        btnSubmit.disabled = fileEntries.length === 0;
        progressModal.style.display = "none";
        alert("Hata: " + err.message);
    }
});

// Tema Altyapısı (Kasa Paneli Senkronizasyonu)
const STATION_THEME_CACHE_KEY = "zeroprint_station_theme_cache";
const stationThemeMediaQuery = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
let currentStationThemeMode = "system";
let kioskThemeWs = null;
let kioskThemeWsReconnectTimer = null;

function resolveStationTheme(mode) {
    if (mode === "light" || mode === "dark") return mode;
    return stationThemeMediaQuery && stationThemeMediaQuery.matches ? "dark" : "light";
}

function applyStationTheme(mode) {
    const normalized = (mode === "light" || mode === "dark" || mode === "system") ? mode : "system";
    currentStationThemeMode = normalized;
    try {
        localStorage.setItem(STATION_THEME_CACHE_KEY, normalized);
    } catch (e) {}
    const resolved = resolveStationTheme(normalized);
    document.documentElement.setAttribute("data-theme", resolved);
    document.documentElement.style.colorScheme = resolved;
}

if (stationThemeMediaQuery) {
    const handleSystemThemeChange = () => {
        if (currentStationThemeMode === "system") {
            const resolved = resolveStationTheme("system");
            document.documentElement.setAttribute("data-theme", resolved);
            document.documentElement.style.colorScheme = resolved;
        }
    };
    if (typeof stationThemeMediaQuery.addEventListener === "function") {
        stationThemeMediaQuery.addEventListener("change", handleSystemThemeChange);
    } else if (typeof stationThemeMediaQuery.addListener === "function") {
        stationThemeMediaQuery.addListener(handleSystemThemeChange);
    }
}

async function fetchInitialStationTheme() {
    try {
        const res = await fetch("/api/kiosk/config", { cache: "no-store" });
        if (!res.ok) return;
        const cfg = await res.json();
        if (cfg && cfg.station_theme) {
            applyStationTheme(cfg.station_theme);
        }
    } catch (err) {
        // Ağ hatası olursa cache'teki tema korunur
    }
}

function connectKioskThemeSocket() {
    if (kioskThemeWs && (kioskThemeWs.readyState === WebSocket.OPEN || kioskThemeWs.readyState === WebSocket.CONNECTING)) {
        return;
    }
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${proto}//${window.location.host}/ws/station`;
    try {
        kioskThemeWs = new WebSocket(wsUrl);
    } catch (err) {
        scheduleKioskThemeWsReconnect();
        return;
    }

    kioskThemeWs.onmessage = (event) => {
        try {
            const msg = JSON.parse(event.data);
            if (msg && msg.event === "station_theme_changed" && msg.theme) {
                applyStationTheme(msg.theme);
            }
        } catch (err) {}
    };

    kioskThemeWs.onclose = () => {
        kioskThemeWs = null;
        scheduleKioskThemeWsReconnect();
    };

    kioskThemeWs.onerror = () => {
        if (kioskThemeWs) {
            try { kioskThemeWs.close(); } catch (err) {}
        }
    };
}

function scheduleKioskThemeWsReconnect() {
    if (kioskThemeWsReconnectTimer) return;
    kioskThemeWsReconnectTimer = setTimeout(() => {
        kioskThemeWsReconnectTimer = null;
        connectKioskThemeSocket();
    }, 3000);
}

window.addEventListener("DOMContentLoaded", async () => {
    try {
        const cachedTheme = localStorage.getItem(STATION_THEME_CACHE_KEY);
        if (cachedTheme) applyStationTheme(cachedTheme);
    } catch (e) {}
    requestAnimationFrame(() => document.documentElement.setAttribute("data-theme-ready", "1"));
    updateBundleUI();
    updateSelectionSummary();
    fetchInitialStationTheme();
    connectKioskThemeSocket();
    await fetchQR();
    startQRCountdown();
});
