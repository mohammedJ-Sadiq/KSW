"""The HR Desk itself: one per company.

Who may assign requests is data here, not a security group. The HR Desk
Manager (a group the administrator grants) names the Coordinators, so
changing the assistant needs no access-rights change (KSW access policy:
only a Settings administrator grants rights). Coordinators are picked from
the HR Desk Team, whose group already gives them the screens.
"""
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

TEAM = 'KSW_hr_helpdesk.group_hr_desk_team'
MANAGER = 'KSW_hr_helpdesk.group_hr_desk_manager'


class KswHrDesk(models.Model):
    _name = 'ksw.hr.desk'
    _description = 'HR Desk'
    _inherit = ['mail.thread']

    name = fields.Char(required=True, default='HR Desk', translate=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    coordinator_ids = fields.Many2many(
        'res.users', 'ksw_hr_desk_coordinator_rel', 'desk_id', 'user_id', string='Coordinators',
        domain=lambda self: [('all_group_ids', 'in', self.env.ref(TEAM).id), ('share', '=', False)],
        tracking=True,
        help='Members of the HR Desk Team who assign and reassign requests, besides the HR Desk '
             'Manager. They do not see confidential requests.')
    x_team_ids = fields.Many2many('res.users', compute='_compute_people', string='HR Desk Team')
    x_manager_ids = fields.Many2many('res.users', compute='_compute_people', string='HR Desk Managers')

    _company_uniq = models.Constraint('unique(company_id)', 'Each company has one HR Desk.')

    def _compute_people(self):
        team = self.env.ref(TEAM).sudo().all_user_ids.filtered(lambda u: u.active and not u.share)
        managers = self.env.ref(MANAGER).sudo().all_user_ids.filtered(lambda u: u.active and not u.share)
        for desk in self:
            desk.x_team_ids = team
            desk.x_manager_ids = managers

    @api.constrains('coordinator_ids')
    def _check_coordinators(self):
        team = self.env.ref(TEAM).sudo().all_user_ids
        for desk in self:
            outside = desk.coordinator_ids - team
            if outside:
                raise ValidationError(_('Coordinators come from the HR Desk Team: %s is not on it.',
                                        ', '.join(outside.mapped('name'))))

    def write(self, vals):
        if not self.env.su and not self.env.user.has_group(MANAGER):
            raise UserError(_('Only the HR Desk Manager changes the desk settings.'))
        return super().write(vals)

    @api.model
    def _get_desk(self, company=None):
        company = company or self.env.company
        desk = self.sudo().search([('company_id', '=', company.id)], limit=1)
        if not desk:
            desk = self.sudo().create({'company_id': company.id})
        return desk

    # ------------------------------------------------------------------ people
    @api.model
    def _managers(self):
        return self.env.ref(MANAGER).sudo().all_user_ids.filtered(lambda u: u.active and not u.share)

    @api.model
    def _coordinators(self, company=None):
        """Who assigns: the HR Desk Managers and the named Coordinators."""
        desk = self._get_desk(company)
        return self._managers() | desk.coordinator_ids.filtered('active')

    @api.model
    def _is_coordinator(self, user=None):
        user = user or self.env.user
        return user.has_group(MANAGER) or user in self._get_desk().coordinator_ids

    def action_open_settings(self):
        desk = self._get_desk()
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': desk.id,
            'view_mode': 'form', 'name': _('Desk Settings'), 'target': 'current',
        }

    # ------------------------------------------------------------------ digest
    def _post_digest(self, partners, title, tickets):
        rows = Markup('')
        for t in tickets:
            rows += Markup('<li><a href="/odoo/ksw.hr.ticket/%(id)s">%(ref)s</a> · %(cat)s · %(who)s</li>') % {
                'id': t.id, 'ref': t.name, 'cat': t.category_id.name,
                'who': t.user_id.name or _('not assigned')}
        body = Markup('<p><b>%(t)s</b></p><ul>%(r)s</ul>') % {'t': title, 'r': rows}
        self.sudo().message_post(body=body, partner_ids=partners.ids, subtype_xmlid='mail.mt_comment',
                                 message_type='comment')
