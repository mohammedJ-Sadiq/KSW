/** The cells of a KSW report.
 *
 * A column of a report is not one field: it is what the reader looks for on
 * the first line and what explains it on the second (the document and what
 * kind it was, the customer and who delivered, the amount and its unit price).
 * A handful of such columns fit a page that twenty single-field columns did
 * not. The other fields of the row ride along in the list (hidden columns), so
 * each cell reads its neighbours from the record; which neighbours is said in
 * the view, in the field's options.
 */
import { Component } from "@odoo/owl";
import { formatCurrency } from "@web/core/currency";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { formatFloat } from "@web/core/utils/numbers";
import { formatFloatTime, formatInteger } from "@web/views/fields/formatters";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

// ---------------------------------------------------------------------------
// Reading a record
// ---------------------------------------------------------------------------
export function nameOf(value) {
    if (!value) {
        return "";
    }
    return value.display_name ?? value[1] ?? "";
}

export function idOf(value) {
    if (!value) {
        return false;
    }
    return value.id ?? value[0] ?? value;
}

export function labelOf(record, name) {
    const options = (record.fields[name] && record.fields[name].selection) || [];
    const hit = options.find((option) => option[0] === record.data[name]);
    return hit ? hit[1] : "";
}

/** 1 Jun 2026: always with the year, in the user's language, in the same
 *  digits as the figures beside it (an Arabic session would otherwise write
 *  the date alone in Arabic-Indic digits). */
export function dayOf(value) {
    return value ? value.reconfigure({ numberingSystem: "latn" }).toFormat("d LLL yyyy") : "";
}

/** A figure reads the same in every language: "-3.7M" and "60.4%", never
 *  "3.7M-" or "%60.4". In a right-to-left line the sign and the percent are
 *  put on the other side of the number unless the figure is isolated. */
export function figureOf(text) {
    return text ? `\u2066${text}\u2069` : "";
}

/** December 2026: a month by its name, in the same digits as the figures. */
export function monthOf(value) {
    return value ? value.reconfigure({ numberingSystem: "latn" }).toFormat("LLLL yyyy") : "";
}

/** Any field of the row as plain text; "" when the row does not carry it. */
export function textOf(record, name) {
    const field = record.fields[name];
    const value = record.data[name];
    if (!field || value === false || value === null || value === undefined || value === "") {
        return "";
    }
    switch (field.type) {
        case "many2one":
            return nameOf(value);
        case "selection":
            return labelOf(record, name);
        case "date":
            return dayOf(value);
        case "float":
        case "monetary":
            return formatFloat(value, { digits: field.digits });
        default:
            return String(value);
    }
}

/** The first of `names` the row has a value for: an analytic account, or the
 *  name as the source system wrote it when no account matches. */
export function firstOf(record, names) {
    for (const name of [].concat(names)) {
        const value = textOf(record, name);
        if (value) {
            return { name, value };
        }
    }
    return { name: [].concat(names)[0], value: "" };
}

/** Which of the facts of a second line give way when the line is too long
 *  for the column, one true / false per fact: the long ones share the
 *  shortage, the short ones stay whole ("SHAMS" cut to "SHA..." says less
 *  and is no shorter). With no long one, the longest. */
const LONG_FACT = 14;
export function givingWay(texts) {
    const lengths = texts.map((text) => String(text || "").length);
    const most = Math.max(...lengths, 0);
    const some = lengths.some((length) => length > LONG_FACT);
    return lengths.map((length) => (some ? length > LONG_FACT : length === most));
}

// ---------------------------------------------------------------------------
// Date. options.weekday: the name of the day underneath (an attendance day
// is read as "Friday" before it is read as a date).
// ---------------------------------------------------------------------------
export class DateCell extends Component {
    static template = "KSW_report_kit.DateCell";
    static props = { ...standardFieldProps, weekday: { type: Boolean, optional: true } };

    get value() {
        return this.props.record.data[this.props.name];
    }

    get day() {
        return dayOf(this.value);
    }

    get weekday() {
        return this.props.weekday && this.value ? this.value.toFormat("cccc") : "";
    }
}

// ---------------------------------------------------------------------------
// Document: its number (a link to its own page), other fields underneath.
//   options.open  the method of the row that returns the document's action
//   options.when  the field that says there is a document to open
//   options.sub   the fields of the second line
// ---------------------------------------------------------------------------
export class DocumentCell extends Component {
    static template = "KSW_report_kit.DocumentCell";
    static props = {
        ...standardFieldProps,
        open: { type: String, optional: true },
        when: { type: String, optional: true },
        sub: { type: Array, optional: true },
    };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
    }

    get data() {
        return this.props.record.data;
    }

    get number() {
        return this.data[this.props.name] || "";
    }

    get openMethod() {
        return this.props.open;
    }

    get canOpen() {
        return Boolean(
            this.number && this.openMethod && (!this.props.when || this.data[this.props.when])
        );
    }

    get subs() {
        return (this.props.sub || [])
            .map((names) => firstOf(this.props.record, names).value)
            .filter(Boolean);
    }

    get hint() {
        return this.subs.join(" · ");
    }

    get longSubs() {
        return givingWay(this.subs);
    }

    async onOpen(ev) {
        // The row itself opens the side panel; the number goes to the document.
        ev.preventDefault();
        ev.stopPropagation();
        const action = await this.orm.call(this.props.record.resModel, this.openMethod, [
            [this.props.record.resId],
        ]);
        if (action) {
            await this.action.doAction(action);
        }
    }
}

// ---------------------------------------------------------------------------
// A value with other fields of the row underneath.
//   options.sub       the fields of the second line, each with its label; an
//                     entry may be a list, the first field with a value wins
//   options.fallback  the field to show when the column's own is empty
//   options.bare      the second line without the labels (the column's own
//                     title says what it is: "Driver / Vehicle")
//   options.wrap      a long name takes a second line instead of being cut
//                     (a review queue, where the name is what is decided on)
// ---------------------------------------------------------------------------
export class StackCell extends Component {
    static template = "KSW_report_kit.StackCell";
    static props = {
        ...standardFieldProps,
        sub: { type: Array, optional: true },
        fallback: { type: String, optional: true },
        bare: { type: Boolean, optional: true },
        wrap: { type: Boolean, optional: true },
    };

    // A long name may take a second line; what is under it stays under it.
    get wrapped() {
        return Boolean(this.props.wrap);
    }

    get main() {
        const names = this.props.fallback ? [this.props.name, this.props.fallback] : this.props.name;
        return firstOf(this.props.record, names).value;
    }

    get subs() {
        const record = this.props.record;
        return (this.props.sub || [])
            .map((names) => {
                const label = [].concat(names)[0];
                return {
                    name: label,
                    label:
                        !this.props.bare && record.fields[label] ? record.fields[label].string : "",
                    value: firstOf(record, names).value,
                };
            })
            .filter((sub) => sub.value);
    }

    get hint() {
        return this.subs
            .map((sub) => (sub.label ? `${sub.label}: ${sub.value}` : sub.value))
            .join(" · ");
    }

    get longSubs() {
        return givingWay(this.subs.map((sub) => sub.value));
    }
}

// ---------------------------------------------------------------------------
// Item: the name first, its code underneath (options.code, "item_code")
// ---------------------------------------------------------------------------
export class ItemCell extends Component {
    static template = "KSW_report_kit.ItemCell";
    static props = { ...standardFieldProps, code: { type: String, optional: true } };

    get code() {
        return textOf(this.props.record, this.props.code || "item_code");
    }

    get name() {
        const full = textOf(this.props.record, this.props.name);
        const prefix = `[${this.code}] `;
        return this.code && full.startsWith(prefix) ? full.slice(prefix.length) : full;
    }
}

// ---------------------------------------------------------------------------
// Quantity: empty when nothing moved, the unit under the figure
// (options.unit, "uom_id"). `bare`: the figure alone.
// ---------------------------------------------------------------------------
export class QuantityCell extends Component {
    static template = "KSW_report_kit.QuantityCell";
    static props = {
        ...standardFieldProps,
        bare: { type: Boolean, optional: true },
        unit: { type: String, optional: true },
    };

    get value() {
        return this.props.record.data[this.props.name];
    }

    get text() {
        const field = this.props.record.fields[this.props.name];
        if (!this.value) {
            return "";
        }
        return field.type === "integer"
            ? formatInteger(this.value)
            : formatFloat(this.value, { digits: field.digits });
    }

    get unit() {
        return this.props.bare ? "" : textOf(this.props.record, this.props.unit || "uom_id");
    }
}

// ---------------------------------------------------------------------------
// Hours: 7:48, empty when none. The totals of the column read the same way
// (the formatter registered under the widget's name, below).
// ---------------------------------------------------------------------------
export function hoursOf(value) {
    return value ? formatFloatTime(value, { noLeadingZeroHour: true }) : "";
}

export class HoursCell extends QuantityCell {
    get text() {
        return hoursOf(this.value);
    }
}

// ---------------------------------------------------------------------------
// Status: where the row stands, as a chip, and under it what it waits for or
// why ("Not Signed" over "3 days", "Held" over "1.2 km from the client").
//   options.tones  {value: "ok" | "warn" | "bad" | "info" | "muted"}
//   options.tone   a field of the row that names the tone instead
//   options.note   the text field of the second line
// ---------------------------------------------------------------------------
export class StatusCell extends Component {
    static template = "KSW_report_kit.StatusCell";
    static props = {
        ...standardFieldProps,
        tones: { type: Object, optional: true },
        tone: { type: String, optional: true },
        note: { type: String, optional: true },
    };

    get text() {
        return textOf(this.props.record, this.props.name);
    }

    get tone() {
        const record = this.props.record;
        const named = this.props.tone
            ? record.data[this.props.tone]
            : (this.props.tones || {})[record.data[this.props.name]];
        return named ? `is_${named}` : "is_muted";
    }

    get note() {
        return this.props.note ? textOf(this.props.record, this.props.note) : "";
    }
}

// ---------------------------------------------------------------------------
// Value: the amount, the unit price underneath. The currency is said once, by
// the totals; a row names it only when it is not the company's.
//   options.currency  the currency field ("currency_id"); a report in the
//                     company's currency only has none (or says False, where
//                     the model has a currency the list does not carry), and
//                     an amount of zero is then left empty
//   options.price     the unit price ("price_unit")
//   options.unit      the unit the price is for ("uom_id")
//   options.note      a text field of the row for the second line instead of
//                     the unit price: what the amount is for ("1 day")
// ---------------------------------------------------------------------------
export class AmountCell extends Component {
    static template = "KSW_report_kit.AmountCell";
    static props = {
        ...standardFieldProps,
        currency: { type: [String, Boolean], optional: true },
        price: { type: String, optional: true },
        unit: { type: String, optional: true },
        note: { type: String, optional: true },
    };

    get data() {
        return this.props.record.data;
    }

    get note() {
        return this.props.note ? textOf(this.props.record, this.props.note) : "";
    }

    get currencyField() {
        if (this.props.currency === false) {
            return false;
        }
        const name = this.props.currency || "currency_id";
        return name in this.props.record.fields ? name : false;
    }

    get currencyId() {
        return this.currencyField ? idOf(this.data[this.currencyField]) : false;
    }

    get amount() {
        const value = this.data[this.props.name];
        if (!this.currencyField) {
            return value ? formatFloat(value, { digits: [16, 2] }) : "";
        }
        if (!this.currencyId) {
            return "";
        }
        const foreign = this.currencyId !== user.activeCompany.currency_id;
        return formatCurrency(value, this.currencyId, { noSymbol: !foreign });
    }

    get price() {
        const name = this.props.price || "price_unit";
        const value = this.data[name];
        if (!this.amount || !value || this.props.note) {
            return "";
        }
        return formatFloat(value, { digits: this.props.record.fields[name].digits || [16, 2] });
    }

    get unit() {
        return textOf(this.props.record, this.props.unit || "uom_id");
    }
}

// Column widths. The compact columns (date, quantities, value) have one fixed
// width; the text columns have a minimum only and share what is left. Do not
// give a column a [min, max] range: Odoo's width computation (computeWidths in
// column_width_hook.js) counts a column that reached its maximum once per pass,
// so two ranged columns filling up in different passes leave the table wider
// than the page.
//
// A report's columns must fit a 1366 px screen in English and in Arabic, and
// a long list has a scrollbar: 1351 px. A column takes its width here plus
// 9 px, the date 108 or 122 by language, and the list adds 72 px of its own
// (the tick box and the column chooser). A heading longer than its column
// wraps and makes the whole heading row taller: check the Arabic ones.
//
// A report whose columns are narrower or wider than these says so in the
// view, options="{'width': 88}" (fixed) or "{'width': [120]}" (a minimum).
const widthOr = (width) => ({ options }) => (options && options.width) || width;

/** The room the longest date of the year takes in the session's language,
 *  measured once in the list's own font: "30 Sept 2026" is 106 px, the same
 *  day in Arabic (months are never shortened) 120 px. A fixed width was either
 *  too narrow for one language or wasted on the other. */
let dateWidth = 0;
function widestDate() {
    if (!dateWidth) {
        const probe = document.createElement("span");
        probe.style.cssText = "position:absolute;visibility:hidden;white-space:nowrap";
        (document.querySelector(".o_ksw_rk .o_list_renderer") || document.body).appendChild(probe);
        let widest = 0;
        for (let month = 1; month <= 12; month++) {
            probe.textContent = dayOf(luxon.DateTime.local(2026, month, 30));
            widest = Math.max(widest, probe.getBoundingClientRect().width);
        }
        probe.remove();
        if (!widest) {
            return 120;
        }
        dateWidth = Math.ceil(widest) + 2;
    }
    return dateWidth;
}

/** The width a report page gives its date column: the widest day of the
 *  session's language plus the cell's padding. "26 August 2026" in Arabic was
 *  cut in a column sized for "26 Aug 2026". */
export function dateColumnWidth(padding = 16) {
    return widestDate() + padding;
}

const fields = registry.category("fields");
fields.add("ksw_rk_date", {
    component: DateCell,
    supportedTypes: ["date"],
    listViewWidth: widestDate,
    extractProps: ({ options }) => ({ weekday: Boolean(options.weekday) }),
});
fields.add("ksw_rk_document", {
    component: DocumentCell,
    supportedTypes: ["char"],
    listViewWidth: widthOr([150]),
    extractProps: ({ options }) => ({ open: options.open, when: options.when, sub: options.sub }),
});
fields.add("ksw_rk_stack", {
    component: StackCell,
    supportedTypes: ["many2one", "char", "selection"],
    listViewWidth: widthOr([150]),
    extractProps: ({ options }) => ({
        sub: options.sub,
        fallback: options.fallback,
        bare: Boolean(options.bare),
        wrap: Boolean(options.wrap),
    }),
});
fields.add("ksw_rk_item", {
    component: ItemCell,
    supportedTypes: ["many2one", "char"],
    listViewWidth: widthOr([144]),
    extractProps: ({ options }) => ({ code: options.code }),
});
fields.add("ksw_rk_qty", {
    component: QuantityCell,
    supportedTypes: ["float"],
    listViewWidth: widthOr(88),
    extractProps: ({ options }) => ({ unit: options.unit }),
});
// A figure that is empty when zero, with nothing under it (a count, a factor).
fields.add("ksw_rk_number", {
    component: QuantityCell,
    supportedTypes: ["float", "integer"],
    listViewWidth: widthOr(80),
    extractProps: () => ({ bare: true }),
});
// Hours as 7:48, on the rows and in the totals of the column.
fields.add("ksw_rk_hours", {
    component: HoursCell,
    supportedTypes: ["float"],
    listViewWidth: widthOr(80),
    extractProps: () => ({ bare: true }),
});
registry.category("formatters").add("ksw_rk_hours", hoursOf);
fields.add("ksw_rk_status", {
    component: StatusCell,
    supportedTypes: ["selection", "char"],
    listViewWidth: widthOr(140),
    extractProps: ({ options }) => ({
        tones: options.tones,
        tone: options.tone,
        note: options.note,
    }),
});
fields.add("ksw_rk_amount", {
    component: AmountCell,
    supportedTypes: ["monetary", "float"],
    listViewWidth: widthOr(132),
    extractProps: ({ options }) => ({
        currency: options.currency,
        price: options.price,
        unit: options.unit,
        note: options.note,
    }),
});
