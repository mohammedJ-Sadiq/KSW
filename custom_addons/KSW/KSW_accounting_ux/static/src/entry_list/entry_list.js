/** The invoice lists (Invoices, Credit Notes, Debit Notes, Bills, Refunds)
 *  on the report kit: figures above the list, two-line columns that fit the
 *  page, the document opened beside the list.
 *
 *  Odoo's own invoice list (js_class="account_tree") is a list with three
 *  things of its own, and this one keeps them: the Upload button, the extra
 *  entries of the Print menu, and the warning a deletion gives about the
 *  numbers it leaves a gap in. Its drop zone (a file dragged onto the list)
 *  is not carried over: Upload does the same.
 *
 *  Use: js_class="ksw_entry_list" on an account.move <list>.
 */
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { deleteConfirmationMessage } from "@web/core/confirmation_dialog/confirmation_dialog";
import { AccountFileUploader } from "@account/components/account_file_uploader/account_file_uploader";
import { DocumentFileUploader } from "@account/components/document_file_uploader/document_file_uploader";
import { ReportListController, reportListView } from "@KSW_report_kit/kit/report_list";

export class EntryListController extends ReportListController {
    static components = {
        ...ReportListController.components,
        DocumentFileUploader,
        AccountFileUploader,
    };

    setup() {
        super.setup();
        this.orm = useService("orm");
        this.account_move_service = useService("account_move");
        this.showUploadButton =
            this.props.context.default_move_type !== "entry" || "active_id" in this.props.context;
    }

    get actionMenuProps() {
        const actionMenuProps = {
            ...super.actionMenuProps,
            printDropdownTitle: _t("Print"),
        };
        if (this.props.resModel === "account.move") {
            actionMenuProps.loadExtraPrintItems = this.loadExtraPrintItems.bind(this);
        }
        return actionMenuProps;
    }

    async loadExtraPrintItems() {
        if (this.actionMenuProps.resModel === "account.move") {
            return this.orm.call("account.move", "get_extra_print_items", [
                this.actionMenuProps.getActiveIds(),
            ]);
        }
        return [];
    }

    async onDeleteSelectedRecords() {
        const deleteConfirmationDialogProps = this.deleteConfirmationDialogProps;
        const selectedResIds = await this.model.root.getResIds(true);
        if (this.props.resModel === "account.move") {
            let body = deleteConfirmationMessage;
            if (this.model.root.isDomainSelected || this.model.root.selection.length > 1) {
                body = _t("Are you sure you want to delete these records?");
            }
            deleteConfirmationDialogProps.body = await this.account_move_service.getDeletionDialogBody(
                body,
                selectedResIds
            );
        }
        this.deleteRecordsWithConfirmation(deleteConfirmationDialogProps);
    }
}

export const entryListView = {
    ...reportListView,
    Controller: EntryListController,
    buttonTemplate: "account.AccountMoveListView.Buttons",
};

registry.category("views").add("ksw_entry_list", entryListView);
