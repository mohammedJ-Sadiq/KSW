"""The workshop request's Home tile now also carries requests the workshop
returned to their requester (Dec 2026), so "Vehicle receipts awaiting me"
no longer says what it counts. The source is noupdate in KSW_backend_theme,
so existing databases are renamed here."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    source = env.ref('KSW_backend_theme.inbox_vehicle_receipts', raise_if_not_found=False)
    if not source:
        return
    source.write({'name': 'Workshop requests awaiting me'})
    source.with_context(lang='ar_001').write({'name': 'طلبات الورشة بانتظاري'})
