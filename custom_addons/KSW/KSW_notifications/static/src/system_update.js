import { browser } from "@web/core/browser/browser";
import { deserializeDateTime } from "@web/core/l10n/dates";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { session } from "@web/session";

/**
 * One banner while the system is being updated (see ksw.system.update).
 *
 * The session says what is true when the page loads. The bus replays up to a day
 * of old messages to a returning user, so a state not newer than the one already
 * known is ignored, and so is one whose time has passed.
 */
export const kswSystemUpdateService = {
    dependencies: ["bus_service", "notification"],
    start(env, { bus_service: bus, notification }) {
        let current = { at: 0, until: false, expires: false };
        let closeBanner = () => {};
        let timer;

        const timeLeft = ({ expires }) =>
            expires ? deserializeDateTime(expires).diffNow().toMillis() : 0;

        function apply(state) {
            if (state.at <= current.at) {
                return;
            }
            const wasRunning = timeLeft(current) > 0;
            current = state;
            browser.clearTimeout(timer);
            closeBanner();
            closeBanner = () => {};
            const left = timeLeft(state);
            if (left > 0) {
                // Western digits, as everywhere else in KSW's Arabic screens.
                const until = deserializeDateTime(state.until)
                    .reconfigure({ numberingSystem: "latn" })
                    .toLocaleString(luxon.DateTime.TIME_SIMPLE);
                closeBanner = notification.add(
                    _t("The system is being updated until about %s. Some screens may pause; please save your work.", until),
                    { title: _t("System Update"), type: "warning", sticky: true, className: "ksw_system_update" }
                );
                timer = browser.setTimeout(() => closeBanner(), left);
            } else if (wasRunning) {
                notification.add(_t("The update is finished. Please refresh the page."), {
                    title: _t("System Update"),
                    type: "success",
                    autocloseDelay: 10000,
                    className: "ksw_system_update",
                });
            }
        }

        bus.subscribe("ksw_system_update", apply);
        apply(session.ksw_system_update || current);
        return { apply };
    },
};
registry.category("services").add("ksw_system_update", kswSystemUpdateService);
