/** @odoo-module **/
/*
 * Shared Leaflet helpers for every Eagle map (Eagle Live, the vehicle form
 * and the Vehicles list panel in KSW_fleet_allocation_eagle).
 *
 * Speed: the map is locked to Saudi Arabia (no world tiles to fetch when
 * panning or zooming out) and draws on one canvas (preferCanvas) instead of
 * one SVG element per marker / geofence, which is what made it lag.
 */
import { loadCSS, loadJS } from "@web/core/assets";
import { _t } from "@web/core/l10n/translation";

const LEAFLET = "/KSW_eagle_iot/static/lib/leaflet/";

// Saudi Arabia, with a small margin for the borders and the Gulf coast.
export const SAUDI_BOUNDS = [[15.6, 33.8], [32.6, 56.0]];
export const SAUDI_CENTER = [24.0, 45.0];

export const STATUS = {
    moving: { label: _t("Moving"), color: "#16a34a" },
    idle: { label: _t("Idle"), color: "#f59e0b" },
    stopped: { label: _t("Stopped"), color: "#dc2626" },
    offline: { label: _t("Offline"), color: "#64748b" },
    never: { label: _t("No position yet"), color: "#a855f7" },
    unknown: { label: _t("Unknown"), color: "#94a3b8" },
};

export async function loadLeaflet() {
    await loadCSS(LEAFLET + "leaflet.css");
    await loadJS(LEAFLET + "leaflet.js");
    return window.L;
}

export function escapeHtml(text) {
    return String(text ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

export function inSaudi(lat, lng) {
    const [[s, w], [n, e]] = SAUDI_BOUNDS;
    return lat !== null && lat !== undefined && lat >= s && lat <= n && lng >= w && lng <= e;
}

export function createSaudiMap(L, el, { zoomControl = true, layersControl = true } = {}) {
    const tileOptions = { maxZoom: 18, minZoom: 5, bounds: SAUDI_BOUNDS, updateWhenZooming: false, keepBuffer: 2 };
    const streets = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        ...tileOptions,
        attribution: "&copy; OpenStreetMap contributors",
    });
    const satellite = L.tileLayer(
        "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        { ...tileOptions, attribution: "&copy; Esri" }
    );
    const map = L.map(el, {
        preferCanvas: true,
        zoomControl,
        minZoom: 5,
        maxZoom: 18,
        maxBounds: SAUDI_BOUNDS,
        maxBoundsViscosity: 1.0,
        worldCopyJump: false,
        layers: [streets],
    });
    map.fitBounds(SAUDI_BOUNDS);
    if (layersControl) {
        L.control.layers({ [_t("Streets")]: streets, [_t("Satellite")]: satellite }, {}, { position: "topright" }).addTo(map);
    }
    L.control.scale({ imperial: false }).addTo(map);
    return map;
}

export function statusMarker(L, latlng, status, { highlighted = false } = {}) {
    return L.circleMarker(latlng, markerStyle(status, highlighted));
}

export function markerStyle(status, highlighted = false) {
    return {
        radius: highlighted ? 12 : status === "moving" ? 8 : 7,
        color: highlighted ? "#111827" : "#ffffff",
        weight: highlighted ? 3 : 2,
        fillColor: (STATUS[status] || STATUS.unknown).color,
        fillOpacity: 0.95,
    };
}
