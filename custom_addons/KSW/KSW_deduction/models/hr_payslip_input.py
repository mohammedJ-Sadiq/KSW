import re

from odoo import api, fields, models

# KSW_DED_<installment id>: collected by this payslip. KSW_DEDP_<installment
# id>: already collected by the payslip a revision replaces.
_DEDUCTION_CODE = re.compile(r'^KSW_DEDP?_(\d+)$')
# The reference our own labels carry: "Internal Penalty [PE00328] inst 1/1".
_DEDUCTION_REF = re.compile(r'\[([^\]]+)\]')


class HrPayslipInput(models.Model):
    """Carry the *uncollected* half of a KSW deduction input.

    On an ordinary monthly payslip a pending installment the salary cannot
    afford is simply capped down (`hr.payslip._ksw_apply_deduction_priority`)
    and the shortfall is invisible.  On a vacation / EOS payslip the whole
    obligation must stay on the document so the accountant sees the real
    picture, even when that drives the NET negative — so the input keeps its
    FULL amount and the part the pay could not absorb is recorded here.

    `amount - x_ksw_uncollected` is what `_sync_deductions_on_done` settles
    as paid; the remainder stays pending and rolls into a later payroll run.
    Default 0.0 means "everything shown was collected", which is exactly the
    right reading for every payslip computed before this field existed.
    """
    _inherit = 'hr.payslip.input'

    x_ksw_uncollected = fields.Float(
        string='Not Collected',
        digits=(16, 2),
        default=0.0,
        copy=False,
        help='Part of this installment the payslip could not afford. It is '
             'shown on the payslip for visibility but is NOT settled as '
             'paid — the installment stays pending for this amount and is '
             'collected by a later payroll run.',
    )

    x_deduction_id = fields.Many2one(
        'ksw.deduction',
        string='Deduction',
        compute='_compute_x_deduction_id',
        help='The loan, penalty or advance this line collects. Press it to '
             'open the deduction.',
    )

    @api.depends_context('uid')
    @api.depends('code', 'name', 'payslip_id.employee_id')
    def _compute_x_deduction_id(self):
        """The deduction behind the line, only for a user who may open it.

        A payslip is read by more people than a deduction is (an indirect
        manager, the read-only Payroll Reviewer), so the link stays empty for
        them instead of leading to an access error.
        """
        Line = self.env['ksw.deduction.line'].sudo()
        Deduction = self.env['ksw.deduction']
        line_ids = {}
        for inp in self:
            match = _DEDUCTION_CODE.match(inp.code or '')
            if match:
                line_ids[inp] = int(match.group(1))
        lines = {l.id: l for l in Line.browse(set(line_ids.values())).exists()}
        found = {}
        for inp, line_id in line_ids.items():
            employee = inp.payslip_id.employee_id
            if line_id in lines:
                found[inp] = lines[line_id].deduction_id.id
                continue
            # A reschedule replaces the installments, so an older payslip can
            # name one that is gone. Its deduction is still there.
            ref = _DEDUCTION_REF.search(inp.name or '')
            if ref and employee:
                found[inp] = Deduction.sudo().search([
                    ('name', '=', ref.group(1)),
                    ('employee_id', '=', employee.id),
                ], limit=1).id
        readable = set(Deduction.browse(
            {ded_id for ded_id in found.values() if ded_id}
        )._filtered_access('read').ids)
        for inp in self:
            ded_id = found.get(inp)
            inp.x_deduction_id = ded_id if ded_id in readable else False
