import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Receipt and handover split (19.0.2.0.0): the handover form has no
    inspection step any more. A form waiting for its inspection waits for the
    workshop's handover; its inspection goes on by itself."""
    cr.execute("UPDATE ksw_vehicle_custody_request SET state = 'workshop' WHERE state = 'inspection'")
    _logger.info('Handover forms moved from Vehicle Inspection to Workshop: %s', cr.rowcount)
