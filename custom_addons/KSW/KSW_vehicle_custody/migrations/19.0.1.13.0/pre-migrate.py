import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """The HR step and the signed copy are gone (user, 2026-12-06). Keep the
    old state for the post script, then map it onto the new selection."""
    cr.execute("ALTER TABLE ksw_vehicle_custody_request ADD COLUMN IF NOT EXISTS x_legacy_state varchar")
    cr.execute("UPDATE ksw_vehicle_custody_request SET x_legacy_state = state WHERE x_legacy_state IS NULL")
    cr.execute("UPDATE ksw_vehicle_custody_request SET state = 'workshop' WHERE state = 'hr'")
    cr.execute("UPDATE ksw_vehicle_custody_request SET state = 'done' WHERE state = 'signed'")
    _logger.info('Handover forms: HR / signed states mapped (%s rows touched)', cr.rowcount)
