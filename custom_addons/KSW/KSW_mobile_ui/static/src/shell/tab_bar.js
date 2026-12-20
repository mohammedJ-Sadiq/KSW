import { Component, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useBus, useService } from "@web/core/utils/hooks";

const HOME_ACTION = "KSW_backend_theme.action_ksw_home";
const ME_ACTION = "KSW_mobile_ui.action_ksw_me";

/**
 * Phone shell, second design (Dec 2026): three tabs, Home · Search · Me, as in
 * ServiceNow's and Apple's own apps. What waits for you is the top of Home, not
 * a tab of its own; "+" on Home opens the New sheet (env bus "KSW:NEW_SHEET").
 * Phone only; hidden while a record is open, where the record's own action bar
 * takes the bottom of the screen.
 */
export class KswTabBar extends Component {
    static template = "KSW_mobile_ui.TabBar";
    static props = {};

    setup() {
        this.ui = useState(useService("ui"));
        this.action = useService("action");
        this.orm = useService("orm");
        this.command = useService("command");
        this.store = useState(useService("mail.store"));
        this.state = useState({ sheet: false, launchers: null, onRecord: false, current: "" });
        useBus(this.env.bus, "ACTION_MANAGER:UI-UPDATED", () => this.onUiUpdated());
        useBus(this.env.bus, "KSW:NEW_SHEET", () => this.openNew());
    }

    get visible() {
        return this.ui.isSmall && !this.state.onRecord;
    }

    onUiUpdated() {
        const controller = this.action.currentController;
        this.state.onRecord = controller?.view?.type === "form";
        const tag = controller?.action?.tag;
        this.state.current = tag === "ksw_me" ? "me" : ["ksw_home", "ksw_todo", "ksw_my_requests"].includes(tag) ? "home" : "";
        this.state.sheet = false;
        document.body.classList.toggle("ksw_m_has_tabbar", this.visible);
        document.body.classList.toggle("ksw_m_on_me", tag === "ksw_me");
    }

    get meBadge() {
        const count = this.store.globalCounter || 0;
        return count > 99 ? "99+" : count;
    }

    openHome() {
        this.action.doAction(HOME_ACTION, { clearBreadcrumbs: true });
    }

    openMe() {
        this.action.doAction(ME_ACTION, { clearBreadcrumbs: true });
    }

    openSearch() {
        this.state.sheet = false;
        this.command.openMainPalette({ searchValue: "/" });
    }

    async openNew() {
        if (!this.state.launchers) {
            this.state.launchers = await this.orm.call("res.users", "ksw_mobile_launchers", []);
        }
        this.state.sheet = true;
    }

    /** The New sheet in sections, like Jisr's request catalogue. */
    get launcherGroups() {
        const groups = [];
        for (const launcher of this.state.launchers || []) {
            let group = groups.find((g) => g.name === launcher.group);
            if (!group) {
                group = { name: launcher.group, launchers: [] };
                groups.push(group);
            }
            group.launchers.push(launcher);
        }
        return groups;
    }

    closeSheet() {
        this.state.sheet = false;
    }

    launch(launcher) {
        this.state.sheet = false;
        this.action.doAction(launcher.action);
    }
}

registry.category("main_components").add("KswTabBar", { Component: KswTabBar });
