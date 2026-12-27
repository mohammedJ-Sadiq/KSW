/** @odoo-module **/
/*
 * Eagle Live: the module's client action (menu Eagle IoT > Live).
 *
 * Tabs: Live Map, Trip History, Fuel, Reports, API Capabilities. Every
 * figure comes from model methods on ksw.eagle.api (models/eagle_live.py),
 * which call Eagle server-side, so the browser never holds the Eagle token.
 * Leaflet is vendored in static/lib and loaded lazily, only for this action.
 */
import { Component, onMounted, onWillStart, onWillUnmount, useRef, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

import { ROUTE, STATUS, SAUDI_BOUNDS, createSaudiMap, escapeHtml, inSaudi, loadLeaflet } from "@KSW_eagle_iot/map_utils";

export { STATUS };
const REFRESH_MS = 30000;
const STATUS_ORDER = ["moving", "idle", "stopped", "offline", "never", "unknown"];

function createMap(L, el) {
    return createSaudiMap(L, el);
}

export function fmtDateTime(value) {
    if (!value) {
        return "";
    }
    const dt = typeof value === "number" ? luxon.DateTime.fromMillis(value) : luxon.DateTime.fromISO(String(value).replace(" ", "T"), { zone: "utc" }).toLocal();
    return dt.isValid ? dt.toFormat("dd LLL yyyy HH:mm") : "";
}

export function fmtAgo(ms) {
    if (!ms) {
        return _t("never");
    }
    return luxon.DateTime.fromMillis(ms).toRelative() || "";
}

export function fmtDuration(seconds) {
    const s = Math.max(0, Math.round(seconds || 0));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    if (h >= 24) {
        return `${Math.floor(h / 24)}d ${h % 24}h`;
    }
    return h ? `${h}h ${m}m` : `${m}m`;
}

function num(value, digits = 0) {
    const n = Number(value || 0);
    return n.toLocaleString(undefined, { maximumFractionDigits: digits, minimumFractionDigits: digits });
}

function toLocalInput(dt) {
    return dt.toFormat("yyyy-LL-dd'T'HH:mm");
}

function geofenceLayer(L, geofences) {
    const group = L.layerGroup();
    for (const g of geofences || []) {
        const s = g.shape;
        if (!s) {
            continue;
        }
        const style = { color: g.color || "#3b82f6", weight: 2, fillOpacity: 0.12 };
        let layer = null;
        if (s.type === "circle") {
            layer = L.circle(s.center, { ...style, radius: s.radius });
        } else if (s.type === "rectangle") {
            layer = L.rectangle(s.bounds, style);
        } else if (s.type === "polygon" && s.points.length > 2) {
            layer = L.polygon(s.points, style);
        } else if (s.type === "polyline" && s.points.length > 1) {
            layer = L.polyline(s.points, { ...style, weight: 4, opacity: 0.6 });
        }
        if (layer) {
            const limit = g.speed_limit ? ` · ${g.speed_limit} km/h` : "";
            layer.bindTooltip(escapeHtml(g.name) + limit, { sticky: true });
            group.addLayer(layer);
        }
    }
    return group;
}

// ---------------------------------------------------------------------------
// Live map
// ---------------------------------------------------------------------------
class EagleLiveMap extends Component {
    static template = "KSW_eagle_iot.LiveMap";
    static props = { meta: Object, focusId: { type: [Number, Boolean], optional: true }, openHistory: Function, openRecord: Function };

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.mapRef = useRef("map");
        this.STATUS = STATUS;
        this.STATUS_ORDER = STATUS_ORDER;
        this.fmtAgo = fmtAgo;
        this.fmtDateTime = fmtDateTime;
        this.num = num;
        this.state = useState({
            data: null,
            loading: true,
            error: null,
            search: "",
            filter: new Set(),
            selectedId: this.props.focusId || false,
            detail: null,
            detailLoading: false,
            autoRefresh: true,
            geofences: false,
        });
        this.markers = new Map();
        onWillStart(async () => {
            this.L = await loadLeaflet();
        });
        onMounted(() => {
            this.map = createMap(this.L, this.mapRef.el);
            this.markerLayer = this.L.layerGroup().addTo(this.map);
            this.geofenceLayer = geofenceLayer(this.L, this.props.meta.geofences);
            this.load(true);
            this.timer = setInterval(() => this.state.autoRefresh && this.load(false), REFRESH_MS);
        });
        onWillUnmount(() => {
            clearInterval(this.timer);
            this.map?.remove();
        });
    }

    async load(first) {
        this.state.loading = true;
        try {
            this.state.data = await this.orm.call("ksw.eagle.api", "get_live_fleet", []);
            this.state.error = null;
            this.drawMarkers(first);
            if (this.state.selectedId && first) {
                this.select(this.state.selectedId, true);
            }
        } catch (e) {
            this.state.error = e.data?.message || e.message || String(e);
        } finally {
            this.state.loading = false;
        }
    }

    drawMarkers(fit) {
        const L = this.L;
        const seen = new Set();
        for (const a of this.state.data.fleet) {
            if (a.lat === null || a.lng === null) {
                continue;
            }
            seen.add(a.id);
            const style = {
                radius: a.status === "moving" ? 9 : 7,
                color: "#ffffff",
                weight: 2,
                fillColor: STATUS[a.status]?.color || STATUS.unknown.color,
                fillOpacity: 0.95,
            };
            let m = this.markers.get(a.id);
            if (m) {
                m.setLatLng([a.lat, a.lng]).setStyle(style);
            } else {
                m = L.circleMarker([a.lat, a.lng], style).addTo(this.markerLayer);
                m.on("click", () => this.select(a.id));
                this.markers.set(a.id, m);
            }
            m.bindTooltip(`<b>${escapeHtml(a.name)}</b><br/>${escapeHtml(STATUS[a.status]?.label)} · ${escapeHtml(fmtAgo(a.last_comm))}`);
        }
        for (const [id, m] of this.markers) {
            if (!seen.has(id)) {
                this.markerLayer.removeLayer(m);
                this.markers.delete(id);
            }
        }
        this.applyFilterToMarkers();
        if (fit && !this.state.selectedId) {
            // Frame the assets reporting now; stale trackers include bogus
            // fixes (0,0 or another continent) that would zoom out to the world.
            const located = this.state.data.fleet.filter((a) => a.lat !== null && (a.lat || a.lng));
            const fresh = located.filter((a) => ["moving", "idle", "stopped"].includes(a.status));
            const pts = (fresh.length ? fresh : located).filter((a) => inSaudi(a.lat, a.lng)).map((a) => [a.lat, a.lng]);
            this.map.fitBounds(pts.length ? pts : SAUDI_BOUNDS, { padding: [30, 30], maxZoom: 12 });
        }
    }

    applyFilterToMarkers() {
        const visible = new Set(this.filtered.map((a) => a.id));
        for (const [id, m] of this.markers) {
            const on = visible.has(id);
            if (on && !this.markerLayer.hasLayer(m)) {
                this.markerLayer.addLayer(m);
            } else if (!on && this.markerLayer.hasLayer(m)) {
                this.markerLayer.removeLayer(m);
            }
        }
    }

    get filtered() {
        const fleet = this.state.data?.fleet || [];
        const q = this.state.search.trim().toLowerCase();
        return fleet
            .filter((a) => !this.state.filter.size || this.state.filter.has(a.status))
            .filter((a) => !q || [a.name, a.driver, a.site, a.category, a.imei, a.address].join(" ").toLowerCase().includes(q))
            .sort((a, b) => STATUS_ORDER.indexOf(a.status) - STATUS_ORDER.indexOf(b.status) || a.name.localeCompare(b.name));
    }

    get selected() {
        return (this.state.data?.fleet || []).find((a) => a.id === this.state.selectedId);
    }

    get motionSeries() {
        const motion = this.state.data?.motion || {};
        return ["moving", "idle", "stopped"].map((key) => ({
            key,
            color: STATUS[key].color,
            label: STATUS[key].label,
            data: motion[key]?.graph?.data || [],
        }));
    }

    sparkPath(data) {
        if (!data.length) {
            return "";
        }
        const max = Math.max(1, ...this.motionSeries.flatMap((s) => s.data));
        const w = 160;
        const h = 32;
        return data.map((v, i) => `${i ? "L" : "M"}${((i / Math.max(1, data.length - 1)) * w).toFixed(1)},${(h - (v / max) * h).toFixed(1)}`).join(" ");
    }

    toggleFilter(status) {
        const f = new Set(this.state.filter);
        f.has(status) ? f.delete(status) : f.add(status);
        this.state.filter = f;
        this.applyFilterToMarkers();
    }

    onSearch(ev) {
        this.state.search = ev.target.value;
        this.applyFilterToMarkers();
    }

    toggleGeofences() {
        this.state.geofences = !this.state.geofences;
        if (this.state.geofences) {
            this.geofenceLayer.addTo(this.map);
        } else {
            this.map.removeLayer(this.geofenceLayer);
        }
    }

    async select(id, keepZoom = false) {
        this.state.selectedId = id;
        const a = this.selected;
        if (a && a.lat !== null) {
            this.map.setView([a.lat, a.lng], keepZoom ? Math.max(this.map.getZoom(), 14) : Math.max(this.map.getZoom(), 13));
            this.markers.get(id)?.bringToFront();
        }
        this.state.detail = null;
        this.state.detailLoading = true;
        try {
            this.state.detail = await this.orm.call("ksw.eagle.api", "get_asset_detail", [id]);
        } catch (e) {
            this.notification.add(e.data?.message || String(e), { type: "danger" });
        } finally {
            this.state.detailLoading = false;
        }
    }

    closeDetail() {
        this.state.selectedId = false;
        this.state.detail = null;
    }
}

// ---------------------------------------------------------------------------
// Trip history
// ---------------------------------------------------------------------------
const PRESETS = [
    ["today", _t("Today")],
    ["yesterday", _t("Yesterday")],
    ["24h", _t("Last 24 h")],
    ["7d", _t("Last 7 days")],
];

function presetRange(key) {
    const now = luxon.DateTime.local();
    switch (key) {
        case "yesterday":
            return [now.minus({ days: 1 }).startOf("day"), now.minus({ days: 1 }).endOf("day")];
        case "24h":
            return [now.minus({ hours: 24 }), now];
        case "7d":
            // 6 days back from midnight: stays inside the API key's 7-day limit.
            return [now.minus({ days: 6 }).startOf("day"), now];
        default:
            return [now.startOf("day"), now];
    }
}

class EagleTripHistory extends Component {
    static template = "KSW_eagle_iot.TripHistory";
    static props = { meta: Object, assetId: { type: [Number, Boolean], optional: true } };

    setup() {
        this.orm = useService("orm");
        this.mapRef = useRef("map");
        this.PRESETS = PRESETS;
        this.fmtDateTime = fmtDateTime;
        this.fmtDuration = fmtDuration;
        this.num = num;
        const [from, to] = presetRange("today");
        this.state = useState({
            assetId: this.props.assetId || this.props.meta.assets[0]?.eagle_id || false,
            preset: "today",
            start: toLocalInput(from),
            end: toLocalInput(to),
            data: null,
            loading: false,
            error: null,
            index: 0,
            playing: false,
            tripIndex: null,
            showPoints: false,
        });
        onWillStart(async () => {
            this.L = await loadLeaflet();
        });
        onMounted(() => {
            this.map = createMap(this.L, this.mapRef.el);
            this.layer = this.L.layerGroup().addTo(this.map);
            if (this.state.assetId) {
                this.load();
            }
        });
        onWillUnmount(() => {
            this.stop();
            this.map?.remove();
        });
    }

    setPreset(key) {
        const [from, to] = presetRange(key);
        this.state.preset = key;
        this.state.start = toLocalInput(from);
        this.state.end = toLocalInput(to);
        this.load();
    }

    onAsset(ev) {
        this.state.assetId = parseInt(ev.target.value) || false;
        this.load();
    }

    onDate(field, ev) {
        this.state[field] = ev.target.value;
        this.state.preset = false;
    }

    async load() {
        if (!this.state.assetId) {
            return;
        }
        this.stop();
        this.state.loading = true;
        this.state.error = null;
        this.state.tripIndex = null;
        try {
            const start = luxon.DateTime.fromISO(this.state.start).toUTC().toISO();
            const end = luxon.DateTime.fromISO(this.state.end).toUTC().toISO();
            this.state.data = await this.orm.call("ksw.eagle.api", "get_trip_history", [this.state.assetId, start, end]);
            this.state.index = 0;
            this.draw();
        } catch (e) {
            this.state.data = null;
            this.state.error = e.data?.message || e.message || String(e);
            this.layer.clearLayers();
        } finally {
            this.state.loading = false;
        }
    }

    draw() {
        const L = this.L;
        const { points, trips, stops } = this.state.data;
        this.layer.clearLayers();
        if (!points.length) {
            return;
        }
        const latlngs = points.map((p) => [p.lat, p.lng]);
        L.polyline(latlngs, { color: ROUTE.other, weight: 3, opacity: 0.7 }).addTo(this.layer);
        for (const t of trips) {
            L.polyline(latlngs.slice(t.start_index, t.end_index + 1), { color: ROUTE.trip, weight: 4 }).addTo(this.layer);
        }
        for (const s of stops) {
            L.circleMarker([s.lat, s.lng], { radius: 6, color: "#fff", weight: 2, fillColor: "#f59e0b", fillOpacity: 1 })
                .bindTooltip(`${escapeHtml(_t("Stop"))} ${fmtDuration(s.duration_s)}<br/>${escapeHtml(s.addr)}`)
                .addTo(this.layer);
        }
        const mk = (p, color, label) =>
            L.circleMarker([p.lat, p.lng], { radius: 8, color: "#fff", weight: 2, fillColor: color, fillOpacity: 1 })
                .bindTooltip(`<b>${escapeHtml(label)}</b> ${escapeHtml(fmtDateTime(p.t))}<br/>${escapeHtml(p.addr)}`)
                .addTo(this.layer);
        mk(points[0], ROUTE.start, _t("Start"));
        mk(points[points.length - 1], ROUTE.end, _t("End"));
        this.cursor = L.circleMarker(latlngs[0], { radius: 9, color: "#111827", weight: 3, fillColor: "#fde047", fillOpacity: 1 }).addTo(this.layer);
        this.highlight = null;
        this.map.fitBounds(latlngs, { padding: [30, 30], maxZoom: 15 });
    }

    get current() {
        return this.state.data?.points[this.state.index];
    }

    seek(index) {
        const points = this.state.data?.points || [];
        if (!points.length) {
            return;
        }
        this.state.index = Math.max(0, Math.min(points.length - 1, index));
        const p = points[this.state.index];
        this.cursor?.setLatLng([p.lat, p.lng]);
    }

    onSlider(ev) {
        this.seek(parseInt(ev.target.value));
    }

    togglePlay() {
        if (this.state.playing) {
            this.stop();
            return;
        }
        const points = this.state.data?.points || [];
        if (points.length < 2) {
            return;
        }
        if (this.state.index >= points.length - 1) {
            this.seek(0);
        }
        this.state.playing = true;
        const step = Math.max(1, Math.round(points.length / 400));
        this.playTimer = setInterval(() => {
            if (this.state.index >= points.length - 1) {
                this.stop();
                return;
            }
            this.seek(this.state.index + step);
        }, 50);
    }

    stop() {
        clearInterval(this.playTimer);
        this.state.playing = false;
    }

    focusTrip(i) {
        const t = this.state.data.trips[i];
        this.state.tripIndex = i;
        const latlngs = this.state.data.points.slice(t.start_index, t.end_index + 1).map((p) => [p.lat, p.lng]);
        if (this.highlight) {
            this.layer.removeLayer(this.highlight);
        }
        this.highlight = this.L.polyline(latlngs, { color: "#e11d48", weight: 6 }).addTo(this.layer);
        this.map.fitBounds(latlngs, { padding: [40, 40], maxZoom: 16 });
        this.seek(t.start_index);
    }

    downloadCsv() {
        const { points, asset } = this.state.data;
        const head = ["time_utc", "latitude", "longitude", "speed_kmh", "direction", "ignition", "event", "km_from_previous", "driver", "battery_v", "geofences", "address"];
        const q = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
        const rows = points.map((p) => [p.t, p.lat, p.lng, p.spd, p.dir, p.ign ? "on" : "off", p.info, p.km, p.drv, p.bat, p.geo, p.addr].map(q).join(","));
        const blob = new Blob(["﻿" + [head.join(","), ...rows].join("\n")], { type: "text/csv;charset=utf-8" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = `trip-history-${(asset.name || asset.id).toString().replace(/[^\w-]+/g, "_")}-${this.state.start.slice(0, 10)}.csv`;
        a.click();
        URL.revokeObjectURL(a.href);
    }
}

// ---------------------------------------------------------------------------
// Fuel, reports, capabilities
// ---------------------------------------------------------------------------
class EagleFuel extends Component {
    static template = "KSW_eagle_iot.Fuel";
    static props = {};

    setup() {
        this.orm = useService("orm");
        this.num = num;
        const now = luxon.DateTime.local();
        this.state = useState({ start: now.startOf("month").toFormat("yyyy-LL-dd"), end: now.toFormat("yyyy-LL-dd"), data: null, loading: false, error: null });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.loading = true;
        this.state.error = null;
        try {
            const start = luxon.DateTime.fromISO(this.state.start).startOf("day").toUTC().toISO();
            const end = luxon.DateTime.fromISO(this.state.end).endOf("day").toUTC().toISO();
            this.state.data = await this.orm.call("ksw.eagle.api", "get_fuel_overview", [start, end]);
        } catch (e) {
            this.state.error = e.data?.message || String(e);
        } finally {
            this.state.loading = false;
        }
    }

    get kpis() {
        const o = this.state.data?.overview || {};
        return [
            { label: _t("Fuel consumed"), value: num(o.fuel_consumed_ltr, 1), unit: "L" },
            { label: _t("Fuel cost"), value: num(o.fuel_cost, 2), unit: "SAR" },
            { label: _t("Average"), value: num(o.fuel_average, 2), unit: "km/L" },
            { label: _t("Cost per km"), value: num(o.fuel_cost_km, 2), unit: "SAR" },
            { label: _t("CO₂ emitted"), value: num(o.carbon_emission, 0), unit: "kg" },
            { label: _t("Invoiced cost"), value: num(o.total_invoiced_cost, 2), unit: "SAR" },
        ];
    }
}

class EagleReports extends Component {
    static template = "KSW_eagle_iot.Reports";
    static props = {};

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.fmtDateTime = fmtDateTime;
        this.state = useState({ data: null });
        onWillStart(async () => {
            this.state.data = await this.orm.call("ksw.eagle.api", "get_reports_overview", []);
        });
    }

    get maxCount() {
        return Math.max(1, ...(this.state.data?.by_type || []).map((r) => r[2]));
    }

    openAll(type, label) {
        if (!type) {
            this.action.doAction("KSW_eagle_iot.ksw_eagle_report_action");
            return;
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            name: label,
            res_model: "ksw.eagle.report",
            views: [[false, "list"], [false, "form"]],
            domain: [["report_type", "=", type]],
        });
    }

    openSchedules() {
        this.action.doAction("KSW_eagle_iot.ksw_eagle_report_schedule_action");
    }
}

class EagleCapabilities extends Component {
    static template = "KSW_eagle_iot.Capabilities";
    static props = {};

    setup() {
        this.orm = useService("orm");
        this.state = useState({ data: null, checks: {} });
        onWillStart(async () => {
            this.state.data = await this.orm.call("ksw.eagle.api", "get_capabilities", []);
        });
    }

    async check(key) {
        this.state.checks[key] = { loading: true };
        try {
            this.state.checks[key] = await this.orm.call("ksw.eagle.api", "check_capability", [key]);
        } catch (e) {
            this.state.checks[key] = { ok: false, message: e.data?.message || String(e) };
        }
    }

    async checkAll() {
        await Promise.all(this.state.data.items.filter((c) => c.checkable).map((c) => this.check(c.key)));
    }
}

// ---------------------------------------------------------------------------
// Shell
// ---------------------------------------------------------------------------
export class EagleLive extends Component {
    static template = "KSW_eagle_iot.Live";
    static components = { EagleLiveMap, EagleTripHistory, EagleFuel, EagleReports, EagleCapabilities };
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        const params = this.props.action?.params || {};
        this.tabs = [
            ["map", _t("Live Map"), "fa-map-marker"],
            ["history", _t("Route History"), "fa-road"],
            ["fuel", _t("Fuel"), "fa-tint"],
            ["reports", _t("Reports"), "fa-file-text-o"],
            ["caps", _t("API Capabilities"), "fa-plug"],
        ];
        this.fmtDateTime = fmtDateTime;
        this.state = useState({ tab: params.tab || "map", assetId: params.asset_eagle_id || false, meta: null, syncing: false });
        onWillStart(async () => {
            this.state.meta = await this.orm.call("ksw.eagle.api", "get_dashboard_meta", []);
        });
    }

    get visibleTabs() {
        // Fuel analytics exists only on the user-login API; the API check is
        // integration tooling, for the people who own the connection.
        return this.tabs.filter((t) =>
            (t[0] !== "fuel" || !this.state.meta?.key_mode) && (t[0] !== "caps" || this.state.meta?.is_manager)
        );
    }

    setTab(tab) {
        this.state.tab = tab;
    }

    openHistory(eagleId) {
        this.state.assetId = eagleId;
        this.state.tab = "history";
    }

    openRecord(odooId) {
        if (odooId) {
            this.action.doAction({ type: "ir.actions.act_window", res_model: "ksw.eagle.asset", res_id: odooId, views: [[false, "form"]] });
        }
    }

    async sync() {
        this.state.syncing = true;
        try {
            const result = await this.orm.call("ksw.eagle.api", "action_sync_all", []);
            this.state.meta = await this.orm.call("ksw.eagle.api", "get_dashboard_meta", []);
            this.action.doAction({ ...result, params: { ...result.params, next: undefined } });
        } finally {
            this.state.syncing = false;
        }
    }

    openSettings() {
        this.action.doAction("KSW_eagle_iot.ksw_eagle_config_settings_action");
    }
}

registry.category("actions").add("ksw_eagle_iot.live", EagleLive);
