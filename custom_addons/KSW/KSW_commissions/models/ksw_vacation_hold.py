"""KSW Commissions — the vacation hold.

When an employee goes on vacation the company settles his whole position
**at the request**, not at the end of the month: at the accounting step of
the leave chain the department accountant lists the commission months he is
still owed (``hr.leave.x_commission_line_ids``) and they ride out on the
vacation payslip, together with the balance and whatever he owes.  He walks
away with everything he had earned up to the day he left.

So the month he left in has already been paid on the leave, up to the day
he left — and the monthly pay run must not pay it a second time.

This is the commissions twin of ``hr.payslip._check_unresolved_vacation``,
with one deliberate difference.  Payroll asks a **state** question — "has
anybody confirmed he is back?" — and that works there because a payslip is
computed inside the month it covers.  A commission month is prepared the
month after, or the month after that: an employee who left on 11 August and
came back on 17 September is long back by the time August is being prepared,
his return state has cleared, and a state question would wave through
exactly the month the settlement already paid.  The question has to be about
the **period**:

  * he left during the month            → the whole month was settled → hold
    (unless he also came back inside it — see the next-but-one line)
  * the month sits inside the vacation  → nothing was earned there    → hold
  * he came back during the month       → payable from the return date on,
    whether he left before the month or during it
  * **he left AFTER the month ended, and the month had not been paid yet**
    → hold: it was still owed to him that day, so it went out with the
    settlement (a driver who left on 3 September was paid his August the
    same morning, and August is only being prepared now)

That last one is the case the period rule still missed on its first pass,
and it is the common one: the settlement pays **everything outstanding**,
not only the month he happened to leave in. Its bound is the month's own
pay run — once that run is approved or paid the money went out through
the register instead, so a later vacation settled nothing for it.

Three call sites, one predicate (the lesson of ``ksw_commission_lock``):
``ksw.pay.entry`` create/write, the BAS driver import, and the payment
register built by ``ksw.pay.run``.

The hold is a **policy, not a fact**: if Accounting never listed that month
on the leave then nobody has paid it, and holding it would simply lose the
employee his money.  So it can be released, per employee per month, with a
reason, on the record — ``ksw.pay.vacation.release``.

**Unpaid leave goes by the record, not by the policy** (Dec 2026).  The
policy above assumes the request paid him.  An unpaid leave often pays
nothing: it has no settlement payslip, or that payslip was cancelled, or it
was confirmed before the month's entries were typed.  The hold still said
"settled on that request" and the money was paid nowhere (KSWCO leave 5396:
November, 3,514).  So an unpaid leave holds only

  * what its own live settlement payslip carries (``VacationHold.carried``;
    once that payslip is confirmed the entry is stamped and the register
    leaves it out by itself), and
  * the days he was away (``VacationHold.windows``): not earned.

Everything else he is owed goes in the monthly run, with no release.  If a
settlement is issued later it takes only what no run has paid
(``ksw.pay.entry._paid_by_run``) and takes it out of an approved register,
so nothing is paid twice.  A type flagged both annual and unpaid keeps the
annual policy, and so does a request with commission lines typed by hand
that its payslip paid: those name no entry, so there is no record to read.
"""
import calendar
from collections import defaultdict, namedtuple
from datetime import timedelta

from odoo import _
from odoo.exceptions import UserError
from odoo.tools.misc import format_date

from .ksw_commission_lock import (
    gm_for_department, normalise_period, period_is_locked)

#: ``kind`` is one of:
#:   'full'          — nothing in the month is payable
#:   'settled_later' — he left after the month ended, while it was still
#:                     owed to him, so the settlement paid it
#:   'partial'       — payable from ``payable_from`` onwards
#:   'away'          — unpaid leave: only ``windows`` and ``carried`` are held
#: ``leave`` is the request that caused it, so every message can name dates
#: the user recognises.
#: ``left_out`` is the ids of entries that request's CONFIRMED settlement
#: listed and did not pay (awaiting approval when it was latched) — see
#: :func:`_left_out_by_settlement`.
#: ``windows`` is the ``(first, last)`` days of unpaid leave touching the
#: month (``last`` is None while he is still away) and ``carried`` the ids of
#: entries an unconfirmed unpaid-leave settlement is about to pay. Both may
#: come with any kind; for 'away' they are all there is.
#: ``month`` is the first day of the month the hold speaks for.
VacationHold = namedtuple(
    'VacationHold',
    'kind payable_from leave left_out windows carried month',
    defaults=(frozenset(), (), frozenset(), None))

#: Which answer wins when two requests both speak for one month.  A
#: month he was actually away for explains itself better than one that
#: was merely settled later, and either outranks a part month.
_HOLD_RANK = {'partial': 1, 'settled_later': 2, 'full': 3}

#: Which requests are on the hold's radar at all: a validated one, or one
#: still 'confirm' but already 'On Vacation'.  The employee leaves at GM
#: final approval, while the KSW chain sits in 'confirm' until HR files the
#: signed form, which can take days (CLAUDE.md gotcha #48) — asking for
#: 'validate' alone offered his recurring entries to the supervisor for that
#: whole gap.  A refused, cancelled or still-unapproved request has settled
#: nothing; _sync_gm_final_state clears 'On Vacation' on every route back.
_HELD_LEAVE_DOMAIN = [
    '|',
    ('state', '=', 'validate'),
    '&', ('state', '=', 'confirm'), ('x_return_state', '=', 'on_vacation'),
]


def month_bounds(period):
    """``(first_day, last_day)`` of ``period``'s month, or ``(False, False)``."""
    start = normalise_period(period)
    if not start:
        return False, False
    last = calendar.monthrange(start.year, start.month)[1]
    return start, start.replace(day=last)


def _away_until(leave):
    """The last day the employee was away — ``None`` while still away.

    ``x_return_date`` is authoritative in both directions: it is the day he
    actually walked back in, whether that is earlier than the planned end
    (KSW_annual_leave shortens the request to match) or later.  With no
    return date and the request still reading 'On Vacation', nobody has said
    he is back, so the vacation is open-ended — which is exactly the state
    the payroll guard refuses to compute a payslip against.
    """
    if leave.x_return_date:
        return leave.x_return_date - timedelta(days=1)
    if leave.x_return_state == 'on_vacation':
        return None
    return leave.request_date_to


def _goes_by_record(leave):
    """Is this an unpaid leave whose settlement can be read entry by entry?"""
    leave_type = leave.holiday_status_id
    if not leave_type.is_unpaid_leave or leave_type.is_annual_leave:
        return False
    return not (leave.x_commission_line_ids
                and _live_settlements(leave.env, leave.ids))


def _live_settlements(env, leave_ids):
    """The settlement payslips that paid, or are about to pay: not
    cancelled, and not a provisional preview."""
    return env['hr.payslip'].sudo().search([
        ('x_leave_id', 'in', leave_ids), ('state', '!=', 'cancel'),
        ('x_is_vacation_preview', '=', False)])


def _carried_entries(env, leave_ids, month_start):
    """``{leave_id: frozenset(entry ids)}`` of ``month_start`` that a live
    settlement carries and has not stamped yet."""
    carried = {}
    for slip in _live_settlements(env, leave_ids):
        entries = env['ksw.pay.entry'].sudo().browse(
            slip._ksw_commission_entry_ids()).exists().filtered(
                lambda e: e.period == month_start
                and not e.x_vacation_payslip_id)
        if entries:
            carried[slip.x_leave_id.id] = (
                carried.get(slip.x_leave_id.id, frozenset())
                | frozenset(entries.ids))
    return carried


def vacation_holds(env, employees, period, settling=None):
    """``{employee_id: VacationHold}`` for whoever this month holds.

    :param settling: the request whose own settlement is asking. It is
        ranked like any other vacation, so the caller recognises it by
        ``hold.leave``, and it never holds its own entries.

    One ``hr.leave`` search for the whole set, because every caller has a
    batch of employees in hand and a per-row search would be one query per
    entry on a screen that routinely carries forty.

    sudo() throughout: this is an *identity* read, not a scope one.  A
    supervisor has no ``hr.leave`` access at all, and whether his driver was
    away is not a question his record rules get a say in.
    """
    month_start, month_end = month_bounds(period)
    employee_ids = list(getattr(employees, 'ids', employees) or [])
    if not month_start or not employee_ids:
        return {}

    leaves = env['hr.leave'].sudo().search([
        ('employee_id', 'in', employee_ids),
        *_HELD_LEAVE_DOMAIN,
        # No leave-type clause, for the same reason
        # hr.payslip._get_unresolved_vacation_leaves has none: x_return_state
        # only ever leaves 'not_applicable' on a type that settles at the
        # request — annual leave, and unpaid leave since Sep 2026 — so the
        # state IS the filter, and a type adopting the system later is
        # covered without touching this query again.
        ('x_return_state', '!=', 'not_applicable'),
        # Ends on or after the month began, OR is open-ended. The
        # second half is not redundant: a request whose planned end is
        # long past but which nobody has confirmed a return from is
        # still running, and it holds every month from its start on.
        # Dropping it is what stopped an unconfirmed August return
        # from holding September.
        '|',
        ('request_date_to', '>=', month_start),
        ('x_return_state', '=', 'on_vacation'),
    ], order='request_date_from')
    if not leaves:
        return {}

    # Has this month already gone out through its own register? If so,
    # no later settlement paid it and nothing here holds it. Each GM has his
    # own run per month, so "its own register" is the run of the GM the
    # employee's department resolves to.
    paid_by_gm = {}

    def already_paid_for(employee):
        gm = gm_for_department(env, employee.sudo().department_id)
        if gm.id not in paid_by_gm:
            paid_by_gm[gm.id] = period_is_locked(env, month_start, gm=gm)
        return paid_by_gm[gm.id]

    released = released_employee_ids(env, employee_ids, month_start)
    holds = {}
    by_record = defaultdict(lambda: env['hr.leave'].sudo())
    for leave in leaves:
        employee_id = leave.employee_id.id
        if employee_id in released:
            continue
        if leave != settling and _goes_by_record(leave):
            by_record[employee_id] |= leave
            continue
        candidate = _hold_for(leave, month_start, month_end,
                              already_paid_for(leave.employee_id))
        if candidate is None:
            continue
        current = holds.get(employee_id)
        if current is None or _outranks(candidate, current):
            holds[employee_id] = candidate
    if holds:
        left_out = _left_out_by_settlement(
            env, [h.leave.id for h in holds.values()])
        holds = {
            employee_id: hold._replace(
                left_out=left_out.get(hold.leave.id, frozenset()),
                month=month_start)
            for employee_id, hold in holds.items()}
    if by_record:
        _add_unpaid_leaves(env, holds, by_record, month_start, month_end)
    return holds


def _add_unpaid_leaves(env, holds, by_record, month_start, month_end):
    """Add to ``holds`` what each employee's unpaid leaves really hold."""
    carried = _carried_entries(
        env, [leave.id for leaves in by_record.values() for leave in leaves],
        month_start)
    for employee_id, leaves in by_record.items():
        away = [(leave, leave.request_date_from, _away_until(leave))
                for leave in leaves]
        away = [(leave, start, until) for leave, start, until in away
                if start <= month_end
                and (until is None or until >= month_start)]
        paying = leaves.filtered(lambda l: l.id in carried)
        if not away and not paying:
            continue
        hold = holds.get(employee_id) or VacationHold(
            'away', None, away[0][0] if away else paying[0],
            month=month_start)
        holds[employee_id] = hold._replace(
            windows=tuple((start, until) for _leave, start, until in away),
            carried=frozenset().union(*(carried[l.id] for l in paying)))


def _left_out_by_settlement(env, leave_ids):
    """``{leave_id: frozenset(entry ids)}`` its confirmed settlement did
    NOT pay.

    The hold is a policy ("the settlement paid this month"), and here the
    request says otherwise in writing: the entry was latched on it as
    awaiting approval, and the vacation payslip has since been confirmed
    without it. Holding it as well paid the employee nothing for it while
    every screen said "already paid" (KSWCO leave 5230, Sep 2026: 700.03).
    Only once the payslip is confirmed — before that, Accounting's Refresh
    may still take the entry in, and the run must not race it.
    """
    settled = env['hr.payslip'].sudo().search([
        ('x_leave_id', 'in', leave_ids), ('state', '=', 'done'),
    ]).x_leave_id
    if not settled:
        return {}
    rows = env['ksw.leave.commission.entry'].sudo().search_read([
        ('leave_id', 'in', settled.ids), ('included', '=', False),
        ('entry_id', '!=', False),
    ], ['leave_id', 'entry_id'])
    left_out = {}
    for row in rows:
        left_out.setdefault(row['leave_id'][0], set()).add(
            row['entry_id'][0])
    return {k: frozenset(v) for k, v in left_out.items()}


def _outranks(candidate, current):
    """Is `candidate` the better answer for this month than `current`?"""
    rank_new = _HOLD_RANK[candidate.kind]
    rank_old = _HOLD_RANK[current.kind]
    if rank_new != rank_old:
        return rank_new > rank_old
    if candidate.kind == 'partial':
        # Two part months: the later return is the binding one.
        return candidate.payable_from > current.payable_from
    return False


def _hold_for(leave, month_start, month_end, already_paid):
    """What one request says about one month, or ``None`` for nothing."""
    away_until = _away_until(leave)
    if away_until is not None and away_until < month_start:
        # The vacation was over before the month began. It settled what
        # was owed on ITS departure day, which is earlier still.
        return None
    if leave.request_date_from > month_end:
        # He left AFTER the month ended. The month was still owed to him
        # that day, so the settlement paid it — unless its own run had
        # already gone out, in which case there was nothing left to pay.
        if already_paid:
            return None
        return VacationHold('settled_later', None, leave)
    if away_until is None or away_until >= month_end:
        # The rest of the month sits inside the vacation, or nobody has
        # said he is back.
        return VacationHold('full', None, leave)
    # He came back inside the month — whether he left before it or during
    # it. The settlement paid what he had earned up to the day he left;
    # what he did after he walked back in was never on it. Holding the
    # month whole because he *left* in it too cost every same-month
    # return his last days, and only a GM release could pay them (KSWCO
    # batch 115: away 1 Oct, back 26 Oct). Everything dated before the
    # return — the settled days and the days away alike — stays held.
    return VacationHold('partial', away_until + timedelta(days=1), leave)


def pending_vacations(env, employees, period):
    """``{employee_id: hr.leave}`` — vacations still being approved.

    The other side of the hold: a request that has not reached GM final
    approval yet is not 'On Vacation', so it holds nothing — the GM may
    still refuse it. But if it goes through, the settlement pays this month
    and the run must not. Nobody can know which today, so the supervisor
    is asked rather than the system guessing (the Add Recurring prompt).

    Same month test as :func:`vacation_holds` — it ends on or after the
    month began, because one starting later settles this month too — and
    the same "does this type settle commissions" question the settlement
    itself asks. sudo(): an identity read, as above.
    """
    month_start, _month_end = month_bounds(period)
    employee_ids = list(getattr(employees, 'ids', employees) or [])
    if not month_start or not employee_ids:
        return {}
    leaves = env['hr.leave'].sudo().search([
        ('employee_id', 'in', employee_ids),
        ('state', '=', 'confirm'),
        # Past GM final it reads 'on_vacation' and the hold owns it.
        ('x_return_state', '=', 'not_applicable'),
        ('request_date_to', '>=', month_start),
    ], order='request_date_from')
    settles = env['hr.leave']._settles_commission_entries
    pending = {}
    for leave in leaves:
        if settles(leave):
            pending.setdefault(leave.employee_id.id, leave)
    return pending


def vacation_hold(env, employee, period):
    """The :class:`VacationHold` on one employee for one month, or ``None``."""
    return vacation_holds(env, employee, period).get(employee.id)


def released_employee_ids(env, employee_ids, period):
    """Employees the General Manager has released for ``period``.

    ``ksw_ignore_release_ids`` in the context pretends the named releases
    away.  Only ``ksw.pay.vacation.release`` itself uses it, to ask what it
    is about to release while its own row already exists.
    """
    period = normalise_period(period)
    employee_ids = list(employee_ids or [])
    if not period or not employee_ids:
        return set()
    domain = [('employee_id', 'in', employee_ids), ('period', '=', period)]
    ignore = list(env.context.get('ksw_ignore_release_ids') or ())
    if ignore:
        domain.append(('id', 'not in', ignore))
    releases = env['ksw.pay.vacation.release'].sudo().search_read(
        domain, ['employee_id'])
    return {r['employee_id'][0] for r in releases}


def _is_away(hold, entry_date=None):
    """Is ``entry_date`` a day of unpaid leave? Undated: the whole month?"""
    first, last = entry_date, entry_date
    if not entry_date and hold.windows:
        first, last = month_bounds(hold.month)
    return any(start <= first and (until is None or last <= until)
               for start, until in hold.windows)


def hold_blocks(hold, entry_date=None):
    """Does ``hold`` stand in the way of something dated ``entry_date``?

    An undated occurrence in the month he came back is deliberately let
    through: meals and fixed allowances are a monthly figure with no day
    attached, so there is nothing to compare, and refusing them would cost a
    returning employee the part of the month he really did work.  The screen
    warns on those rows instead — see ``ksw.pay.entry.x_vacation_hold``.
    """
    if not hold:
        return False
    if _is_away(hold, entry_date):
        return True
    if hold.kind == 'away':
        return False
    # Only a part month has a date to argue with. 'full' and
    # 'settled_later' both mean the whole month was paid elsewhere.
    # `not entry_date`, not `entry_date is None`: an unset Date field reads
    # back as False, which is what every caller actually passes.
    if hold.kind == 'partial' and (
            not entry_date or entry_date >= hold.payable_from):
        return False
    return True


def fridays_from(day):
    """How many Fridays fall from ``day`` to the end of its month."""
    last = calendar.monthrange(day.year, day.month)[1]
    first_friday = day + timedelta(days=(4 - day.weekday()) % 7)
    if first_friday.day > last:
        return 0
    return (last - first_friday.day) // 7 + 1


def _fridays_not_away(hold, entry):
    """How many Fridays of the month an undated count may still claim: the
    ones he was not on unpaid leave for, minus any a vacation payslip has
    already paid him."""
    start, end = month_bounds(hold.month)
    days = (start + timedelta(days=n) for n in range((end - start).days + 1))
    fridays = sum(
        1 for day in days if day.weekday() == 4 and not _is_away(hold, day))
    settled = entry.env['ksw.pay.entry'].sudo().search([
        ('employee_id', '=', entry.employee_id.id),
        ('period', '=', hold.month),
        ('component_id.x_paid_day', '=', 'friday'),
        ('x_vacation_payslip_id', '!=', False),
    ])
    return max(fridays - int(sum(settled.mapped('quantity'))), 0)


def entry_blocked(hold, entry):
    """:func:`hold_blocks` for an entry in hand.

    A dated entry is judged on its day, as always. The one an entry adds is
    an undated **Friday count** in the month he came back: it carries no
    day, but it does say how many Fridays it claims, and the calendar says
    how many were left after his return. Within that, it is payable;
    beyond it, it pays Fridays he was still away for.

    Holiday bonuses need nothing here: their date is filled from the Public
    Holidays calendar (``ksw.pay.entry._apply_paid_day``), so they arrive
    dated.
    """
    if hold and entry.id in hold.carried:
        return True
    if hold and hold.windows:
        if _is_away(hold, entry.date):
            return True
        if (not entry.date and entry.component_id.x_paid_day == 'friday'
                and entry.quantity > _fridays_not_away(hold, entry)):
            return True
    if hold and hold.kind == 'away':
        return False
    if hold and entry.id in hold.left_out:
        # The settlement listed it and paid it nothing: it is owed here.
        return False
    if (hold and hold.kind == 'partial' and not entry.date
            and entry.component_id.x_paid_day == 'friday'):
        return entry.quantity > fridays_from(hold.payable_from)
    return hold_blocks(hold, entry.date)


def _days_away(env, hold):
    """'2 Dec to 10 Dec', or 'since 2 Dec' while he is still away."""
    return ', '.join(
        _("%(first)s to %(last)s", first=format_date(env, start),
          last=format_date(env, until)) if until
        else _("since %(first)s", first=format_date(env, start))
        for start, until in hold.windows)


def hold_reason(env, hold):
    """One line naming the vacation, for a warning banner or a summary."""
    leave = hold.leave
    if hold.kind == 'away':
        leave_type = leave.holiday_status_id.sudo().display_name
        if not hold.windows:
            return _("on the settlement payslip of %(type)s, not confirmed "
                     "yet", type=leave_type)
        return _("on %(type)s (%(days)s): the days away are not payable, the "
                 "rest of the month is",
                 type=leave_type, days=_days_away(env, hold))
    if hold.kind == 'partial':
        return _(
            "on %(type)s until %(last_day)s — payable from %(return_date)s",
            type=leave.holiday_status_id.sudo().display_name,
            last_day=format_date(env, hold.payable_from - timedelta(days=1)),
            return_date=format_date(env, hold.payable_from),
        )
    if hold.kind == 'settled_later':
        return _(
            "went on %(type)s on %(start)s — this month was still owed to "
            "him then, so it went out with that settlement",
            type=leave.holiday_status_id.sudo().display_name,
            start=format_date(env, leave.request_date_from),
        )
    return _(
        "went on %(type)s on %(start)s — the month was settled on that "
        "request",
        type=leave.holiday_status_id.sudo().display_name,
        start=format_date(env, leave.request_date_from),
    )


def hold_message(env, employee, period, hold, what, entry_date=None):
    """The full explanation raised at a blocked route."""
    leave = hold.leave
    name = employee.sudo().display_name
    month = normalise_period(period).strftime('%B %Y')
    leave_type = leave.holiday_status_id.sudo().display_name
    if hold.kind == 'away' or _is_away(hold, entry_date):
        if not _is_away(hold, entry_date):
            return _(
                "The settlement payslip of %(employee)s's %(type)s already "
                "carries this commission and is waiting to be confirmed.\n\n"
                "%(what)s is therefore not possible.",
                employee=name, type=leave_type, what=what)
        return _(
            "%(employee)s was on unpaid leave (%(days)s). The days away are "
            "not payable; the days worked in %(month)s are.\n\n"
            "%(what)s is therefore not possible. Use the day the work was "
            "done.",
            employee=name, days=_days_away(env, hold), month=month,
            what=what)
    if hold.kind == 'partial':
        return _(
            "%(employee)s was on %(type)s until %(last_day)s and came back "
            "on %(return_date)s.\n\n"
            "Everything up to the day he left was settled on that request, "
            "so only what he did from %(return_date)s onwards is payable in "
            "%(month)s — and this entry is dated %(date)s.\n\n"
            "%(what)s is therefore not possible.",
            employee=name, type=leave_type,
            last_day=format_date(env, hold.payable_from - timedelta(days=1)),
            return_date=format_date(env, hold.payable_from),
            month=month, date=format_date(env, entry_date), what=what,
        )
    if hold.kind == 'settled_later':
        return _(
            "%(employee)s went on %(type)s on %(start)s — after %(month)s "
            "had ended, but before %(month)s was ever paid.\n\n"
            "Everything still owed to him that day was settled on the "
            "request itself, and %(month)s was one of those months: "
            "Accounting lists them on the leave and they go out with the "
            "vacation payslip. So it has already been paid.\n\n"
            "%(what)s is therefore not possible.\n\n"
            "If %(month)s was in fact never listed on the leave, the "
            "General Manager can release it — Commissions → Vacation "
            "Releases — and it becomes payable again.",
            employee=name, type=leave_type,
            start=format_date(env, leave.request_date_from),
            month=month, what=what,
        )
    return _(
        "%(employee)s went on %(type)s on %(start)s.\n\n"
        "Everything he had earned up to that day was settled on the request "
        "itself: Accounting lists the commission months still owed on the "
        "leave and they are paid out with the vacation payslip. So "
        "%(month)s has already been paid and is not payable again here.\n\n"
        "%(what)s is therefore not possible.\n\n"
        "If that month was in fact never listed on the leave, the General "
        "Manager can release it — Commissions → Vacation Releases — and it "
        "becomes payable again.",
        employee=name, type=leave_type,
        start=format_date(env, leave.request_date_from),
        month=month, what=what,
    )


def check_not_held(env, employee, period, what,
                   entry_date=None, hold=None, allow_su=True, entry=None):
    """Raise :class:`UserError` when ``period`` is held for ``employee``.

    :param what: what the caller was trying to do, e.g. ``"Adding an
        entry"`` — used verbatim in the message.
    :param hold: a hold already computed by the caller (batched lookups
        pass it in rather than paying for a second search).
    :param allow_su: exempt ``env.su``, as every other guard in this module
        does.  Pass ``False`` from a call site that writes through
        ``sudo()`` after checking authorisation itself.
    :param entry: the ``ksw.pay.entry`` being checked, when there is one,
        so an undated Friday count is judged by :func:`entry_blocked`.
    """
    if allow_su and env.su:
        return
    if hold is None:
        hold = vacation_hold(env, employee, period)
    if entry is not None:
        if not entry_blocked(hold, entry):
            return
        if (hold.windows and not entry.date
                and entry.component_id.x_paid_day == 'friday'
                and entry.id not in hold.carried
                and not _is_away(hold)):
            raise UserError(_(
                "%(employee)s was on unpaid leave (%(days)s). Only %(count)s "
                "Friday(s) of %(month)s are still payable, and this entry "
                "claims %(qty)s.\n\n%(what)s is therefore not possible.",
                employee=employee.sudo().display_name,
                days=_days_away(env, hold),
                count=_fridays_not_away(hold, entry),
                month=normalise_period(period).strftime('%B %Y'),
                qty='%g' % entry.quantity, what=what))
        if (hold.kind == 'partial' and not entry.date
                and entry.component_id.x_paid_day == 'friday'):
            raise UserError(_(
                "%(employee)s came back on %(return_date)s. Only "
                "%(count)s Friday(s) of %(month)s fall on or after that "
                "day, and this entry claims %(qty)s.\n\n"
                "The Fridays before his return were settled on his "
                "vacation request. %(what)s is therefore not possible.",
                employee=employee.sudo().display_name,
                return_date=format_date(env, hold.payable_from),
                count=fridays_from(hold.payable_from),
                month=normalise_period(period).strftime('%B %Y'),
                qty='%g' % entry.quantity, what=what))
    elif not hold_blocks(hold, entry_date):
        return
    raise UserError(hold_message(env, employee, period, hold, what,
                                 entry_date=entry_date))
