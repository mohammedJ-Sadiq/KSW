/** The counter: the form of a dispatch that is not made yet.
 *
 *  A desk enters a few hundred sales a day. The page is an ordinary form (its
 *  pickers, its onchange and its messages are the dispatch's own), with four
 *  things of its own:
 *
 *   - it never saves. Its one button sends the whole sale to
 *     `ksw_counter_sell`, which makes the dispatch and dispatches it in one
 *     transaction, so a sale that a rule refuses leaves no draft behind, and
 *     leaving the page with half a sale typed keeps nothing;
 *   - Enter is the button;
 *   - after a sale the page is ready for the next one, which starts from this
 *     one (the server's `default_get`);
 *   - a dispatch that already exists is not shown here but on its own page.
 *
 *  And three inputs: the choices of a field as buttons, cash or on account,
 *  and a quantity with its unit and the usual quantities beside it.
 */
import { Component, onMounted, onWillUnmount } from "@odoo/owl";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import {
    BadgeSelectionField,
    badgeSelectionField,
} from "@web/views/fields/badge_selection/badge_selection_field";
import { FloatField, floatField } from "@web/views/fields/float/float_field";
import { formatFloat, formatMonetary } from "@web/views/fields/formatters";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { FormController } from "@web/views/form/form_controller";
import { formView } from "@web/views/form/form_view";

/** The button of the page. Named after what it does without this file too:
 *  save, then dispatch. */
const SELL = "action_dispatch";
/** What a sale is made of (the server keeps its own list and has the last word). */
const SENT = [
    "picking_type_id",
    "x_is_cash",
    "x_collected_by",
    "partner_id",
    "product_id",
    "entered_qty",
    "entered_uom",
    "driver_user_id",
    "note",
    "x_buyer_name",
    "x_buyer_phone",
    "x_pickup_plate",
    "x_pickup_driver",
];
/** A sale just made is not made again by a second press that was already on
 *  its way. */
const COOLDOWN = 1200;

const idOf = (value) => (value ? value.id ?? value[0] ?? value : false);
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// ---------------------------------------------------------------------------
// The page
// ---------------------------------------------------------------------------
export class CounterController extends FormController {
    setup() {
        super.setup();
        this.notification = useService("notification");
        this.selling = false;
        this.soldAt = 0;
        this.onKeydown = this.onKeydown.bind(this);
        onMounted(() => {
            if (this.model.root.resId) {
                this.toItsOwnPage(this.model.root.resId);
                return;
            }
            this.rootRef.el.addEventListener("keydown", this.onKeydown);
            this.focusStart();
        });
        onWillUnmount(() => {
            if (this.rootRef.el) {
                this.rootRef.el.removeEventListener("keydown", this.onKeydown);
            }
        });
    }

    get className() {
        return { ...super.className, o_ksw_wd_counter_view: true };
    }

    /** A dispatch that exists has a page of its own (the model's first form). */
    toItsOwnPage(resId) {
        return this.actionService.doAction(
            {
                type: "ir.actions.act_window",
                res_model: this.props.resModel,
                res_id: resId,
                views: [[false, "form"]],
                target: "current",
            },
            { stackPosition: "replaceCurrentAction" }
        );
    }

    // ------------------------------------------------------------------
    // Nothing is saved from here
    // ------------------------------------------------------------------
    /** Switching to another window is not a sale, and not a draft. */
    beforeVisibilityChange() {}

    /** Half a sale typed when the page is left is dropped. */
    async beforeLeave() {}

    async beforeUnload() {}

    /** The last word, whoever asks: this page's record is never written. */
    async onWillSaveRecord() {
        return false;
    }

    async save() {
        return false;
    }

    /** The cloud button of the bar is the page's own button. */
    saveButtonClicked() {
        return this.sell();
    }

    async shouldExecuteAction() {
        return false;
    }

    /** Discard, and New: the counter again, as it was before the typing. */
    async discard() {
        await this.model.load({ resId: false });
        this.focusStart();
    }

    async create() {
        return this.discard();
    }

    async beforeExecuteActionButton(clickParams) {
        if (clickParams.name === SELL && !this.model.root.resId) {
            await this.sell();
            return false;
        }
        return super.beforeExecuteActionButton(clickParams);
    }

    // ------------------------------------------------------------------
    // The sale
    // ------------------------------------------------------------------
    onKeydown(ev) {
        if (ev.key !== "Enter" || ev.repeat || ev.isComposing || ev.defaultPrevented) {
            return;
        }
        const target = ev.target;
        // A button answers Enter itself, and an open picker takes it as "this one".
        if (
            target.closest("button, a, textarea, summary") ||
            target.matches('input[aria-expanded="true"]')
        ) {
            return;
        }
        ev.preventDefault();
        this.sell();
    }

    async sell() {
        const record = this.model.root;
        if (this.selling || Date.now() - this.soldAt < COOLDOWN) {
            return;
        }
        this.selling = true;
        try {
            // A figure still being typed arrives first, and its price with it.
            await record.isDirty();
            if (!(await record.checkValidity({ displayNotification: true }))) {
                return;
            }
            if (record.data.x_is_pickup && !(await this.confirmPickup(record.data))) {
                return;
            }
            const values = {};
            for (const name of SENT) {
                const field = record.fields[name];
                const value = record.data[name];
                values[name] = field && field.type === "many2one" ? idOf(value) : value;
            }
            const sale = await this.orm.call(record.resModel, "ksw_counter_sell", [values]);
            this.soldAt = Date.now();
            this.notification.add(sale.words, {
                title:
                    sale.state === "delivered"
                        ? _t("%s: sold and delivered", sale.name)
                        : _t("%s: sent to the driver", sale.name),
                type: "success",
            });
            await this.model.load({ resId: false });
            this.focusStart();
        } finally {
            this.selling = false;
        }
    }

    /** The customer's tanker leaves with the water at once and the sale cannot
     *  be taken back at the desk: it is said in full before it is made. */
    confirmPickup(data) {
        const quantity = `${formatFloat(data.entered_qty, { digits: [16, 2] })} ${
            data.x_unit_name || ""
        }`.trim();
        const product = data.product_id ? data.product_id.display_name : "";
        const body = data.x_is_cash
            ? _t(
                  "Take %(amount)s in cash. The customer's tanker collects %(quantity)s of %(product)s now.",
                  {
                      amount: formatMonetary(data.x_cash_amount, {
                          currencyId: idOf(data.x_currency_id),
                      }),
                      quantity,
                      product,
                  }
              )
            : _t(
                  "The customer's tanker collects %(quantity)s of %(product)s now, on the client's account.",
                  { quantity, product }
              );
        return new Promise((resolve) => {
            this.dialogService.add(
                ConfirmationDialog,
                {
                    title: _t("Sell and Deliver Now"),
                    body,
                    confirmLabel: _t("Sell"),
                    cancelLabel: _t("Discard"),
                    confirm: () => resolve(true),
                    cancel: () => resolve(false),
                },
                { onClose: () => resolve(false) }
            );
        });
    }

    /** Where the next sale begins: the client of a sale on account, the
     *  quantity of a cash sale (the rest came from the last one). */
    async focusStart() {
        for (let attempt = 0; attempt < 10; attempt++) {
            await wait(50);
            const page = this.rootRef.el;
            if (!page) {
                return;
            }
            const name = this.model.root.data.x_is_cash ? "entered_qty" : "partner_id";
            const input = page.querySelector(`.o_field_widget[name="${name}"] input`);
            if (input) {
                input.focus();
                input.select();
                return;
            }
        }
    }
}

registry.category("views").add("ksw_water_counter", {
    ...formView,
    Controller: CounterController,
});

// ---------------------------------------------------------------------------
// The choices of a field as buttons (a selection, or a many2one of a few)
// ---------------------------------------------------------------------------
export class ChoiceField extends BadgeSelectionField {
    static template = "KSW_water_delivery.Choice";
    static props = { ...BadgeSelectionField.props, placeholder: { type: String, optional: true } };

    /** "[11006] Sweet water" reads as the name with its code under it. */
    get choices() {
        return (this.options || []).map(([value, label]) => {
            const match = /^\[([^\]]+)\]\s*(.+)$/.exec(label || "");
            return match
                ? { value, name: match[2], code: match[1] }
                : { value, name: label || "", code: "" };
        });
    }

    /** A second press on the chosen one keeps it: a sale always has a kind. */
    pick(value) {
        if (value !== this.value) {
            this.onChange(value);
        }
    }
}

registry.category("fields").add("ksw_wd_choice", {
    ...badgeSelectionField,
    component: ChoiceField,
    extractProps: (fieldInfo, dynamicInfo) => ({
        ...badgeSelectionField.extractProps(fieldInfo, dynamicInfo),
        placeholder: fieldInfo.attrs.placeholder,
    }),
});

// ---------------------------------------------------------------------------
// Cash, or on account
// ---------------------------------------------------------------------------
export class PayField extends Component {
    static template = "KSW_water_delivery.Pay";
    static props = { ...standardFieldProps };

    get choices() {
        return [
            { value: true, name: _t("Cash") },
            { value: false, name: _t("On Account") },
        ];
    }

    get value() {
        return Boolean(this.props.record.data[this.props.name]);
    }

    pick(value) {
        if (value !== this.value) {
            this.props.record.update({ [this.props.name]: value });
        }
    }
}

registry.category("fields").add("ksw_wd_pay", {
    component: PayField,
    supportedTypes: ["boolean"],
});

// ---------------------------------------------------------------------------
// A quantity: the figure, its unit (or trips, once the tanker is known), and
// the quantities this product usually leaves in.
//   options.unit    the product's unit, as text
//   options.uom     the field that says product unit or trips
//   options.trips   whether trips can be entered
//   options.usual   the usual quantities (a list)
//   options.volume  what the trips come to, in the product's unit
// ---------------------------------------------------------------------------
const QUANTITY_OPTIONS = ["unit", "uom", "trips", "usual", "volume"];
const TRIP = "trip";
const PRODUCT_UNIT = "product";

export class QuantityField extends Component {
    static template = "KSW_water_delivery.Quantity";
    static components = { FloatField };
    static props = {
        ...FloatField.props,
        unit: { type: String, optional: true },
        uom: { type: String, optional: true },
        trips: { type: String, optional: true },
        usual: { type: String, optional: true },
        volume: { type: String, optional: true },
    };

    get data() {
        return this.props.record.data;
    }

    get floatProps() {
        const props = { ...this.props };
        for (const name of QUANTITY_OPTIONS) {
            delete props[name];
        }
        return props;
    }

    get value() {
        return this.data[this.props.name];
    }

    get unit() {
        return this.data[this.props.unit] || "";
    }

    get inTrips() {
        return this.data[this.props.uom] === TRIP;
    }

    get tripsLabel() {
        return _t("Trips");
    }

    get canTrips() {
        return Boolean(this.props.uom && this.data[this.props.trips]);
    }

    get usual() {
        const usual = this.inTrips ? [] : this.data[this.props.usual];
        return Array.isArray(usual) ? usual : [];
    }

    get volume() {
        const volume = this.inTrips ? this.data[this.props.volume] : 0;
        return volume ? `${this.text(volume)} ${this.unit}`.trim() : "";
    }

    text(quantity) {
        return formatFloat(quantity, { digits: [16, 2], trailingZeros: false });
    }

    set(quantity) {
        this.props.record.update({ [this.props.name]: quantity });
    }

    setTrips(trips) {
        if (this.inTrips !== trips) {
            this.props.record.update({ [this.props.uom]: trips ? TRIP : PRODUCT_UNIT });
        }
    }
}

registry.category("fields").add("ksw_wd_qty", {
    component: QuantityField,
    supportedTypes: ["float"],
    extractProps: (fieldInfo, dynamicInfo) => {
        const { options } = fieldInfo;
        return {
            ...floatField.extractProps(fieldInfo, dynamicInfo),
            unit: options.unit,
            uom: options.uom,
            trips: options.trips,
            usual: options.usual,
            volume: options.volume,
        };
    },
});
