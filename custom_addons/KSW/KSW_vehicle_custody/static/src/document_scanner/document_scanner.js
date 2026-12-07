import { Component, onWillUnmount, useRef, useState } from "@odoo/owl";
import { loadJS } from "@web/core/assets";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

// scanic (MIT, static/lib/scanic): page detection, corner editor and
// perspective flattening in the browser, WASM inlined. Loaded only when the
// scanner opens, never in the backend bundle.
const SCANIC = "/KSW_vehicle_custody/static/lib/scanic/scanic.umd.js";
const MAX_INPUT = 2400; // px, long side of the photo we work on
const MAX_OUTPUT = 2000; // px, long side of a finished page (~240 dpi on A4)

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
 * The "scanner" look: divide out the uneven light (the page shrunk to a few
 * dozen pixels and stretched back is its lighting), so the paper turns white
 * and shadows vanish, then deepen the ink. Grey, not pure black and white,
 * so a light signature survives.
 */
function cleanPage(canvas) {
    const { width: w, height: h } = canvas;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    const small = document.createElement("canvas");
    small.width = Math.max(8, Math.round(w / 24));
    small.height = Math.max(8, Math.round(h / 24));
    const sctx = small.getContext("2d");
    sctx.imageSmoothingQuality = "high";
    sctx.drawImage(canvas, 0, 0, small.width, small.height);
    const light = document.createElement("canvas");
    light.width = w;
    light.height = h;
    const lctx = light.getContext("2d", { willReadFrequently: true });
    lctx.imageSmoothingQuality = "high";
    lctx.drawImage(small, 0, 0, w, h);
    const page = ctx.getImageData(0, 0, w, h);
    const d = page.data;
    const l = lctx.getImageData(0, 0, w, h).data;
    for (let i = 0; i < d.length; i += 4) {
        const grey = 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2];
        const bg = Math.max(1, 0.299 * l[i] + 0.587 * l[i + 1] + 0.114 * l[i + 2]);
        let v = (grey / bg) * 255;
        v = v >= 225 ? 255 : Math.max(0, ((v - 70) * 255) / (225 - 70));
        d[i] = d[i + 1] = d[i + 2] = v;
    }
    ctx.putImageData(page, 0, 0);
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
            clean: true,
            refused: !!this.params.refused_to_sign,
            reason: this.params.refusal_reason || "",
        });
        this.cameraInput = useRef("camera");
        this.fileInput = useRef("file");
        this.editorHost = useRef("editor");
        this.editor = null;
        this.source = null;
        onWillUnmount(() => this.editor?.destroy());
    }

    get canUpload() {
        return !this.state.busy && !this.state.editing && (this.state.pages.length || this.state.pdf);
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
            const canvas = downscale(await loadImage(file), MAX_INPUT);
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
            const flat = await scanic.extractDocument(this.source, this.editor.getCorners(), { output: "canvas" });
            const page = downscale(flat.output, MAX_OUTPUT);
            if (this.state.clean) {
                cleanPage(page);
            }
            this.state.pages.push(page.toDataURL("image/jpeg", 0.85));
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
