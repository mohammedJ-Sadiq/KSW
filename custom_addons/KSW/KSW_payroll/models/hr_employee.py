from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.fields import Domain

def _ksw_readable_name_search_domain(model, operator, value):
    """Domain over only the `_rec_names_search` fields the caller may READ,
    or None to fall through to the standard path.

    `_rec_names_search` below lists identifiers that carry
    `groups='hr.group_hr_user'` (`barcode`, and `x_employee_no` where a
    module adds it). Odoo generates a search condition for **every** field in
    that list and enforces the field-level ACL *during the search*, so any
    non-HR user with model read on `hr.employee` -- i.e. everyone in the
    Employees privilege tier (Employee / Supervisor / Supervisor Cascading) --
    got a hard `AccessError: ... the field "barcode" ...` the moment they
    typed a character into any Employee field. The dropdown listed fine while
    empty and died on the first keystroke, which is why it reads as "search is
    broken" rather than as a permissions problem.

    The fix is to drop the unreadable fields from the search, NOT to resolve
    them under sudo. Sudo-resolving would hand every internal user an SSN /
    badge-number lookup over the whole company, which is a privacy boundary
    KSW_deduction deliberately restricts to the deduction roles (see
    `_deduction_identifier_domain` there, and
    `TestEmployeeIdentifierSearch.test_plain_user_cannot_find_employee_by_ssn`
    which pins it). Filtering keeps matching *exactly* as it was for every
    role and only removes the crash.

    `ssnid` / `identification_id` are deliberately NOT filtered here: they
    carry no field-level `groups` (they are delegated from `hr.version` via
    `_inherits`), so they raise nothing -- hr.version's record rules simply
    make them match nothing for a non-HR user, which is the pre-existing
    behaviour this must preserve.
    """
    env = model.env
    if env.su or not value or env.user.has_group('hr.group_hr_user'):
        return None

    user = env.user
    readable = []
    for fname in (model._rec_names_search or [model._rec_name]):
        field = model._fields.get(fname)
        if field is None:
            continue
        groups = getattr(field, 'groups', None)
        if groups and not any(
            user.has_group(g.strip()) for g in groups.split(',') if g.strip()
        ):
            continue
        readable.append(fname)

    if len(readable) == len(model._rec_names_search or [model._rec_name]):
        # Nothing was restricted -- let the standard implementation run.
        return None
    return Domain.OR([Domain(fname, operator, value) for fname in readable])


class HrEmployee(models.Model):
    _inherit = 'hr.employee'
    _rec_names_search = [
        'name',
        'ssnid',
        'identification_id',
        'barcode',
        'work_email',
        'mobile_phone',
    ]

    @api.model
    def _search_display_name(self, operator, value):
        domain = _ksw_readable_name_search_domain(self, operator, value)
        if domain is None:
            return super()._search_display_name(operator, value)
        return domain

    x_auto_send_payslip = fields.Boolean(
        string='Auto-Email Payslip',
        default=False,
        groups='hr.group_hr_user',
        help="If enabled, a PDF copy of each confirmed payslip is emailed "
             "automatically to this employee's Work Email.",
    )
    x_salary_bank_account_id = fields.Many2one(
        'res.partner.bank',
        string='Salary Paying Bank Account',
        groups='hr.group_hr_user',
        tracking=True,
        domain="[('partner_id', '=', company_partner_id)]",
        help='Company bank account used to pay this employee\'s salary. '
             'This is the source account the accounting team transfers from, '
             'not the employee\'s personal bank account.',
    )
    x_employee_no = fields.Char(
        string='Employee No.',
        index=True,
        groups='hr.group_hr_user',
        help='Internal employee number used by HR.',
    )
    x_payslip_export_order = fields.Integer(
        string='Payslip File Order',
        default=0,
        index=True,
        groups='hr.group_hr_user',
        help='Lower numbers are exported first in payroll TXT/Excel files.',
    )
    x_exclude_from_payroll = fields.Boolean(
        string='Exclude from Payroll Batches',
        default=False,
        # Must carry an HR group like every other custom hr.employee field:
        # without it, this stored field is the only custom employee field that
        # leaks into the non-HR "public profile" fetch path, raising an
        # AccessError ("not available for employee public profiles") the moment
        # a regular employee opens their own Time Off form (which reads their
        # employee record via hr.employee.public). group_hr_payroll_user (used
        # by the payslip batch wizard) implies hr.group_hr_user, so the wizard
        # keeps full access. Not referenced in any invisible= expression, so
        # gotcha #31 does not apply.
        groups='hr.group_hr_user',
        help='If enabled, this employee is hidden from payslip batch generation '
             'and the skip log for all non-administrator users.',
    )
    # GOSI (Dec 2026): a Saudi may have no GOSI subscription. HR used to leave
    # his nationality empty so the deduction would not fire, which hid him from
    # Saudization counts and reports. The nationality now stays true and this
    # says whether GOSI is deducted; x_gosi_applies is the one predicate the
    # salary rule and the vacation advance read.
    x_gosi_subscribed = fields.Boolean(
        string='GOSI Subscribed', default=True, groups='hr.group_hr_user', tracking=True,
        help="Untick for a Saudi employee who has no GOSI subscription: no GOSI is deducted from "
             "the salary. The nationality stays as it is.")
    x_is_saudi = fields.Boolean(string='Saudi', compute='_compute_gosi_applies', compute_sudo=True)
    x_gosi_applies = fields.Boolean(
        string='GOSI Deducted', compute='_compute_gosi_applies', compute_sudo=True,
        help="Saudi and subscribed: the GOSI salary rule deducts the employee's share.")

    @api.depends('country_id', 'x_gosi_subscribed')
    def _compute_gosi_applies(self):
        for emp in self:
            emp.x_is_saudi = emp.country_id.code == 'SA'
            emp.x_gosi_applies = emp.x_is_saudi and emp.x_gosi_subscribed

    @api.onchange('country_id')
    def _onchange_country_gosi(self):
        """Picking Saudi ticks GOSI Subscribed; HR may untick it before saving.
        A form onchange, not write(): a script setting the nationality (the
        19.0.1.36.0 migration) must not re-tick an unsubscribed Saudi."""
        for emp in self:
            if emp.country_id.code == 'SA':
                emp.x_gosi_subscribed = True

    company_partner_id = fields.Many2one(
        related='company_id.partner_id',
        store=False,
    )

    def _attendance_sheet_missing_prerequisites(self):
        """A sheet feeds a payslip, so there must be a structure to feed."""
        missing = super()._attendance_sheet_missing_prerequisites()
        if not self.sudo().struct_id:
            missing.append(_('Salary Structure'))
        return missing

    x_contract_missing = fields.Boolean(
        string='Contract Start Date Missing',
        compute='_compute_x_contract_missing', compute_sudo=True,
        help='No contract start date on any version: the employee has no '
             'joining date, so the attendance sheet, leave accrual and '
             'payroll window cannot tell when employment began.',
    )

    # No groups= on purpose: the form's warning banner references it in an
    # invisible= visible to every HR user, while contract_date_start itself
    # is HR-Manager-only (gotcha #31). compute_sudo reads it for them.
    @api.depends('contract_date_start', 'version_ids.contract_date_start')
    def _compute_x_contract_missing(self):
        for employee in self:
            employee.x_contract_missing = not (
                employee.contract_date_start
                or employee.version_ids.filtered('contract_date_start'))

    @api.model_create_multi
    def create(self, vals_list):
        # om_hr_payroll's struct_id is related to current_version_id, which
        # does not exist yet while the employee is being created: the value
        # is silently dropped. Re-apply it once the version exists, and only
        # then run the attendance-sheet gate (which requires it).
        structs = [vals.get('struct_id') for vals in vals_list]
        employees = super(
            HrEmployee, self.with_context(ksw_defer_sheet_finalize=True),
        ).create(vals_list).with_env(self.env)
        for employee, struct_id in zip(employees, structs):
            if struct_id and not employee.sudo().struct_id:
                employee.sudo().struct_id = struct_id
        employees._finalize_attendance_sheet_on_create()
        # A warning, not a refusal: saving without a contract is allowed,
        # but it is written down so nobody can say they were not told.
        if not self.env.su:
            for employee in employees.filtered('x_contract_missing'):
                employee.sudo().message_post(
                    body=Markup(
                        '<strong>⚠️ No contract start date</strong><br/>'
                        '%(text)s'
                    ) % {'text': _(
                        'This employee was saved without a contract start '
                        'date. Until it is set, the attendance sheet covers '
                        'the whole month and leave accrual has no joining '
                        'date.')},
                    subtype_xmlid='mail.mt_note',
                )
        return employees

    _ATTENDANCE_SHEET_PREREQUISITE_FIELDS = (
        'x_is_attendance_sheet', 'main_calendar_id', 'parent_id', 'struct_id')



    @api.constrains('x_employee_no')
    def _check_unique_employee_no(self):
        """One person, one Employee No. (KSWCO had 611 on two people)."""
        for emp in self.filtered(lambda e: e.active and e.x_employee_no):
            if self.sudo().search_count([('x_employee_no', '=', emp.x_employee_no), ('id', '!=', emp.id),
                                         ('active', '=', True)]):
                raise ValidationError(self.env._('Employee No. %(no)s is already used by another employee.',
                                                 no=emp.x_employee_no))

class HrEmployeePublic(models.Model):
    """Same identifier search, on the model non-HR users actually reach.

    `hr.employee.search_fetch` / `._search` delegate the whole query to
    `hr.employee.public` for any user WITHOUT model-level read access on
    `hr.employee` (the HACK in `addons/hr/models/hr_employee.py`). Overriding
    only `hr.employee` would therefore be dead code for exactly the users the
    override exists for. Ids match between the two models, so the shared
    helper works for either.
    """
    _inherit = 'hr.employee.public'

    @api.model
    def _search_display_name(self, operator, value):
        domain = _ksw_readable_name_search_domain(self, operator, value)
        if domain is None:
            return super()._search_display_name(operator, value)
        return domain
