import { Component, onWillUnmount, useRef, useState } from "@odoo/owl";
import { loadJS } from "@web/core/assets";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

// scanic (MIT, static/lib/scanic): page detection, corner editor and
// perspective flattening in the browser, WASM inlined. Loaded only when the
// scanner opens, never in the backend bundle.
const SCANIC = "/KSW_vehicle_custody/static/lib/scanic/scanic.umd.js";
const MAX_INPUT = 2400; // px, long side of the photo shown in the corner editor (detection, display)
const MAX_SOURCE = 4096; // px, long side of the photo the page is cut out of (a phone's full photo)
const MAX_OUTPUT = 3300; // px, long side of a finished page (~280 dpi on A4, like a phone scanner)

function loadImage(file) {
    return new Promise((resolve, reject) => {
        const url = URL.createObjectURL(file);
        const img = new Image();
        img.onload = () => {
            URL.revokeObjectURL(url);
            resolve(img);
        };
        img.onerror = () => {
            URL.revokeObjectURL(url);
            reject(new Error("image"));
        };
        img.src = url;
    });
}

function readDataUrl(file) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(file);
    });
}

function downscale(source, max) {
    const w = source.naturalWidth || source.width;
    const h = source.naturalHeight || source.height;
    const k = Math.min(1, max / Math.max(w, h));
    if (k === 1 && source instanceof HTMLCanvasElement) {
        return source;
    }
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(w * k);
    canvas.height = Math.round(h * k);
    const ctx = canvas.getContext("2d");
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(source, 0, 0, canvas.width, canvas.height);
    return canvas;
}

/**
 * The "scanner" look, as phone scanners do it (2026-12-07: the first version
 * erased thin strokes and light text on VIF/2026/0768):
 * 1. Estimate the paper, not the page: a MAX filter on a quarter-size copy
 *    keeps the brightest pixel around each point, so ink never darkens the
 *    estimate (an average did, and then blew the text away), then a blur
 *    smooths the lighting.
 * 2. Divide the lighting out per colour channel: shadows go, colours stay.
 * 3. A gentle tone curve: paper to white, ink a little deeper, every grey in
 *    between kept (no hard clip), so light labels and signatures survive.
 * 4. A light unsharp mask on the result, for crisp text.
 */
function paperEstimate(canvas) {
    const { width: w, height: h } = canvas;
    const sw = Math.max(16, Math.round(w / 4));
    const sh = Math.max(16, Math.round(h / 4));
    const small = document.createElement("canvas");
    small.width = sw;
    small.height = sh;
    const sctx = small.getContext("2d", { willReadFrequently: true });
    sctx.imageSmoothingQuality = "high";
    sctx.drawImage(canvas, 0, 0, sw, sh);
    const img = sctx.getImageData(0, 0, sw, sh);
    const d = img.data;
    // Separable max then box filter, per channel. Radius ~ a few text lines.
    const r = Math.max(4, Math.round(Math.min(sw, sh) / 60));
    const tmp = new Uint8ClampedArray(d.length);
    const pass = (src, dst, horizontal, op) => {
        for (let y = 0; y < sh; y++) {
            for (let x = 0; x < sw; x++) {
                for (let c = 0; c < 3; c++) {
                    let acc = op === "max" ? 0 : 0;
                    let n = 0;
                    for (let k = -r; k <= r; k++) {
                        const xx = horizontal ? Math.min(sw - 1, Math.max(0, x + k)) : x;
                        const yy = horizontal ? y : Math.min(sh - 1, Math.max(0, y + k));
                        const v = src[(yy * sw + xx) * 4 + c];
                        if (op === "max") {
                            if (v > acc) {
                                acc = v;
                            }
                        } else {
                            acc += v;
                            n++;
                        }
                    }
                    dst[(y * sw + x) * 4 + c] = op === "max" ? acc : acc / n;
                }
                dst[(y * sw + x) * 4 + 3] = 255;
            }
        }
    };
    pass(d, tmp, true, "max");
    pass(tmp, d, false, "max");
    pass(d, tmp, true, "mean");
    pass(tmp, d, false, "mean");
    sctx.putImageData(img, 0, 0);
    const full = document.createElement("canvas");
    full.width = w;
    full.height = h;
    const fctx = full.getContext("2d", { willReadFrequently: true });
    fctx.imageSmoothingQuality = "high";
    fctx.drawImage(small, 0, 0, w, h);
    return fctx.getImageData(0, 0, w, h).data;
}

function cleanPage(canvas, mode = "colour") {
    const { width: w, height: h } = canvas;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    const page = ctx.getImageData(0, 0, w, h);
    const d = page.data;
    const bg = paperEstimate(canvas);
    const BLACK = 0.12; // below this share of the paper's light: full ink
    const WHITE = 0.9; // above it: paper
    const curve = new Float32Array(1001);
    for (let i = 0; i <= 1000; i++) {
        const t = Math.min(1, Math.max(0, (i / 1000 - BLACK) / (WHITE - BLACK)));
        curve[i] = Math.pow(t, 1.25); // mid-greys a touch deeper, never erased
    }
    const out = new Uint8ClampedArray(w * h * 3);
    for (let p = 0, i = 0; i < d.length; i += 4, p += 3) {
        for (let c = 0; c < 3; c++) {
            const ratio = d[i + c] / Math.max(1, bg[i + c]);
            out[p + c] = 255 * curve[Math.min(1000, Math.round(ratio * 1000))];
        }
        if (mode === "grey") {
            const y = 0.299 * out[p] + 0.587 * out[p + 1] + 0.114 * out[p + 2];
            out[p] = out[p + 1] = out[p + 2] = y;
        }
    }
    // Unsharp mask on the cleaned page: 3x3 box blur, separable (a phone
    // handles a 3300 px page this way in well under a second), amount 0.6.
    const AMOUNT = 0.6;
    const row = new Uint16Array(w * h * 3);
    for (let y = 0; y < h; y++) {
        for (let x = 0; x < w; x++) {
            const xl = x > 0 ? x - 1 : x;
            const xr = x < w - 1 ? x + 1 : x;
            for (let c = 0; c < 3; c++) {
                row[(y * w + x) * 3 + c] = out[(y * w + xl) * 3 + c] + out[(y * w + x) * 3 + c] + out[(y * w + xr) * 3 + c];
            }
        }
    }
    for (let y = 0; y < h; y++) {
        const yu = y > 0 ? y - 1 : y;
        const yd = y < h - 1 ? y + 1 : y;
        for (let x = 0; x < w; x++) {
            const p = (y * w + x) * 3;
            const i = (y * w + x) * 4;
            for (let c = 0; c < 3; c++) {
                const blur = (row[(yu * w + x) * 3 + c] + row[p + c] + row[(yd * w + x) * 3 + c]) / 9;
                const v = out[p + c] + AMOUNT * (out[p + c] - blur);
                d[i + c] = v < 0 ? 0 : v > 255 ? 255 : v;
            }
        }
    }
    ctx.putImageData(page, 0, 0);
}

// Live camera (user, 2026-12-07: "like the iPhone, it finds the page and
// captures by itself"). Detection runs on a small copy of each frame; the
// page is captured once its outline holds still, at full resolution.
const LIVE_DETECT_SIZE = 640; // px, long side of the frame copy we detect on
const LIVE_INTERVAL = 120; // ms between detections (~8 per second)
const LIVE_STABLE = 8; // steady detections in a row before capturing (~1 s)
const LIVE_STEADY = 0.015; // corners may move this share of the diagonal and still count as steady
const LIVE_MIN_AREA = 0.15; // the page must fill this share of the frame
const CORNER_KEYS = ["topLeft", "topRight", "bottomRight", "bottomLeft"];

function quadArea(c) {
    const p = CORNER_KEYS.map((k) => c[k]);
    let a = 0;
    for (let i = 0; i < 4; i++) {
        const j = (i + 1) % 4;
        a += p[i].x * p[j].y - p[j].x * p[i].y;
    }
    return Math.abs(a) / 2;
}

function cornerShift(a, b, diag) {
    return Math.max(...CORNER_KEYS.map((k) => Math.hypot(a[k].x - b[k].x, a[k].y - b[k].y))) / diag;
}

function scaleCorners(c, kx, ky = kx) {
    return Object.fromEntries(CORNER_KEYS.map((k) => [k, { x: c[k].x * kx, y: c[k].y * ky }]));
}

const nextFrame = () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));

export class DocumentScanner extends Component {
    static template = "KSW_vehicle_custody.DocumentScanner";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");
        this.notification = useService("notification");
        this.params = this.props.action.params || {};
        this.state = useState({
            pages: [],
            pdf: null,
            pdfName: "",
            editing: false,
            busy: false,
            // Like a phone scanner's filters: Colour (default), Greyscale, Original.
            filter: "colour",
            refused: !!this.params.refused_to_sign,
            reason: this.params.refusal_reason || "",
        });
        Object.assign(this.state, { live: false, liveHint: "", liveProgress: 0, liveFlash: false });
        this.video = useRef("video");
        this.overlay = useRef("overlay");
        this.stream = null;
        this.liveTimer = null;
        this.cameraInput = useRef("camera");
        this.fileInput = useRef("file");
        this.editorHost = useRef("editor");
        this.editor = null;
        this.source = null;
        onWillUnmount(() => {
            this.editor?.destroy();
            this.stopLive();
        });
    }

    get canUpload() {
        return !this.state.busy && !this.state.editing && !this.state.live && (this.state.pages.length || this.state.pdf);
    }

    async scanic() {
        if (!window.scanic) {
            await loadJS(SCANIC);
        }
        if (!window.scanic) {
            throw new Error("scanic");
        }
        return window.scanic;
    }

    takePhoto() {
        this.cameraInput.el.value = "";
        this.cameraInput.el.click();
    }

    // ---- live camera -------------------------------------------------
    get liveProgressPct() {
        return Math.round(this.state.liveProgress * 100);
    }

    get liveAvailable() {
        // Browsers stream the camera to secure pages only (HTTPS, or localhost).
        return Boolean(window.isSecureContext && navigator.mediaDevices?.getUserMedia);
    }

    async scanPage() {
        if (!this.liveAvailable) {
            this.takePhoto();
            return;
        }
        try {
            await this.startLive();
        } catch {
            this.stopLive();
            this.notification.add(_t("The live camera could not start: take a photo instead."), { type: "warning" });
            this.takePhoto();
        }
    }

    async startLive() {
        const scanic = await this.scanic();
        this.state.live = true;
        this.state.liveHint = _t("Point the camera at the page");
        await nextFrame();
        this.stream = await navigator.mediaDevices.getUserMedia({
            audio: false,
            video: { facingMode: { ideal: "environment" }, width: { ideal: 3840 }, height: { ideal: 2160 } },
        });
        const video = this.video.el;
        video.srcObject = this.stream;
        await video.play();
        this.detectCanvas = document.createElement("canvas");
        this.lastCorners = null;
        this.steady = 0;
        this.armed = true;
        const loop = async () => {
            if (!this.state.live) {
                return;
            }
            try {
                await this.detectFrame(scanic);
            } catch {
                // A frame that fails is skipped.
            }
            this.liveTimer = setTimeout(loop, LIVE_INTERVAL);
        };
        loop();
    }

    stopLive() {
        clearTimeout(this.liveTimer);
        this.liveTimer = null;
        this.stream?.getTracks().forEach((t) => t.stop());
        this.stream = null;
        this.state.live = false;
        this.state.liveProgress = 0;
    }

    async detectFrame(scanic) {
        const video = this.video.el;
        const vw = video.videoWidth;
        const vh = video.videoHeight;
        if (!vw || !vh || this.state.busy) {
            return;
        }
        const k = Math.min(1, LIVE_DETECT_SIZE / Math.max(vw, vh));
        const c = this.detectCanvas;
        c.width = Math.round(vw * k);
        c.height = Math.round(vh * k);
        c.getContext("2d").drawImage(video, 0, 0, c.width, c.height);
        const found = await scanic.scanDocument(c, { mode: "detect", maxProcessingDimension: LIVE_DETECT_SIZE });
        let corners = found?.success && found.corners && (found.confidence ?? 1) >= 0.4 ? found.corners : null;
        if (corners && quadArea(corners) < LIVE_MIN_AREA * c.width * c.height) {
            corners = null;
        }
        const diag = Math.hypot(c.width, c.height);
        if (!corners) {
            this.steady = 0;
            this.lastCorners = null;
            this.armed = true; // the page left the frame: the next one may be taken
            this.state.liveHint = _t("Point the camera at the page");
        } else {
            const moved = this.lastCorners ? cornerShift(corners, this.lastCorners, diag) : 1;
            if (!this.armed && moved > 0.08) {
                this.armed = true; // a different page (or the same one moved away)
            }
            this.steady = moved < LIVE_STEADY ? this.steady + 1 : 0;
            this.lastCorners = corners;
            this.state.liveHint = this.armed ? _t("Hold still…") : _t("Captured. Turn to the next page, or press Done.");
        }
        this.state.liveProgress = this.armed ? Math.min(1, this.steady / LIVE_STABLE) : 0;
        this.drawOverlay(corners, c.width, c.height);
        if (corners && this.armed && this.steady >= LIVE_STABLE) {
            this.armed = false;
            this.steady = 0;
            await this.captureLive(scaleCorners(corners, vw / c.width, vh / c.height));
        }
    }

    drawOverlay(corners, fw, fh) {
        const canvas = this.overlay.el;
        const video = this.video.el;
        if (!canvas || !video) {
            return;
        }
        const cw = (canvas.width = canvas.clientWidth);
        const ch = (canvas.height = canvas.clientHeight);
        const ctx = canvas.getContext("2d");
        ctx.clearRect(0, 0, cw, ch);
        if (!corners) {
            return;
        }
        // The video is shown "contain": map frame pixels onto the box.
        const k = Math.min(cw / fw, ch / fh);
        const ox = (cw - fw * k) / 2;
        const oy = (ch - fh * k) / 2;
        ctx.beginPath();
        CORNER_KEYS.forEach((key, i) => {
            const x = ox + corners[key].x * k;
            const y = oy + corners[key].y * k;
            i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
        });
        ctx.closePath();
        ctx.fillStyle = "rgba(255, 204, 0, 0.22)";
        ctx.fill();
        ctx.lineWidth = 3 + 3 * this.state.liveProgress;
        ctx.strokeStyle = "#ffcc00";
        ctx.stroke();
    }

    async grabFullFrame() {
        // The phone's full photo when the browser can take one (Android
        // Chrome), else the video frame at the stream's resolution.
        const track = this.stream?.getVideoTracks()[0];
        if (track && window.ImageCapture) {
            try {
                const blob = await new ImageCapture(track).takePhoto();
                return downscale(await loadImage(blob), MAX_SOURCE);
            } catch {
                // fall back to the video frame
            }
        }
        const video = this.video.el;
        const canvas = document.createElement("canvas");
        canvas.width = video.videoWidth;
        canvas.height = video.videoHeight;
        canvas.getContext("2d").drawImage(video, 0, 0);
        return canvas;
    }

    async captureLive(videoCorners) {
        this.state.busy = true;
        try {
            const scanic = await this.scanic();
            const video = this.video.el;
            const full = await this.grabFullFrame();
            let corners = scaleCorners(videoCorners, full.width / video.videoWidth, full.height / video.videoHeight);
            // Refine on the full picture when it finds the page there too.
            try {
                const probe = downscale(full, 1600);
                const found = await scanic.scanDocument(probe, { mode: "detect", maxProcessingDimension: 1600 });
                if (found.success && found.corners && (found.confidence ?? 1) >= 0.4) {
                    const refined = scaleCorners(found.corners, full.width / probe.width, full.height / probe.height);
                    // Only a refinement: the outline the user saw in yellow wins
                    // unless the full picture finds the same page (it can lock
                    // onto the frame's edge instead).
                    if (cornerShift(refined, corners, Math.hypot(full.width, full.height)) < 0.03) {
                        corners = refined;
                    }
                }
            } catch {
                // keep the live corners
            }
            await this.addPage(scanic, full, corners);
            this.state.liveFlash = true;
            setTimeout(() => (this.state.liveFlash = false), 350);
        } catch {
            this.notification.add(_t("This page could not be captured. Hold the phone steady and try again."), { type: "warning" });
            this.armed = true;
        } finally {
            this.state.busy = false;
        }
    }

    async shutter() {
        // Manual capture: the detected outline if there is one, else the
        // corner editor on the whole frame.
        if (this.lastCorners) {
            const video = this.video.el;
            const c = this.detectCanvas;
            this.armed = false;
            await this.captureLive(scaleCorners(this.lastCorners, video.videoWidth / c.width, video.videoHeight / c.height));
            return;
        }
        const full = await this.grabFullFrame();
        this.stopLive();
        full.toBlob((blob) => this.openPhoto(blob), "image/jpeg", 0.95);
    }

    async addPage(scanic, source, corners) {
        const flat = await scanic.extractDocument(source, corners, { output: "canvas" });
        const page = downscale(flat.output, MAX_OUTPUT);
        if (this.state.filter !== "original") {
            cleanPage(page, this.state.filter);
        }
        this.state.pages.push(page.toDataURL("image/jpeg", 0.92));
    }

    chooseFile() {
        this.fileInput.el.value = "";
        this.fileInput.el.click();
    }

    async onCameraChange(ev) {
        const file = ev.target.files && ev.target.files[0];
        if (file) {
            await this.openPhoto(file);
        }
    }

    async onFileChange(ev) {
        const file = ev.target.files && ev.target.files[0];
        if (!file) {
            return;
        }
        if (file.type === "application/pdf") {
            this.state.pdf = await readDataUrl(file);
            this.state.pdfName = file.name;
            this.state.pages = [];
        } else {
            await this.openPhoto(file);
        }
    }

    async openPhoto(file) {
        this.state.busy = true;
        try {
            const scanic = await this.scanic();
            const photo = await loadImage(file);
            const canvas = downscale(photo, MAX_INPUT);
            // The page is cut out of the photo at full resolution; the editor
            // works on a smaller copy, its corners scaled back up.
            this.full = downscale(photo, MAX_SOURCE);
            this.fullScale = this.full.width / canvas.width;
            let corners;
            try {
                const found = await scanic.scanDocument(canvas, { mode: "detect", maxProcessingDimension: 800 });
                if (found.success && found.corners && (found.confidence ?? 1) >= 0.3) {
                    corners = found.corners;
                }
            } catch {
                // No page found: the editor starts from an inset frame.
            }
            this.source = canvas;
            this.state.pdf = null;
            this.state.editing = true;
            await nextFrame(); // the editor's host must be laid out before it measures
            this.editor?.destroy();
            this.editor = scanic.createCornerEditor({
                container: this.editorHost.el,
                image: canvas,
                corners,
                toolbar: { enabled: false },
                magnifier: { enabled: true },
                theme: { accent: "#0d8aaf" },
            });
        } catch {
            this.closeEditor();
            this.notification.add(_t("The photo could not be opened. Try again, or upload a file."), { type: "danger" });
        } finally {
            this.state.busy = false;
        }
    }

    async usePage() {
        if (!this.editor) {
            return;
        }
        this.state.busy = true;
        try {
            const scanic = await this.scanic();
            const k = this.fullScale || 1;
            const corners = Object.fromEntries(Object.entries(this.editor.getCorners()).map(
                ([key, pt]) => [key, { x: pt.x * k, y: pt.y * k }]));
            await this.addPage(scanic, this.full || this.source, corners);
            this.closeEditor();
        } catch {
            this.notification.add(_t("This page could not be flattened. Move the corners onto the paper and try again."), { type: "danger" });
        } finally {
            this.state.busy = false;
        }
    }

    retake() {
        this.closeEditor();
        this.takePhoto();
    }

    closeEditor() {
        this.editor?.destroy();
        this.editor = null;
        this.source = null;
        this.full = null;
        this.state.editing = false;
    }

    removePage(index) {
        this.state.pages.splice(index, 1);
    }

    removePdf() {
        this.state.pdf = null;
        this.state.pdfName = "";
    }

    async upload() {
        if (!this.canUpload) {
            return;
        }
        if (this.state.refused && !this.state.reason.trim()) {
            this.notification.add(_t("Say why the outgoing driver did not sign."), { type: "warning" });
            return;
        }
        this.state.busy = true;
        try {
            await this.orm.call(
                this.params.res_model,
                "action_upload_signed_scan",
                [[this.params.res_id], this.state.pdf ? [this.state.pdf] : this.state.pages],
                { refused_to_sign: this.state.refused, refusal_reason: this.state.reason }
            );
            this.notification.add(_t("Signed copy uploaded."), { type: "success" });
            await this.actionService.doAction({ type: "ir.actions.act_window_close" });
        } finally {
            this.state.busy = false;
        }
    }
}

registry.category("actions").add("ksw_vehicle_custody.document_scanner", DocumentScanner);
