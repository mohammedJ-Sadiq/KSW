"""A card in the request catalogue (Requests revision, Dec 2026).

Every request goes to HR, who decides how it is done. A category says:
* its area (how the catalogue groups it) and what the request is about:
  an employee, a vehicle, a facility or a department;
* which of a fixed set of fields it asks for (Required / Optional / Hidden),
  as Odoo Approvals does, so nobody builds forms;
* whether a GM or the requester's manager approves it before HR acts;
* who sees it. Implicitly by what it is about (a vehicle card only to people
  who answer for vehicles), and explicitly by departments, business units
  or groups, as ServiceNow's "Available for" does.
"""
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.KSW_service_desk.models.service_ticket_mixin import wanted_from

from .hr_desk import TEAM

GROUPS = [
    ('letters', 'Letters and Certificates'),
    ('questions', 'Questions'),
    ('personal', 'Personal Data'),
    ('insurance', 'Medical Insurance'),
    ('government', 'Government Relations'),
    ('facilities', 'Facilities and Compound'),
    ('operations', 'Operations and Fleet'),
    ('complaints', 'Complaints'),
    ('own_request', 'Has Its Own Request'),
    ('other', 'Something Else'),
]
ABOUT = [('employee', 'An Employee'), ('vehicle', 'A Vehicle'), ('facility', 'A Facility'),
         ('department', 'A Department')]
SWITCH = [('none', 'Hidden'), ('optional', 'Optional'), ('required', 'Required')]


class KswHrDeskCategory(models.Model):
    _name = 'ksw.hr.desk.category'
    _description = 'Request Category'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    group = fields.Selection(GROUPS, string='Area', required=True, default='questions')
    kind = fields.Selection([('ticket', 'Request to HR'), ('redirect', 'Opens Its Own Request'),
                             ('renewal', 'Raised by the Register')], required=True, default='ticket')
    about = fields.Selection(ABOUT, required=True, default='employee',
                             help='What the request is about. The requester picks only from what they answer for.')
    description = fields.Text(translate=True, help='Shown on the catalogue card: what to include.')
    icon = fields.Char(default='fa-question-circle', help='Font Awesome class shown on the catalogue card.')
    confidential = fields.Boolean(
        help='Seen only by the HR Desk Manager and the handler; emails carry the number only.')
    default_user_id = fields.Many2one(
        'res.users', string='Default Handler',
        domain=lambda self: [('all_group_ids', 'in', self.env.ref(TEAM).id), ('share', '=', False)],
        help='New requests go straight to this HR person. Empty: they wait in To Assign.')
    target_days = fields.Integer(string='Target (Working Days)', default=3,
                                 help='Working days from receipt to resolution. Urgent requests: one day.')
    letter_type = fields.Selection([('salary', 'Salary Certificate'), ('employment', 'Employment Certificate')],
                                   string='Issues', help='The certificate printed when the request is resolved.')
    details_required = fields.Boolean(default=True, string='Details Required')
    # The fixed set of fields a category may ask for (Odoo Approvals' pattern).
    f_needed_by = fields.Selection(SWITCH, string='Needed By', default='none', required=True)
    f_amount = fields.Selection(SWITCH, string='Amount', default='none', required=True)
    f_reference = fields.Selection(SWITCH, string='Reference', default='none', required=True)
    f_location = fields.Selection(SWITCH, string='Location', default='none', required=True)
    f_attachment = fields.Selection(SWITCH, string='Attachment', default='optional', required=True)
    approval = fields.Selection([('none', 'No Approval'), ('manager', "The Requester's Manager"),
                                 ('unit_gm', "The Business Unit's GM")], default='none', required=True,
                                help='Who approves once, before HR acts. For requests that spend money or '
                                     'commit the company; a renewal of a mandatory licence needs none.')
    audience_department_ids = fields.Many2many(
        'hr.department', 'ksw_hr_desk_category_department_rel', 'category_id', 'department_id',
        string='Only for Departments', help='With their sub-departments. Empty: no department limit.')
    audience_unit_ids = fields.Many2many(
        'ksw.business.unit', 'ksw_hr_desk_category_unit_rel', 'category_id', 'unit_id',
        string='Only for Business Units')
    audience_group_ids = fields.Many2many(
        'res.groups', 'ksw_hr_desk_category_group_rel', 'category_id', 'group_id', string='Only for Roles')
    redirect_action = fields.Char(help='External id of the action that opens the request this category belongs to.')
    redirect_new_form = fields.Boolean(help='Open a new form of that action instead of its list.')
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company')
    x_open_count = fields.Integer(string='Open', compute='_compute_open_count')
    x_available = fields.Boolean(string='Available to Me', compute='_compute_available',
                                 search='_search_available')
    x_frequent = fields.Boolean(string='Frequent in My Department', compute='_compute_frequent',
                                search='_search_frequent')

    def _compute_open_count(self):
        counts = dict(self.env['ksw.hr.ticket']._read_group(
            [('category_id', 'in', self.ids), ('is_closed', '=', False)], ['category_id'], ['__count']))
        for cat in self:
            cat.x_open_count = counts.get(cat, 0)

    @api.onchange('kind')
    def _onchange_kind(self):
        if self.kind == 'redirect':
            self.group = 'own_request'

    # ------------------------------------------------------------------ who sees a card
    @api.model
    def _ksw_scope(self, user=None):
        """What a user answers for: {'departments', 'vehicles', 'facilities'} as id sets (sudo)."""
        user = (user or self.env.user).sudo()
        headed = set(user._ksw_headed_department_ids()) | set(user._ksw_assisted_department_ids())
        fleet = set(user._ksw_fleet_department_ids()) | set(user._ksw_fleet_assisted_department_ids())
        own = {e.department_id.id for e in user.employee_ids if e.department_id}
        Vehicle = self.env['ksw.fleet.vehicle'].sudo()
        vehicles = set(Vehicle.search(['|', ('x_department_id', 'in', sorted(headed | fleet)),
                                       ('driver_id.user_id', '=', user.id)]).ids)
        facilities = set(self.env['ksw.facility'].sudo().search(
            self.env['ksw.facility']._ksw_scope_domain(user)).ids)
        return {'departments': headed, 'own_departments': own, 'vehicles': vehicles, 'facilities': facilities}

    @api.model
    def _available_ids(self):
        cats = self.sudo().search([])
        user = self.env.user
        if self.env.su or user.has_group(TEAM):
            return set(cats.ids)
        scope = self._ksw_scope(user)
        employee = user.sudo().employee_ids[:1]
        dept = employee.department_id
        dept_chain = set(self.env['hr.department'].sudo().search([('id', 'parent_of', dept.ids)]).ids) if dept else set()
        unit = dept.x_effective_business_unit_id
        has = {'employee': True, 'vehicle': bool(scope['vehicles']), 'facility': bool(scope['facilities']),
               'department': bool(scope['departments'])}
        result = set()
        for cat in cats:
            if cat.kind == 'renewal':
                continue
            if not has[cat.about]:
                continue
            if cat.audience_department_ids and not (dept_chain & set(cat.audience_department_ids.ids)):
                continue
            if cat.audience_unit_ids and unit not in cat.audience_unit_ids:
                continue
            if cat.audience_group_ids and not (cat.audience_group_ids & user.all_group_ids):
                continue
            result.add(cat.id)
        return result

    @api.depends_context('uid')
    def _compute_available(self):
        ids = self._available_ids()
        for cat in self:
            cat.x_available = cat.id in ids

    def _search_available(self, operator, value):
        wanted = wanted_from(operator, value)
        if wanted is None:
            return NotImplemented
        return [('id', 'in' if wanted else 'not in', sorted(self._available_ids()))]

    @api.model
    def _frequent_ids(self):
        """Categories people of my department used in the last 90 days."""
        employee = self.env.user.sudo().employee_ids[:1]
        if not employee.department_id:
            return set()
        since = fields.Datetime.now() - timedelta(days=90)
        rows = self.env['ksw.hr.ticket'].sudo()._read_group(
            [('create_date', '>=', since), ('raised_by_id.employee_ids.department_id', '=', employee.department_id.id)],
            ['category_id'], ['__count'], order='__count desc', limit=6)
        return {cat.id for cat, count in rows if count}

    @api.depends_context('uid')
    def _compute_frequent(self):
        ids = self._frequent_ids()
        for cat in self:
            cat.x_frequent = cat.id in ids

    def _search_frequent(self, operator, value):
        wanted = wanted_from(operator, value)
        if wanted is None:
            return NotImplemented
        return [('id', 'in' if wanted else 'not in', sorted(self._frequent_ids()))]

    # ------------------------------------------------------------------ the card
    def action_start(self):
        """The catalogue card: a request form for this category, or the request
        that already does this job (Design Principle 6)."""
        self.ensure_one()
        if not self.env.su and not self.env.user.has_group(TEAM) and self.id not in self._available_ids():
            raise UserError(_('"%s" is not for your department.', self.name))
        if self.kind == 'redirect':
            action = self.env.ref(self.redirect_action, raise_if_not_found=False) if self.redirect_action else None
            if not action:
                raise UserError(_('"%s" is not available in this database. Ask HR.', self.name))
            result = self.env['ir.actions.actions']._for_xml_id(self.redirect_action)
            if self.redirect_new_form and result.get('res_model'):
                result = {'type': 'ir.actions.act_window', 'res_model': result['res_model'],
                          'views': [(False, 'form')], 'target': 'current', 'name': self.name,
                          'context': result.get('context') or {}}
            return result
        return {
            'type': 'ir.actions.act_window', 'res_model': 'ksw.hr.ticket', 'name': self.name,
            'views': [(False, 'form')], 'target': 'current',
            'context': {'default_category_id': self.id},
        }

    @api.model
    def action_open_catalogue(self):
        return self.env['ir.actions.actions']._for_xml_id('KSW_hr_helpdesk.action_hr_catalogue')
