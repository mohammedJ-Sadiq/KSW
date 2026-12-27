# -*- coding: utf-8 -*-
from markupsafe import Markup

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



class HrEmployeeForm(models.Model):
    """The employee form, organised by who uses each part (Dec 2026 review).

    Fourteen KSW modules add to the form, most of them into Settings, which
    had grown to 33 fields: the login, the approvers, the clock, the BAS
    accounts and the commission settings. After every module's view is
    applied, this moves the clock and the attendance sheet to an Attendance
    tab, and the BAS / accounting / commission fields to an Accounting tab.
    It hides what KSWCO never uses (Visa & Work Permit: 0 filled; Badges: 0
    awarded) and the two upload fields the Documents register replaced.
    Fields keep their own groups= and modules; only their place changes."""
    _inherit = 'hr.employee'

    _KSW_ATTENDANCE_FIELDS = ('x_is_attendance_sheet', 'x_check_in_only')
    _KSW_ACCOUNTING_FIELDS = ('x_posting_preview', 'x_posting_exception_ids', 'x_loan_acc_no', 'x_site_id', 'x_commission_import_name',
                              'x_deduct_commission_priority', 'x_bas_driver_cost_center',
                              'x_bas_equipment_code', 'x_bas_driver_cost_center_alt')

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == 'form':
            self._ksw_organise_employee_form(arch)
        return arch, view

    @api.model
    def _ksw_organise_employee_form(self, arch):
        from lxml import etree
        settings = arch.xpath("//page[@name='hr_settings']")
        if not settings:
            return
        settings = settings[0]
        notebook = settings.getparent()
        def page(name, string):
            p = etree.Element('page', name=name, string=string)
            settings.addnext(p)
            return p
        def group(parent, string, name):
            g = etree.SubElement(parent, 'group', string=string, name=name)
            return g
        # Accounting: BAS accounts and cost centres (whole groups) and the
        # commission / loan settings (single fields).
        accounting = page('ksw_accounting', self.env._('Accounting'))
        acc_group = etree.SubElement(accounting, 'group')
        for g in settings.xpath(".//group[@name='ksw_cost_centre']"):
            acc_group.append(g)
        for g in settings.xpath(".//group[.//field[@name='x_posting_group_id']]"):
            if g.get('name') != 'ksw_cost_centre':
                g.set('string', self.env._('BAS Accounts'))
                acc_group.append(g)
        commissions = group(acc_group, self.env._('Commissions and Loans'), 'ksw_commission_settings')
        for fname in self._KSW_ACCOUNTING_FIELDS:
            for f in settings.xpath(".//field[@name='%s']" % fname):
                commissions.append(f)
        # Attendance: the clock (whole group) and the sheet.
        attendance = page('ksw_attendance', self.env._('Attendance'))
        att_group = etree.SubElement(attendance, 'group')
        for g in settings.xpath(".//group[@name='identification_group']"):
            g.set('string', self.env._('Clocking In'))
            att_group.append(g)
        sheet = group(att_group, self.env._('Attendance Sheet'), 'ksw_attendance_sheet')
        for fname in self._KSW_ATTENDANCE_FIELDS:
            for f in settings.xpath(".//field[@name='%s']" % fname):
                sheet.append(f)
        # Settings keeps the login, the approvers and the application settings.
        # Its own "Bank Accounts" repeats Personal's.
        for f in settings.xpath(".//field[@name='bank_account_ids']"):
            f.set('invisible', '1')
        for g in settings.xpath(".//group[not(.//field[not(@invisible='1')])][not(.//div)][not(.//button)]"):
            g.set('invisible', '1')
        # Unused here, or replaced by the Documents register.
        for xp in ("//page[@name='personal_information']//group[@string='Visa & Work Permit']",
                   "//page[@name='personal_information']//group[@name='hr_document_group']",
                   "//page[@name='received_badges']",
                   # Little used on KSWCO (14 resume lines, 11 skills, 2 plans): debug only.
                   "//page[@name='resume']",
                   "//page[@name='certification']",
                   "//page[@name='personal_information']//field[@name='identification_id']"):
            for el in arch.xpath(xp):
                el.set('invisible', '1')
        # A new employee needs a job position (Qiwa / GOSI carry the occupation;
        # 421 of 438 had none on KSWCO). On the form only: imports and existing
        # employees are not refused, HR fills the gaps from Missing Job Position.
        for el in arch.xpath("//field[@name='job_id']"):
            el.set('required', 'not id')
        plan = self.env.ref('hr.plan_wizard_action', raise_if_not_found=False)
        if plan:
            for el in arch.xpath("//header/button[@name='%s']" % plan.id):
                el.set('invisible', '1')
        # Tab order: the work, the person, the pay, then the operational tabs.
        order = ['work_information', 'personal_information', 'payroll_information', 'ksw_documents',
                 'ksw_attendance', 'ksw_accounting', 'ksw_vehicle_custody', 'water_delivery',
                 'hr_settings', 'resume', 'certification', 'received_badges']
        pages = {p.get('name'): p for p in notebook.findall('page')}
        for name in order:
            if name in pages:
                notebook.append(pages[name])


class HrEmployeeLeaver(models.Model):
    """Leaving closes the login (Settings revision, Dec 2026).

    Archiving an employee, by any route (Archive, the departure wizard, an
    approved end of service, a script), closes their login in the same step.
    Odoo only did it when the departure wizard's "Related User" box was ticked,
    so KSWCO kept logins of people who had left. A Settings administrator's
    login, the caller's own, and a login another active employee still uses
    stay open and are named in the chatter. Restoring the employee reopens a
    login this closed, and only that one.
    """
    _inherit = 'hr.employee'

    # What Accounting keeps on the employee: the BAS accounts and the posting
    # data. Its people may read every employee and change none (Payroll
    # Reviewer, Dec 2026), except these.
    _KSW_ACCOUNTING_KEYS = frozenset({
        'x_loan_acc_no', 'x_site_id', 'x_posting_exception_ids', 'x_commission_import_name',
        'x_bas_driver_cost_center', 'x_bas_equipment_code', 'x_bas_driver_cost_center_alt',
        'x_debt_account_id', 'x_amanat_account_id', 'x_personal_accounts_confirmed'})
    _KSW_ACCOUNTING_EDITORS = (
        'account.group_account_manager', 'KSW_deduction.group_loan_acc', 'KSW_annual_leave.group_annual_leave_acc')

    def _ksw_is_accounting_edit(self, vals):
        user = self.env.user
        return (not self.env.su and bool(vals) and set(vals) <= self._KSW_ACCOUNTING_KEYS
                and not user._ksw_company_wide_hr_edit()
                and any(self.env.ref(g, raise_if_not_found=False) and user.has_group(g)
                        for g in self._KSW_ACCOUNTING_EDITORS))

    def write(self, vals):
        if self._ksw_is_accounting_edit(vals):
            self.check_access('read')
            return self.sudo().write(vals)
        if 'active' not in vals:
            return super().write(vals)
        leaving = self.filtered('active') if not vals['active'] else self.browse()
        returning = self.filtered(lambda e: not e.active) if vals['active'] else self.browse()
        res = super().write(vals)
        if leaving:
            leaving._ksw_close_logins()
        if returning:
            returning._ksw_reopen_logins()
        return res

    def _ksw_close_logins(self):
        Employee = self.env['hr.employee'].sudo()
        for emp in self.sudo():
            user = emp.user_id
            if not user or not user.active or user.share:
                continue
            if user.has_group('base.group_system') or user == self.env.user \
                    or Employee.search_count([('user_id', '=', user.id), ('active', '=', True)]):
                emp.message_post(body=Markup(self.env._(
                    'The login <b>%(login)s</b> stays open: it belongs to a Settings administrator, '
                    'to you, or to another active employee.')) % {'login': user.login},
                    subtype_xmlid='mail.mt_note')
                continue
            user.write({'active': False, 'x_closed_with_employee': True})
            emp.message_post(body=Markup(self.env._(
                'Login <b>%(login)s</b> closed: the employee was archived.')) % {'login': user.login},
                subtype_xmlid='mail.mt_note')

    def _ksw_reopen_logins(self):
        for emp in self.sudo():
            user = emp.with_context(active_test=False).user_id
            if not user or user.active or not user.x_closed_with_employee:
                continue
            user.write({'active': True, 'x_closed_with_employee': False})
            emp.message_post(body=Markup(self.env._(
                'Login <b>%(login)s</b> reopened: the employee was restored.')) % {'login': user.login},
                subtype_xmlid='mail.mt_note')
