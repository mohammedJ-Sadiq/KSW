import { Component } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const LEARNING_ACTION = "KSW_learning.action_ksw_learning";

/**
 * Help, in the top bar of every screen: the lessons for the app and screen
 * the user is on (the "?" of SAP Companion, the Dynamics help pane). Two taps
 * from being stuck to the answer.
 */
export class KswHelpButton extends Component {
    static template = "KSW_learning.HelpButton";
    static props = {};

    setup() {
        this.action = useService("action");
        this.menu = useService("menu");
    }

    open() {
        const controller = this.action.currentController;
        if (controller?.action?.tag === "ksw_learning") {
            return;
        }
        const app = this.menu.getCurrentApp();
        this.action.doAction(LEARNING_ACTION, {
            additionalContext: {
                ksw_learn_app: app ? app.id : 0,
                ksw_learn_model: controller?.action?.res_model || "",
            },
        });
    }
}

registry.category("systray").add("KSW_learning.help", { Component: KswHelpButton }, { sequence: 12 });
