"""Outcome sentences (KSW Mobile Blueprint, Dec 2026) for the chains this module
already depends on. The waiting row, My requests and the push print them."""
from odoo import _, models
from odoo.tools import format_date, formatLang


class KswDeduction(models.Model):
    _inherit = 'ksw.deduction'

    def _ksw_has_outcome(self):
        return True

    def _ksw_outcome(self):
        """"Loan 6,000 SAR · 12 × 500 SAR from Feb 2027", or "Gov. Penalty 300 SAR"."""
        self.ensure_one()
        amount = formatLang(self.env, self.amount, currency_obj=self.currency_id)
        if self.installments and self.installments > 1:
            plan = _('%(n)s × %(each)s from %(month)s',
                     n=self.installments,
                     each=formatLang(self.env, self.installment_amount, currency_obj=self.currency_id),
                     month=format_date(self.env, self.start_month, date_format='MMM y') if self.start_month else '')
            return ' · '.join(p for p in (self.type_id.name, amount, plan) if p)
        return ' · '.join(p for p in (self.type_id.name, amount) if p)

    def _ksw_todo_subtitle(self):
        """A loan stays `draft` through its whole approval chain: say the step it
        waits at ("Pending DM Approval"), not "Draft"."""
        self.ensure_one()
        field = self._fields.get('approval_state')
        if field and self.state == 'draft' and self.approval_state:
            return dict(field._description_selection(self.env)).get(self.approval_state, '')
        return super()._ksw_todo_subtitle()

    def _ksw_request_kind(self):
        """My requests lists loans only: "Loan", not the model's name."""
        return _('Loan') if self.is_loan else super()._ksw_request_kind()


class KswPaySubmission(models.Model):
    _inherit = 'ksw.pay.submission'

    def _ksw_has_outcome(self):
        return True

    def _ksw_outcome(self):
        """"Workshop · Nov 2026 · 48,200 SAR"."""
        self.ensure_one()
        month = format_date(self.env, self.period, date_format='MMM y') if self.period else ''
        return ' · '.join(p for p in (
            self.department_id.name, month,
            formatLang(self.env, self.total_amount, currency_obj=self.currency_id or self.env.company.currency_id)) if p)


class MailThread(models.AbstractModel):
    _inherit = 'mail.thread'

    def _notify_by_web_push_prepare_payload(self, message, msg_vals=False, force_record_name=False):
        """The push says what is being decided ("Train Employee: Annual Vacation
        · 13 days · …"), not only the record's name; the message stays below."""
        payload = super()._notify_by_web_push_prepare_payload(
            message, msg_vals=msg_vals, force_record_name=force_record_name)
        if len(self) == 1 and self.id and self._ksw_has_outcome():
            try:
                row = self.sudo()._ksw_todo_row()
            except Exception:  # noqa: BLE001 - a push never fails over its wording
                return payload
            title = ': '.join(p for p in (row['title'], row['subtitle']) if p)
            if title:
                payload['title'] = title
        return payload
