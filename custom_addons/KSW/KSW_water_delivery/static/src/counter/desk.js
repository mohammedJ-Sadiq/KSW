/** The counter, as a sale said from top to bottom (Dec 2026).
 *
 *  A desk enters a few hundred sales a day, one a minute at its peak, with a
 *  buyer or a driver waiting at the window. The page follows the sale as it
 *  is said there: how it is paid and who takes it, the product, the quantity,
 *  the driver; then one bar that says the sale in a line, what to collect,
 *  and the button.
 *
 *   - The steps are numbered, a step that is answered shows a tick, and the
 *     first one that is not is the one lit and holding the keyboard. The
 *     button itself says what is still missing.
 *   - The kind of sale and the product come from the last sale. The quantity
 *     and the driver are answered every time.
 *   - Enter means "next": it goes to the next step that is not answered, and
 *     to the button when none is left. Only the button sells, and it says
 *     what it will do; nothing is asked a second time in a dialog.
 *   - It never saves. The button sends the whole sale to `ksw_counter_sell`,
 *     which makes the dispatch and dispatches it in one transaction, so a
 *     sale that a rule refuses leaves no draft behind.
 *   - A dispatch that already exists is not shown here but on its own page.
 *
 *  counter.js beside this file is the first page: it stays for as long as a
 *  database still holds that page's arch, and goes with it.
 */
import { Component, onMounted, onWillUnmount, reactive, useEffect, useRef, useState, useSubEnv } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import {
    BadgeSelectionField,
    badgeSelectionField,
} from "@web/views/fields/badge_selection/badge_selection_field";
import { FloatField, floatField } from "@web/views/fields/float/float_field";
import { formatFloat, formatMonetary } from "@web/views/fields/formatters";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { FormController } from "@web/views/form/form_controller";
import { formView } from "@web/views/form/form_view";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";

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
/** How long the line of the sale just made stays lit. */
const SOLD_LIT = 6000;

const idOf = (value) => (value ? value.id ?? value[0] ?? value : false);
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const quantityText = (quantity) =>
    formatFloat(quantity, { digits: [16, 2], trailingZeros: false });

// ---------------------------------------------------------------------------
// The steps of a sale
// ---------------------------------------------------------------------------
const ANSWERED = {
    kind: () => true,
    client: (data) => Boolean(data.partner_id),
    product: (data) => Boolean(data.product_id),
    quantity: (data) => data.entered_qty > 0,
    driver: (data) => Boolean(data.driver_user_id),
};

/** The questions this sale asks, in the order they are asked. */
export function stepsOf(data) {
    const steps = ["kind"];
    if (!data.x_is_cash) {
        steps.push("client");
    }
    steps.push("product", "quantity");
    if (!data.x_is_pickup) {
        steps.push("driver");
    }
    return steps;
}

/** Those not answered yet, first one first. */
export function missingOf(data) {
    return stepsOf(data).filter((step) => !ANSWERED[step](data));
}

/** Where the keyboard goes for a step. */
const FOCUS = {
    client: '.o_field_widget[name="partner_id"] input',
    product: '.o_field_widget[name="product_id"] button',
    quantity: '.o_field_widget[name="entered_qty"] input',
    driver: '.o_field_widget[name="driver_user_id"] input',
    sell: ".o_ksw_desk_sell",
};

// ---------------------------------------------------------------------------
// The page
// ---------------------------------------------------------------------------
export class DeskController extends FormController {
    setup() {
        super.setup();
        this.selling = false;
        this.soldAt = 0;
        this.desk = reactive({ busy: false });
        // What the page's own inputs may ask of it.
        useSubEnv({
            kswDesk: {
                state: this.desk,
                sell: () => this.sell(),
                next: () => this.focusNext(),
                go: (step) => this.focusStep(step),
            },
        });
        this.onKeydown = this.onKeydown.bind(this);
        onMounted(() => {
            if (this.model.root.resId) {
                this.toItsOwnPage(this.model.root.resId);
                return;
            }
            this.rootRef.el.addEventListener("keydown", this.onKeydown);
            this.focusNext();
        });
        onWillUnmount(() => {
            clearTimeout(this.litTimer);
            if (this.rootRef.el) {
                this.rootRef.el.removeEventListener("keydown", this.onKeydown);
            }
        });
    }

    get className() {
        return { ...super.className, o_ksw_desk_view: true };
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
        await this.startAgain();
        this.focusNext();
    }

    /** The page as new: the next sale owes nothing to the one before it but
     *  what the server carries (the kind of sale and the product). */
    async startAgain() {
        await this.model.load({ resId: false });
        this.client = false;
    }

    async create() {
        return this.discard();
    }

    // ------------------------------------------------------------------
    // The keyboard: Enter is "next"
    // ------------------------------------------------------------------
    get modelParams() {
        const params = super.modelParams;
        params.hooks = {
            ...params.hooks,
            onRecordChanged: (record) => this.onSaleChanged(record),
        };
        return params;
    }

    /** The client is the one answer given in a picker of Odoo's own, which
     *  does not say "next" by itself: once a client is chosen, the page does. */
    onSaleChanged(record) {
        const client = record.data.x_is_cash ? false : idOf(record.data.partner_id);
        if (client && client !== this.client) {
            // Not awaited: the change is still being applied.
            this.focusNext();
        }
        this.client = client;
    }

    onKeydown(ev) {
        if (ev.key !== "Enter" || ev.repeat || ev.isComposing || ev.defaultPrevented) {
            return;
        }
        const target = ev.target;
        // A button answers Enter itself (the page's button is one), and an
        // open picker takes it as "this one".
        if (
            target.closest("button, a, textarea, summary") ||
            target.matches('input[aria-expanded="true"]')
        ) {
            return;
        }
        ev.preventDefault();
        this.focusNext();
    }

    /** To the first step not answered yet; to the button when none is left. */
    async focusNext() {
        // What is still being typed counts, and so does what it changes.
        await this.model.root.isDirty();
        const [step] = missingOf(this.model.root.data);
        return this.focusStep(step || "sell");
    }

    async focusStep(step) {
        for (let attempt = 0; attempt < 10; attempt++) {
            const page = this.rootRef.el;
            if (!page) {
                return;
            }
            const target = page.querySelector(FOCUS[step]);
            if (target && !target.disabled) {
                target.focus();
                if (target.select) {
                    target.select();
                }
                return;
            }
            // The step may only just have appeared (a client, once on account).
            await wait(50);
        }
    }

    // ------------------------------------------------------------------
    // The sale
    // ------------------------------------------------------------------
    async sell() {
        const record = this.model.root;
        if (this.selling || Date.now() - this.soldAt < COOLDOWN) {
            return;
        }
        this.selling = true;
        this.desk.busy = true;
        try {
            // A figure still being typed arrives first, and its price with it.
            await record.isDirty();
            const [step] = missingOf(record.data);
            if (step) {
                this.focusStep(step);
                return;
            }
            if (!(await record.checkValidity({ displayNotification: true }))) {
                return;
            }
            const values = {};
            for (const name of SENT) {
                const field = record.fields[name];
                const value = record.data[name];
                values[name] = field && field.type === "many2one" ? idOf(value) : value;
            }
            await this.orm.call(record.resModel, "ksw_counter_sell", [values]);
            this.soldAt = Date.now();
            // The next sale: the page as new, its last sale on the top line.
            await this.startAgain();
            this.lightLastSale();
            this.focusNext();
        } finally {
            this.selling = false;
            this.desk.busy = false;
        }
    }

    /** The sale just made is said where the eye already is, not in a note
     *  that goes away: its line on top stays lit for a moment. */
    async lightLastSale() {
        clearTimeout(this.litTimer);
        for (let attempt = 0; attempt < 10; attempt++) {
            await wait(50);
            const line = this.rootRef.el && this.rootRef.el.querySelector(".o_ksw_desk_last");
            if (line) {
                line.classList.remove("is_lit");
                void line.offsetWidth;
                line.classList.add("is_lit");
                this.litTimer = setTimeout(() => line.classList.remove("is_lit"), SOLD_LIT);
                return;
            }
        }
    }
}

registry.category("views").add("ksw_water_desk", {
    ...formView,
    Controller: DeskController,
});

// ---------------------------------------------------------------------------
// The head of a step: its number, or a tick once it is answered
//   <widget name="ksw_desk_step" step="quantity" string="Quantity"/>
// ---------------------------------------------------------------------------
export class DeskStep extends Component {
    static template = "KSW_water_delivery.DeskStep";
    static props = {
        ...standardWidgetProps,
        step: String,
        title: String,
        hint: { type: String, optional: true },
    };

    get number() {
        return stepsOf(this.props.record.data).indexOf(this.props.step) + 1;
    }

    get done() {
        return !missingOf(this.props.record.data).includes(this.props.step);
    }

    get current() {
        return missingOf(this.props.record.data)[0] === this.props.step;
    }
}

registry.category("view_widgets").add("ksw_desk_step", {
    component: DeskStep,
    extractProps: ({ attrs }) => ({ step: attrs.step, title: attrs.string, hint: attrs.help }),
});

// ---------------------------------------------------------------------------
// The choices of a field as buttons (a selection, or a many2one of a few)
//   options.icons   {value: "fa-truck"}: a picture before the name
// ---------------------------------------------------------------------------
export class DeskChoiceField extends BadgeSelectionField {
    static template = "KSW_water_delivery.DeskChoice";
    static props = {
        ...BadgeSelectionField.props,
        placeholder: { type: String, optional: true },
        icons: { type: Object, optional: true },
    };

    /** "[11006] Sweet water" reads as the name with its code under it. */
    get choices() {
        const icons = this.props.icons || {};
        return (this.options || []).map(([value, label]) => {
            const match = /^\[([^\]]+)\]\s*(.+)$/.exec(label || "");
            return {
                value,
                name: match ? match[2] : label || "",
                code: match ? match[1] : "",
                icon: icons[value] || "",
            };
        });
    }

    /** A second press on the chosen one keeps it: a sale always has a kind. */
    pick(value) {
        if (value !== this.value) {
            this.onChange(value);
        }
        this.env.kswDesk?.next();
    }
}

registry.category("fields").add("ksw_desk_choice", {
    ...badgeSelectionField,
    component: DeskChoiceField,
    extractProps: (fieldInfo, dynamicInfo) => ({
        ...badgeSelectionField.extractProps(fieldInfo, dynamicInfo),
        placeholder: fieldInfo.attrs.placeholder,
        icons: fieldInfo.options.icons,
    }),
});

// ---------------------------------------------------------------------------
// Cash, or on account
// ---------------------------------------------------------------------------
export class DeskPayField extends Component {
    static template = "KSW_water_delivery.DeskPay";
    static props = { ...standardFieldProps };

    get choices() {
        return [
            { value: true, key: "cash", name: _t("Cash"), icon: "fa-money" },
            { value: false, key: "account", name: _t("On Account"), icon: "fa-file-text-o" },
        ];
    }

    get value() {
        return Boolean(this.props.record.data[this.props.name]);
    }

    async pick(value) {
        if (value !== this.value) {
            await this.props.record.update({ [this.props.name]: value });
        }
        this.env.kswDesk?.next();
    }
}

registry.category("fields").add("ksw_desk_pay", {
    component: DeskPayField,
    supportedTypes: ["boolean"],
});

// ---------------------------------------------------------------------------
// A quantity: the figure, large, with its unit (or trips, once the tanker is
// known), and the quantities this product usually leaves in as buttons that
// say what they cost.
//   options.unit    the product's unit, as text
//   options.uom     the field that says product unit or trips
//   options.trips   whether trips can be entered
//   options.quick   the usual quantities: [{qty, amount}]
//   options.volume  what the trips come to, in the product's unit
// ---------------------------------------------------------------------------
const QUANTITY_OPTIONS = ["unit", "uom", "trips", "quick", "volume"];
const TRIP = "trip";
const PRODUCT_UNIT = "product";

/** Empty until a quantity is given: a sale never starts from a figure
 *  nobody typed. */
export class DeskQuantityInput extends FloatField {
    static template = "KSW_water_delivery.DeskQuantityInput";

    get formattedValue() {
        return this.value ? super.formattedValue : "";
    }
}

export class DeskQuantityField extends Component {
    static template = "KSW_water_delivery.DeskQuantity";
    static components = { DeskQuantityInput };
    static props = {
        ...FloatField.props,
        unit: { type: String, optional: true },
        uom: { type: String, optional: true },
        trips: { type: String, optional: true },
        quick: { type: String, optional: true },
        volume: { type: String, optional: true },
    };

    get data() {
        return this.props.record.data;
    }

    get inputProps() {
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

    get quick() {
        const quick = this.inTrips ? [] : this.data[this.props.quick];
        return Array.isArray(quick) ? quick : [];
    }

    get volume() {
        const volume = this.inTrips ? this.data[this.props.volume] : 0;
        return volume ? `${quantityText(volume)} ${this.unit}`.trim() : "";
    }

    text(quantity) {
        return quantityText(quantity);
    }

    async set(quantity) {
        await this.props.record.update({ [this.props.name]: quantity });
        this.env.kswDesk?.next();
    }

    setTrips(trips) {
        if (this.inTrips !== trips) {
            this.props.record.update({ [this.props.uom]: trips ? TRIP : PRODUCT_UNIT });
        }
    }
}

registry.category("fields").add("ksw_desk_qty", {
    component: DeskQuantityField,
    supportedTypes: ["float"],
    extractProps: (fieldInfo, dynamicInfo) => {
        const { options } = fieldInfo;
        return {
            ...floatField.extractProps(fieldInfo, dynamicInfo),
            unit: options.unit,
            uom: options.uom,
            trips: options.trips,
            quick: options.quick,
            volume: options.volume,
        };
    },
});

// ---------------------------------------------------------------------------
// The driver: every driver of the branch as a button, always in the same
// place, under his tanker's number, with what he still carries. A box above
// narrows them by tanker number or name, and Enter takes the one it lit.
//   options.choices  the drivers: [{id, name, tanker, hand}]
// ---------------------------------------------------------------------------
const EASTERN_DIGITS = /[\u0660-\u0669\u06f0-\u06f9]/g;

/** Text as it is compared: one case, western digits, single spaces. */
function fold(text) {
    return String(text || "")
        .toLowerCase()
        .replace(EASTERN_DIGITS, (digit) => String(digit.charCodeAt(0) & 0xf))
        .replace(/\s+/g, " ")
        .trim();
}

export class DeskDriverField extends Component {
    static template = "KSW_water_delivery.DeskDriver";
    static props = {
        ...standardFieldProps,
        choices: { type: String, optional: true },
        placeholder: { type: String, optional: true },
    };

    setup() {
        this.state = useState({ query: "" });
        this.listRef = useRef("list");
        // The chosen driver is brought into view, wherever the list stood.
        useEffect(
            (value) => {
                const chosen = value && this.listRef.el && this.listRef.el.querySelector(".is_on");
                if (chosen) {
                    chosen.scrollIntoView({ block: "nearest" });
                }
            },
            () => [this.value]
        );
    }

    get all() {
        const rows = this.props.record.data[this.props.choices];
        return Array.isArray(rows) ? rows : [];
    }

    get value() {
        return idOf(this.props.record.data[this.props.name]);
    }

    get chosen() {
        return this.all.find((row) => row.id === this.value);
    }

    get words() {
        return fold(this.state.query).split(" ").filter(Boolean);
    }

    get shown() {
        const words = this.words;
        if (!words.length) {
            return this.all;
        }
        return this.all.filter((row) => {
            const text = fold(`${row.tanker} ${row.name}`);
            return words.every((word) => text.includes(word));
        });
    }

    /** The one Enter takes: the tanker whose number is exactly what was
     *  typed, or the first of those left. */
    get next() {
        const words = this.words;
        if (!words.length) {
            return undefined;
        }
        const shown = this.shown;
        const typed = words.join("");
        const exact = shown.find((row) => {
            const tanker = fold(row.tanker).replace(/\s/g, "");
            return tanker === typed || tanker.replace(/\D/g, "") === typed;
        });
        return exact || shown[0];
    }

    handText(row) {
        return _t("%s in hand", row.hand);
    }

    onInput(ev) {
        this.state.query = ev.target.value;
    }

    onKeydown(ev) {
        if (ev.key === "Escape" && this.state.query) {
            ev.preventDefault();
            ev.stopPropagation();
            this.state.query = "";
            return;
        }
        if (ev.key !== "Enter" || ev.isComposing) {
            return;
        }
        const row = this.next;
        if (row) {
            // Taken here: the page's own Enter would go looking for a step.
            ev.preventDefault();
            this.pick(row);
        } else if (this.words.length) {
            // Nobody by that number: Enter is not "next" until it is fixed.
            ev.preventDefault();
        }
    }

    async pick(row) {
        this.state.query = "";
        if (row.id !== this.value) {
            await this.props.record.update({
                [this.props.name]: { id: row.id, display_name: row.name },
            });
        }
        this.env.kswDesk?.next();
    }

    async clear() {
        await this.props.record.update({ [this.props.name]: false });
        this.env.kswDesk?.go("driver");
    }
}

registry.category("fields").add("ksw_desk_driver", {
    component: DeskDriverField,
    supportedTypes: ["many2one"],
    extractProps: ({ attrs, options }) => ({
        choices: options.choices,
        placeholder: attrs.placeholder,
    }),
});

// ---------------------------------------------------------------------------
// The bar under the sale: the sale in one line, what to collect, the button.
// The button says what it will do, or what is still missing.
// ---------------------------------------------------------------------------
export class DeskBar extends Component {
    static template = "KSW_water_delivery.DeskBar";
    static props = { ...standardWidgetProps };

    setup() {
        this.desk = useState(this.env.kswDesk.state);
    }

    get data() {
        return this.props.record.data;
    }

    get missing() {
        return missingOf(this.data)[0];
    }

    /** What the button asks for while the sale is not complete. */
    get ask() {
        return {
            client: _t("Choose the client"),
            product: _t("Choose the product"),
            quantity: _t("Enter the quantity"),
            driver: _t("Choose the driver"),
        }[this.missing];
    }

    get label() {
        return this.data.x_is_pickup ? _t("Sell and Deliver Now") : _t("Send to the Driver");
    }

    /** The sale as it would be said at the window, part by part. */
    get parts() {
        const data = this.data;
        const parts = [];
        if (data.x_is_cash) {
            parts.push(_t("Cash"));
        } else if (data.partner_id) {
            parts.push(data.partner_id.display_name);
        } else {
            parts.push(_t("On Account"));
        }
        if (data.entered_qty > 0) {
            parts.push(`${quantityText(data.entered_qty)} ${data.x_unit_name || ""}`.trim());
        }
        if (data.product_id) {
            parts.push((data.product_id.display_name || "").replace(/^\[[^\]]+\]\s*/, ""));
        }
        if (data.x_is_pickup) {
            const kinds = this.props.record.fields.x_collected_by.selection || [];
            const kind = kinds.find(([value]) => value === data.x_collected_by);
            parts.push(kind ? kind[1] : "");
        } else if (data.driver_user_id) {
            const id = idOf(data.driver_user_id);
            const rows = Array.isArray(data.x_driver_choices) ? data.x_driver_choices : [];
            const row = rows.find((driver) => driver.id === id);
            parts.push(
                row && row.tanker
                    ? `${row.tanker} ${row.name}`
                    : data.driver_user_id.display_name || ""
            );
        }
        return parts.filter(Boolean);
    }

    get amount() {
        const amount = this.data.x_cash_amount;
        return amount
            ? formatMonetary(amount, { currencyId: idOf(this.data.x_currency_id) })
            : "";
    }

    press() {
        if (this.missing) {
            this.env.kswDesk.go(this.missing);
        } else {
            this.env.kswDesk.sell();
        }
    }
}

registry.category("view_widgets").add("ksw_desk_bar", {
    component: DeskBar,
});
