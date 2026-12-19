import { onWillStart, useState } from "@odoo/owl";
import { KswHome } from "@KSW_backend_theme/home/home";
import { browser } from "@web/core/browser/browser";
import { _t } from "@web/core/l10n/translation";
import { user } from "@web/core/user";
import { patch } from "@web/core/utils/patch";
import { requestTone } from "./my_requests";

const QUICK_ACTIONS = 3;
const PASSKEY_DISMISSED = "ksw_passkey_offer_dismissed";

/**
 * Face ID / fingerprint sign-in (WebAuthn) works only on an HTTPS page, in a
 * browser or an installed web app, on a device with a built-in authenticator.
 * Plain http (the dev server) and most in-app web views (Mobo) cannot create a
 * passkey, so the offer is not shown there: it would only fail.
 */
async function canUsePasskeys() {
    try {
        if (!window.isSecureContext || !window.PublicKeyCredential) {
            return false;
        }
        const check = window.PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable;
        return check ? await check.call(window.PublicKeyCredential) : true;
    } catch {
        return false;
    }
}

function passkeyDismissed() {
    try {
        return browser.localStorage.getItem(PASSKEY_DISMISSED) === "1";
    } catch {
        return false;
    }
}

/**
 * Home on a phone (Dec 2026): what waits for me, what I asked for, my apps.
 * - A waiting row opens its own waiting list, where a swipe approves.
 * - Quick actions (Jisr's "Leave request" chips): the first launchers the
 *   user may use, then More for the whole New sheet (KswTabBar).
 * - My requests (Jisr's "Your requests"): the annual leave balance and the
 *   newest two requests with where each stands; See all opens the list.
 * - Once, until set up or dismissed on this phone: sign in with Face ID or a
 *   fingerprint next time (Odoo's passkeys), so no password on a phone.
 * A desktop keeps the app's own lists and none of these sections.
 */
patch(KswHome.prototype, {
    setup() {
        super.setup(...arguments);
        this.kswPhone = useState({ launchers: [], mine: null, passkey: false });
        onWillStart(async () => {
            if (!this.env.isSmall) {
                return;
            }
            const [launchers, mine, passkey] = await Promise.all([
                this.orm.call("res.users", "ksw_mobile_launchers", []),
                this.orm.call("res.users", "ksw_my_requests", [], { limit: 2 }),
                passkeyDismissed() || !(await canUsePasskeys())
                    ? false
                    : this.orm.call("res.users", "ksw_passkey_offer", []),
            ]);
            this.kswPhone.launchers = launchers;
            this.kswPhone.mine = mine;
            this.kswPhone.passkey = passkey;
        });
    },

    get kswQuickActions() {
        return this.kswPhone.launchers.slice(0, QUICK_ACTIONS);
    },

    get kswBalanceLabel() {
        const balance = this.kswPhone.mine?.balance;
        if (balance === null || balance === undefined) {
            return "";
        }
        return _t("%s days", Math.round(balance * 100) / 100);
    },

    kswTone(row) {
        return requestTone(row);
    },

    async kswSetUpPasskey() {
        const action = await this.orm.call("res.users", "action_create_passkey", [[user.userId]]);
        await this.actionService.doAction(action, {
            onClose: async () => {
                this.kswPhone.passkey = await this.orm.call("res.users", "ksw_passkey_offer", []);
            },
        });
    },

    kswDismissPasskey() {
        this.kswPhone.passkey = false;
        try {
            browser.localStorage.setItem(PASSKEY_DISMISSED, "1");
        } catch {
            // Private window: the offer comes back next time, which is fine.
        }
    },

    kswLaunch(launcher) {
        this.actionService.doAction(launcher.action);
    },

    kswOpenRequest(row) {
        this.actionService.doAction({
            type: "ir.actions.act_window",
            res_model: row.model,
            res_id: row.id,
            views: [[false, "form"]],
        });
    },

    kswOpenMyRequests() {
        this.actionService.doAction("KSW_mobile_ui.action_ksw_my_requests");
    },

    openCounter(counter) {
        if (!this.env.isSmall) {
            return super.openCounter(counter);
        }
        return this.actionService.doAction({
            type: "ir.actions.client",
            tag: "ksw_todo",
            name: counter.name,
            params: { source: counter.id },
        });
    },

    openNewSheet() {
        this.env.bus.trigger("KSW:NEW_SHEET");
    },
});
