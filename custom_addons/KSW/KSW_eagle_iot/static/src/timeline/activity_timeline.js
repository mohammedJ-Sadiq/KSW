/** @odoo-module **/
/*
 * A vehicle's day as one strip: driving / idling / stopped / no data across
 * the 24 hours, the way fleet products lead a vehicle page (Samsara, Fleet
 * Pro activity timeline). Segments come from ksw.eagle.api._day_payload
 * (day_segments). Positions use inline-start, so the strip mirrors in Arabic.
 */
import { Component } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";

import { SEGMENT } from "@KSW_eagle_iot/map_utils";

function ms(iso) {
    return iso ? luxon.DateTime.fromISO(iso, { zone: "utc" }).toMillis() : 0;
}

export function fmtClock(iso) {
    if (!iso) {
        return "";
    }
    const dt = luxon.DateTime.fromISO(iso, { zone: "utc" }).toLocal();
    return dt.isValid ? dt.toFormat("HH:mm") : "";
}

// "522, At Tuhaymiyah, Al Ahsa Governorate, Eastern Province, 36362, Saudi Arabia"
// -> "522, At Tuhaymiyah, Al Ahsa Governorate": the country and postal code say nothing here.
export function shortPlace(addr, parts = 3) {
    const kept = String(addr || "")
        .split(",")
        .map((p) => p.trim())
        .filter((p) => p && !/^\d{5}$/.test(p) && !/^(Saudi Arabia|المملكة العربية السعودية|السعودية)$/i.test(p));
    return kept.slice(0, parts).join(", ");
}

export function fmtSpan(seconds) {
    const s = Math.max(0, Math.round(seconds || 0));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    return h ? _t("%(h)s h %(m)s min", { h, m }) : _t("%(m)s min", { m });
}

export class ActivityTimeline extends Component {
    static template = "KSW_eagle_iot.ActivityTimeline";
    static props = {
        segments: Array,
        dayStart: String,
        dayEnd: String,
        now: { type: String, optional: true },
        selected: { optional: true },
        onSelect: { type: Function, optional: true },
        compact: { type: Boolean, optional: true },
    };

    get span() {
        return Math.max(ms(this.props.dayEnd) - ms(this.props.dayStart), 1);
    }

    pct(iso) {
        return Math.min(100, Math.max(0, ((ms(iso) - ms(this.props.dayStart)) / this.span) * 100));
    }

    get bars() {
        return this.props.segments.map((seg, index) => {
            const start = this.pct(seg.start);
            const width = Math.max(this.pct(seg.end) - start, 0.15);
            const info = SEGMENT[seg.state] || SEGMENT.silent;
            let title = `${info.label} · ${fmtClock(seg.start)} - ${fmtClock(seg.end)} · ${fmtSpan(seg.duration_s)}`;
            if (seg.state === "moving" && seg.km) {
                title += ` · ${seg.km.toFixed(1)} km`;
            }
            return { index, seg, start, width, color: info.color, title, silent: seg.state === "silent" };
        });
    }

    get ticks() {
        // The day is the Riyadh day (ksw.eagle.api day_bounds_utc), whatever the browser's zone.
        const start = luxon.DateTime.fromISO(this.props.dayStart, { zone: "utc" }).setZone("Asia/Riyadh");
        const step = this.props.compact ? 12 : 3;
        const out = [];
        for (let h = 0; h <= 24; h += step) {
            out.push({ label: start.plus({ hours: h }).toFormat("HH"), pos: (h / 24) * 100 });
        }
        return out;
    }

    get nowPos() {
        const now = this.props.now;
        return now && ms(now) < ms(this.props.dayEnd) ? this.pct(now) : null;
    }

    get legend() {
        return Object.entries(SEGMENT).map(([key, info]) => ({ key, ...info }));
    }

    onClick(bar) {
        if (this.props.onSelect && !bar.silent) {
            this.props.onSelect(bar.index);
        }
    }
}
