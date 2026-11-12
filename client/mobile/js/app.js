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
let selectedFiles = [];
let selectedFile = null;
let copies = 1;
let isColor = false;
let isDuplex = true;
let selectedPaperSize = "A4";
let selectedOrientation = "auto";
let selectedNup = 1;
let countdownTimer = null;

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
const uploadView = document.getElementById("upload-view");
const resultView = document.getElementById("result-view");
const tagNumber = document.getElementById("tag-number");
const ttlCountdown = document.getElementById("ttl-countdown");
const btnReset = document.getElementById("btn-reset");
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
const previewSection = document.getElementById("preview-section");
const previewSummaryBadge = document.getElementById("preview-summary-badge");
const previewGallery = document.getElementById("preview-gallery");
const btnRefreshPreview = document.getElementById("btn-refresh-preview");
const previewZoomModal = document.getElementById("preview-zoom-modal");
const zoomImg = document.getElementById("zoom-img");
const zoomCaption = document.getElementById("zoom-caption");
const btnCloseZoom = document.getElementById("btn-close-zoom");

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
    if (!selectedFiles || selectedFiles.length === 0) {
        if (previewSection) previewSection.style.display = "none";
        return;
    }

    if (previewAbortController) {
        previewAbortController.abort();
    }
    previewAbortController = new AbortController();
    const currentSignal = previewAbortController.signal;

    if (previewSection) previewSection.style.display = "block";
    if (previewSummaryBadge) previewSummaryBadge.textContent = "Önizleme hazırlanıyor...";

    try {
        if (token) {
            await refreshMobileTokenIfNeeded();
        }
        if (currentSignal.aborted) return;

        const formData = new FormData();
        selectedFiles.forEach((f) => {
            formData.append("files", f);
        });
        formData.append("file", selectedFiles[0]);
        formData.append("token", token || "");
        formData.append("color", isColor);
        formData.append("duplex", isDuplex);
        formData.append("page_range", pageRangeInput.value.trim() || "all");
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
        if (currentSignal.aborted) return;

        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || "Önizleme alınamadı");
        }

        const data = await res.json();
        if (currentSignal.aborted) return;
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

        const summaryText = `${totalDocPages} Syf → ${totalSheets} Yaprak${isDuplex ? ` (${totalFaces} Yüz)` : ""}${breakdown}`;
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
        if (previewSummaryBadge) previewSummaryBadge.textContent = "Önizleme alınamadı";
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

// File Selection Handlers
dropArea.addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", (e) => {
    if (e.target.files && e.target.files.length > 0) {
        handleFiles(e.target.files);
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

function handleFiles(files) {
    selectedFiles = Array.from(files || []);
    if (selectedFiles.length === 0) return;
    selectedFile = selectedFiles[0];

    const totalBytes = selectedFiles.reduce((acc, f) => acc + f.size, 0);
    const totalMb = (totalBytes / (1024 * 1024)).toFixed(1);

    // Görsel tespiti (Fotoğraf, kamera çekimi, taranmış resim)
    isImageFile = Boolean(selectedFile && (
        (selectedFile.type && selectedFile.type.startsWith("image/")) ||
        /\.(jpe?g|png|webp|bmp|tiff?)$/i.test(selectedFile.name)
    ));

    if (isImageFile) {
        if (camscannerPanel) camscannerPanel.style.display = "block";
    } else {
        if (camscannerPanel) camscannerPanel.style.display = "none";
        selectedImageFilter = "original";
    }

    if (selectedFiles.length > 1) {
        fileBadge.textContent = `${selectedFiles.length} dosya seçildi (Toplam: ${totalMb} MB)`;
    } else {
        const singleMb = (selectedFiles[0].size / (1024 * 1024)).toFixed(2);
        fileBadge.textContent = `${selectedFiles[0].name} (${singleMb} MB)`;
    }
    fileBadge.style.display = "block";
    btnSubmit.disabled = false;
    schedulePreview();
}

// Stepper
btnMinus.addEventListener("click", () => {
    if (copies > 1) {
        copies--;
        copiesVal.textContent = copies;
    }
});
btnPlus.addEventListener("click", () => {
    if (copies < 99) {
        copies++;
        copiesVal.textContent = copies;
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
        schedulePreview();
    });
});

pageRangeInput.addEventListener("input", () => {
    syncPageRangeQuickBar();
    schedulePreview();
});

const updatePreview = schedulePreview;
window.updatePreview = schedulePreview;

// =========================================================================
// Doğal Dil Baskı Terminali (NLP Print Console -> POST /api/smart/nlp-parse)
// =========================================================================
const nlpCommandInput = document.getElementById("nlp-command-input");
const btnNlpApply = document.getElementById("btn-nlp-apply");
const nlpStatusBadge = document.getElementById("nlp-status-badge");
const nlpEngineBadge = document.getElementById("nlp-engine-badge");
const nlpChips = document.querySelectorAll(".nlp-chip");

function applyNlpParsedConfig(data) {
    if (!data || typeof data !== "object") return;

    if (typeof data.copies === "number" && !isNaN(data.copies)) {
        copies = Math.max(1, Math.min(99, Math.round(data.copies)));
        copiesVal.textContent = String(copies);
    }

    if (typeof data.color === "boolean") {
        isColor = data.color;
        if (isColor) {
            btnColorColor.classList.add("active");
            btnColorBw.classList.remove("active");
        } else {
            btnColorBw.classList.add("active");
            btnColorColor.classList.remove("active");
        }
    }

    if (typeof data.duplex === "boolean") {
        isDuplex = data.duplex;
        if (isDuplex) {
            btnDuplexDouble.classList.add("active");
            btnDuplexSingle.classList.remove("active");
        } else {
            btnDuplexSingle.classList.add("active");
            btnDuplexDouble.classList.remove("active");
        }
    }

    if (typeof data.page_range === "string" && data.page_range.trim()) {
        pageRangeInput.value = data.page_range.trim().toLowerCase();
        syncPageRangeQuickBar();
    }

    if (typeof data.orientation === "string") {
        const orient = data.orientation.trim().toLowerCase();
        if (orient === "portrait" || orient === "landscape" || orient === "auto") {
            selectedOrientation = orient;
            btnOrientAuto.classList.toggle("active", orient === "auto");
            btnOrientPortrait.classList.toggle("active", orient === "portrait");
            btnOrientLandscape.classList.toggle("active", orient === "landscape");
        }
    }

    const colorLabel = isColor ? "Renkli" : "S/B";
    const duplexLabel = isDuplex ? "Arkalı Önlü" : "Tek Yüz";
    const rangeVal = (pageRangeInput.value || "all").trim().toLowerCase();
    let rangeLabel = rangeVal.toUpperCase();
    if (rangeVal === "all") rangeLabel = "Tümü";
    else if (rangeVal === "odd") rangeLabel = "Tek (1,3,5)";
    else if (rangeVal === "even") rangeLabel = "Çift (2,4,6)";

    let orientLabel = "Otomatik";
    if (selectedOrientation === "portrait") orientLabel = "Dikey";
    else if (selectedOrientation === "landscape") orientLabel = "Yatay";

    if (nlpEngineBadge) {
        nlpEngineBadge.textContent = "✨ Akıllı Asistan";
    }

    if (nlpStatusBadge) {
        nlpStatusBadge.classList.remove("error");
        nlpStatusBadge.textContent = `${copies} Kopya | ${colorLabel} | ${duplexLabel} | Sayfa: ${rangeLabel} | ${orientLabel}`;
        nlpStatusBadge.style.display = "block";
    }

    updatePreview();
}

async function submitNlpPrompt(rawPrompt) {
    const promptText = String(rawPrompt !== undefined ? rawPrompt : (nlpCommandInput ? nlpCommandInput.value : "")).trim();
    if (!promptText) {
        if (nlpStatusBadge) {
            nlpStatusBadge.classList.add("error");
            nlpStatusBadge.textContent = "Lütfen bir baskı komutu yazın";
            nlpStatusBadge.style.display = "block";
        }
        return;
    }

    if (btnNlpApply) {
        btnNlpApply.disabled = true;
        btnNlpApply.textContent = "İşleniyor...";
    }

    try {
        const res = await fetch("/api/smart/nlp-parse", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ prompt: promptText })
        });

        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || "Komut çözümlenemedi");
        }

        const parsed = await res.json();
        applyNlpParsedConfig(parsed);
    } catch (err) {
        if (nlpStatusBadge) {
            nlpStatusBadge.classList.add("error");
            nlpStatusBadge.textContent = `Komut hatası: ${err.message}`;
            nlpStatusBadge.style.display = "block";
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
        submitNlpPrompt(p);
    });
});

// Color toggles
btnColorBw.addEventListener("click", () => {
    isColor = false;
    btnColorBw.classList.add("active");
    btnColorColor.classList.remove("active");
    schedulePreview();
});
btnColorColor.addEventListener("click", () => {
    isColor = true;
    btnColorColor.classList.add("active");
    btnColorBw.classList.remove("active");
    schedulePreview();
});

// Duplex toggles
btnDuplexSingle.addEventListener("click", () => {
    isDuplex = false;
    btnDuplexSingle.classList.add("active");
    btnDuplexDouble.classList.remove("active");            
    if (typeof schedulePreview === "function") schedulePreview();
});
btnDuplexDouble.addEventListener("click", () => {
    isDuplex = true;
    btnDuplexDouble.classList.add("active");
    btnDuplexSingle.classList.remove("active");            
    if (typeof schedulePreview === "function") schedulePreview();
});

// Paper Size toggles
btnPaperA4.addEventListener("click", () => {
    selectedPaperSize = "A4";
    btnPaperA4.classList.add("active");
    btnPaperA3.classList.remove("active");
    schedulePreview();
});
btnPaperA3.addEventListener("click", () => {
    selectedPaperSize = "A3";
    btnPaperA3.classList.add("active");
    btnPaperA4.classList.remove("active");
    schedulePreview();
});

// Orientation toggles
btnOrientAuto.addEventListener("click", () => {
    selectedOrientation = "auto";
    btnOrientAuto.classList.add("active");
    btnOrientPortrait.classList.remove("active");
    btnOrientLandscape.classList.remove("active");
    schedulePreview();
});
btnOrientPortrait.addEventListener("click", () => {
    selectedOrientation = "portrait";
    btnOrientPortrait.classList.add("active");
    btnOrientAuto.classList.remove("active");
    btnOrientLandscape.classList.remove("active");
    schedulePreview();
});
btnOrientLandscape.addEventListener("click", () => {
    selectedOrientation = "landscape";
    btnOrientLandscape.classList.add("active");
    btnOrientAuto.classList.remove("active");
    btnOrientPortrait.classList.remove("active");
    schedulePreview();
});

// Handout N-up toggles
btnNup1.addEventListener("click", () => {
    selectedNup = 1;
    btnNup1.classList.add("active");
    btnNup2.classList.remove("active");
    btnNup4.classList.remove("active");
    schedulePreview();
});
btnNup2.addEventListener("click", () => {
    selectedNup = 2;
    btnNup2.classList.add("active");
    btnNup1.classList.remove("active");
    btnNup4.classList.remove("active");
    schedulePreview();
});
btnNup4.addEventListener("click", () => {
    selectedNup = 4;
    btnNup4.classList.add("active");
    btnNup1.classList.remove("active");
    btnNup2.classList.remove("active");
    schedulePreview();
});

// Submit Flow
btnSubmit.addEventListener("click", async () => {
    if (!selectedFiles || selectedFiles.length === 0) return;

    // Show progress modal
    progressModal.style.display = "flex";
    modalStatus.textContent = "Belgeniz Hazırlanıyor...";
    modalSub.textContent = "Bağlantı kontrol ediliyor, lütfen bekleyin...";

    try {
        // Ensure fresh dynamic token if initially provided
        if (token) {
            await refreshMobileTokenIfNeeded();
        }

        // 1. Fetch PoW challenge
        const chalRes = await fetch("/api/challenge");
        if (!chalRes.ok) throw new Error("Güvenlik anahtarı alınamadı");
        const chalData = await chalRes.json();

        // 2. Solve PoW
        const nonce = await solvePoWAsync(chalData.challenge, chalData.difficulty || 16);

        // 3. Upload File via FormData
        modalStatus.textContent = "Belge Gönderiliyor...";
        modalSub.textContent = selectedFiles.length > 1
            ? `${selectedFiles.length} dosya güvenli aktarılıyor`
            : "Güvenli aktarım yapılıyor";

        const formData = new FormData();
        selectedFiles.forEach((f) => {
            formData.append("files", f);
        });
        formData.append("file", selectedFiles[0]);
        formData.append("token", token || "");
        formData.append("pow_challenge", chalData.challenge);
        formData.append("pow_nonce", nonce);
        formData.append("copies", copies);
        formData.append("color", isColor);
        formData.append("duplex", isDuplex);
        formData.append("page_range", pageRangeInput.value.trim() || "all");
        formData.append("paper_size", selectedPaperSize);
        formData.append("orientation", selectedOrientation);
        formData.append("nup", String(selectedNup));
        if (isImageFile) {
            formData.append("image_filter", selectedImageFilter);
            formData.append("rotation", String(selectedRotation));
            if (selectedCropBox) {
                formData.append("crop_box", JSON.stringify(selectedCropBox));
            }
        }

        const upRes = await fetch("/api/upload", {
            method: "POST",
            body: formData
        });

        if (!upRes.ok) {
            const err = await upRes.json().catch(() => ({}));
            throw new Error(err.detail || "Yükleme başarısız");
        }

        const upData = await upRes.json();

        // Success!
        progressModal.style.display = "none";
        uploadView.style.display = "none";
        resultView.style.display = "block";
        tagNumber.textContent = upData.tag || "#---";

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
            schedulePreview();
        });
    });
}

if (btnRotateImg) {
    btnRotateImg.addEventListener("click", () => {
        selectedRotation = (selectedRotation + 90) % 360;
        if (rotateAngleBadge) rotateAngleBadge.textContent = `${selectedRotation}°`;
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
        if (!selectedFiles || selectedFiles.length === 0) return;
        const file = selectedFiles[0];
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
        if (cropModal) cropModal.style.display = "none";
        schedulePreview();
    });
}

// Reset
btnReset.addEventListener("click", () => {
    selectedFiles = [];
    selectedFile = null;
    fileInput.value = "";
    fileBadge.style.display = "none";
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
    syncPageRangeQuickBar();
    if (nlpCommandInput) nlpCommandInput.value = "";
    if (nlpStatusBadge) {
        nlpStatusBadge.style.display = "none";
        nlpStatusBadge.textContent = "";
        nlpStatusBadge.classList.remove("error");
    }
    if (nlpEngineBadge) nlpEngineBadge.textContent = "✨ Akıllı Asistan";
    btnSubmit.disabled = true;

    // CamScanner Sıfırla
    isImageFile = false;
    selectedImageFilter = "bw_binarize";
    selectedRotation = 0;
    selectedCropBox = null;
    if (rotateAngleBadge) rotateAngleBadge.textContent = "0°";
    if (cropStatusBadge) cropStatusBadge.textContent = "Tam";
    if (camscannerPanel) camscannerPanel.style.display = "none";
    if (filterButtons) {
        filterButtons.forEach(b => {
            if (b.dataset.filter === "bw_binarize") b.classList.add("active");
            else b.classList.remove("active");
        });
    }

    if (previewDebounceTimer) clearTimeout(previewDebounceTimer);
    if (previewAbortController) {
        previewAbortController.abort();
        previewAbortController = null;
    }
    if (previewSection) previewSection.style.display = "none";
    if (previewGallery) previewGallery.innerHTML = "";
    resultView.style.display = "none";
    uploadView.style.display = "block";
    if (countdownTimer) clearInterval(countdownTimer);
});
