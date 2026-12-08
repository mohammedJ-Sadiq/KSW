import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """A replacement vehicle is inspected on the checklist whatever its type
    (user, 2026-12-08), so the items a trailer has not got become Isuzu-only:
    the water tank and the water motor. Only where nobody chose a type."""
    cr.execute("""
        UPDATE ksw_vehicle_custody_checklist c
           SET vehicle_type = 'isuzu'
          FROM ir_model_data d
         WHERE d.model = 'ksw.vehicle.custody.checklist' AND d.res_id = c.id
           AND d.module = 'KSW_vehicle_custody' AND d.name IN ('checklist_water_tank', 'checklist_water_motor')
           AND c.vehicle_type IS NULL""")
    _logger.info('Checklist items made Isuzu-only: %s', cr.rowcount)
