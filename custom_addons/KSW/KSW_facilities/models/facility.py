from odoo import api, fields, models

KINDS = [
    ('well', 'Well'),
    ('filling_station', 'Filling Station'),
    ('water_plant', 'Water Plant'),
    ('compound_building', 'Compound Building'),
    ('branch_premises', 'Branch Premises'),
    ('workshop', 'Workshop'),
    ('warehouse', 'Warehouse'),
    ('other', 'Other'),
]


class KswFacility(models.Model):
    """A place the company runs that holds licences of its own and that
    requests can be about: a well, a filling station, a compound building."""
    _name = 'ksw.facility'
    _description = 'Facility'
    _inherit = ['mail.thread', 'ksw.document.owner.mixin']
    _order = 'kind, name'

    name = fields.Char(required=True, tracking=True)
    code = fields.Char(help='Short reference used by the people who run it, e.g. W-07.')
    kind = fields.Selection(KINDS, required=True, default='well', tracking=True, index=True)
    department_id = fields.Many2one('hr.department', string='Department', tracking=True, index=True,
                                    help='The department that runs it: its head and their assistant raise requests about it.')
    business_unit_id = fields.Many2one(
        'ksw.business.unit', string='Business Unit', compute='_compute_business_unit', store=True,
        readonly=False, index=True)
    responsible_id = fields.Many2one('hr.employee', string='Person in Charge', tracking=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    registration_id = fields.Many2one(
        'ksw.company.registration', string='Registration (CR)',
        domain="[('company_id', '=', company_id)]",
        help='The commercial registration the facility operates under; its licences are issued to it.')
    location = fields.Char(help='City and district, or the site name drivers use.')
    note = fields.Text()
    active = fields.Boolean(default=True)
    x_document_ids = fields.One2many('ksw.document', 'facility_id', string='Licences',
                                     domain=[('state', '!=', 'replaced')])

    @api.depends('department_id.x_effective_business_unit_id')
    def _compute_business_unit(self):
        for facility in self:
            if facility.department_id:
                facility.business_unit_id = facility.department_id.x_effective_business_unit_id

    @api.depends('name', 'code')
    def _compute_display_name(self):
        for facility in self:
            facility.display_name = ' · '.join(filter(None, [facility.code, facility.name]))

    # ------------------------------------------------------------------ owner of documents
    def _ksw_doc_owner_field(self):
        return 'facility_id'

    def _ksw_required_types(self):
        types = self.env['ksw.document.type'].sudo().search(
            [('applies_to', '=', 'facility'), ('required_for', '=', 'facilities')])
        return {f.id: types.filtered(lambda t: not t.x_facility_kind or t.x_facility_kind == f.kind)
                for f in self}

    def _ksw_requirement_candidates(self):
        return self.sudo().search([])

    # ------------------------------------------------------------------ scope
    @api.model
    def _ksw_scope_domain(self, user=None):
        """Facilities a user answers for: those of the departments they head or
        assist on, and the ones they are in charge of. Not every member of the
        department: the card list stays short, and anyone can still use
        Something Else."""
        user = (user or self.env.user).sudo()
        depts = set(user._ksw_headed_department_ids()) | set(user._ksw_assisted_department_ids())
        return ['|', ('department_id', 'in', sorted(depts)), ('responsible_id.user_id', '=', user.id)]

    def action_add_document(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'res_model': 'ksw.document', 'views': [(False, 'form')],
            'target': 'current', 'name': self.env._('New Licence'),
            'context': {'default_applies_to': 'facility', 'default_facility_id': self.id},
        }
