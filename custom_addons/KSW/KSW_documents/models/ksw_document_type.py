from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

# What "missing or expired" means to a handover, in the requirement rows' words.
NOT_VALID = ('missing', 'overdue')


class KswDocumentType(models.Model):
    """What a document is, who must have one, and what a missing one does.
    Configuration: a new kind of permit is a record here, not code.

    Two separate questions (user, 2026-12-23): ``required_for`` says who must
    hold it, so HR follows it in Renewals; ``handover_rule`` says whether a
    vehicle may change hands without it. A paper the authority is slow to
    issue stays required and stops nobody."""
    _name = 'ksw.document.type'
    _description = 'Document Type'
    _inherit = ['mail.thread']
    _order = 'owner_rank, sequence, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, copy=False, help='Stable key used by the code and the AI reader.')
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True, tracking=True)
    applies_to = fields.Selection([('vehicle', 'Vehicle'), ('employee', 'Employee'), ('company', 'Company')],
                                  required=True)
    owner_rank = fields.Integer(compute='_compute_owner_rank', store=True)
    required_for = fields.Selection([
        ('none', 'Nobody (optional)'),
        ('own_fleet', 'Every company vehicle'),
        ('public_transport', 'Public-transport company vehicles (نقل عام)'),
        ('water_tankers', 'Water tankers (trailer heads and Isuzu tankers)'),
        ('custodians', 'Employees who hold a vehicle'),
        ('public_transport_custodians', 'Employees who hold a public-transport vehicle (نقل عام)'),
        ('non_saudi', 'Non-Saudi employees'),
        ('all', 'Every employee'),
    ], string='Required For', required=True, default='none', tracking=True,
        help='Who must hold it. Whoever has none, or an expired one, is listed under Renewals for HR.')
    required_for_options = fields.Json(compute='_compute_required_for_options')
    # Read by every way a vehicle reaches a new driver (driver change,
    # receipt, vacation relief, replacement, a release's driver change).
    handover_rule = fields.Selection([
        ('none', 'Not Checked'),
        ('warn', 'Warn Only'),
        ('block', 'Block'),
    ], string='At a Vehicle Handover', required=True, default='none', tracking=True,
        help='When the vehicle or its new driver has no valid one. Block: the handover stops until HR registers '
             'it. Warn Only: the handover goes on, and what was missing is written on it. Not Checked: nothing '
             'is said.')
    not_valid_count = fields.Integer(string='Missing or Expired Now', compute='_compute_not_valid_count',
                                     compute_sudo=True,
                                     help='How many of those who must hold it have none, or an expired one.')
    has_expiry = fields.Boolean(default=True)
    # The istimara card no longer prints its expiry (it is in Absher): it
    # is confirmed without one, and the date is asked for until HR adds it.
    expiry_on_document = fields.Boolean(string='Expiry Printed on It', default=True)
    has_class = fields.Boolean(string='Has a Class', help='e.g. a driving licence: private, heavy, public.')
    alert_days = fields.Integer(string='Alert Days Before Expiry', default=30, tracking=True,
                                aggregator=None)
    # An employee document Odoo already has fields for: the register writes
    # them back on confirmation, so it stays the only place to enter them.
    sync_number_field = fields.Char(help='hr.employee field that receives the number.')
    sync_expiry_field = fields.Char(help='hr.employee field that receives the expiry date.')
    ai_hint = fields.Char(string='How It Looks', help='Told to the AI reader, e.g. its Arabic title.')

    _code_uniq = models.Constraint('unique(code)', 'The code must be unique.')

    # What decides the Renewals rows: they follow at once, not at night.
    _KSW_REQUIREMENT_FIELDS = {'required_for', 'applies_to', 'alert_days', 'has_expiry', 'active'}

    @api.model
    def _ksw_required_for_by_owner(self):
        """{kind of owner: who among them can be asked for a document}. A
        module adding an owner (KSW_facilities) extends it."""
        return {
            'vehicle': ['none', 'own_fleet', 'public_transport', 'water_tankers'],
            'employee': ['none', 'custodians', 'public_transport_custodians', 'non_saudi', 'all'],
        }

    @api.depends('applies_to')
    def _compute_owner_rank(self):
        """Vehicles and drivers first: theirs are the rules HR comes to change."""
        ranks = {'vehicle': 1, 'employee': 2, 'company': 9}
        for doc_type in self:
            doc_type.owner_rank = ranks.get(doc_type.applies_to, 5)

    @api.depends('applies_to')
    def _compute_required_for_options(self):
        by_owner = self._ksw_required_for_by_owner()
        for doc_type in self:
            doc_type.required_for_options = by_owner.get(doc_type.applies_to, ['none'])

    @api.constrains('applies_to', 'required_for')
    def _check_required_for(self):
        """"Every employee" on a vehicle's paper would ask nobody, silently."""
        by_owner = self._ksw_required_for_by_owner()
        owners = dict(self._fields['applies_to']._description_selection(self.env))
        choices = dict(self._fields['required_for']._description_selection(self.env))
        for doc_type in self:
            if doc_type.required_for not in by_owner.get(doc_type.applies_to, ['none']):
                raise ValidationError(_('%(t)s is a document of a %(o)s: it cannot be required for "%(r)s".',
                                        t=doc_type.name, o=owners[doc_type.applies_to],
                                        r=choices[doc_type.required_for]))

    def _compute_not_valid_count(self):
        counts = dict(self.env['ksw.document.requirement']._read_group(
            [('type_id', 'in', self.ids), ('status', 'in', NOT_VALID)], ['type_id'], ['__count']))
        for doc_type in self:
            doc_type.not_valid_count = counts.get(doc_type._origin, 0)

    @api.onchange('handover_rule')
    def _onchange_handover_rule(self):
        if self.handover_rule == 'block' and self._origin.handover_rule != 'block' and self.not_valid_count:
            return {'warning': {
                'title': _('This stops handovers today'),
                'message': _('%(n)s have no valid %(t)s: none of them can take part in a vehicle handover until HR '
                             'registers it.', n=self.not_valid_count, t=self.name),
                'type': 'notification',
            }}

    @api.model
    def _ksw_new_code(self):
        """A key for a type HR adds: the code is ours, not a question for HR."""
        number = self.sudo().with_context(active_test=False).search([], order='id desc', limit=1).id + 1
        while self.sudo().with_context(active_test=False).search_count([('code', '=', 'type_%s' % number)]):
            number += 1
        return 'type_%s' % number

    @api.model_create_multi
    def create(self, vals_list):
        types = self.browse()
        for vals in vals_list:
            types |= super().create([dict(vals, code=vals.get('code') or self._ksw_new_code())])
        # Data files of a module being installed: the nightly sync (or the
        # migration) follows, not one full pass per record.
        if not self.env.context.get('install_mode') and types.filtered(lambda t: t.required_for != 'none'):
            self.env['ksw.document.requirement']._ksw_sync()
        return types

    def write(self, vals):
        res = super().write(vals)
        if self._KSW_REQUIREMENT_FIELDS & set(vals):
            self.env['ksw.document.requirement']._ksw_sync()
        return res

    @api.model
    def _ksw_handover_rule_of(self, code):
        """The rule in force for a type: one nobody must hold is not checked."""
        doc_type = self.sudo().search([('code', '=', code)], limit=1)
        return doc_type.handover_rule if doc_type and doc_type.required_for != 'none' else 'none'

    def action_open_not_valid(self):
        """The rows behind the count, in Renewals."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('KSW_documents.action_ksw_document_requirement')
        return dict(action, domain=[('type_id', '=', self.id), ('status', 'in', NOT_VALID)], context={},
                    display_name=self.name)
