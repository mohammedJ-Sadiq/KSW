"""The old sheet's technician names, as technicians (Dec 2026).

The sheet (2022 to 2024) wrote bare first names, sometimes several at once
(«جلال وجاهدول»). Today's repairs name ksw.workshop.technician records on
their labor lines. To report both eras on one axis, each name becomes the
technician it stands for:

- a name whose person is a current technician links to that technician
  (LEGACY_TECHNICIAN_MATCH, confirmed by the user 2026-12-15);
- an outside workshop or shop links to External Service Location;
- anyone else becomes an archived technician named exactly as written, so
  «سلطان» stays one row across the years without appearing in any picker.

x_legacy_technician_name keeps the original text either way.
"""
import logging
import re

from odoo import api, models

_logger = logging.getLogger(__name__)

# Sheet name -> the start of the current technician's name in Odoo.
LEGACY_TECHNICIAN_MATCH = {
    'جاهدول': 'JAHIDUL',
    'اشفاق': 'ISHFAQ',
    'عمير': 'UMAIR',
    'زبيل': 'ZABIULLA',
    'زبيلا': 'ZABIULLA',
    'زابيلا': 'ZABIULLA',
    'زببل': 'ZABIULLA',
    'جلال': 'JALAL',
    'احتشام': 'ETASHAM',
    'زوبير': 'ZUBER',
    'عاصف': 'ASIF ALI',
    'اصرار': 'ISRAR',
    'بيرساد': 'DEV PRASAD',
}
# Misspellings of a name that is not a current technician.
LEGACY_TYPOS = {'يلال': 'بلال'}
LEGACY_EXTERNAL = {
    'ورشه خارجيه', 'خارج الورشه', 'ورشه شاه خارجيه', 'ورشه شاه',
    'ورشه فن الاحساء', 'محل الحارثيي للزجاج', 'الحارثي للزجاج', 'بنشري',
}
# Written in the technician column, but not a person ("duplicate request").
LEGACY_NOT_A_TECHNICIAN = {'الطلب مكرر'}
# One person whose name contains « و», which is otherwise the "and" between names.
LEGACY_UNSPLIT = ('قول ولي',)
LEGACY_NOTE = 'Old workshop sheet'

_AND = re.compile(r'\s+و\s*')


def split_legacy_technician_name(text):
    """«جلال و عاصف» -> ['جلال', 'عاصف']; one name -> [name]."""
    text = ' '.join((text or '').split())
    for keep in LEGACY_UNSPLIT:
        text = text.replace(keep, keep.replace(' ', '\0'))
    names = [part.replace('\0', ' ').strip() for part in _AND.split(text)]
    return [LEGACY_TYPOS.get(name, name) for name in names if name]


class KswWorkshopRequest(models.Model):
    _inherit = 'ksw.workshop.request'

    @api.model
    def _ksw_link_legacy_technicians(self):
        """Fill x_legacy_technician_ids from x_legacy_technician_name on every
        request that has a name and no link yet. Idempotent. Returns the
        number of requests linked."""
        Technician = self.env['ksw.workshop.technician'].sudo().with_context(active_test=False)
        external = self.env.ref('KSW_workshop.technician_external_service_location')
        nabiya = self.env.ref('KSW_workshop.workshop_nabiya', raise_if_not_found=False)

        current = {}
        for name, prefix in LEGACY_TECHNICIAN_MATCH.items():
            found = Technician.search([
                ('active', '=', True), ('is_external', '=', False),
                '|', ('name', '=ilike', prefix), ('name', '=ilike', prefix + ' %'),
            ])
            if len(found) == 1:
                current[name] = found
            else:
                _logger.info('Old sheet name %s: %d technicians match %r, kept as written.',
                             name, len(found), prefix)

        requests = self.sudo().search([
            ('x_legacy_technician_name', '!=', False),
            ('x_legacy_technician_ids', '=', False),
        ])
        archived = {t.name: t for t in Technician.search([
            ('active', '=', False), ('note', '=', LEGACY_NOTE)])}
        plan = {}
        for request in requests:
            names = split_legacy_technician_name(request.x_legacy_technician_name)
            if not names or any(n in LEGACY_NOT_A_TECHNICIAN for n in names):
                continue
            plan[request] = names
            for name in names:
                if name not in current and name not in LEGACY_EXTERNAL and name not in archived:
                    archived[name] = None
        missing = [name for name, tech in archived.items() if not tech]
        if missing:
            created = Technician.create([{
                'name': name, 'active': False, 'note': LEGACY_NOTE,
                'workshop_id': nabiya.id if nabiya else False,
            } for name in missing])
            archived.update({t.name: t for t in created})

        def technician(name):
            if name in LEGACY_EXTERNAL:
                return external
            return current.get(name) or archived[name]

        # Grouped by the set of technicians: one write per combination
        # instead of one per request (4,000+ rows, ~130 distinct names).
        by_set = {}
        for request, names in plan.items():
            ids = tuple(sorted({technician(n).id for n in names}))
            by_set.setdefault(ids, []).append(request.id)
        Request = self.sudo().with_context(tracking_disable=True, mail_notrack=True)
        for ids, request_ids in by_set.items():
            Request.browse(request_ids).write({'x_legacy_technician_ids': [(6, 0, list(ids))]})
        return len(plan)
