"""KSW Salesperson Profile — yearly target with 12-month breakdown.

Defines the role of a salesperson (sales / collect / both) and the
per-year sales / collection target. The yearly figure is split into
12 monthly target rows on creation; admins may override individual
months for seasonality.

The :class:`ksw.sales.commission.line` reads the matching monthly
target via :meth:`_get_targets` so the accountant entering achieved
numbers immediately sees the achievement percentage.
"""
from datetime import date

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


ROLE_SELECTION = [
    ('sales', 'Salesman'),
    ('collect', 'Collector'),
    ('both', 'Salesman & Collector'),
]
# The sections of a Sales & Collection sheet: the three roles, plus the
# company-wide collection line (the workbook's «هدف بدون المتعثر / محمد فارس»).
LINE_TYPE_SELECTION = ROLE_SELECTION + [('total', 'Company Total')]


class KswSalespersonProfile(models.Model):
    _name = 'ksw.salesperson.profile'
    _description = 'KSW Salesperson Profile (yearly target)'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'year desc, employee_id'
    _rec_name = 'display_name'

    employee_id = fields.Many2one(
        'hr.employee', required=True, ondelete='restrict', tracking=True,
    )
    year = fields.Integer(
        required=True, tracking=True,
        default=lambda s: fields.Date.context_today(s).year,
    )
    role = fields.Selection(
        ROLE_SELECTION, required=True, default='sales', tracking=True,
        help='Drives which kind of commission rules apply: sales, '
             'collection, or combined.',
    )
    annual_sales_target = fields.Monetary(tracking=True)
    annual_collection_target = fields.Monetary(tracking=True)
    currency_id = fields.Many2one(
        'res.currency', default=lambda s: s.env.company.currency_id,
        required=True,
    )
    target_line_ids = fields.One2many(
        'ksw.salesperson.target.line', 'profile_id', copy=True,
    )
    # ------------------------------------------------------------------
    # Explicit rule assignments — override auto-resolution per kind
    # ------------------------------------------------------------------
    sales_rule_id = fields.Many2one(
        'ksw.sales.commission.rule',
        domain=[('kind', '=', 'sales')],
        string='Sales Commission Rule',
        help='Rule used to calculate sales commission for this employee. '
             'If blank, the system auto-selects the most specific active '
             'rule that matches this employee (scope matching).',
    )
    collection_rule_id = fields.Many2one(
        'ksw.sales.commission.rule',
        domain=[('kind', '=', 'collection')],
        string='Collection Commission Rule',
        help='Rule used to calculate collection commission for this employee. '
             'If blank, auto-selected by scope matching.',
    )
    combined_rule_id = fields.Many2one(
        'ksw.sales.commission.rule',
        domain=[('kind', '=', 'combined')],
        string='Combined Commission Rule',
        help='Combined (sales + collection) rule for this employee. '
             'If blank, auto-selected by scope matching.',
    )
    split_ids = fields.One2many(
        'ksw.salesperson.profile.client.split', 'profile_id',
        string='Client Splits',
    )
    # ------------------------------------------------------------------
    # Collection Manager special flag
    # ------------------------------------------------------------------
    x_collection_based_on_total = fields.Boolean(
        string='Collection Based on Total',
        tracking=True,
        help='When enabled, the Excel import sets this employee\'s '
             'Achieved Collection to the grand total of ALL collections '
             'across every rep in the Excel file — not just the rows '
             'labelled with this employee\'s name. '
             'Use for the Collection Manager whose commission is driven '
             'by overall company collection performance.',
    )
    x_sales_excluded_accounts = fields.Char(
        string='Sales Left Out (BAS Accounts)',
        tracking=True,
        help='BAS customer accounts, comma separated, whose sales Pull from '
             'BAS leaves out of this employee\'s sales line — e.g. the '
             'distilled-water customer whose commission is worked '
             'separately (7% of the margin, paid after collection) and '
             'entered as an addition. Collections are not affected.',
    )
    x_sales_ytd_opening = fields.Monetary(
        string='Sales This Year Brought Forward', tracking=True,
        help='His sales from January to the month below, as the accountant '
             'carried them before Odoo took over (the workbook\'s «اجمالي '
             'مبيعات» running total). Odoo adds every later month to it.')
    x_sales_ytd_opening_until = fields.Date(
        string='Brought Forward Up To', tracking=True,
        help='Last month the amount above covers (any day of that month).')
    x_type_rule_ids = fields.One2many(
        'ksw.salesperson.profile.type.rule', 'profile_id',
        string='Rule per Commission Type',
        help='Which rule pays each of this employee\'s commission types '
             '(Salesman / Collector / Salesman & Collector lines that Pull '
             'from BAS creates). A type listed here with no rule of a kind '
             'earns nothing of that kind. Types not listed fall back to the '
             'rules above.')
    active = fields.Boolean(default=True)
    note = fields.Text()

    x_bas_collection_target_today = fields.Monetary(
        string='BAS Collection Target (Today)',
        compute='_compute_bas_collection_target_today',
        help='Live reference figure: the aged (overdue, past each '
             'customer\'s own BAS credit term) open balance across every '
             'customer this employee currently collects for, as of today. '
             'This is what actually feeds the Collection Target on the '
             'monthly commission sheet (via the "Pull from BAS" button) — '
             'the Annual Collection Target / monthly split below are no '
             'longer used for that calculation, kept only for historical '
             'reference. Limited to this fiscal year\'s BAS data — debt '
             'carried over from before Jan 1 is not visible here.',
    )

    display_name = fields.Char(compute='_compute_display_name', store=True)

    _unique_employee_year = models.Constraint(
        'UNIQUE(employee_id, year)',
        'A salesperson can only have one profile per year.',
    )

    @api.depends('employee_id', 'year')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = (
                f"{rec.employee_id.name or ''} — {rec.year}"
                if rec.employee_id else (str(rec.year) if rec.year else '')
            )

    def _compute_bas_collection_target_today(self):
        # Raw BAS is finance-only; the figure is computed for any reader.
        BasCustomer = self.env['ksw.bas.customer'].sudo()
        today = fields.Date.context_today(self)
        for rec in self:
            rec.x_bas_collection_target_today = (
                BasCustomer._compute_collection_target(rec.employee_id, today)
                if rec.employee_id else 0.0)

    # ------------------------------------------------------------------
    # CRUD — seed 12 monthly rows on create / when annual totals change
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        recs = super().create(vals_list)
        for rec in recs:
            if not rec.target_line_ids:
                rec._seed_monthly_lines()
        return recs

    def _seed_monthly_lines(self):
        """Create 12 monthly target rows, evenly splitting the
        annual figures across months. Existing rows are kept.
        """
        Line = self.env['ksw.salesperson.target.line']
        for rec in self:
            existing = {l.month: l for l in rec.target_line_ids}
            sales_share = (rec.annual_sales_target or 0.0) / 12.0
            coll_share = (rec.annual_collection_target or 0.0) / 12.0
            for m in range(1, 13):
                if str(m) in existing:
                    continue
                Line.create({
                    'profile_id': rec.id,
                    'month': str(m),
                    'sales_target': sales_share,
                    'collection_target': coll_share,
                })

    def action_redistribute_targets(self):
        """Reset the 12 monthly rows to an even split of the current
        annual totals — overwrites manual overrides.
        """
        for rec in self:
            sales_share = (rec.annual_sales_target or 0.0) / 12.0
            coll_share = (rec.annual_collection_target or 0.0) / 12.0
            for line in rec.target_line_ids:
                line.write({
                    'sales_target': sales_share,
                    'collection_target': coll_share,
                })

    # ------------------------------------------------------------------
    # Public lookup
    # ------------------------------------------------------------------
    @api.model
    def _get_targets(self, employee, period, ctype=None):
        """Return ``(sales_target, collection_target, profile)`` for the
        given employee/period. ``period`` is a date (first-of-month).

        ``sales_target`` still comes from the manually-entered monthly
        split on the profile (``target_line_ids`` / ``annual_sales_target``
        even split), unchanged.

        ``collection_target`` is derived live from BAS AR aging — the sum
        of overdue balance (past each customer's own BAS credit term)
        across every customer this employee collects for, as of the last
        day of ``period`` — see ``ksw.bas.customer._compute_collection_target``.
        It does NOT depend on a ``ksw.salesperson.profile`` existing, so an
        employee with no profile record can still show a computed
        collection target (their sales target is then 0, as before).
        """
        if not employee or not period:
            return (0.0, 0.0, self.browse())
        period = fields.Date.to_date(period)
        profile = self.sudo().search([
            ('employee_id', '=', employee.id),
            ('year', '=', period.year),
            ('active', '=', True),
        ], limit=1)

        sales_target = profile._monthly_sales_target(period)

        period_end = period + relativedelta(months=1) - relativedelta(days=1)
        collection_target = self.env['ksw.bas.customer'].sudo()._compute_collection_target(
            employee, period_end, ctype=ctype)

        return (sales_target, collection_target, profile)


    def _monthly_sales_target(self, period):
        """This profile's sales target for the month of ``period``."""
        if not self:
            return 0.0
        self.ensure_one()
        period = fields.Date.to_date(period)
        line = self.target_line_ids.filtered(
            lambda l: l.month == str(period.month))
        return (line[0].sales_target if line
                else (self.annual_sales_target or 0.0) / 12.0)


class KswSalespersonTargetLine(models.Model):
    _name = 'ksw.salesperson.target.line'
    _description = 'KSW Salesperson Monthly Target'
    _order = 'profile_id, month'

    @api.depends('profile_id', 'month')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = ' · '.join(filter(None, [
                rec.profile_id.display_name,
                dict(rec._fields['month']._description_selection(rec.env)).get(rec.month),
            ])) or str(rec.id)

    profile_id = fields.Many2one(
        'ksw.salesperson.profile', required=True, ondelete='cascade',
    )
    month = fields.Selection(
        [(str(i), date(2000, i, 1).strftime('%B')) for i in range(1, 13)],
        required=True,
    )
    sales_target = fields.Monetary()
    collection_target = fields.Monetary()
    currency_id = fields.Many2one(
        related='profile_id.currency_id', store=True, readonly=True,
    )

    _unique_profile_month = models.Constraint(
        'UNIQUE(profile_id, month)',
        'Each month can only appear once per profile.',
    )

    @api.constrains('sales_target', 'collection_target')
    def _check_non_negative(self):
        for rec in self:
            if (rec.sales_target or 0.0) < 0 \
                    or (rec.collection_target or 0.0) < 0:
                raise ValidationError(_(
                    "Monthly targets must be zero or positive."))


class KswSalespersonProfileClientSplit(models.Model):
    """A named client-bucket on a salesperson profile.

    Each split defines a GROUP of clients (taken from the commission
    rule's ``partner_ids``) whose sales/collection are isolated into
    a dedicated commission sheet line and evaluated with their own rule.

    The main (general) sheet line for the same employee will receive
    the REMAINDER — i.e. total achieved minus the sum of all splits.

    Example:
        Employee "Noufal" has:
          • General rule: Sales & Collection for all regular clients
          • Split "Special Clients Sales": rule = "Noufal Special Clients"
            (scope=employee_client, partner_ids=[Client A, Client B, Client C])
            role = 'sales'  → sales commission only, no collection

        On the commission sheet, Noufal will have two lines:
          1. General line  — achieved_sales = total − (A+B+C); + collection
          2. "Special Clients Sales" line — achieved_sales = A+B+C; no collection
    """
    _name = 'ksw.salesperson.profile.client.split'
    _description = 'KSW Salesperson Profile — Client Split Rule'
    _order = 'profile_id, sequence, id'

    @api.depends('profile_id', 'label')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = ' · '.join(filter(None, [
                rec.profile_id.display_name,
                rec.label,
            ])) or str(rec.id)

    profile_id = fields.Many2one(
        'ksw.salesperson.profile', required=True, ondelete='cascade',
    )
    sequence = fields.Integer(default=10)
    label = fields.Char(
        required=True,
        help='Short description of this bucket, '
             'e.g. "Special Clients — Sales Only".',
    )
    rule_id = fields.Many2one(
        'ksw.sales.commission.rule',
        required=True, ondelete='restrict',
        domain=[('scope', 'in', ['client', 'employee_client']),
                ('active', '=', True)],
        string='Commission Rule',
        help='Rule for this client group. Its Clients list (partner_ids) '
             'defines which customers belong to this split bucket. '
             'Must have scope "Client-specific" or "Employee + Client".',
    )
    role = fields.Selection(
        ROLE_SELECTION, required=True, default='sales',
        help='Commission type applied to this client bucket (sales-only '
             'is the most common for special-client splits).',
    )
    client_names = fields.Char(
        compute='_compute_client_names', string='Clients',
        help='Names of clients from the rule, shown for quick reference.',
    )

    @api.depends('rule_id', 'rule_id.partner_ids')
    def _compute_client_names(self):
        for rec in self:
            names = rec.rule_id.partner_ids.mapped('name')
            rec.client_names = ', '.join(names) if names else '—'







class KswSalespersonProfileTypeRule(models.Model):
    """One commission type of one employee, and the rule that pays it.

    The commission workbook pays the same person in several sections —
    e.g. Abu Sadeq on the customers he sells and collects (50/75/100 tiers)
    and, separately, on customers he only collects (65% threshold).
    """
    _name = 'ksw.salesperson.profile.type.rule'
    _description = 'Salesperson Profile: rule per commission type'
    _order = 'profile_id, commission_type, id'

    @api.depends('profile_id', 'commission_type')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = ' · '.join(filter(None, [
                rec.profile_id.display_name,
                dict(rec._fields['commission_type']._description_selection(rec.env)).get(rec.commission_type),
            ])) or str(rec.id)

    profile_id = fields.Many2one(
        'ksw.salesperson.profile', required=True, ondelete='cascade')
    commission_type = fields.Selection(
        LINE_TYPE_SELECTION, string='Type', required=True)
    rule_id = fields.Many2one(
        'ksw.sales.commission.rule', string='Rule', required=True,
        ondelete='restrict')
    rule_kind = fields.Selection(related='rule_id.kind')
