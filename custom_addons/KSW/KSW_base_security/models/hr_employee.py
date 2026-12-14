# -*- coding: utf-8 -*-
from odoo import api, fields, models

class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    # Extend access to leave-related fields for custom Employee and Supervisor groups
    # Standard Odoo restricts these to hr.group_hr_user (Officer)
    
    current_leave_id = fields.Many2one(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    current_leave_state = fields.Selection(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    leave_date_from = fields.Date(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    allocation_count = fields.Float(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    allocations_count = fields.Integer(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    exceptional_location_id = fields.Many2one(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    version_id = fields.Many2one(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    version_ids = fields.One2many(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    versions_count = fields.Integer(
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
    legal_name = fields.Char(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    private_phone = fields.Char(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    private_email = fields.Char(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    birthday = fields.Date(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    # Read by the stock kanban's birthday_public_display_string compute: without
    # it a supervisor's Employees kanban (and a phone Search More) is refused.
    birthday_public_display = fields.Boolean(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    emergency_contact = fields.Char(
        groups="hr.group_hr_user,KSW_base_security.group_hr_employee_subordinate,KSW_base_security.group_hr_employee_supervisor,KSW_base_security.group_hr_employee_supervisor_cascading"
    )
    emergency_phone = fields.Char(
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

    # ------------------------------------------------------------------
    # Who signs the GM step of this employee's requests (Dec 2026)
    # ------------------------------------------------------------------
    # One answer for every app, so they cannot disagree again. A unit's GM
    # and whoever signs for him (Compound: Ali H. Shakhs, Ahmed Nazmi for
    # him); a signer's own request goes to the others; the GM's own request
    # goes up to the Group Head and whoever signs for him (Mohammed Amin for
    # Hussain Al-Shakhs). Nobody with a login left (Mohammed Amin's own) =
    # HR records the Group Head's paper approval.

    def _ksw_business_unit(self):
        """The employee's unit: his department's, else the default one."""
        self.ensure_one()
        emp = self.sudo()
        return (emp.department_id.x_effective_business_unit_id
                or self.env['ksw.business.unit']._ksw_default_unit(emp.company_id or self.env.company))

    def _ksw_step_enabled(self, process, step):
        """Does `step` of `process` run for this employee's unit? Set per unit
        by HR (Business Units); True when nothing says otherwise."""
        if not self:
            return True
        return self._ksw_business_unit()._ksw_step_enabled(process, step)

    def _ksw_gm_step(self):
        """(signer employees, the GM they sign for) for this employee's requests."""
        if not self:   # a request with no employee yet (a new, unsaved form)
            return self.browse(), self.browse()
        self.ensure_one()
        emp = self.sudo()
        company = emp.company_id or self.env.company
        dept = emp.department_id
        if dept and dept.x_effective_gm_id:
            gm, signers = dept.x_effective_gm_id, dept.x_effective_gm_signer_ids
        else:
            default = self.env['ksw.business.unit']._ksw_default_unit(company)
            if default.gm_id:
                gm, signers = default.gm_id, default.gm_id | default.gm_acting_ids
            else:
                gm = company.x_default_gm_id
                signers = gm
        if emp in signers:
            others = signers - emp
            if emp != gm and others:
                signers = others
            else:
                gm = company.x_group_head_id
                signers = (company.x_group_head_id | company.x_group_head_acting_ids) - emp
        return signers, gm

    def _ksw_gm_signer_users(self, exclude=None):
        """Users who may sign the GM step; `exclude`, who already signed an
        earlier step of the same request, is left out while another remains."""
        signers, _gm = self._ksw_gm_step()
        users = signers.sudo().user_id
        if exclude:
            users = (users - exclude) or users
        return users

    def _ksw_gm_step_on_paper(self):
        """True when nobody can sign the GM step in the system: HR records the
        Group Head's paper approval instead."""
        return bool(self) and not self._ksw_gm_signer_users()

    def _ksw_manager_step_user(self, dm_user):
        """The manager step, unless the manager is the one who signs the GM
        step for the GM: then the GM signs it, so one request never carries
        the same person twice (Compound: Nazmi manages, signs for Ali)."""
        if not self:
            return dm_user
        self.ensure_one()
        signers, gm = self._ksw_gm_step()
        gm_user = gm.sudo().user_id
        if dm_user and gm_user and dm_user != gm_user and dm_user in (signers - gm).sudo().user_id:
            return gm_user
        return dm_user

    @api.model
    def _ksw_on_paper_employee_ids(self):
        """Employees whose GM step only the Group Head decides, on paper (no
        signer with a login): HR records it for them."""
        company = self.env.company.sudo()
        candidates = (self.env['hr.department'].sudo().search([('x_gm_id', '!=', False)]).mapped('x_gm_id')
                      | self.env['ksw.business.unit'].sudo().search([]).mapped('gm_id')
                      | company.x_default_gm_id | company.x_group_head_acting_ids)
        return candidates.filtered(lambda e: e._ksw_gm_step_on_paper()).ids

