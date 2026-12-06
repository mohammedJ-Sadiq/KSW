import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Held By (who held the vehicle when the form opened) for older forms:
    the previous user's name, else "Nobody"."""
    cr.execute("""UPDATE ksw_vehicle_custody_request
                     SET previous_holder = COALESCE(NULLIF(previous_name, ''), 'Nobody')
                   WHERE previous_holder IS NULL""")
    _logger.info('Handover forms: Held By filled on %s older forms', cr.rowcount)
