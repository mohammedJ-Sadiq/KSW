from odoo import _, api, fields, models, tools
from odoo.exceptions import ValidationError

EMAIL_CHOICES = [
    ('now', 'Immediately'),
    ('daily', 'Daily Summary'),
    ('off', 'Never'),
]


class KswNotificationType(models.Model):
    """One kind of notification: a line of the settings page.

    A kind is a set of documents (technical model names, like Home's
    `ksw.home.inbox.source`: a model that is not installed is ignored). Every
    message on such a document follows its kind, so no app needs code for it.

    Who decides, as in Workday and Oracle: the administrator sets the company
    default and may lock it, the person chooses within that. With neither, the
    person's general Odoo setting (email / in Odoo) applies, so installing
    this changes nobody's email until somebody chooses.
    """
    _name = 'ksw.notification.type'
    _description = 'Notification Kind'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    app = fields.Char(string='App', required=True, translate=True)
    note = fields.Char(translate=True, help='Shown under the name on the settings page.')
    icon = fields.Char(default='fa-bell-o', help='Font Awesome class, e.g. fa-tint.')
    sequence = fields.Integer(default=100)
    active = fields.Boolean(default=True)
    model_names = fields.Char(
        string='Documents', required=True,
        help='Technical model names, separated by commas, e.g. hr.leave. '
             'Ignored while their module is not installed.')
    default_email = fields.Selection(
        EMAIL_CHOICES, string='Company Default',
        help="How it is emailed to a person who chose nothing. Empty: the person's "
             'general setting. It is always kept in Odoo.')
    user_can_change = fields.Boolean(
        string='People May Change It', default=True,
        help='Off: the company default applies to everyone, whatever they chose.')
    preference_ids = fields.One2many('ksw.notification.preference', 'type_id')
    preference_count = fields.Integer(string='Own Choices', compute='_compute_preference_count')

    @api.depends('preference_ids')
    def _compute_preference_count(self):
        for kind in self:
            kind.preference_count = len(kind.preference_ids)

    def _models(self):
        self.ensure_one()
        return [name.strip() for name in (self.model_names or '').split(',') if name.strip()]

    @api.constrains('model_names', 'active')
    def _check_model_names(self):
        owner = {}
        for kind in self.sudo().search([]):
            for name in kind._models():
                if owner.setdefault(name, kind) != kind:
                    raise ValidationError(_(
                        '%(model)s is already in "%(kind)s"; a document belongs to one kind.',
                        model=name, kind=owner[name].name))

    @api.model_create_multi
    def create(self, vals_list):
        kinds = super().create(vals_list)
        self.env.registry.clear_cache()
        return kinds

    def write(self, vals):
        res = super().write(vals)
        self.env.registry.clear_cache()
        return res

    def unlink(self):
        res = super().unlink()
        self.env.registry.clear_cache()
        return res

    # ------------------------------------------------------------------
    # Who gets it how
    # ------------------------------------------------------------------
    @api.model
    @tools.ormcache()
    def _id_by_model(self):
        return {name: kind.id for kind in self.sudo().search([]) for name in kind._models()}

    @api.model
    def _for_model(self, model_name):
        return self.browse(self._id_by_model().get(model_name))

    def _resolve(self, users):
        """{user id: (choice, who decided)}: the person ('mine'), the company
        ('company') or the person's general setting ('general'). An empty
        recordset stands for a document no kind covers."""
        kind = self.sudo()
        mine = {}
        if kind and kind.user_can_change:
            mine = {p.user_id.id: p.email for p in self.env['ksw.notification.preference'].sudo().search([
                ('type_id', '=', kind.id), ('user_id', 'in', users.ids), ('email', '!=', False)])}
        result = {}
        for user in users.sudo():
            if user.id in mine:
                result[user.id] = (mine[user.id], 'mine')
            elif kind.default_email:
                result[user.id] = (kind.default_email, 'company')
            else:
                result[user.id] = ('off' if user.notification_type == 'inbox' else 'now', 'general')
        return result

    def _phone_choices(self, users):
        """{user id: 'on'/'off'} for those who chose. The lock is about email;
        his own phone stays his own."""
        return {p.user_id.id: p.phone for p in self.env['ksw.notification.preference'].sudo().search([
            ('type_id', 'in', self.ids), ('user_id', 'in', users.ids), ('phone', '!=', False)])}

    def action_view_preferences(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.name,
            'res_model': 'ksw.notification.preference',
            'view_mode': 'list',
            'domain': [('type_id', '=', self.id)],
            'context': {'default_type_id': self.id},
        }
