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
let autoNupFromLandscape = false;
let countdownTimer = null;
let mobileTtlRemainingSec = 180;

// Live Queue Status Tracking State (Memory-only, never persisted)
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

// Active Multi-File Bundle State (Single Queue Tag)
let activeBundleId = null;
let activeBundleTag = null;
let bundleFiles = [];

// CamScanner & Belge Filtresi State
let isImageFile = false;
let selectedImageFilter = "bw_binarize"; // Varsayılan önerilen filtre: S/B Belge Tarama
let userSelectedImageFilter = false;
let selectedRotation = 0;
let selectedCropBox = null; // null veya [left, top, right, bottom]

// ID Card 2-in-1 Mode State
let isIdCardStaging = false;
let pendingIdBackFile = null;
let pendingIdBackRotation = 0;
let pendingIdBackCropBox = null;
let cropTargetSide = "front"; // "front" | "back"
let activeFrontThumbUrl = null;
let activeFrontThumbFile = null;
let activeBackThumbUrl = null;
let activeBackThumbFile = null;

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
const liveQueuePanel = document.getElementById("live-queue-panel");
const liveQueueStepper = document.getElementById("live-queue-stepper");
const liveStatusDot = document.getElementById("live-status-dot");
const liveStatusLabel = document.getElementById("live-status-label");
const liveStatusMeta = document.getElementById("live-status-meta");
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
const camscannerStatusBadge = document.getElementById("camscanner-status-badge");
const camscannerActions = document.getElementById("camscanner-actions");
const filterButtons = document.querySelectorAll("#filter-toggle-group .toggle-btn");
const btnRotateImg = document.getElementById("btn-rotate-img");
const rotateAngleBadge = document.getElementById("rotate-angle-badge");
const btnCropOpen = document.getElementById("btn-crop-open");
const cropStatusBadge = document.getElementById("crop-status-badge");

// ID Card 2-in-1 Elements
const btnIdCardMode = document.getElementById("btn-id-card-mode");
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
const groupPageRange = pageRangeInput ? pageRangeInput.closest(".form-group") : null;
const groupPaperSize = btnPaperA4 ? btnPaperA4.closest(".form-group") : null;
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

// Encrypted PDF Password Elements
const pdfPasswordPanel = document.getElementById("pdf-password-panel");
const pdfPasswordStatus = document.getElementById("pdf-password-status");
const pdfPasswordMessage = document.getElementById("pdf-password-message");
const pdfPasswordInput = document.getElementById("pdf-password-input");
const btnTogglePdfPassword = document.getElementById("btn-toggle-pdf-password");
const btnUnlockPdfPassword = document.getElementById("btn-unlock-pdf-password");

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
    [groupDuplex, groupPageRange, groupPaperSize, groupOrientation, groupNup].forEach((el) => {
        if (el) el.style.display = hideDisplay;
    });
    if (idCardLockedSpec) {
        idCardLockedSpec.style.display = isIdCardActive ? "flex" : "none";
    }
    if (camscannerActions) {
        camscannerActions.style.display = isIdCardActive ? "none" : "grid";
    }
    if (camscannerStatusBadge) {
        camscannerStatusBadge.textContent = isIdCardActive ? "Kimlik Modu" : "Fotoğraf Algılandı";
    }
}

function syncIdCardPanelUI() {
    const activeEntry = getActiveFileEntry();
    const activeIsIdCard = Boolean(activeEntry && activeEntry.isIdCard);
    const showPanel = Boolean(isIdCardStaging || activeIsIdCard);

    if (btnIdCardMode) {
        btnIdCardMode.classList.toggle("is-active", showPanel);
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
    const settings = createDefaultFileSettings();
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

function getActiveFileEntry() {
    if (!fileEntries || fileEntries.length === 0) return null;
    if (activeFileIndex < 0 || activeFileIndex >= fileEntries.length) {
        activeFileIndex = 0;
    }
    return fileEntries[activeFileIndex];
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
    const entry = getActiveFileEntry();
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
        const entry = getActiveFileEntry();
        if (entry && entry.settings) {
            entry.settings.password = pdfPasswordInput.value;
            if (pdfPasswordPanel && pdfPasswordPanel.classList.contains("is-error")) {
                pdfPasswordPanel.classList.remove("is-error");
                if (pdfPasswordStatus) pdfPasswordStatus.textContent = "Kilitli";
            }
        }
    });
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

function formatFileSettingsBadge(settings, entry = null) {
    if (!settings) return "S/B · Çift · 1x";
    if (entry && entry.isIdCard) {
        const colorLabel = settings.color ? "Renkli" : "S/B";
        const copiesLabel = `${settings.copies || 1}x`;
        return `${colorLabel} · Tek · ${copiesLabel} · A4 Dikey`;
    }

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
    s.copies = Math.max(1, Math.min(99, parseInt(copies, 10) || 1));
    const rangeState = parsePageRangeState(pageRangeInput ? pageRangeInput.value : "all");
    s.pageRangeMode = rangeState.pageRangeMode;
    s.pageRangeValue = rangeState.pageRangeValue;
    s.paperSize = selectedPaperSize === "A3" ? "A3" : "A4";
    s.orientation = ["auto", "portrait", "landscape"].includes(selectedOrientation) ? selectedOrientation : "auto";
    s.nup = [1, 2, 4].includes(selectedNup) ? selectedNup : 1;
    if (isImageFileObj(entry.file)) {
        s.imageFilter = selectedImageFilter || "bw_binarize";
        s.userSelectedImageFilter = Boolean(userSelectedImageFilter);
        s.rotation = selectedRotation || 0;
        s.cropBox = selectedCropBox ? [...selectedCropBox] : null;
    }
}

function setOrientationSelection(orientation) {
    selectedOrientation = ["auto", "portrait", "landscape"].includes(orientation) ? orientation : "auto";
    if (btnOrientAuto) btnOrientAuto.classList.toggle("active", selectedOrientation === "auto");
    if (btnOrientPortrait) btnOrientPortrait.classList.toggle("active", selectedOrientation === "portrait");
    if (btnOrientLandscape) btnOrientLandscape.classList.toggle("active", selectedOrientation === "landscape");
}

function setNupSelection(nup) {
    selectedNup = [1, 2, 4].includes(nup) ? nup : 1;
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
    syncControlsToActiveEntry();
    updateActiveChipBadge();
    schedulePreview();
}

function handleNupChange(nup) {
    autoNupFromLandscape = false;
    setNupSelection(nup);
    syncControlsToActiveEntry();
    updateActiveChipBadge();
    schedulePreview();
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

    autoNupFromLandscape = false;
    setOrientationSelection(s.orientation);
    setNupSelection(s.nup);

    if (pageRangeInput) {
        pageRangeInput.value = s.pageRangeMode === "custom"
            ? (s.pageRangeValue || "")
            : (s.pageRangeMode || "all");
    }
    syncPageRangeQuickBar();

    isImageFile = Boolean(entry && (entry.isIdCard || isImageFileObj(entry.file)));
    if (isImageFile) {
        selectedImageFilter = s.imageFilter || "bw_binarize";
        userSelectedImageFilter = Boolean(s.userSelectedImageFilter);
        selectedRotation = s.rotation || 0;
        selectedCropBox = s.cropBox ? [...s.cropBox] : null;
        if (camscannerPanel) camscannerPanel.style.display = "block";
    } else {
        selectedImageFilter = "bw_binarize";
        userSelectedImageFilter = false;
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
    syncIdCardPrintControlsUI(Boolean(entry && entry.isIdCard));
    syncIdCardPanelUI();
    syncPasswordPanelUI(entry);
}

function updateActiveChipBadge() {
    const entry = getActiveFileEntry();
    if (!entry || !fileChipsList) return;
    const activeChip = fileChipsList.querySelector(`.file-chip[data-index="${activeFileIndex}"]`);
    if (activeChip) {
        const metaEl = activeChip.querySelector(".file-chip-meta");
        if (metaEl) metaEl.textContent = formatFileSettingsBadge(entry.settings, entry);
    }
}

function restoreSubmitButton() {
    if (!btnSubmit) return;
    btnSubmit.innerHTML = defaultSubmitBtnHtml;
    btnSubmit.disabled = fileEntries.length === 0 && !(isIdCardStaging && pendingIdBackFile);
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
    const targetBackFile = activeEntry.backFile || null;
    const displayName = getEntryDisplayName(activeEntry);
    const effectivePageRange = getEffectivePageRange(activeEntry.settings);
    if (!validatePageRange(effectivePageRange)) {
        if (previewSection) previewSection.style.display = "block";
        if (previewSummaryBadge) previewSummaryBadge.textContent = "Geçersiz sayfa aralığı (ör. 1-5, 8)";
        if (previewGallery) previewGallery.innerHTML = "";
        return;
    }

    if (previewAbortController) {
        previewAbortController.abort();
    }
    previewAbortController = new AbortController();
    const currentSignal = previewAbortController.signal;

    if (previewSection) previewSection.style.display = "block";
    if (previewSummaryBadge) {
        previewSummaryBadge.textContent = fileEntries.length > 1
            ? `${displayName}: Önizleme hazırlanıyor...`
            : "Önizleme hazırlanıyor...";
    }

    try {
        if (token) {
            await refreshMobileTokenIfNeeded();
        }
        if (currentSignal.aborted || getActiveFileEntry() !== activeEntry || getActiveFileEntry()?.file !== targetFile || (getActiveFileEntry()?.backFile || null) !== targetBackFile) return;

        const formData = new FormData();
        formData.append("file", targetFile);
        formData.append("token", token || "");
        if (activeEntry.isIdCard) {
            const s = activeEntry.settings;
            formData.append("layout_mode", "id_card_2in1");
            formData.append("color", Boolean(s.color));
            formData.append("duplex", "false");
            formData.append("page_range", "all");
            formData.append("paper_size", "A4");
            formData.append("orientation", "portrait");
            formData.append("nup", "1");
            formData.append("max_preview_pages", "6");
            formData.append("image_filter", s.imageFilter || "bw_binarize");
            formData.append("rotation", String(s.rotation || 0));
            if (s.cropBox) {
                formData.append("crop_box", JSON.stringify(s.cropBox));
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
            if (activeEntry.settings.password) {
                formData.append("password", activeEntry.settings.password);
            }
        }

        const res = await fetch("/api/preview", {
            method: "POST",
            body: formData,
            signal: currentSignal,
        });
        if (currentSignal.aborted || getActiveFileEntry() !== activeEntry || getActiveFileEntry()?.file !== targetFile || (getActiveFileEntry()?.backFile || null) !== targetBackFile) return;

        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            if (
                res.status === 422 &&
                (err.error_code === "PDF_PASSWORD_REQUIRED" || err.error_code === "PDF_INVALID_PASSWORD")
            ) {
                const isInvalidPwd = err.error_code === "PDF_INVALID_PASSWORD";
                activeEntry.settings.requiresPassword = true;
                activeEntry.settings.passwordUnlocked = false;
                activeEntry.settings.passwordError = err.detail || (
                    isInvalidPwd
                        ? "Girilen PDF parolası hatalı. Lütfen kontrol edip tekrar deneyin."
                        : "Bu PDF şifreli. Açmak için parolasını girin."
                );
                syncPasswordPanelUI(activeEntry, {
                    focusInput: true,
                    selectInput: isInvalidPwd,
                    isError: isInvalidPwd
                });
                renderFileChips();
                if (previewSection) previewSection.style.display = "block";
                if (previewSummaryBadge) {
                    previewSummaryBadge.textContent = fileEntries.length > 1
                        ? `${displayName}: Parola doğrulaması gerekli`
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
        if (currentSignal.aborted || getActiveFileEntry() !== activeEntry || getActiveFileEntry()?.file !== targetFile || (getActiveFileEntry()?.backFile || null) !== targetBackFile) return;

        const hadLockState = Boolean(activeEntry.settings.requiresPassword || activeEntry.settings.password);
        if (activeEntry.settings.password) {
            activeEntry.settings.requiresPassword = true;
            activeEntry.settings.passwordUnlocked = true;
            activeEntry.settings.passwordError = "";
        } else {
            activeEntry.settings.requiresPassword = false;
            activeEntry.settings.passwordUnlocked = false;
            activeEntry.settings.passwordError = "";
        }
        syncPasswordPanelUI(activeEntry);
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

        const filePrefix = fileEntries.length > 1
            ? `[${activeFileIndex + 1}/${fileEntries.length} • ${displayName}] `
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
        if (getActiveFileEntry() === activeEntry && previewSummaryBadge) {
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
        const chip = document.createElement("div");
        chip.className = "file-chip" + (isActive ? " active" : "");
        chip.dataset.index = String(idx);
        chip.setAttribute("role", "tab");
        chip.setAttribute("aria-selected", isActive ? "true" : "false");
        chip.setAttribute("tabindex", "0");

        const displayName = getEntryDisplayName(entry);
        const sizeMb = (getEntryTotalSizeBytes(entry) / (1024 * 1024)).toFixed(2);
        const safeName = escapeHtml(displayName);
        const safeBadge = escapeHtml(formatFileSettingsBadge(entry.settings, entry));
        const idBadgeHtml = entry.isIdCard ? `<span class="file-chip-id-badge">[KİMLİK]</span>` : "";


        let lockBadgeHtml = "";
        if (entry.settings && entry.settings.requiresPassword) {
            lockBadgeHtml = entry.settings.passwordUnlocked
                ? `<span class="file-chip-lock is-unlocked">[AÇIK]</span>`
                : `<span class="file-chip-lock is-locked">[ŞİFRELİ]</span>`;
        }

        chip.innerHTML = `
            <div class="file-chip-main">
                <div class="file-chip-top">
                    <span class="file-chip-index">#${idx + 1}</span>
                    <span class="file-chip-name" title="${safeName}">${safeName}</span>
                    ${idBadgeHtml}
                    ${lockBadgeHtml}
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
        const displayName = getEntryDisplayName(activeEntry);
        activeFileLabel.textContent = fileEntries.length > 1
            ? `Düzenlenen (${activeFileIndex + 1}/${fileEntries.length}): ${displayName}`
            : `Düzenlenen: ${displayName}`;
        activeFileLabel.title = displayName;
    }
    if (btnApplySettingsAll) {
        btnApplySettingsAll.style.display = fileEntries.length >= 2 ? "inline-flex" : "none";
    }
}

function selectFileEntry(index) {
    if (index < 0 || index >= fileEntries.length) return;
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
    if (index === activeFileIndex) {
        if (wasStaging) {
            const activeEntry = getActiveFileEntry();
            selectedFile = activeEntry ? activeEntry.file : null;
            applyEntryToControls(activeEntry);
            renderFileChips();
            updateActiveFileBar();
            if (btnSubmit) btnSubmit.disabled = fileEntries.length === 0;
            schedulePreview();
        }
        return;
    }
    if (!wasStaging) {
        syncControlsToActiveEntry();
    }
    activeFileIndex = index;
    const activeEntry = getActiveFileEntry();
    selectedFile = activeEntry ? activeEntry.file : null;
    applyEntryToControls(activeEntry);
    renderFileChips();
    updateActiveFileBar();
    if (btnSubmit) btnSubmit.disabled = fileEntries.length === 0;
    if (previewDebounceTimer) {
        clearTimeout(previewDebounceTimer);
        previewDebounceTimer = null;
    }
    fetchPreview();
}

function removeFileEntry(index) {
    if (index < 0 || index >= fileEntries.length) return;
    syncControlsToActiveEntry();
    const wasActive = index === activeFileIndex;
    wipeEntryPdfPassword(fileEntries[index]);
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
        btnSubmit.disabled = fileEntries.length === 0 && !(isIdCardStaging && pendingIdBackFile);
        syncIdCardPanelUI();
        return;
    }

    const activeEntry = getActiveFileEntry();
    selectedFile = activeEntry ? activeEntry.file : null;
    const totalBytes = fileEntries.reduce((acc, entry) => acc + getEntryTotalSizeBytes(entry), 0);
    const totalMb = (totalBytes / (1024 * 1024)).toFixed(1);

    if (fileEntries.length > 1) {
        fileBadge.textContent = `${fileEntries.length} dosya seçildi (Toplam: ${totalMb} MB)`;
    } else {
        const singleMb = (getEntryTotalSizeBytes(fileEntries[0]) / (1024 * 1024)).toFixed(2);
        fileBadge.textContent = `${getEntryDisplayName(fileEntries[0])} (${singleMb} MB)`;

    }
    fileBadge.style.display = "block";

    renderFileChips();
    updateActiveFileBar();

    syncIdCardPanelUI();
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
    if (isIdCardStaging) {
        isIdCardStaging = false;
        pendingIdBackFile = null;
        pendingIdBackRotation = 0;
        pendingIdBackCropBox = null;
        revokeIdThumbUrls("back");
    }
    const wasEmpty = fileEntries.length === 0;
    if (!wasEmpty) {
        syncControlsToActiveEntry();
    }
    let addedCount = 0;
    incoming.forEach((file) => {
        const exists = fileEntries.some(
            (entry) =>
                !entry.isIdCard &&
                entry.file.name === file.name &&
                entry.file.size === file.size &&
                entry.file.lastModified === file.lastModified
        );
        if (!exists) {
            fileEntries.push({
                file,
                isIdCard: false,
                backFile: null,
                idCardGroup: null,
                settings: createDefaultFileSettings()
            });
            addedCount++;
        }
    });
    if (wasEmpty && fileEntries.length > 0) {
        userSelectedImageFilter = false;
        activeFileIndex = 0;
        applyEntryToControls(fileEntries[0]);
        syncSelectedFilesUI({ triggerPreview: true, immediatePreview: true });
    } else if (addedCount > 0) {
        userSelectedImageFilter = false;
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

function validatePageRange(val) {
    const clean = String(val || "").trim().toLowerCase();
    if (!clean || clean === "all" || clean === "odd" || clean === "even") return true;
    const compact = clean.replace(/\s+/g, "");
    if (!/^\d+(-\d+)?(,\d+(-\d+)?)*$/.test(compact)) return false;
    const parts = compact.split(",");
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

const isValidPageRange = validatePageRange;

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

// Color toggles
btnColorBw.addEventListener("click", () => {
    isColor = false;
    btnColorBw.classList.add("active");
    btnColorColor.classList.remove("active");
    const activeBwEntry = getActiveFileEntry();
    if (!userSelectedImageFilter && activeBwEntry && activeBwEntry.isIdCard && (selectedImageFilter === "original" || selectedImageFilter === "color_enhanced")) {
        selectedImageFilter = "bw_binarize";
        if (filterButtons) {
            filterButtons.forEach(b => {
                b.classList.toggle("active", (b.dataset.filter || "bw_binarize") === selectedImageFilter);
            });
        }
    }
    syncControlsToActiveEntry();
    updateActiveChipBadge();
    schedulePreview();
});
btnColorColor.addEventListener("click", () => {
    isColor = true;
    btnColorColor.classList.add("active");
    btnColorBw.classList.remove("active");
    if (!userSelectedImageFilter && selectedImageFilter === "bw_binarize") {

        selectedImageFilter = "original";
        if (filterButtons) {
            filterButtons.forEach(b => {
                b.classList.toggle("active", (b.dataset.filter || "bw_binarize") === selectedImageFilter);
            });
        }
    }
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
btnOrientAuto.addEventListener("click", () => handleOrientationChange("auto"));
btnOrientPortrait.addEventListener("click", () => handleOrientationChange("portrait"));
btnOrientLandscape.addEventListener("click", () => handleOrientationChange("landscape"));

// Handout N-up toggles
btnNup1.addEventListener("click", () => handleNupChange(1));
btnNup2.addEventListener("click", () => handleNupChange(2));
btnNup4.addEventListener("click", () => handleNupChange(4));

// =========================================================================
// Submit Flow (Independent Per-File Upload under Single Bundle Tag)
// =========================================================================
btnSubmit.addEventListener("click", async () => {
    if (isIdCardStaging) {
        setIdCardNotice("Lütfen kimliğin en az ön yüzünü seçin veya kimlik modundan vazgeçin.", true);
        alert("Lütfen kimliğin en az ön yüzünü seçin veya kimlik modundan vazgeçin.");
        if (btnIdFrontPick) btnIdFrontPick.focus();
        return;
    }
    syncControlsToActiveEntry();
    if (!fileEntries || fileEntries.length === 0) return;

    const invalidEntry = fileEntries.find((entry) => !validatePageRange(getEffectivePageRange(entry.settings)));
    if (invalidEntry) {
        if (pageRangeInput) pageRangeInput.classList.add("input-invalid");
        alert(`Geçersiz sayfa aralığı (${invalidEntry.file.name}): Sayfa numaraları en az 1 olmalı ve aralık başlangıcı bitişten büyük olmamalıdır (ör. 1-5, 8).`);
        return;
    }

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
            : `${getEntryDisplayName(fileEntries[0])} güvenli aktarılıyor`;

        // 3. Upload all files atomically with per-file settings in a single request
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
                const isImg = isImageFileObj(entry.file);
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
                    image_filter: isImg ? (s.imageFilter || "bw_binarize") : "original",
                    rotation: isImg ? (s.rotation || 0) : 0,
                    crop_box: (isImg && s.cropBox) ? s.cropBox : null,
                    password: s.password || undefined
                });
            }
        });

        const firstEntry = fileEntries[0];
        const firstDisplayName = getEntryDisplayName(firstEntry);
        const firstSettings = firstEntry.settings;
        const firstIsImage = isImageFileObj(firstEntry.file);

        formData.append("file_settings", JSON.stringify(fileSettingsPayload));
        formData.append("token", token || "");
        formData.append("pow_challenge", chalData.challenge);
        formData.append("pow_nonce", nonce);
        formData.append("copies", firstSettings.copies);
        formData.append("color", firstSettings.color);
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
                restoreSubmitButton();
                const rawIdx = err.file_index;
                const mappedIdx = (typeof rawIdx === "number" && rawIdx >= 0 && rawIdx < uploadIndexToEntryIndex.length)
                    ? uploadIndexToEntryIndex[rawIdx]
                    : activeFileIndex;
                const targetIdx = (mappedIdx >= 0 && mappedIdx < fileEntries.length)
                    ? mappedIdx
                    : activeFileIndex;
                if (targetIdx !== activeFileIndex) {
                    activeFileIndex = targetIdx;
                    const switchedEntry = getActiveFileEntry();
                    selectedFile = switchedEntry ? switchedEntry.file : null;
                    applyEntryToControls(switchedEntry);
                    updateActiveFileBar();
                }
                const targetEntry = getActiveFileEntry();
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
                    if (previewSection) previewSection.style.display = "block";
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
            throw new Error(err.detail || "Yükleme başarısız");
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
        selectedFiles = [];
        selectedFile = null;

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
        restoreSubmitButton();

        // Success!
        progressModal.style.display = "none";
        uploadView.style.display = "none";
        resultView.style.display = "block";
        tagNumber.textContent = activeBundleTag || "#---";

        if (upData && upData.status_token) {
            startJobStatusTracking(upData.status_token);
        } else {
            stopJobStatusTracking(true);
        }

        // Start 180s countdown timer
        mobileTtlRemainingSec = Number(upData.ttl_seconds) > 0 ? Math.round(Number(upData.ttl_seconds)) : 180;
        if (ttlCountdown) ttlCountdown.textContent = formatMobileTtl(mobileTtlRemainingSec);
        if (countdownTimer) clearInterval(countdownTimer);
        countdownTimer = setInterval(() => {
            mobileTtlRemainingSec--;
            if (mobileTtlRemainingSec <= 0) {
                clearInterval(countdownTimer);
                ttlCountdown.textContent = "Süre Doldu";
            } else {
                const m = Math.floor(mobileTtlRemainingSec / 60);
                const s = mobileTtlRemainingSec % 60;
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
            userSelectedImageFilter = true;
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

let activeCropObjectUrl = null;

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

function openCropModalForSide(side = "front") {
    const activeEntry = getActiveFileEntry();
    let file = null;
    let box = null;

    if (side === "back") {
        if (isIdCardStaging && pendingIdBackFile) {
            file = pendingIdBackFile;
            box = pendingIdBackCropBox;
        } else if (activeEntry && activeEntry.isIdCard && activeEntry.backFile) {
            file = activeEntry.backFile;
            box = activeEntry.settings.backCropBox;
        }
    } else {
        if (!activeEntry || !activeEntry.file) return;
        file = activeEntry.file;
        box = activeEntry.settings.cropBox;
    }

    if (!file) return;
    cropTargetSide = side === "back" ? "back" : "front";

    if (cropModalTitle) {
        if (side === "back") {
            cropModalTitle.textContent = "Kimlik Arka Yüz Kırpma";
        } else if (activeEntry && activeEntry.isIdCard) {
            cropModalTitle.textContent = "Kimlik Ön Yüz Kırpma";
        } else {
            cropModalTitle.textContent = "Belge Kenar & Köşe Kırpma";
        }
    }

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
    const activeEntry = getActiveFileEntry();
    if (cropTargetSide === "back") {
        if (isIdCardStaging && pendingIdBackFile) {
            pendingIdBackCropBox = newBox;
            syncIdCardPanelUI();
            closeCropModal();
            return;
        }
        if (activeEntry && activeEntry.isIdCard) {
            activeEntry.settings.backCropBox = newBox;
            syncIdCardPanelUI();
            closeCropModal();
            schedulePreview();
            return;
        }
    } else {
        selectedCropBox = newBox;
        if (activeEntry && activeEntry.settings) {
            activeEntry.settings.cropBox = newBox ? [...newBox] : null;
        }
        if (cropStatusBadge) cropStatusBadge.textContent = newBox ? "Kırpıldı" : "Tam";
        syncControlsToActiveEntry();
        syncIdCardPanelUI();
        closeCropModal();
        schedulePreview();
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
        syncControlsToActiveEntry();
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
    if (idCardPanel && typeof idCardPanel.scrollIntoView === "function") {
        idCardPanel.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
}

if (btnIdCardMode) {
    btnIdCardMode.addEventListener("click", enterIdCardStagingMode);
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
        applyEntryToControls(getActiveFileEntry());
        syncSelectedFilesUI({ triggerPreview: false });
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
        if (!isImageFileObj(file)) {
            alert("Lütfen JPG veya PNG formatında bir kimlik fotoğrafı seçin.");
            return;
        }
        if (isIdCardStaging || !getActiveFileEntry()?.isIdCard) {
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
            applyEntryToControls(newEntry);
            syncSelectedFilesUI({ triggerPreview: true, immediatePreview: true });
        } else {
            const activeEntry = getActiveFileEntry();
            activeEntry.file = file;
            activeEntry.settings.rotation = 0;
            activeEntry.settings.cropBox = null;
            selectedRotation = 0;
            selectedCropBox = null;
            applyEntryToControls(activeEntry);
            syncSelectedFilesUI({ triggerPreview: true, immediatePreview: true });
        }
    });
}

if (idBackInput) {
    idBackInput.addEventListener("change", (e) => {
        const file = e.target.files && e.target.files[0];
        e.target.value = "";
        if (!file) return;
        if (!isImageFileObj(file)) {
            alert("Lütfen JPG veya PNG formatında bir kimlik fotoğrafı seçin.");
            return;
        }
        const activeEntry = getActiveFileEntry();
        if (isIdCardStaging || !activeEntry || !activeEntry.isIdCard) {
            isIdCardStaging = true;
            pendingIdBackFile = file;
            pendingIdBackRotation = 0;
            pendingIdBackCropBox = null;
            syncIdCardPrintControlsUI(true);
            syncIdCardPanelUI();
            if (btnSubmit) {
                btnSubmit.disabled = fileEntries.length === 0 && !pendingIdBackFile;
            }
        } else {
            activeEntry.backFile = file;
            activeEntry.settings.backRotation = 0;
            activeEntry.settings.backCropBox = null;
            syncIdCardPanelUI();
            renderFileChips();
            updateActiveFileBar();
            fetchPreview();
        }
    });
}

if (btnIdFrontRotate) {
    btnIdFrontRotate.addEventListener("click", () => {
        const activeEntry = getActiveFileEntry();
        if (!activeEntry || !activeEntry.isIdCard) return;
        activeEntry.settings.rotation = ((activeEntry.settings.rotation || 0) + 90) % 360;
        selectedRotation = activeEntry.settings.rotation;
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
        const activeEntry = getActiveFileEntry();
        if (!activeEntry || !activeEntry.isIdCard || !activeEntry.backFile) return;
        activeEntry.settings.backRotation = ((activeEntry.settings.backRotation || 0) + 90) % 360;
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
            if (btnSubmit) btnSubmit.disabled = fileEntries.length === 0;
            return;
        }
        const activeEntry = getActiveFileEntry();
        if (!activeEntry || !activeEntry.isIdCard) return;
        activeEntry.backFile = null;
        activeEntry.settings.backRotation = 0;
        activeEntry.settings.backCropBox = null;
        revokeIdThumbUrls("back");
        if (idBackInput) idBackInput.value = "";
        syncIdCardPanelUI();
        renderFileChips();
        updateActiveFileBar();
        fetchPreview();
    });
}

// =========================================================================
// Reset
// =========================================================================
// =========================================================================
// Live Queue Status Tracking (WebSocket + HTTP Fallback)
// =========================================================================
function formatMobileTtl(seconds) {
    const safeSec = Math.max(0, Math.round(Number(seconds) || 0));
    const m = Math.floor(safeSec / 60);
    const s = safeSec % 60;
    return `${m.toString().padStart(2, "0")}:${s.toString().padStart(2, "0")}`;
}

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
        fallbackLabel = "Hazır";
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
        if (countdownTimer) {
            clearInterval(countdownTimer);
            countdownTimer = null;
        }
        if (ttlCountdown) {
            if (status === "completed") ttlCountdown.textContent = "TAMAMLANDI";
            else if (status === "cancelled") ttlCountdown.textContent = "İPTAL";
            else if (status === "expired") ttlCountdown.textContent = "SÜRE DOLDU";
            else ttlCountdown.textContent = "HATA";
        }
        activeBundleId = null;
        activeBundleTag = null;
        updateBundleUI();
    } else if (
        snapshot.remaining_ttl_seconds !== undefined &&
        snapshot.remaining_ttl_seconds !== null &&
        Number.isFinite(Number(snapshot.remaining_ttl_seconds))
    ) {
        mobileTtlRemainingSec = Math.max(0, Math.round(Number(snapshot.remaining_ttl_seconds)));
        if (ttlCountdown && mobileTtlRemainingSec > 0) {
            ttlCountdown.textContent = formatMobileTtl(mobileTtlRemainingSec);
        }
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

function resetMobileForm(clearBundle = true) {
    stopJobStatusTracking(true);
    closeCropModal();
    if (previewZoomModal) previewZoomModal.style.display = "none";
    if (zoomImg) zoomImg.src = "";
    wipeAllPdfPasswords();
    revokeIdThumbUrls("both");
    isIdCardStaging = false;
    pendingIdBackFile = null;
    pendingIdBackRotation = 0;
    pendingIdBackCropBox = null;
    cropTargetSide = "front";
    fileEntries = [];
    activeFileIndex = 0;
    selectedFiles = [];
    selectedFile = null;
    fileInput.value = "";
    if (idFrontInput) idFrontInput.value = "";
    if (idBackInput) idBackInput.value = "";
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
