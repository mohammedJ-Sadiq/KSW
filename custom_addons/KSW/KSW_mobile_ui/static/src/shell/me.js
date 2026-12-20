import { Component, onMounted, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";

/**
 * Me (Dec 2026, second phone design): what the top bar's messaging, activity
 * and user menus held on a desktop, as one list: profile, messages, my own
 * screens, language, sign out.
 */
export class KswMe extends Component {
    static template = "KSW_mobile_ui.Me";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.store = useState(useService("mail.store"));
        this.state = useState({ data: null });
        this.avatar = `/web/image/res.users/${user.userId}/avatar_128`;
        onWillStart(async () => {
            this.state.data = await this.orm.call("res.users", "ksw_me_data", []);
        });
        onMounted(() => document.body.classList.add("ksw_m_full"));
        onWillUnmount(() => document.body.classList.remove("ksw_m_full"));
    }

    badge(link) {
        if (link.key !== "messages") {
            return 0;
        }
        const count = this.store.globalCounter || 0;
        return count > 99 ? "99+" : count;
    }

    get switchLabel() {
        return _t("Switch to %s", this.state.data.other_lang.name);
    }

    open(link) {
        this.action.doAction(link.action);
    }

    async openProfile() {
        const action = await this.orm.call("res.users", "action_get", []);
        this.action.doAction(action);
    }

    async switchLang() {
        await this.orm.call("res.users", "ksw_set_lang", [this.state.data.other_lang.code]);
        browser.location.reload();
    }

    signOut() {
        browser.location.href = "/web/session/logout";
    }
}

registry.category("actions").add("ksw_me", KswMe);
