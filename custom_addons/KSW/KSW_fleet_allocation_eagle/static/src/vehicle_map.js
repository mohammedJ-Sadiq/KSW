/** @odoo-module **/
/*
 * Vehicle Allocation > Vehicles: the list with a map panel (js_class
 * "ksw_vehicle_map_list"), and the map on the vehicle form (view widget
 * "ksw_vehicle_tracking_map").
 *
 * The panel reads the same domain as the list (so it follows the search
 * and the department scope) but every matching vehicle, not just the rows of
 * the groups that happen to be open. Hovering a row highlights its marker;
 * hovering a marker highlights its row; clicking a marker opens the vehicle.
 */
import { Component, onMounted, onWillStart, onWillUnmount, onWillUpdateProps, useRef, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { ListController } from "@web/views/list/list_controller";
import { listView } from "@web/views/list/list_view";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";
import {
    ROUTE,
    SAUDI_BOUNDS,
    SEGMENT,
    STATUS,
    createSaudiMap,
    escapeHtml,
    inSaudi,
    loadLeaflet,
    markerStyle,
} from "@KSW_eagle_iot/map_utils";
import { ActivityTimeline, fmtClock, fmtSpan, shortPlace } from "@KSW_eagle_iot/timeline/activity_timeline";

const PANEL_FIELDS = [
    "name", "x_eagle_status", "x_eagle_latitude", "x_eagle_longitude", "x_eagle_location",
    "x_eagle_last_contact", "x_eagle_speed", "x_eagle_driver", "x_eagle_asset_id", "x_department_id",
    "x_eagle_status_for",
];

function fmtWhen(value) {
    if (!value) {
        return "";
    }
    const dt = luxon.DateTime.fromSQL(value, { zone: "utc" });
    return dt.isValid ? dt.toLocal().toRelative() : "";
}

function tooltipHtml(v) {
    const status = STATUS[v.x_eagle_status] || STATUS.unknown;
    const parts = [`<b>${escapeHtml(v.name)}</b>`, `${escapeHtml(status.label)} · ${escapeHtml(fmtWhen(v.x_eagle_last_contact))}`];
    if (v.x_eagle_status === "moving") {
        parts.push(`${Math.round(v.x_eagle_speed || 0)} km/h`);
    }
    if (v.x_eagle_driver) {
        parts.push(escapeHtml(v.x_eagle_driver));
    }
    if (v.x_eagle_location) {
        parts.push(`<span class="text-muted">${escapeHtml(v.x_eagle_location)}</span>`);
    }
    return parts.join("<br/>");
}

// ---------------------------------------------------------------------------
// Map panel next to the Vehicles list
// ---------------------------------------------------------------------------
export class VehicleMapPanel extends Component {
    static template = "KSW_fleet_allocation_eagle.VehicleMapPanel";
    static components = { ActivityTimeline };
    static props = {
        domain: Array,
        context: { type: Object, optional: true },
        hoveredId: { type: [Number, Boolean], optional: true },
        onOpen: Function,
        onHover: Function,
        onRefreshed: Function,
        onStatusFilter: Function,
        onToggleWide: Function,
        wide: { type: Boolean, optional: true },
    };

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.mapRef = useRef("map");
        this.STATUS = STATUS;
        this.state = useState({ vehicles: [], loading: true, refreshing: false, untracked: 0, outside: 0, selectedId: false, cardDay: null });
        this.markers = new Map();
        this.highlighted = false;
        onWillStart(async () => {
            this.L = await loadLeaflet();
        });
        onMounted(async () => {
            this.map = createSaudiMap(this.L, this.mapRef.el, { layersControl: true });
            this.layer = this.L.layerGroup().addTo(this.map);
            await this.load(this.props.domain);
        });
        onWillUpdateProps(async (next) => {
            if (JSON.stringify(next.domain) !== JSON.stringify(this.props.domain)) {
                await this.load(next.domain);
            }
            if (next.hoveredId !== this.props.hoveredId) {
                this.highlight(next.hoveredId, false);
            }
        });
        onWillUnmount(() => this.map?.remove());
    }

    async load(domain) {
        this.state.loading = true;
        const vehicles = await this.orm.searchRead("ksw.fleet.vehicle", domain, PANEL_FIELDS, {
            context: this.props.context,
        });
        this.state.vehicles = vehicles;
        this.state.untracked = vehicles.filter((v) => !v.x_eagle_asset_id).length;
        if (this.state.selectedId && !vehicles.some((v) => v.id === this.state.selectedId)) {
            this.state.selectedId = false;
        }
        this.draw();
        this.state.loading = false;
    }

    draw() {
        const L = this.L;
        this.layer.clearLayers();
        this.markers.clear();
        const shown = [];
        let outside = 0;
        for (const v of this.state.vehicles) {
            if (!v.x_eagle_asset_id || (!v.x_eagle_latitude && !v.x_eagle_longitude)) {
                continue;
            }
            if (!inSaudi(v.x_eagle_latitude, v.x_eagle_longitude)) {
                outside++;
                continue;
            }
            const marker = L.circleMarker([v.x_eagle_latitude, v.x_eagle_longitude], markerStyle(v.x_eagle_status));
            marker.bindTooltip(tooltipHtml(v), { direction: "top", offset: [0, -6] });
            marker.on("click", () => this.select(v.id));
            marker.on("mouseover", () => this.props.onHover(v.id));
            marker.on("mouseout", () => this.props.onHover(false));
            marker.addTo(this.layer);
            this.markers.set(v.id, { marker, vehicle: v });
            shown.push([v.x_eagle_latitude, v.x_eagle_longitude]);
        }
        this.state.outside = outside;
        this.map.fitBounds(shown.length ? shown : SAUDI_BOUNDS, { padding: [30, 30], maxZoom: 12 });
    }

    // A marker click shows the vehicle's card; the card opens the vehicle.
    select(id) {
        this.state.selectedId = id;
        this.state.cardDay = null;
        this.highlight(id, true);
        if (id) {
            this.loadCardDay(id);
        }
    }

    // The selected vehicle's day so far, for the card: figures and the strip.
    async loadCardDay(id) {
        try {
            const day = await this.orm.call("ksw.fleet.vehicle", "get_tracking_day", [[id], false]);
            if (this.state.selectedId === id) {
                this.state.cardDay = day;
            }
        } catch {
            // the card still shows the live position
        }
    }

    get selected() {
        return this.state.selectedId && this.state.vehicles.find((v) => v.id === this.state.selectedId);
    }

    selectedStatus(v) {
        return STATUS[v.x_eagle_status] || STATUS.unknown;
    }

    selectedWhen(v) {
        return fmtWhen(v.x_eagle_last_contact);
    }

    fmtSpan(seconds) {
        return fmtSpan(seconds);
    }

    shortPlace(addr) {
        return shortPlace(addr, 3);
    }

    highlight(id, pan) {
        if (this.highlighted && this.markers.has(this.highlighted)) {
            const { marker, vehicle } = this.markers.get(this.highlighted);
            marker.setStyle(markerStyle(vehicle.x_eagle_status)).closeTooltip();
        }
        this.highlighted = id;
        if (id && this.markers.has(id)) {
            const { marker, vehicle } = this.markers.get(id);
            marker.setStyle(markerStyle(vehicle.x_eagle_status, true)).bringToFront().openTooltip();
            if (pan && !this.map.getBounds().contains(marker.getLatLng())) {
                this.map.panTo(marker.getLatLng());
            }
        }
    }

    get counts() {
        const counts = {};
        for (const v of this.state.vehicles) {
            if (v.x_eagle_asset_id) {
                counts[v.x_eagle_status || "unknown"] = (counts[v.x_eagle_status || "unknown"] || 0) + 1;
            }
        }
        return ["moving", "idle", "stopped", "offline", "never", "unknown"]
            .filter((s) => counts[s])
            .map((s) => ({ key: s, label: STATUS[s].label, color: STATUS[s].color, count: counts[s] }));
    }

    async refresh() {
        this.state.refreshing = true;
        try {
            await this.orm.call("ksw.fleet.vehicle", "action_eagle_refresh", [[]]);
            await this.load(this.props.domain);
            await this.props.onRefreshed();
            this.notification.add(_t("Tracking data refreshed from Eagle."), { type: "success" });
        } catch (e) {
            this.notification.add(e.data?.message || String(e), { type: "danger" });
        } finally {
            this.state.refreshing = false;
        }
    }
}

// ---------------------------------------------------------------------------
// List controller with the panel
// ---------------------------------------------------------------------------
export class VehicleMapListController extends ListController {
    static template = "KSW_fleet_allocation_eagle.VehicleMapListView";
    static components = { ...ListController.components, VehicleMapPanel };

    setup() {
        super.setup();
        this.mapState = useState({ hoveredId: false, show: true, wide: false });
        try {
            this.mapState.show = window.localStorage.getItem("ksw_vehicle_map_hidden") !== "1";
        } catch {
            // private mode: keep the default
        }
    }

    _loadedRecords() {
        const out = [];
        const walk = (list) => {
            if (list.groups) {
                for (const group of list.groups) {
                    if (group.list) {
                        walk(group.list);
                    }
                }
            } else {
                out.push(...list.records);
            }
        };
        walk(this.model.root);
        return out;
    }

    onListMouseOver(ev) {
        const row = ev.target.closest("tr.o_data_row");
        const record = row && this._loadedRecords().find((r) => r.id === row.dataset.id);
        const resId = record ? record.resId : false;
        if (resId !== this.mapState.hoveredId) {
            this.mapState.hoveredId = resId;
            this._markRows(resId);
        }
    }

    onListMouseLeave() {
        this.mapState.hoveredId = false;
        this._markRows(false);
    }

    onMarkerHover(resId) {
        this.mapState.hoveredId = resId;
        this._markRows(resId);
    }

    _markRows(resId) {
        const root = this.rootRef?.el;
        if (!root) {
            return;
        }
        root.querySelectorAll("tr.o_ksw_vmap_row_hover").forEach((tr) => tr.classList.remove("o_ksw_vmap_row_hover"));
        if (!resId) {
            return;
        }
        for (const record of this._loadedRecords()) {
            if (record.resId === resId) {
                root.querySelector(`tr.o_data_row[data-id="${record.id}"]`)?.classList.add("o_ksw_vmap_row_hover");
            }
        }
    }

    async onMarkerOpen(resId) {
        const record = this._loadedRecords().find((r) => r.resId === resId);
        if (record) {
            await this.openRecord(record);
        } else {
            await this.actionService.doAction({
                type: "ir.actions.act_window",
                res_model: "ksw.fleet.vehicle",
                res_id: resId,
                views: [[false, "form"]],
            });
        }
    }

    async onMapRefreshed() {
        await this.model.load();
    }

    // A status chip on the map narrows the list (and so the map) to it.
    onStatusFilter(key, label) {
        this.env.searchModel.createNewFilters([{
            description: _t("Tracking: %s", label),
            domain: `[("x_eagle_status", "=", "${key}")]`,
        }]);
    }

    toggleWide() {
        this.mapState.wide = !this.mapState.wide;
    }

    toggleMap() {
        this.mapState.show = !this.mapState.show;
        try {
            window.localStorage.setItem("ksw_vehicle_map_hidden", this.mapState.show ? "0" : "1");
        } catch {
            // ignore
        }
    }
}

registry.category("views").add("ksw_vehicle_map_list", {
    ...listView,
    Controller: VehicleMapListController,
});

// ---------------------------------------------------------------------------
// One line at the top of the vehicle record: where it is and what it does now
// ---------------------------------------------------------------------------
export class VehicleLiveLine extends Component {
    static template = "KSW_fleet_allocation_eagle.VehicleLiveLine";
    static props = { ...standardWidgetProps };

    get d() {
        return this.props.record.data;
    }

    get status() {
        return STATUS[this.d.x_eagle_status] || STATUS.unknown;
    }

    get place() {
        return shortPlace(this.d.x_eagle_location, 4);
    }

    get driver() {
        const name = (this.d.x_eagle_driver || "").trim();
        return name.toUpperCase() === "NO DRIVER" ? "" : name;
    }

    get seen() {
        return this.d.x_eagle_last_contact ? this.d.x_eagle_last_contact.toRelative() : "";
    }

    showDay() {
        document.querySelector(".o_ksw_vday")?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
}

registry.category("view_widgets").add("ksw_vehicle_live_line", {
    component: VehicleLiveLine,
    fieldDependencies: [
        { name: "x_eagle_status", type: "selection" },
        { name: "x_eagle_status_for", type: "char" },
        { name: "x_eagle_speed", type: "float" },
        { name: "x_eagle_location", type: "char" },
        { name: "x_eagle_driver", type: "char" },
        { name: "x_eagle_geofence", type: "char" },
        { name: "x_eagle_last_contact", type: "datetime" },
    ],
});

// ---------------------------------------------------------------------------
// The vehicle's day on its form: figures, activity timeline, route and trips
// ---------------------------------------------------------------------------
const DAY_TZ = "Asia/Riyadh";

function localToday() {
    return luxon.DateTime.now().setZone(DAY_TZ).toISODate();
}

function tripIcon(L, number, selected) {
    return L.divIcon({
        className: "o_ksw_trip_pin" + (selected ? " is_selected" : ""),
        html: `<span>${number}</span>`,
        iconSize: [22, 22],
        iconAnchor: [11, 11],
    });
}

export class VehicleTrackingDay extends Component {
    static template = "KSW_fleet_allocation_eagle.VehicleTrackingDay";
    static components = { ActivityTimeline };
    static props = { ...standardWidgetProps };

    setup() {
        this.orm = useService("orm");
        this.mapRef = useRef("map");
        this.fmtClock = fmtClock;
        this.fmtSpan = fmtSpan;
        this.shortPlace = shortPlace;
        this.state = useState({ date: localToday(), data: null, loading: false, error: "", tripIndex: null, segIndex: null });
        onWillStart(async () => {
            this.L = await loadLeaflet();
        });
        onMounted(async () => {
            this.map = createSaudiMap(this.L, this.mapRef.el, { layersControl: true });
            this.layer = this.L.layerGroup().addTo(this.map);
            this.focusLayer = this.L.layerGroup().addTo(this.map);
            await this.load();
        });
        onWillUnmount(() => this.map?.remove());
    }

    get isToday() {
        return this.state.date >= localToday();
    }

    get stats() {
        return this.state.data?.stats || {};
    }

    get dateLabel() {
        const dt = luxon.DateTime.fromISO(this.state.date);
        return dt.isValid ? dt.toLocaleString({ weekday: "long", day: "numeric", month: "long" }) : "";
    }

    shift(days) {
        const next = luxon.DateTime.fromISO(this.state.date).plus({ days }).toISODate();
        if (next <= localToday()) {
            this.state.date = next;
            this.load();
        }
    }

    onDate(ev) {
        if (ev.target.value && ev.target.value <= localToday()) {
            this.state.date = ev.target.value;
            this.load();
        }
    }

    goToday() {
        this.state.date = localToday();
        this.load();
    }

    async load() {
        const resId = this.props.record.resId;
        if (!resId) {
            return;
        }
        this.state.loading = true;
        this.state.error = "";
        this.state.tripIndex = null;
        this.state.segIndex = null;
        try {
            this.state.data = await this.orm.call("ksw.fleet.vehicle", "get_tracking_day", [[resId], this.state.date]);
            this.draw();
        } catch (e) {
            this.state.data = null;
            this.state.error = e.data?.message || e.message || String(e);
            this.layer.clearLayers();
            this.focusLayer.clearLayers();
        } finally {
            this.state.loading = false;
        }
    }

    draw() {
        const L = this.L;
        const { points, trips, stops } = this.state.data;
        const rec = this.props.record.data;
        this.layer.clearLayers();
        this.focusLayer.clearLayers();
        this.tripLines = [];
        this.tripPins = [];
        const bounds = [];
        if (points.length) {
            const latlngs = points.map((p) => [p.lat, p.lng]);
            L.polyline(latlngs, { color: ROUTE.other, weight: 3, opacity: 0.5, dashArray: "4 6" }).addTo(this.layer);
            trips.forEach((t, i) => {
                const line = L.polyline(latlngs.slice(t.start_index, t.end_index + 1), { color: ROUTE.trip, weight: 4 })
                    .on("click", () => this.focusTrip(i))
                    .addTo(this.layer);
                this.tripLines.push(line);
                this.tripPins.push(
                    L.marker(latlngs[t.start_index], { icon: tripIcon(L, i + 1, false), keyboard: false })
                        .bindTooltip(`${escapeHtml(fmtClock(t.start))} - ${escapeHtml(fmtClock(t.end))} · ${t.distance_km.toFixed(1)} km`)
                        .on("click", () => this.focusTrip(i))
                        .addTo(this.layer)
                );
            });
            for (const st of stops) {
                L.circleMarker([st.lat, st.lng], { radius: 5, color: "#fff", weight: 2, fillColor: STATUS.stopped.color, fillOpacity: 1 })
                    .bindTooltip(`${escapeHtml(SEGMENT.stopped.label)} ${escapeHtml(fmtSpan(st.duration_s))} · ${escapeHtml(fmtClock(st.start))}<br/>${escapeHtml(shortPlace(st.addr))}`)
                    .addTo(this.layer);
            }
            bounds.push(...latlngs);
        }
        // Today: where the vehicle is now, as the Vehicles map shows it.
        if (this.state.data.today && (rec.x_eagle_latitude || rec.x_eagle_longitude) && inSaudi(rec.x_eagle_latitude, rec.x_eagle_longitude)) {
            L.circleMarker([rec.x_eagle_latitude, rec.x_eagle_longitude], markerStyle(rec.x_eagle_status, true))
                .bindTooltip(tooltipHtml({ ...rec, x_eagle_last_contact: rec.x_eagle_last_contact && rec.x_eagle_last_contact.toUTC().toSQL({ includeOffset: false }) }),
                    { direction: "top", offset: [0, -8] })
                .addTo(this.layer);
            bounds.push([rec.x_eagle_latitude, rec.x_eagle_longitude]);
        }
        this.bounds = bounds;
        this.fitAll();
    }

    fitAll() {
        if (this.bounds?.length) {
            this.map.fitBounds(this.bounds, { padding: [30, 30], maxZoom: 15 });
        } else {
            this.map.fitBounds(SAUDI_BOUNDS);
        }
    }

    showAll() {
        this.state.tripIndex = null;
        this.state.segIndex = null;
        this.focusLayer.clearLayers();
        this.styleTrips(null);
        this.fitAll();
    }

    styleTrips(index) {
        this.tripLines?.forEach((l, i) => l.setStyle({ color: i === index ? ROUTE.selected : ROUTE.trip, weight: i === index ? 6 : 4 }));
        this.tripPins?.forEach((m, i) => m.setIcon(tripIcon(this.L, i + 1, i === index)));
        if (index !== null && this.tripLines?.[index]) {
            this.tripLines[index].bringToFront();
        }
    }

    focusTrip(index) {
        const line = this.tripLines?.[index];
        if (!line) {
            return;
        }
        this.focusLayer.clearLayers();
        this.styleTrips(index);
        this.map.fitBounds(line.getBounds(), { padding: [30, 30], maxZoom: 16 });
        this.state.tripIndex = index;
        this.state.segIndex = null;
    }

    // A timeline segment on the map: the stretch driven, or where it stood.
    focusSegment(index) {
        const seg = this.state.data?.segments[index];
        const points = this.state.data?.points || [];
        if (!seg || seg.i0 === null || seg.i0 === undefined) {
            return;
        }
        this.state.segIndex = index;
        this.state.tripIndex = null;
        this.styleTrips(null);
        this.focusLayer.clearLayers();
        const L = this.L;
        const color = (SEGMENT[seg.state] || SEGMENT.silent).color;
        const label = `${escapeHtml(SEGMENT[seg.state].label)} · ${escapeHtml(fmtClock(seg.start))} - ${escapeHtml(fmtClock(seg.end))} · ${escapeHtml(fmtSpan(seg.duration_s))}`;
        if (seg.state === "moving") {
            const latlngs = points.slice(seg.i0, seg.i1 + 1).map((p) => [p.lat, p.lng]);
            const line = L.polyline(latlngs, { color: ROUTE.selected, weight: 6 }).bindTooltip(label).addTo(this.focusLayer);
            this.map.fitBounds(line.getBounds(), { padding: [30, 30], maxZoom: 16 });
        } else {
            const p = points[seg.i0];
            L.circleMarker([p.lat, p.lng], { radius: 10, color: "#111827", weight: 3, fillColor: color, fillOpacity: 1 })
                .bindTooltip(`${label}<br/>${escapeHtml(shortPlace(p.addr))}`, { permanent: true, direction: "top", offset: [0, -10] })
                .addTo(this.focusLayer);
            this.map.setView([p.lat, p.lng], 15);
        }
    }
}

registry.category("view_widgets").add("ksw_vehicle_tracking_day", {
    component: VehicleTrackingDay,
    fieldDependencies: [
        { name: "name", type: "char" },
        { name: "x_eagle_latitude", type: "float" },
        { name: "x_eagle_longitude", type: "float" },
        { name: "x_eagle_status", type: "selection" },
        { name: "x_eagle_location", type: "char" },
        { name: "x_eagle_last_contact", type: "datetime" },
        { name: "x_eagle_speed", type: "float" },
        { name: "x_eagle_driver", type: "char" },
    ],
});
