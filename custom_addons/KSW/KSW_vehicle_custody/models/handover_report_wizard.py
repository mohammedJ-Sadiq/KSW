from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.addons.KSW_form_guide import at_field


class KswVehicleHandoverReportWizard(models.TransientModel):
    """HR's check of the handovers done between two dates (user, 2026-12-06):
    who handed which vehicle to whom, and whether logisti.sa and TAMM were
    updated."""
    _name = 'ksw.vehicle.handover.report.wizard'
    _description = 'Vehicle Handover Report'

    date_from = fields.Date(string='From', required=True,
                            default=lambda self: fields.Date.context_today(self).replace(day=1))
    date_to = fields.Date(string='To', required=True, default=fields.Date.context_today)
    department_ids = fields.Many2many('hr.department', string='Departments',
                                      domain="[('x_fleet_holder', '=', True)]",
                                      help='Empty: every department.')
    only_not_updated = fields.Boolean(string='Only Not Yet Updated in logisti.sa / TAMM')

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for wizard in self:
            if wizard.date_from > wizard.date_to:
                raise at_field(UserError(_('The start date is after the end date.')), wizard, 'date_from')

    def _domain(self):
        self.ensure_one()
        start = fields.Datetime.to_datetime(self.date_from)
        end = fields.Datetime.to_datetime(self.date_to).replace(hour=23, minute=59, second=59)
        domain = [('state', '=', 'done'), ('done_date', '>=', start), ('done_date', '<=', end)]
        if self.department_ids:
            domain.append(('department_id', 'in', self.department_ids.ids))
        if self.only_not_updated:
            domain += [('gov_update_required', '=', True), '|', ('logisti_done', '=', False),
                       ('tamm_done', '=', False)]
        return domain

    def _forms(self):
        return self.env['ksw.vehicle.custody.request'].search(self._domain(), order='done_date, id')

    def action_view(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Vehicle Handovers %(f)s – %(t)s', f=self.date_from, t=self.date_to),
            'res_model': 'ksw.vehicle.custody.request',
            'view_mode': 'list,pivot,graph,form',
            'views': [(self.env.ref('KSW_vehicle_custody.view_ksw_vehicle_handover_report_list').id, 'list'),
                      (self.env.ref('KSW_vehicle_custody.view_ksw_vehicle_handover_report_pivot').id, 'pivot'),
                      (self.env.ref('KSW_vehicle_custody.view_ksw_vehicle_handover_report_graph').id, 'graph'),
                      (False, 'form')],
            'domain': self._domain(),
            'context': {'create': False},
        }

    def action_print(self):
        self.ensure_one()
        if not self._forms():
            raise UserError(_('No handover was done in this period.'))
        return self.env.ref('KSW_vehicle_custody.action_report_vehicle_handover_period').report_action(self)
