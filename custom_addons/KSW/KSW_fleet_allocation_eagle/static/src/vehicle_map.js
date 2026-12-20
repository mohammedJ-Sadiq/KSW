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
    SAUDI_BOUNDS,
    STATUS,
    createSaudiMap,
    escapeHtml,
    inSaudi,
    loadLeaflet,
    markerStyle,
} from "@KSW_eagle_iot/map_utils";

const PANEL_FIELDS = [
    "name", "x_eagle_status", "x_eagle_latitude", "x_eagle_longitude", "x_eagle_location",
    "x_eagle_last_contact", "x_eagle_speed", "x_eagle_driver", "x_eagle_asset_id",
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
    static props = {
        domain: Array,
        context: { type: Object, optional: true },
        hoveredId: { type: [Number, Boolean], optional: true },
        onOpen: Function,
        onHover: Function,
        onRefreshed: Function,
    };

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.mapRef = useRef("map");
        this.STATUS = STATUS;
        this.state = useState({ vehicles: [], loading: true, refreshing: false, untracked: 0, outside: 0 });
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
            marker.on("click", () => this.props.onOpen(v.id));
            marker.on("mouseover", () => this.props.onHover(v.id));
            marker.on("mouseout", () => this.props.onHover(false));
            marker.addTo(this.layer);
            this.markers.set(v.id, { marker, vehicle: v });
            shown.push([v.x_eagle_latitude, v.x_eagle_longitude]);
        }
        this.state.outside = outside;
        this.map.fitBounds(shown.length ? shown : SAUDI_BOUNDS, { padding: [30, 30], maxZoom: 12 });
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
        this.mapState = useState({ hoveredId: false, show: true });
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
// Map on the vehicle form
// ---------------------------------------------------------------------------
export class VehicleTrackingMap extends Component {
    static template = "KSW_fleet_allocation_eagle.VehicleTrackingMap";
    static props = { ...standardWidgetProps };

    setup() {
        this.mapRef = useRef("map");
        onWillStart(async () => {
            this.L = await loadLeaflet();
        });
        onMounted(() => {
            this.map = createSaudiMap(this.L, this.mapRef.el, { layersControl: true });
            this.render_marker(this.props.record.data);
        });
        onWillUpdateProps((next) => this.render_marker(next.record.data));
        onWillUnmount(() => this.map?.remove());
    }

    render_marker(data) {
        if (!this.map) {
            return;
        }
        this.marker?.remove();
        this.marker = null;
        const lat = data.x_eagle_latitude;
        const lng = data.x_eagle_longitude;
        if (!lat && !lng) {
            this.map.fitBounds(SAUDI_BOUNDS);
            return;
        }
        this.marker = this.L.circleMarker([lat, lng], markerStyle(data.x_eagle_status, true)).addTo(this.map);
        this.marker.bindTooltip(
            tooltipHtml({ ...data, name: data.name, x_eagle_last_contact: data.x_eagle_last_contact && data.x_eagle_last_contact.toUTC().toSQL({ includeOffset: false }) }),
            { direction: "top", offset: [0, -8], permanent: true }
        );
        if (inSaudi(lat, lng)) {
            this.map.setView([lat, lng], 14);
        }
    }

    get outside() {
        const d = this.props.record.data;
        return (d.x_eagle_latitude || d.x_eagle_longitude) && !inSaudi(d.x_eagle_latitude, d.x_eagle_longitude);
    }
}

registry.category("view_widgets").add("ksw_vehicle_tracking_map", {
    component: VehicleTrackingMap,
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
