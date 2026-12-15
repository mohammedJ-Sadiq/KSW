# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import ValidationError

class HrVersion(models.Model):
    _inherit = 'hr.version'

    @api.constrains('ssnid')
    def _check_unique_iqama(self):
        """One person, one Iqama: two active employees cannot share it."""
        for version in self.filtered('ssnid'):
            emp = version.employee_id
            if not emp.active or emp.current_version_id != version:
                continue
            clash = self.env['hr.employee'].sudo().search([
                ('ssnid', '=', version.ssnid), ('id', '!=', emp.id), ('active', '=', True)], limit=1)
            if clash:
                raise ValidationError(self.env._('Iqama / National ID %(no)s is already on %(name)s.',
                                                 no=version.ssnid, name=clash.name))

    # Extend access to version fields for custom Employee and Supervisor groups
    # Standard Odoo restricts these to hr.group_hr_user (Officer)
    
    date_version = fields.Date(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    employee_id = fields.Many2one(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    date_start = fields.Date(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    date_end = fields.Date(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    contract_wage = fields.Monetary(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    currency_id = fields.Many2one(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    private_phone = fields.Char(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    private_email = fields.Char(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    # The Iqama (residents) or National ID (Saudis) number: payroll's WPS file,
    # TAMM and the document imports all read it here. Core calls it "SSN No".
    ssnid = fields.Char(
        string='Iqama / National ID No.',
        help="The Iqama number of a resident, or the National ID of a Saudi. "
             "The WPS salary file, TAMM and the documents import read it.",
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    passport_id = fields.Char(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    sex = fields.Selection([
        ('male', 'Male'),
        ('female', 'Female'),
        ('other', 'Other'),
    ], groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading")

    marital = fields.Selection(
        selection='_get_marital_status_selection',
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    children = fields.Integer(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    visa_no = fields.Char(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    visa_expire = fields.Date(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    permit_no = fields.Char(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    work_permit_expiration_date = fields.Date(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
