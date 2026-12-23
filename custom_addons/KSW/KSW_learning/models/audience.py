from odoo import api, fields, models


class KswLearningAudience(models.Model):
    """Who a lesson is for: a role as people name it (Supervisor, HR, Driver),
    mapped to the access groups that carry it. Only used to put a person's own
    lessons first; what he may SEE follows the app's menu, not this."""
    _name = 'ksw.learning.audience'
    _description = 'Learning Centre: Role'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, copy=False, help='Key used by content packs.')
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    group_ids = fields.Many2many(
        'res.groups', string='Access Groups',
        help='A user holding any of these is in this role.')
    managers = fields.Boolean(
        string='Everyone Who Manages People',
        help='Department managers and anyone with employees reporting to them.')
    everyone = fields.Boolean(help='Every user is in this role.')

    _code_unique = models.Constraint('unique(code)', 'This role key is already used.')

    @api.model
    def _of_user(self):
        """The roles of the current user."""
        user = self.env.user
        audiences = self.sudo().search([])
        manages = None
        mine = self.browse()
        for audience in audiences:
            if audience.everyone or (audience.group_ids & user.all_group_ids):
                mine |= audience
            elif audience.managers:
                if manages is None:
                    employee = user.employee_id.sudo()
                    manages = bool(employee and (
                        employee.child_ids
                        or self.env['hr.department'].sudo().search_count(
                            [('manager_id', '=', employee.id)], limit=1)))
                if manages:
                    mine |= audience
        return mine
