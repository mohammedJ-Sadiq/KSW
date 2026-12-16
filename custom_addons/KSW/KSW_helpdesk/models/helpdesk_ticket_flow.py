"""Helpdesk revision (Dec 2026 UI review).

* The queue reaches Home: an unassigned open ticket waits on every agent, an
  assigned one on its agent, a ticket On Hold "waiting for the requester" on
  the requester (KSWCO: 36 of 60 closed tickets were never assigned, so the
  "assigned to me" source never showed them to anyone).
* One closing route: moving a ticket into a closed stage by any means (Close
  Ticket, the status bar, a kanban drag) asks for resolution notes and emails
  the requester. Before, only the button did (KSWCO: 7 closed with no notes).
* Due time from priority and type, as service desks run an SLA; a typed
  deadline still wins (KSWCO: a deadline was typed on 3 of 64 tickets).
"""
from datetime import datetime, time, timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain
from odoo.tools import is_html_empty

# Working days to resolve, by priority, then by type when it matters.
DUE_DAYS = {'3': 0, '2': 1, '0': 5}
DUE_DAYS_MEDIUM = {'incident': 2, 'request': 5}
URGENT_HOURS = 4


class HelpdeskTicketFlow(models.Model):
    _inherit = 'helpdesk.ticket'

    x_hold_reason = fields.Selection([
        ('requester', 'Waiting for the requester'),
        ('supplier', 'Waiting for a supplier'),
        ('part', 'Waiting for a part'),
        ('other', 'Other'),
    ], string='On Hold Because', tracking=True, copy=False)
    x_is_on_hold = fields.Boolean(string='On Hold', compute='_compute_is_on_hold')
    x_due_date = fields.Datetime(
        string='Due', compute='_compute_due_date', store=True,
        help='From the priority and type (Urgent: 4 working hours; High: 1 working day; '
             'Medium: 2 for an incident, 5 for a request; Low: 5). A typed deadline wins.')
    x_days_open = fields.Integer(string='Days Open', compute='_compute_days_open')
    x_next_text = fields.Char(string='Next', compute='_compute_next_text')
    x_is_pending_my_action = fields.Boolean(
        string='Waiting for Me', compute='_compute_is_pending_my_action',
        search='_search_is_pending_my_action')

    # ------------------------------------------------------------------ hold
    @api.model
    def _ksw_hold_stage(self):
        return self.env.ref('KSW_helpdesk.stage_on_hold', raise_if_not_found=False)

    @api.depends('stage_id')
    def _compute_is_on_hold(self):
        hold = self._ksw_hold_stage()
        for ticket in self:
            ticket.x_is_on_hold = bool(hold) and ticket.stage_id == hold

    # ------------------------------------------------------------------ due
    @api.depends('create_date', 'priority', 'ticket_type', 'deadline')
    def _compute_due_date(self):
        calendar = self.env.company.resource_calendar_id
        for ticket in self:
            if ticket.deadline:
                ticket.x_due_date = datetime.combine(ticket.deadline, time(23, 59))
                continue
            start = ticket.create_date or fields.Datetime.now()
            # Working time from the company calendar; calendar time when it has no hours.
            if ticket.priority == '3':
                due = (calendar and calendar.plan_hours(URGENT_HOURS, start)) or start + timedelta(hours=URGENT_HOURS)
            else:
                days = DUE_DAYS.get(ticket.priority) or DUE_DAYS_MEDIUM.get(ticket.ticket_type, 2)
                due = (calendar and calendar.plan_days(days, start)) or start + timedelta(days=days)
            ticket.x_due_date = due.replace(tzinfo=None)

    def _compute_is_overdue(self):
        now = fields.Datetime.now()
        for ticket in self:
            ticket.is_overdue = bool(ticket.x_due_date and ticket.x_due_date < now and not ticket.is_closed)

    def _search_is_overdue(self, operator, value):
        if operator in ('in', 'not in'):
            wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            wanted = (operator == '=') == bool(value)
        else:
            return NotImplemented
        overdue = Domain([('x_due_date', '<', fields.Datetime.now()), ('is_closed', '=', False)])
        return overdue if wanted else ~overdue

    @api.depends('create_date', 'close_date')
    def _compute_days_open(self):
        now = fields.Datetime.now()
        for ticket in self:
            ticket.x_days_open = ((ticket.close_date or now) - ticket.create_date).days if ticket.create_date else 0

    # ------------------------------------------------------------------ who acts
    def _pending_domain(self):
        user = self.env.user
        open_ = Domain('is_closed', '=', False)
        hold = self._ksw_hold_stage()
        not_on_hold = Domain('stage_id', '!=', hold.id) if hold else Domain.TRUE
        parts = []
        if user.has_group('KSW_helpdesk.group_helpdesk_agent'):
            parts.append(open_ & not_on_hold & (Domain('user_id', '=', user.id) | Domain('user_id', '=', False)))
        if hold:
            parts.append(open_ & Domain('stage_id', '=', hold.id) & Domain('x_hold_reason', '=', 'requester')
                         & Domain('employee_id.user_id', '=', user.id))
        return Domain.OR(parts) if parts else Domain.FALSE

    @api.depends_context('uid')
    def _compute_is_pending_my_action(self):
        mine = set(self.search(self._pending_domain()).ids) if self.ids else set()
        for ticket in self:
            ticket.x_is_pending_my_action = ticket.id in mine

    def _search_is_pending_my_action(self, operator, value):
        if operator in ('in', 'not in'):
            wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            wanted = (operator == '=') == bool(value)
        else:
            return NotImplemented
        domain = self._pending_domain()
        return domain if wanted else ~domain

    @api.depends_context('uid')
    @api.depends('stage_id', 'user_id', 'x_hold_reason', 'is_closed', 'create_date')
    def _compute_next_text(self):
        hold = self._ksw_hold_stage()
        for ticket in self:
            if not ticket.id:
                ticket.x_next_text = False
            elif ticket.is_closed:
                ticket.x_next_text = _('Closed by %(who)s on %(date)s.', who=ticket.closed_by.name or '',
                                       date=fields.Date.to_string(ticket.close_date) if ticket.close_date else '')
            elif hold and ticket.stage_id == hold:
                if ticket.x_hold_reason == 'requester' and ticket.employee_id.user_id == self.env.user:
                    ticket.x_next_text = _('IT needs something from you: reply in the messages below. '
                                           'Your reply sends the ticket back to IT.')
                else:
                    reason = dict(self._fields['x_hold_reason']._description_selection(self.env)).get(
                        ticket.x_hold_reason) or _('On hold')
                    ticket.x_next_text = _('%(reason)s (open %(days)s days).', reason=reason, days=ticket.x_days_open)
            elif not ticket.user_id:
                ticket.x_next_text = _('Waiting for IT to pick it up (open %(days)s days).', days=ticket.x_days_open)
            else:
                ticket.x_next_text = _('With %(who)s (open %(days)s days).', who=ticket.user_id.name,
                                       days=ticket.x_days_open)

    # ------------------------------------------------------------------ one closing route
    def write(self, vals):
        closing = self.browse()
        hold = self._ksw_hold_stage()
        if vals.get('stage_id'):
            stage = self.env['helpdesk.ticket.stage'].browse(vals['stage_id'])
            if stage.is_closed:
                closing = self.filtered(lambda t: not t.is_closed)
                if not self.env.su:
                    new_notes = vals.get('resolution_notes') if 'resolution_notes' in vals else None
                    missing = closing.filtered(lambda t: is_html_empty(
                        new_notes if new_notes is not None else t.resolution_notes))
                    if missing:
                        raise UserError(_(
                            'Fill in the Resolution Notes before closing "%s": how it was solved, '
                            'so it can be used as a reference next time.', missing[0].name))
            if not hold or stage != hold:
                vals = dict(vals, x_hold_reason=False)
        result = super().write(vals)
        if closing:
            closing._send_close_notification()
        return result

    def message_post(self, **kwargs):
        """The requester's reply ends "waiting for the requester": back to IT."""
        message = super().message_post(**kwargs)
        hold = self._ksw_hold_stage()
        if hold and kwargs.get('message_type', 'notification') == 'comment':
            back = self.filtered(lambda t: t.stage_id == hold and t.x_hold_reason == 'requester'
                                 and t.employee_id.user_id == self.env.user)
            if back:
                stage = self.env.ref('KSW_helpdesk.stage_in_progress', raise_if_not_found=False)
                if stage:
                    back.sudo().write({'stage_id': stage.id})
        return message
