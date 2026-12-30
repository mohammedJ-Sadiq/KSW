import base64
import io
import zipfile

from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.addons.KSW_form_guide import at_field

try:
    import openpyxl
except ImportError:
    openpyxl = None

EXPORT_MODES = [
    ('all_excel', 'All banks – Excel files'),
    ('all_txt', 'All banks – Text files'),
    ('specific_excel', 'Specific bank – Excel'),
    ('specific_txt', 'Specific bank – Text file'),
    ('journal_entry', 'Journal entries – BAS import file'),
]


class BankFileExportWizard(models.TransientModel):
    _name = 'ksw.bank.file.export.wizard'
    _description = 'Unified Bank File Export Wizard'

    payslip_run_id = fields.Many2one(
        'hr.payslip.run', string='Payslip Batch',
        required=True, readonly=True,
    )
    export_mode = fields.Selection(
        EXPORT_MODES,
        string='Export Mode',
        required=True,
        default='all_excel',
    )
    bank_account_id = fields.Many2one(
        'res.partner.bank',
        string='Bank Account',
        domain="[('x_file_type', '!=', False),"
               " ('partner_id', '=', company_partner_id)]",
    )
    company_partner_id = fields.Many2one(
        'res.partner',
        compute='_compute_company_partner_id',
    )
    # Changes held back by the bank freeze (models/payslip_bank_freeze.py):
    # shown before exporting again, and acknowledged, because this file
    # will NOT carry them.
    pending_change_count = fields.Integer(
        compute='_compute_pending_changes')
    pending_change_summary = fields.Text(
        compute='_compute_pending_changes')
    confirm_pending = fields.Boolean(
        string='Export without the pending changes')

    # Who is not paid with this transfer (models/payslip_postponed.py). The
    # list IS the state: it opens with the payslips postponed now, and
    # Export postpones what was added and resumes what was removed. An
    # editable stored compute, not a default: a dialog created without the
    # list (the off-cycle file, a test) must keep what is postponed.
    unpaid_slip_ids = fields.Many2many(
        'hr.payslip', 'ksw_bank_export_unpaid_slip_rel',
        compute='_compute_unpaid_slip_ids')
    postponed_slip_ids = fields.Many2many(
        'hr.payslip', 'ksw_bank_export_postponed_slip_rel',
        string='Postponed Payments',
        compute='_compute_postponed_slip_ids', store=True, readonly=False,
        domain="[('id', 'in', unpaid_slip_ids)]",
        help='Payslips left out of this bank file and of Mark As Done. The '
             'salary stays owed; remove a payslip from the list to pay it '
             'with the next file.')
    has_new_postponement = fields.Boolean(
        compute='_compute_new_postponement')
    sent_new_names = fields.Char(compute='_compute_new_postponement')
    postpone_reason = fields.Char(
        string='Why Postponed',
        help='Recorded on each payslip added to the list now.')
    confirm_not_paid = fields.Boolean(
        string='The bank did not pay these payslips')
    can_postpone = fields.Boolean(compute='_compute_can_postpone')

    @api.depends('payslip_run_id')
    def _compute_unpaid_slip_ids(self):
        for wiz in self:
            wiz.unpaid_slip_ids = wiz.payslip_run_id.slip_ids.filtered(
                lambda s: s.state not in ('done', 'cancel'))

    @api.depends('payslip_run_id')
    def _compute_postponed_slip_ids(self):
        for wiz in self:
            wiz.postponed_slip_ids = (
                wiz.payslip_run_id._ksw_postponed_slips()
                if wiz.payslip_run_id else False)

    @api.depends('postponed_slip_ids')
    def _compute_new_postponement(self):
        for wiz in self:
            # _origin: in the dialog the list holds NewIds (pitfall 406).
            new = wiz.postponed_slip_ids._origin.sudo().filtered(
                lambda s: not s.x_payment_postponed)
            sent = new.filtered(lambda s: s._ksw_is_bank_frozen())
            wiz.has_new_postponement = bool(new)
            wiz.sent_new_names = ', '.join(
                sent.mapped('employee_id.name')) or False

    @api.depends_context('uid')
    def _compute_can_postpone(self):
        self.can_postpone = self.env.user.has_group(
            'om_hr_payroll.group_hr_payroll_manager')

    @api.depends('payslip_run_id')
    def _compute_pending_changes(self):
        for wiz in self:
            pending = wiz.payslip_run_id._ksw_pending_changes()
            wiz.pending_change_count = len(pending)
            wiz.pending_change_summary = '\n'.join(
                '%s: %s → %s' % (p.employee_id.name,
                                 '{:,.2f}'.format(p.net_current),
                                 '{:,.2f}'.format(p.net_after))
                for p in pending)

    @api.depends('payslip_run_id')
    def _compute_company_partner_id(self):
        for rec in self:
            rec.company_partner_id = rec.env.company.partner_id
    value_date = fields.Date(
        string='Value Date',
        default=fields.Date.context_today,
        help='Payment value date for the WPS text file header.',
    )

    # Import operation codes from the Kawthar wizard module
    operation_code = fields.Selection(
        selection='_get_operation_codes',
        string='Kawthar Operation',
        default='2',
        help='Operation type for Kawthar payroll card files.',
    )

    @api.model
    def _get_operation_codes(self):
        from .kawthar_file_wizard import OPERATION_CODES
        return OPERATION_CODES

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _group_and_validate(self, require_type=None):
        """Group slips by bank and validate.

        :param require_type: if set, filter to banks with this x_file_type
        :returns: dict {res.partner.bank: hr.payslip recordset}
        """
        batch = self.payslip_run_id
        if not batch.slip_ids:
            raise UserError(_('No payslips in this batch to export.'))

        groups = batch._group_slips_by_bank_account()

        # A file is a payment instruction: once part of the batch is
        # confirmed or postponed it carries the rest only, never again a
        # payslip already paid. The postponed stay in the Excel, in amber
        # with the reason, and in no text file. A batch with nothing left
        # to pay exports as it always did: a copy of what was paid.
        payable = batch._ksw_payable_now()
        held = batch._ksw_postponed_slips()
        confirmed = batch.slip_ids.filtered(lambda s: s.state == 'done')
        if payable and (held or confirmed):
            groups = {bank: slips - confirmed
                      for bank, slips in groups.items() if slips & payable}
        elif held and not payable:
            raise UserError(_(
                'Nothing is left to transfer: the %(count)s payslip(s) not '
                'paid yet are postponed (%(names)s). Take off Postponed '
                'Payments the ones to pay now.',
                count=len(held), names=batch.x_postponed_names))

        # Check for employees without any bank
        no_bank = groups.pop(self.env['res.partner.bank'], None)
        if no_bank and payable and (held or confirmed):
            no_bank &= payable
        if no_bank:
            names = ', '.join(no_bank.mapped('employee_id.name'))
            raise UserError(_(
                'The following employees have no Salary Paying Bank Account '
                'set (and no fallback on the batch):\n%s', names,
            ) + '\n' + _(
                'Set the account, or add them to Postponed Payments to pay '
                'the others now.'))

        # Validate every bank account has x_file_type configured
        no_type = [
            b for b in groups
            if not b.x_file_type
        ]
        if no_type:
            names = ', '.join(b.acc_number or b.bank_id.name or str(b.id)
                              for b in no_type)
            raise UserError(_(
                'The following bank accounts have no Payroll File Type set. '
                'Please configure it on each bank account:\n%s', names,
            ))

        # Filter by type if requested
        if require_type:
            groups = {b: s for b, s in groups.items()
                      if b.x_file_type == require_type}

        return groups

    def _make_wps_excel(self, bank, slips):
        """Generate a WPS Excel workbook (summary + bank sheet) as bytes."""
        if not openpyxl:
            raise UserError(_('The openpyxl library is required.'))
        batch = self.payslip_run_id
        wb = openpyxl.Workbook()
        batch._fill_payroll_summary_sheet(wb, slips, file_type='wps')
        batch._fill_wps_sheet(wb, bank, slips)
        if 'Sheet' in wb.sheetnames and len(wb.sheetnames) > 1:
            del wb['Sheet']
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def _make_wps_txt(self, bank, slips):
        """Generate a WPS text file as bytes."""
        wps_wiz = self.env['ksw.wps.file.wizard'].new({
            'payslip_run_id': self.payslip_run_id.id,
            'value_date': self.value_date,
        })
        content = wps_wiz._build_wps_text(bank, slips)
        return content.encode('utf-8')

    def _make_kawthar_excel(self, slips):
        """Generate a Kawthar Excel workbook as bytes."""
        if not openpyxl:
            raise UserError(_('The openpyxl library is required.'))
        kaw_wiz = self.env['ksw.kawthar.file.wizard'].new({
            'payslip_run_id': self.payslip_run_id.id,
            'operation_code': self.operation_code or '2',
        })
        batch = self.payslip_run_id
        wb = openpyxl.Workbook()
        # Every payslip is written; rows the text file drops are colour-coded.
        batch._fill_payroll_summary_sheet(wb, slips, file_type='kawthar')
        kaw_wiz._fill_kawthar_sheet(wb, slips)
        if 'Sheet' in wb.sheetnames and len(wb.sheetnames) > 1:
            del wb['Sheet']
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def _make_kawthar_txt(self, bank, slips):
        """Generate a Kawthar text file as bytes."""
        kaw_wiz = self.env['ksw.kawthar.file.wizard'].new({
            'payslip_run_id': self.payslip_run_id.id,
            'operation_code': self.operation_code or '2',
        })
        content = kaw_wiz._build_kawthar_text(bank, slips, self.value_date)
        return content.encode('utf-8')

    def _bank_label(self, bank):
        """Short label for a bank account, safe for filenames."""
        label = (bank.acc_number or bank.bank_id.name or str(bank.id))
        return label.replace(' ', '_').replace('/', '-')

    def _batch_label(self):
        return self.payslip_run_id.name.replace(' ', '_').replace('/', '-')

    def _bundle_and_download(self, files):
        """Create attachment(s) and return download action.

        :param files: list of (filename, bytes) tuples
        """
        batch = self.payslip_run_id
        if not files:
            raise UserError(_('No files were generated.'))

        if len(files) == 1:
            fname, data = files[0]
            mimetype = (
                'text/plain' if fname.endswith('.txt')
                else 'application/vnd.openxmlformats-officedocument'
                     '.spreadsheetml.sheet'
            )
            att = self.env['ir.attachment'].create({
                'name': fname,
                'type': 'binary',
                'datas': base64.b64encode(data),
                'mimetype': mimetype,
                'res_model': batch._name,
                'res_id': batch.id,
            })
        else:
            # Bundle into a zip
            zip_buf = io.BytesIO()
            with zipfile.ZipFile(zip_buf, 'w',
                                 zipfile.ZIP_DEFLATED) as zf:
                for fname, data in files:
                    zf.writestr(fname, data)
            zip_name = 'BankFiles_%s.zip' % self._batch_label()
            att = self.env['ir.attachment'].create({
                'name': zip_name,
                'type': 'binary',
                'datas': base64.b64encode(zip_buf.getvalue()),
                'mimetype': 'application/zip',
                'res_model': batch._name,
                'res_id': batch.id,
            })

        return {
            'type': 'ir.actions.act_url',
            'url': '/web/content/%s?download=true' % att.id,
            'target': 'new',
        }

    # ------------------------------------------------------------------
    # Main action
    # ------------------------------------------------------------------

    def action_export(self):
        """Generate and download bank files based on the selected mode."""
        self.ensure_one()
        # The BAS journal books every payslip's right, whoever is paid
        # when: a postponement is about the bank file only.
        if self.export_mode != 'journal_entry' and self._sync_postponements():
            if not self.payslip_run_id._ksw_payable_now():
                # Everyone still unpaid is now postponed: the list is saved
                # and there is no file to make. (Raising here would roll
                # the list back, and it could never be saved.)
                return {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'type': 'warning',
                        'title': _('Payments postponed'),
                        'message': _(
                            'No bank file was made: every payslip not paid '
                            'yet is postponed.'),
                        'next': {'type': 'ir.actions.act_window_close'},
                    },
                }
        if self.export_mode in ('all_txt', 'specific_txt'):
            # Days paid in advance last month are settled on these payslips.
            self.payslip_run_id._ksw_check_advance_settled()
        if self.payslip_run_id._ksw_pending_changes() \
                and not self.confirm_pending:
            raise at_field(UserError(_(
                'This batch has changes waiting behind the bank freeze, and '
                'this file will not include them:\n%(rows)s\n\nApply them '
                'first (Pending Changes on the batch), or tick "Export '
                'without the pending changes".',
                rows=self.pending_change_summary)), self, 'confirm_pending')
        # A vacation / EOS approved after generation leaves a slip the batch
        # would no longer generate; it must not reach the file.
        self.payslip_run_id._ksw_drop_superseded_slips()
        mode = self.export_mode
        handler = {
            'all_excel': self._export_all_excel,
            'all_txt': self._export_all_txt,
            'specific_excel': self._export_specific_excel,
            'specific_txt': self._export_specific_txt,
            'journal_entry': self._export_journal_entry,
        }
        result = handler[mode]()
        # Only once the file exists: from here its figures are a payment.
        self.payslip_run_id._ksw_stamp_bank_export(self._exported_slips())
        return result

    def _exported_slips(self):
        """The payslips the file just generated carries (by paying account).

        Only the text files freeze: they are what is uploaded to the bank.
        An Excel export is a review copy, and the journal entry is a
        posting, so neither freezes anything.
        """
        Payslip = self.env['hr.payslip']
        if self.export_mode not in ('all_txt', 'specific_txt'):
            return Payslip
        groups = self.payslip_run_id._group_slips_by_bank_account()
        groups.pop(self.env['res.partner.bank'], None)
        if self.export_mode == 'specific_txt':
            slips = groups.get(self.bank_account_id, Payslip)
        else:
            slips = Payslip.concat(*groups.values()) if groups else Payslip
        # A postponed payslip is in no text file, so it is not frozen.
        return slips.filtered(lambda s: not s._ksw_is_postponed())

    def _sync_postponements(self):
        """Bring the payslips in step with the list in the dialog.
        Returns whether anything changed."""
        self.ensure_one()
        run = self.payslip_run_id
        Payslip = self.env['hr.payslip']
        current = Payslip.browse(run._ksw_postponed_slips().ids)
        wanted = Payslip.browse(self.postponed_slip_ids._origin.ids)
        outside = wanted.sudo().filtered(
            lambda s: s.payslip_run_id != run.sudo())
        if outside:
            raise UserError(_(
                'These payslips are not in this batch: %s',
                ', '.join(outside.mapped('employee_id.name'))))
        to_postpone, to_resume = wanted - current, current - wanted
        if to_postpone:
            if not (self.postpone_reason or '').strip():
                raise at_field(UserError(_(
                    'Say why these payments are postponed.')), self,
                    'postpone_reason')
            sent = to_postpone.sudo().filtered(
                lambda s: s._ksw_is_bank_frozen())
            if sent and not self.confirm_not_paid:
                raise at_field(UserError(_(
                    'These payslips already left in a bank text file: '
                    '%(names)s.\nPostponing them says the bank did not pay '
                    'them. Confirm it, and make sure the file you upload '
                    'does not carry them.',
                    names=', '.join(sent.mapped('employee_id.name')))),
                    self, 'confirm_not_paid')
            run._ksw_postpone_slips(
                to_postpone, self.postpone_reason,
                confirm_not_paid=self.confirm_not_paid)
        if to_resume:
            run._ksw_resume_slips(to_resume)
        return bool(to_postpone or to_resume)

    def _no_slips_error(self, bank):
        batch = self.payslip_run_id
        mine = batch._group_slips_by_bank_account().get(bank)
        if mine and batch._ksw_payable_now():
            return UserError(_(
                'Nothing is left to pay from this account: its payslips are '
                'confirmed as paid or postponed.'))
        return UserError(_(
            'No payslips are assigned to the selected bank account.'))

    def _export_journal_entry(self):
        """The batch as one BAS journal entry, ready to import.

        No bank grouping: the entry is the month's posting, not a payment
        instruction, so it covers every payslip the batch still pays
        whichever bank the money leaves from.
        """
        batch = self.payslip_run_id
        data = batch._bas_journal_workbook()
        return self._bundle_and_download(
            [('JournalEntry_%s.xlsx' % self._batch_label(), data)])

    # -- Mode handlers -----------------------------------------------------

    def _export_all_excel(self):
        groups = self._group_and_validate()
        files = []
        bl = self._batch_label()
        for bank, slips in groups.items():
            label = self._bank_label(bank)
            if bank.x_file_type == 'wps':
                data = self._make_wps_excel(bank, slips)
                files.append(('WPS_%s_%s.xlsx' % (bl, label), data))
            elif bank.x_file_type == 'kawthar':
                data = self._make_kawthar_excel(slips)
                files.append(('Kawthar_%s_%s.xlsx' % (bl, label), data))
        if not files:
            raise UserError(_('No Excel files could be generated.'))
        return self._bundle_and_download(files)

    def _export_all_txt(self):
        groups = self._group_and_validate()
        if not self.value_date:
            raise at_field(UserError(_('Please set a Value Date for the text file.')), self, 'value_date')
        files = []
        bl = self._batch_label()
        vd = self.value_date.strftime('%Y%m%d')
        for bank, slips in groups.items():
            label = self._bank_label(bank)
            if bank.x_file_type == 'wps':
                data = self._make_wps_txt(bank, slips)
                files.append(('WPS_%s_%s_%s.txt' % (bl, label, vd), data))
            elif bank.x_file_type == 'kawthar':
                data = self._make_kawthar_txt(bank, slips)
                files.append(('Kawthar_%s_%s_%s.txt' % (bl, label, vd), data))
        if not files:
            raise UserError(_('No text files could be generated.'))
        return self._bundle_and_download(files)

    def _export_specific_excel(self):
        if not self.bank_account_id:
            raise at_field(UserError(_('Please select a bank account.')), self, 'bank_account_id')
        bank = self.bank_account_id
        if not bank.x_file_type:
            raise at_field(UserError(_(
                'The selected bank account has no Payroll File Type set.')), bank, 'x_file_type')
        groups = self._group_and_validate()
        slips = groups.get(bank)
        if not slips:
            raise self._no_slips_error(bank)
        bl = self._batch_label()
        label = self._bank_label(bank)
        if bank.x_file_type == 'wps':
            data = self._make_wps_excel(bank, slips)
            fname = 'WPS_%s_%s.xlsx' % (bl, label)
        elif bank.x_file_type == 'kawthar':
            data = self._make_kawthar_excel(slips)
            fname = 'Kawthar_%s_%s.xlsx' % (bl, label)
        else:
            raise UserError(_('Unsupported file type: %s', bank.x_file_type))
        return self._bundle_and_download([(fname, data)])

    def _export_specific_txt(self):
        if not self.bank_account_id:
            raise at_field(UserError(_('Please select a bank account.')), self, 'bank_account_id')
        bank = self.bank_account_id
        if not bank.x_file_type:
            raise at_field(UserError(_(
                'The selected bank account has no Payroll File Type set.')), bank, 'x_file_type')
        if not self.value_date:
            raise at_field(UserError(_('Please set a Value Date for the text file.')), self, 'value_date')
        groups = self._group_and_validate()
        slips = groups.get(bank)
        if not slips:
            raise self._no_slips_error(bank)
        bl = self._batch_label()
        label = self._bank_label(bank)
        vd = self.value_date.strftime('%Y%m%d')
        if bank.x_file_type == 'wps':
            data = self._make_wps_txt(bank, slips)
            fname = 'WPS_%s_%s_%s.txt' % (bl, label, vd)
        elif bank.x_file_type == 'kawthar':
            data = self._make_kawthar_txt(bank, slips)
            fname = 'Kawthar_%s_%s_%s.txt' % (bl, label, vd)
        else:
            raise UserError(_('Unsupported file type: %s', bank.x_file_type))
        return self._bundle_and_download([(fname, data)])
