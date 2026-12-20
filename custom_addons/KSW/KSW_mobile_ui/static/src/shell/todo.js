import { Component, onMounted, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { localization } from "@web/core/l10n/localization";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const HOME_ACTION = "KSW_backend_theme.action_ksw_home";
const ACTION_WIDTH = 76;
const TINTS = ["#0b7899", "#124081", "#b45309", "#7c3aed", "#15803d", "#be185d", "#0e7490"];

/**
 * A waiting list (Dec 2026, second phone design): the records behind one Home
 * "Waiting for you" row (action param `source`), or every source without it.
 * Rows carry no buttons: tap opens the record; swipe towards the start reveals
 * the actions the model offers (`_ksw_todo_actions`), as in ServiceNow's swipe
 * functions and Apple Mail. A danger action (Refuse) asks first. The server
 * re-checks every action before it runs.
 */
export class KswTodo extends Component {
    static template = "KSW_mobile_ui.Todo";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.source = this.props.action?.params?.source || null;
        this.state = useState({
            groups: null, query: "", late: false, openKey: null, busy: null, confirm: null, toast: null,
        });
        this.drag = null;
        this.suppressClick = false;
        onWillStart(() => this.load());
        onMounted(() => document.body.classList.add("ksw_m_full"));
        onWillUnmount(() => {
            document.body.classList.remove("ksw_m_full");
            clearTimeout(this.toastTimer);
        });
    }

    async load() {
        this.state.groups = await this.orm.call("ksw.home.inbox.source", "ksw_todo_items", [this.source]);
        this.state.openKey = null;
    }

    // ---- what is shown ------------------------------------------------------

    get title() {
        const groups = this.state.groups || [];
        return this.source && groups.length === 1 ? groups[0].name : _t("Waiting for you");
    }

    get items() {
        return (this.state.groups || []).flatMap((g) => g.items.map((item) => ({ ...item, group: g.name })));
    }

    get total() {
        return (this.state.groups || []).reduce((sum, g) => sum + g.count, 0);
    }

    get lateCount() {
        return this.items.filter((i) => i.days >= 3).length;
    }

    get shown() {
        const q = this.state.query.trim().toLowerCase();
        return this.items.filter((item) => {
            if (this.state.late && item.days < 3) {
                return false;
            }
            return !q || [item.title, item.subtitle, item.chip].join(" ").toLowerCase().includes(q);
        });
    }

    get moreCount() {
        return this.total - this.items.length;
    }

    get moreLabel() {
        return _t("Showing %(shown)s of %(total)s. Open the app for the rest.", {
            shown: this.items.length,
            total: this.total,
        });
    }

    key(item) {
        return `${item.model}:${item.id}`;
    }

    primary(item) {
        return item.title;
    }

    secondary(item) {
        return item.subtitle;
    }

    chip(item) {
        return item.chip;
    }

    initials(item) {
        const words = this.primary(item).split(/\s+/).filter(Boolean);
        return words.slice(0, 2).map((w) => w[0]).join("").toUpperCase();
    }

    tint(item) {
        let hash = 0;
        for (const ch of this.primary(item)) {
            hash = (hash * 31 + ch.charCodeAt(0)) % 997;
        }
        return TINTS[hash % TINTS.length];
    }

    age(item) {
        if (item.days < 1) {
            return _t("Today");
        }
        return item.days === 1 ? _t("Yesterday") : _t("%s days", item.days);
    }

    // ---- swipe --------------------------------------------------------------

    get rtl() {
        return localization.direction === "rtl";
    }

    reach(item) {
        return item.actions.length * ACTION_WIDTH;
    }

    setShift(el, reveal, animate) {
        el.classList.toggle("is_dragging", !animate);
        el.style.transform = reveal ? `translateX(${this.rtl ? reveal : -reveal}px)` : "";
    }

    onPointerDown(ev, item) {
        if (!item.actions.length) {
            return;
        }
        const base = this.state.openKey === this.key(item) ? this.reach(item) : 0;
        this.drag = { x: ev.clientX, y: ev.clientY, item, base, el: ev.currentTarget, axis: null, reveal: base };
    }

    onPointerMove(ev) {
        const drag = this.drag;
        if (!drag) {
            return;
        }
        const dx = ev.clientX - drag.x;
        const dy = ev.clientY - drag.y;
        if (!drag.axis) {
            if (Math.abs(dy) > 8 && Math.abs(dy) > Math.abs(dx)) {
                this.drag = null;
                return;
            }
            if (Math.abs(dx) < 8) {
                return;
            }
            drag.axis = "x";
            try {
                drag.el.setPointerCapture(ev.pointerId);
            } catch {
                // The pointer already left (a synthetic or cancelled one): the drag still works.
            }
        }
        const toward = this.rtl ? dx : -dx;
        drag.reveal = Math.max(0, Math.min(this.reach(drag.item) + 24, drag.base + toward));
        this.setShift(drag.el, drag.reveal, false);
    }

    onPointerUp() {
        const drag = this.drag;
        this.drag = null;
        if (!drag || !drag.axis) {
            return;
        }
        this.suppressClick = true;
        const open = drag.reveal > this.reach(drag.item) / 2;
        this.closeOpenRow();
        this.state.openKey = open ? this.key(drag.item) : null;
        this.setShift(drag.el, open ? this.reach(drag.item) : 0, true);
    }

    closeOpenRow() {
        if (!this.state.openKey) {
            return;
        }
        const el = document.querySelector(`.ksw_m_swipe_face[data-key="${this.state.openKey}"]`);
        if (el) {
            this.setShift(el, 0, true);
        }
        this.state.openKey = null;
    }

    onRowClick(item) {
        if (this.suppressClick) {
            this.suppressClick = false;
            return;
        }
        if (this.state.openKey) {
            this.closeOpenRow();
            return;
        }
        this.open(item);
    }

    // ---- acting ---------------------------------------------------------------

    open(item) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: item.model,
            res_id: item.id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    ask(item, act) {
        if (act.danger) {
            this.state.confirm = { item, act };
        } else {
            this.run(item, act);
        }
    }

    cancelConfirm() {
        this.state.confirm = null;
    }

    confirmText(confirm) {
        return _t("%(action)s %(name)s?", { action: confirm.act.label, name: this.primary(confirm.item) });
    }

    async run(item, act) {
        this.state.confirm = null;
        this.state.busy = this.key(item);
        try {
            const result = await this.orm.call("ksw.home.inbox.source", "ksw_todo_run", [item.model, item.id, act.method]);
            if (result && result.type) {
                await this.action.doAction(result, { onClose: () => this.load() });
            } else {
                const now = result && result.now;
                this.showToast(now ? _t("Done. Now: %s", now) : _t("Done: %s", this.primary(item)));
            }
        } finally {
            this.state.busy = null;
            await this.load();
        }
    }

    showToast(text) {
        clearTimeout(this.toastTimer);
        this.state.toast = text;
        this.toastTimer = setTimeout(() => (this.state.toast = null), 4000);
    }

    goHome() {
        this.action.doAction(HOME_ACTION, { clearBreadcrumbs: true });
    }
}

registry.category("actions").add("ksw_todo", KswTodo);
