"""KSW Commissions — the period lock.

A commission period is *locked* once its monthly pay run
(``ksw.pay.run``) has been approved by the General Manager.
From that moment the figures have been signed off and, once exported,
paid — so nothing that feeds them may change.

The lesson of ``hr.leave`` (see CLAUDE.md gotcha #37) is that a finalised
record has more than one way out, and guarding the button you were shown
is not locking it.  This module therefore holds **one predicate** and
**one guard**, and every route that could mutate a locked period calls
the same guard:

  * ``ksw.pay.batch``   — create / write / unlink / submit / reset
  * ``ksw.pay.entry``   — create / write / unlink
  * ``ksw.pay.run``     — write / unlink / reopen

Two subtleties, both learned the hard way elsewhere in this codebase:

1. ``allow_su=False`` exists because several call sites write through
   ``sudo()`` after having checked authorisation themselves.  A guard
   that unconditionally exempts ``env.su`` (as it must, or crons and
   computes break) never sees those paths.  They must opt out.

2. Sheet **auto-creation** paths (``_ensure_current_period_sheets``, the
   source sync) must not raise — they run from crons and from unrelated
   ``hr.employee`` writes.  They call :func:`period_is_locked` directly
   and skip the locked period instead.
"""
import functools

from odoo import _, fields, models
from odoo.exceptions import UserError

# A run in one of these states freezes its whole period.
LOCKING_STATES = ('approved', 'paid')

# A department handover or a sub-batch in one of these has been handed over
# and nobody has decided all of it yet: with Accounting for its check
# (Nov 2026), then with the General Manager.
HANDED_STATES = ('checking', 'submitted')


def normalise_period(period):
    """Return ``period`` as the first day of its month, or ``False``."""
    if not period:
        return False
    return fields.Date.to_date(period).replace(day=1)


def gm_for_department(env, department):
    """The General Manager (res.users) whose monthly run a scope belongs to.

    The department's effective GM, else the company default GM — the same
    resolution ``ksw.pay.submission._compute_gm`` stores. Each GM has his
    own run per month (Oct 2026), so this is also *which* run.
    """
    gm = department.sudo().x_effective_gm_id if department else False
    gm = gm or env.company.sudo().x_default_gm_id
    return gm.sudo().user_id if gm else env['res.users']


def period_is_locked(env, period, gm=None):
    """True when an approved or paid pay run covers ``period``.

    Each General Manager has his own run per month, so ``gm`` says whose:
    one GM finalising his month must not freeze another's departments.
    ``gm=None`` keeps the old, conservative reading — any run of that
    month — for callers that cannot name a scope.

    Never raises — safe to call from crons, computes and auto-create
    paths that need to *skip* rather than fail.
    """
    period = normalise_period(period)
    if not period:
        return False
    domain = [('period', '=', period), ('state', 'in', LOCKING_STATES)]
    if gm is not None:
        domain.append(('gm_id', '=', gm.id or False))
    return bool(env['ksw.pay.run'].sudo().search_count(domain))


def check_period_unlocked(env, period, what, allow_su=True, gm=None):
    """Raise :class:`UserError` when ``period`` belongs to a locked run.

    :param what: what the caller was trying to do, e.g.
        ``"Editing this sheet"``.  Used verbatim in the message.
    :param gm: the General Manager whose run the caller belongs to (see
        :func:`period_is_locked`).
    :param allow_su: exempt ``env.su``.  Pass ``False`` from call sites
        that write through ``sudo()`` after their own authorisation
        check — otherwise the guard would never see them.

    The General Manager is exempt in every case: they are the one who
    can reopen the run, so blocking them would be a deadlock.
    """
    if allow_su and env.su:
        return
    if not period_is_locked(env, period, gm=gm):
        return
    if env.user.has_group('KSW_commissions.group_commission_gm'):
        return
    raise UserError(_(
        "The pay run for %(period)s has been approved and is locked. "
        "%(what)s is no longer possible. Ask the General Manager to "
        "reopen it.",
        period=normalise_period(period).strftime('%B %Y'),
        what=what,
    ))


# ----------------------------------------------------------------------
# Workflow fields (Dec 2026, exploit probe): a row, batch, department,
# sub-batch or month changes state, and its stamps are written, only by its
# own workflow methods. Whose month it is (`gm_id`, the department and the run
# behind it) and what the register pays are locked the same way (audit H5, Dec
# 2026: a supervisor named himself the approver of his own department). They
# run with this token; a direct write or create without it is refused. An object, never True: over RPC the client's
# context arrives as sent (odoo/service/model.py), and JSON cannot carry
# this. A superuser (data fixes, the sudo() primitives, crons) is exempt.
# ----------------------------------------------------------------------
PAY_STEP = object()


def pay_step(method):
    """Run a workflow method with the token its own writes need."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        result = method(self.with_context(ksw_pay_step=PAY_STEP), *args, **kwargs)
        # Never hand the token back to the client inside an action.
        if isinstance(result, dict) and isinstance(result.get('context'), dict):
            result['context'] = {k: v for k, v in result['context'].items() if v is not PAY_STEP}
        return result
    return wrapper


def pay_step_methods(cls, *extra):
    """Give the token to every action_* method a model class defines."""
    for name, member in list(vars(cls).items()):
        if callable(member) and (name.startswith('action_') or name in extra):
            setattr(cls, name, pay_step(member))
    return cls


def check_workflow_fields(records, vals_list, names, create=False):
    """Refuse a direct write of the workflow fields `names`.

    With ``create=True`` a field's own starting value (its declared default:
    draft / open, no stamp) is not a step: the web client sends every default
    of a new record, the invisible state included, and refusing it stopped
    every supervisor creating a component (KSWCO, 19 Dec 2026). A
    ``default_<field>`` in the context is checked too, because create()
    applies it after this check.
    """
    if records.env.su or records.env.context.get('ksw_pay_step') is PAY_STEP:
        return
    ctx = records.env.context
    touched = set()
    for name in names:
        field = records._fields[name]
        start = (field.default(records) if field.default else False) or False
        if isinstance(start, models.BaseModel):
            start = start.id or False
        for vals in vals_list:
            if name in vals and not (create and (vals[name] or False) == start):
                touched.add(name)
        if create and 'default_' + name in ctx \
                and (ctx['default_' + name] or False) != start:
            touched.add(name)
    if touched:
        raise UserError(records.env._(
            "%(fields)s: set only by the buttons (Submit, Checked, Approve, Return), "
            "never typed in.",
            fields=', '.join(sorted(records._fields[f]._description_string(records.env)
                                    for f in touched))))
