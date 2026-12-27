from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.addons.KSW_form_guide import at_field


class KswWorkshopTechnician(models.Model):
    """Who can be named on a labor line: the workshop's own technicians, plus
    the one standing entry for work sent outside.

    A model of its own rather than a domain on `hr.employee`, because the
    picker has to offer one thing that is not a person — "External Service
    Location". The alternative, a placeholder employee record, would turn up
    in every employee picker in the database and inflate the headcount: the
    exact trap the legacy history import already walked into (83 placeholder
    employees, archived by the 19.0.7.0.0 migration).

    This is the single source of truth. The "Workshop Technician" checkbox on
    the employee form is a view onto it (see hr_employee.py), not a second
    store — ticking it creates the row here, unticking archives it — so there
    is no mirror to rot.
    """
    _name = 'ksw.workshop.technician'
    _description = 'Workshop Technician'
    # is_external sorts False first, so the people come first and "External
    # Service Location" sits at the bottom of the dropdown.
    _order = 'is_external, name'

    name = fields.Char(
        compute='_compute_name', store=True, readonly=False,
        help="Taken from the linked employee and kept in step if they are renamed. "
             "Free text for a technician who has no employee record.")
    employee_id = fields.Many2one(
        'hr.employee', string='Employee', ondelete='cascade',
        help="Optional. Leave empty for someone who works in the shop but has no "
             "employee record in Odoo.")
    is_external = fields.Boolean(
        readonly=True,
        help="Marks the single built-in 'External Service Location' entry, which "
             "stands for any job sent outside the workshop.")
    active = fields.Boolean(default=True)
    note = fields.Char()
    # Empty only on External Service Location, which every workshop may name.
    workshop_id = fields.Many2one(
        'ksw.workshop', string='Workshop', ondelete='restrict', index=True,
        default=lambda self: self.env['ksw.workshop.client']._default_workshop_id(),
        help="Where this technician works: he is offered on that workshop's repairs "
             "only, and sees that workshop's in-progress jobs.")

    # NULLs do not collide in a Postgres unique index, so several by-name-only
    # technicians are fine; only the employee link is one-to-one.
    _employee_uniq = models.Constraint(
        'unique(employee_id)',
        'This employee is already registered as a workshop technician.',
    )

    @api.constrains('name')
    def _check_name(self):
        for technician in self:
            if not (technician.name or '').strip():
                raise at_field(ValidationError(_(
                    'A workshop technician needs a name. Link an employee, or type one.'
                )), technician, 'name')

    # The technician record rule reads the workshop through the user's
    # employee (res.users._ksw_workshop_scope_ids), and rule domains are
    # cached per user.
    def _check_workshop_rights(self):
        """A manager keeps his own workshops' technicians only; External
        Service Location and other workshops' staff are the administrator's
        (user, 2026-11-30)."""
        if self.env.su or self.env.user.has_group('base.group_system'):
            return
        mine = set(self.env.user._ksw_workshop_scope_ids())
        for technician in self:
            if technician.workshop_id.id not in mine:
                raise UserError(_(
                    '%s works in another workshop, or in every workshop. Only an '
                    'administrator can change it.', technician.display_name))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._check_workshop_rights()
        self.env.registry.clear_cache()
        return records

    def write(self, vals):
        self._check_workshop_rights()
        res = super().write(vals)
        if 'workshop_id' in vals:
            self._check_workshop_rights()
        if {'workshop_id', 'employee_id', 'active'} & vals.keys():
            self.env.registry.clear_cache()
        return res

    def unlink(self):
        self._check_workshop_rights()
        return super().unlink()

    @api.depends('employee_id', 'employee_id.name')
    def _compute_name(self):
        for technician in self:
            if technician.employee_id:
                technician.name = technician.employee_id.name
            elif not technician.name:
                technician.name = False
