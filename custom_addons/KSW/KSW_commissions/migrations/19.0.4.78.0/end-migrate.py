"""Two labels that changed with the month confirmation (Dec 2026).

1. Home ▸ Waiting for you: the two commission counters now carry the
supervisor's month confirmation and the GM's Finalise (Dec 2026), so their
names say so.

KSW_backend_theme's sources file is noupdate, so an existing database is
renamed here, under that module's xml ids. Only a name still at its old
default is changed: an administrator's own wording stays. Idempotent.

2. The Submit dialog's "month" option. A changed label keeps its old Arabic
on upgrade (translations are not overwritten), which still read "submit the
whole month and close it".

end-migrate: ksw.home.inbox.source belongs to KSW_backend_theme, which may
load after this module (Odoo 19 Pitfalls #45).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

RENAMES = {
    'inbox_commission_submissions': (
        'Commission submissions to check or approve',
        'Commission months to confirm, check or approve',
        'أشهر عمولات بانتظار تأكيدي أو تدقيقي أو اعتمادي',
    ),
    'inbox_commission_runs_to_pay': (
        'Commission months to pay',
        'Commission months to finalise or pay',
        'أشهر عمولات بانتظار الإقفال أو الصرف',
    ),
}


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    if env['res.lang']._lang_get('ar_001'):
        env['ir.model.fields.selection'].search([
            ('field_id.model', '=', 'ksw.pay.submit.wizard'),
            ('field_id.name', '=', 'mode'), ('value', '=', 'month'),
        ]).with_context(lang='ar_001').write(
            {'name': 'اكتمل شهري: أرسل كل شيء'})
    if 'ksw.home.inbox.source' not in env:
        _logger.info('KSW_backend_theme not installed: nothing to rename.')
        return
    has_ar = bool(env['res.lang']._lang_get('ar_001'))
    for name, (old, new, new_ar) in RENAMES.items():
        record = env.ref('KSW_backend_theme.%s' % name,
                         raise_if_not_found=False)
        if not record:
            continue
        if record.with_context(lang='en_US').name != old:
            _logger.info('Home counter %s renamed by hand: kept.', name)
            continue
        record.with_context(lang='en_US').write({'name': new})
        if has_ar:
            record.with_context(lang='ar_001').write({'name': new_ar})
        _logger.info('Home counter %s renamed to %r.', name, new)
