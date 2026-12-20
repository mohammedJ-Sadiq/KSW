from dateutil.relativedelta import relativedelta
from markupsafe import Markup

from odoo import _, fields, models

DEDUCTION_READERS = ('KSW_deduction.group_acc_data_entry,KSW_deduction.group_deduction_officer,'
                     'KSW_deduction.group_deduction_manager,KSW_deduction.group_installment_edit')


class KswVehicleInspection(models.Model):
    _inherit = 'ksw.vehicle.inspection'

    # Only the deduction roles read deductions: anyone else opening the
    # inspection (a department supervisor) must not get the field at all.
    deduction_id = fields.Many2one('ksw.deduction', string='Spare Parts Deduction', readonly=True, copy=False,
                                   groups=DEDUCTION_READERS)

    def _ksw_charge(self):
        """Any vehicle but an Isuzu: the valued damage becomes a draft
        Spare Parts deduction, for Accounting Data Entry to review and
        submit through the usual deduction steps."""
        res = super()._ksw_charge()
        for inspection in self.sudo().filtered(lambda i: i.charge_kind == 'deduction' and not i.deduction_id):
            deduction = self.env['ksw.deduction'].sudo().create({
                'employee_id': inspection.charge_employee_id.id,
                'type_id': self.env.ref('KSW_vehicle_custody_deduction.type_spare_parts').id,
                'amount': inspection.total_value,
                'installments': 1,
                'start_month': fields.Date.context_today(self).replace(day=1) + relativedelta(months=1),
                'reason': _('Vehicle inspection %(i)s, %(v)s (%(h)s)', i=inspection.name,
                            v=inspection.vehicle_id.name, h=inspection.workshop_request_id.name or inspection.handover_id.name),
                'description': '\n'.join('%s: %s' % (line.name, '{:,.2f}'.format(line.value))
                                         for line in inspection.line_ids if line.value),
            })
            inspection.deduction_id = deduction
            group = self.env.ref('KSW_deduction.group_acc_data_entry', raise_if_not_found=False)
            technical = self.env.ref('base.user_admin') | self.env.ref('base.user_root')
            users = (group.all_user_ids.filtered(lambda u: u.active and not u.share) - technical) if group else []
            for user in users:
                deduction.activity_schedule('mail.mail_activity_data_todo', user_id=user.id,
                                            summary=_('Review and submit: %s', inspection.vehicle_id.name))
            inspection.message_post(body=Markup(_('Spare parts deduction <b>%(d)s</b> drafted for %(e)s: %(t)s.')) % {
                'd': deduction.name, 'e': inspection.charge_employee_id.name,
                't': '{:,.2f}'.format(inspection.total_value)}, subtype_xmlid='mail.mt_note')
        return res

    def action_open_deduction(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'ksw.deduction', 'res_id': self.deduction_id.id,
                'view_mode': 'form'}
