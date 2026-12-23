import { Component, onWillDestroy, onWillStart, useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { deserializeDateTime } from "@web/core/l10n/dates";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { session } from "@web/session";
import { Store } from "@mail/core/common/store_service";

const PAGE = 40;

/** The unread count, kept current by the messages core already sends each user. */
export const kswNotificationsService = {
    dependencies: ["bus_service", "orm"],
    start(env, { bus_service: bus, orm }) {
        const state = { count: session.ksw_unread_notifications || 0, listeners: new Set() };
        let timer;
        const set = (count) => {
            state.count = count;
            state.listeners.forEach((listener) => listener(count));
        };
        const refresh = () => {
            browser.clearTimeout(timer);
            timer = browser.setTimeout(async () => {
                set(await orm.silent.call("res.users", "ksw_notification_count", []));
            }, 800);
        };
        bus.subscribe("mail.message/inbox", refresh);
        bus.subscribe("mail.message/mark_as_read", refresh);
        return {
            get count() {
                return state.count;
            },
            set,
            listen(listener) {
                state.listeners.add(listener);
                return () => state.listeners.delete(listener);
            },
        };
    },
};
registry.category("services").add("ksw_notifications", kswNotificationsService);

/** The bell. Core's chat icon counts notifications only for "in Odoo" users. */
export class KswNotificationBell extends Component {
    static template = "KSW_notifications.Bell";
    static props = {};

    setup() {
        this.action = useService("action");
        const service = useService("ksw_notifications");
        this.state = useState({ count: service.count });
        onWillDestroy(service.listen((count) => (this.state.count = count)));
    }

    get label() {
        return this.state.count > 99 ? "99+" : `${this.state.count}`;
    }

    get title() {
        return this.state.count ? _t("Notifications: %s not opened", this.state.count) : _t("Notifications");
    }

    open() {
        this.action.doAction("KSW_notifications.action_notifications", { clearBreadcrumbs: true });
    }
}
// Core counts notifications on the chat icon for everyone, but only shows their
// list to "in Odoo" users (a KSWCO manager had 167 he could not open). The bell
// counts and lists them, so the chat icon (and the phone's Me tab) counts
// conversations. The badge on the phone's app icon still counts both.
patch(Store.prototype, {
    computeGlobalCounter() {
        // The inbox counts mentions in chats too, which core already takes off.
        const inChats = Object.values(this.Thread?.records ?? {}).reduce(
            (sum, thread) =>
                sum + (thread.model === "discuss.channel" ? thread.message_needaction_counter : 0),
            0
        );
        return Math.max(super.computeGlobalCounter() - (this.inbox?.counter ?? 0) + inChats, 0);
    },
    updateAppBadge() {
        super.updateAppBadge();
        const total = this.globalCounter + (this.env.services.ksw_notifications?.count ?? 0);
        Promise.resolve(navigator.setAppBadge?.(total)).catch(() => {});
    },
});

registry.category("systray").add("ksw_notifications", { Component: KswNotificationBell }, { sequence: 26 });

/**
 * Notifications: what happened, one row per record, and in the same page how
 * each kind reaches me. An approval still waiting for me says so; one that
 * somebody else has done is closed by the server and leaves Unread.
 */
export class KswNotifications extends Component {
    static template = "KSW_notifications.Page";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.dialogs = useService("notification");
        this.service = useService("ksw_notifications");
        const context = this.props.action?.context || {};
        this.settingsUser = context.ksw_user_id || user.userId;
        this.state = useState({
            view: context.ksw_view === "settings" ? "settings" : "list",
            unread: true,
            app: null,
            limit: PAGE,
            data: null,
            settings: null,
            showOthers: false,
        });
        this.choices = [
            { value: "now", label: _t("Immediately") },
            { value: "daily", label: _t("Daily Summary") },
            { value: "off", label: _t("Never") },
        ];
        onWillStart(() => (this.state.view === "settings" ? this.loadSettings() : this.load()));
    }

    // ---- list -------------------------------------------------------------

    async load() {
        const { unread, app, limit } = this.state;
        this.state.data = await this.orm.call("res.users", "ksw_notifications", [], { unread, app, limit });
        this.service.set(this.state.data.unread);
    }

    get markAllLabel() {
        return this.state.app ? _t("Mark %s as Read", this.state.app) : _t("Mark All as Read");
    }

    messagesLabel(row) {
        return _t("%s messages", row.count);
    }

    show(unread) {
        Object.assign(this.state, { unread, app: null, limit: PAGE });
        return this.load();
    }

    pickApp(app) {
        Object.assign(this.state, { app: this.state.app === app ? null : app, limit: PAGE });
        return this.load();
    }

    more() {
        this.state.limit += PAGE;
        return this.load();
    }

    // Western digits, as everywhere else in KSW's Arabic screens.
    date(row) {
        return deserializeDateTime(row.date).reconfigure({ numberingSystem: "latn" });
    }

    when(row) {
        const date = this.date(row);
        return date.hasSame(luxon.DateTime.now(), "day")
            ? date.toLocaleString(luxon.DateTime.TIME_SIMPLE)
            : date.toLocaleString({ day: "numeric", month: "short" });
    }

    whenFull(row) {
        return this.date(row).toLocaleString(luxon.DateTime.DATETIME_MED);
    }

    async open(row) {
        const action = await this.orm.call("res.users", "ksw_notification_open", [row.ids]);
        if (action) {
            return this.action.doAction(action);
        }
        this.dialogs.add(_t("This record is no longer available to you."), { type: "warning" });
        return this.load();
    }

    async markRead(row) {
        await this.orm.call("res.users", "ksw_notification_read", [row.ids]);
        return this.load();
    }

    async markAllRead() {
        await this.orm.call("res.users", "ksw_notification_read", [], { app: this.state.app });
        return this.load();
    }

    // ---- settings ---------------------------------------------------------

    async openSettings() {
        this.settingsUser = user.userId;
        await this.loadSettings();
        this.state.view = "settings";
    }

    async closeSettings() {
        await this.load();
        this.state.view = "list";
    }

    async loadSettings() {
        this.state.settings = await this.orm.call("res.users", "ksw_notification_settings", [this.settingsUser]);
    }

    get kinds() {
        const { received, others } = this.state.settings;
        return this.state.showOthers || !received.length ? [...received, ...others] : received;
    }

    get othersLabel() {
        return this.state.showOthers
            ? _t("Show less")
            : _t("Show %s more you have not received lately", this.state.settings.others.length);
    }

    countLabel(kind) {
        return kind.count ? _t("%s in the last 30 days", kind.count) : _t("None in the last 30 days");
    }

    sourceLabel(kind) {
        if (kind.locked) {
            return _t("Set by the company");
        }
        return { mine: _t("Your choice"), company: _t("Company default"), general: _t("General setting") }[
            kind.source
        ];
    }

    async setKind(kind, email) {
        this.state.settings = await this.orm.call("res.users", "ksw_notification_set", [
            kind.id, email, this.settingsUser,
        ]);
    }

    async togglePhone(kind) {
        this.state.settings = await this.orm.call("res.users", "ksw_notification_set_phone", [
            kind.id, !kind.phone, this.settingsUser,
        ]);
    }

    async setGeneral(ev) {
        this.state.settings = await this.orm.call("res.users", "ksw_notification_set_general", [
            ev.target.value, this.settingsUser,
        ]);
    }

    configure() {
        return this.action.doAction("KSW_notifications.action_notification_type");
    }
}
registry.category("actions").add("ksw_notifications", KswNotifications);
