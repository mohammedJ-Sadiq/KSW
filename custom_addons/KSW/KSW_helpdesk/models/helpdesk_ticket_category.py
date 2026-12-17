"""A card in the IT catalogue (IT uplift, Dec 2026).

As Jira Service Management's request types and ServiceNow's catalog items:
the card decides whether it is an incident or a service request, which of a
fixed set of fields it asks, whether the requester's manager or the business
unit's GM approves it first, who handles it by default, and who sees it.
The requester no longer chooses "Incident or Service Request".
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.KSW_service_desk.models.service_ticket_mixin import wanted_from

AGENT = 'KSW_helpdesk.group_helpdesk_agent'
SWITCH = [('none', 'Hidden'), ('optional', 'Optional'), ('required', 'Required')]


class HelpdeskTicketCategory(models.Model):
    _name = 'helpdesk.ticket.category'
    _description = 'IT Request Type'
    _order = 'sequence, ticket_type, name'

    name = fields.Char(required=True, translate=True)
    ticket_type = fields.Selection([
        ('incident', 'Incident'),
        ('request', 'Service Request'),
    ], required=True, default='incident',
        help="Incident: something is broken. Service Request: something you need. The card decides it; "
             "it also picks the ticket number (INC/... or REQ/...).",
    )
    kind = fields.Selection([('ticket', 'IT Ticket'), ('redirect', 'Opens Its Own Request')],
                            required=True, default='ticket')
    sequence = fields.Integer(default=10)
    color = fields.Integer(string='Color')
    icon = fields.Char(help="Font Awesome icon class, e.g. fa-laptop")
    description = fields.Text(translate=True, help='Shown on the catalogue card: what to include.')
    active = fields.Boolean(default=True)
    default_user_id = fields.Many2one(
        'res.users', string='Default Agent',
        domain=lambda self: [('all_group_ids', 'in', self.env.ref(AGENT).id), ('share', '=', False)],
        help='New tickets go straight to this agent. Empty: every agent sees them until one takes it.')
    ask_impact = fields.Boolean(
        string='Ask Who Is Affected', default=True,
        help='Ask the requester who is affected and how badly; the priority follows (impact × urgency).')
    approval = fields.Selection([('none', 'No Approval'), ('manager', "The Requester's Manager"),
                                 ('unit_gm', "The Business Unit's GM")], default='none', required=True,
                                help='Who approves once, before IT acts: for what costs money or grants access.')
    f_asset = fields.Selection(SWITCH, string='Asset', default='optional', required=True)
    f_needed_by = fields.Selection(SWITCH, string='Needed By', default='none', required=True)
    f_location = fields.Selection(SWITCH, string='Location', default='none', required=True)
    f_attachment = fields.Selection(SWITCH, string='Attachment', default='optional', required=True)
    audience_department_ids = fields.Many2many(
        'hr.department', 'helpdesk_category_department_rel', 'category_id', 'department_id',
        string='Only for Departments', help='With their sub-departments. Empty: everyone.')
    audience_group_ids = fields.Many2many(
        'res.groups', 'helpdesk_category_group_rel', 'category_id', 'group_id', string='Only for Roles')
    redirect_action = fields.Char(help='External id of the action that opens the request this card belongs to.')
    redirect_new_form = fields.Boolean(help='Open a new form of that action instead of its list.')
    x_available = fields.Boolean(string='Available to Me', compute='_compute_available', search='_search_available')
    x_known_issue_text = fields.Char(string='Known Issue', compute='_compute_known_issue_text')

    _name_type_uniq = models.Constraint(
        'unique(name, ticket_type)',
        'A category with this name already exists for this ticket type.',
    )

    # ------------------------------------------------------------------ who sees a card
    @api.model
    def _available_ids(self):
        cats = self.sudo().search([])
        user = self.env.user
        if self.env.su or user.has_group(AGENT):
            return set(cats.ids)
        dept = user.sudo().employee_ids[:1].department_id
        chain = set(self.env['hr.department'].sudo().search([('id', 'parent_of', dept.ids)]).ids) if dept else set()
        result = set()
        for cat in cats:
            if cat.audience_department_ids and not (chain & set(cat.audience_department_ids.ids)):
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

    def _compute_known_issue_text(self):
        """An open known issue of this kind, shown on the card so people add
        themselves to it instead of raising the same ticket again."""
        issues = self.env['helpdesk.ticket'].sudo().search(
            [('x_is_known_issue', '=', True), ('is_closed', '=', False), ('category_id', 'in', self.ids)],
            order='create_date desc')
        for cat in self:
            issue = issues.filtered(lambda t: t.category_id == cat)[:1]
            cat.x_known_issue_text = issue.x_known_issue_title or issue.name if issue else False

    # ------------------------------------------------------------------ the starting catalogue
    _KSW_CATALOGUE = {
        # incidents: something is broken
        'ticket_category_hardware': {'sequence': 10, 'icon': 'fa-desktop', 'f_asset': 'optional',
                                     'description': 'Computer, screen, keyboard or another device not working.'},
        'ticket_category_software': {'sequence': 20, 'icon': 'fa-cogs', 'f_asset': 'optional',
                                     'description': 'A program crashes, will not open or shows an error. Attach a screenshot.'},
        'ticket_category_network': {'sequence': 30, 'icon': 'fa-wifi', 'f_asset': 'none', 'f_location': 'optional',
                                    'description': 'No internet, slow network or Wi-Fi problem. Say where.'},
        'ticket_category_email': {'sequence': 40, 'icon': 'fa-envelope', 'f_asset': 'none',
                                  'description': 'Cannot send or receive email, or Outlook keeps asking for the password.'},
        'ticket_category_printer': {'sequence': 50, 'icon': 'fa-print', 'f_asset': 'optional', 'f_location': 'optional',
                                    'description': 'Printer not printing, jammed, or out of toner.'},
        'ticket_category_odoo': {'sequence': 60, 'icon': 'fa-th', 'f_asset': 'none', 'f_attachment': 'optional',
                                 'description': 'An error or a wrong figure in Odoo. Say which screen and attach a screenshot.'},
        'ticket_category_attendance_device': {'sequence': 70, 'icon': 'fa-hand-pointer-o', 'f_asset': 'none',
                                              'f_location': 'required',
                                              'description': 'Fingerprint device not reading, or punches not arriving in Odoo. Say which site.'},
        'ticket_category_access': {'sequence': 80, 'icon': 'fa-lock', 'f_asset': 'none',
                                   'description': 'Locked out, or a permission you had stopped working.'},
        'ticket_category_other': {'sequence': 190, 'icon': 'fa-question-circle', 'f_asset': 'optional',
                                  'description': 'Anything else that is broken.'},
        # service requests: something you need
        'ticket_category_password_reset': {'sequence': 200, 'icon': 'fa-unlock-alt', 'f_asset': 'none',
                                           'ask_impact': False, 'description': 'A new password for Windows, email or Odoo.'},
        'ticket_category_new_hardware': {'sequence': 210, 'icon': 'fa-laptop', 'f_asset': 'none', 'f_needed_by': 'optional',
                                         'ask_impact': False, 'approval': 'manager',
                                         'description': 'A laptop, screen, phone or other device. Your manager approves first.'},
        'ticket_category_new_software': {'sequence': 220, 'icon': 'fa-download', 'f_asset': 'optional',
                                         'ask_impact': False, 'approval': 'manager',
                                         'description': 'A program installed or a licence. Your manager approves first.'},
        'ticket_category_access_request': {'sequence': 230, 'icon': 'fa-key', 'f_asset': 'none', 'ask_impact': False,
                                           'approval': 'manager',
                                           'description': 'Access to a system, a shared folder or an Odoo app. Your manager approves first.'},
        'ticket_category_new_email': {'sequence': 240, 'icon': 'fa-at', 'f_asset': 'none', 'ask_impact': False,
                                      'approval': 'manager', 'f_needed_by': 'optional',
                                      'description': 'An email account for a new employee. Give the name and the start date.'},
        'ticket_category_information': {'sequence': 250, 'icon': 'fa-info-circle', 'f_asset': 'none', 'ask_impact': False,
                                 'description': 'How to do something: IT explains or shows you.'},
        'ticket_category_request_other': {'sequence': 290, 'icon': 'fa-question-circle', 'f_asset': 'none',
                                          'ask_impact': False, 'description': 'Anything else you need from IT.'},
    }

    @api.model
    def _ksw_seed_catalogue(self):
        """Descriptions, icons, fields and approvals of the starting cards; a
        description already written by IT is kept."""
        for xmlid, vals in self._KSW_CATALOGUE.items():
            cat = self.env.ref('KSW_helpdesk.' + xmlid, raise_if_not_found=False)
            if not cat:
                continue
            vals = dict(vals)
            if cat.description:
                vals.pop('description', None)
            cat.sudo().write(vals)
        return True

    # ------------------------------------------------------------------ the card
    def action_start(self):
        self.ensure_one()
        if not self.env.su and not self.env.user.has_group(AGENT) and self.id not in self._available_ids():
            raise UserError(_('"%s" is not for your department.', self.name))
        if self.kind == 'redirect':
            action = self.env.ref(self.redirect_action, raise_if_not_found=False) if self.redirect_action else None
            if not action:
                raise UserError(_('"%s" is not available in this database. Ask IT.', self.name))
            result = self.env['ir.actions.actions']._for_xml_id(self.redirect_action)
            if self.redirect_new_form and result.get('res_model'):
                result = {'type': 'ir.actions.act_window', 'res_model': result['res_model'],
                          'views': [(False, 'form')], 'target': 'current', 'name': self.name,
                          'context': result.get('context') or {}}
            return result
        return {
            'type': 'ir.actions.act_window', 'res_model': 'helpdesk.ticket', 'name': self.name,
            'views': [(False, 'form')], 'target': 'current',
            'context': {'default_category_id': self.id, 'default_ticket_type': self.ticket_type},
        }
