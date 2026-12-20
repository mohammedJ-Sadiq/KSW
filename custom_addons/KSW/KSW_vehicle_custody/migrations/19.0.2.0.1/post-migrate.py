def migrate(cr, version):
    """The vehicle plate line may be left empty (user, 2026-12-07). The
    checklist is noupdate data, so the flag is set here, and on the lines of
    forms already opened."""
    cr.execute("""
        UPDATE ksw_vehicle_custody_checklist c SET is_optional = TRUE
          FROM ir_model_data d
         WHERE d.model = 'ksw.vehicle.custody.checklist' AND d.module = 'KSW_vehicle_custody'
           AND d.name = 'checklist_vehicle_plate' AND d.res_id = c.id""")
    cr.execute("""
        UPDATE ksw_vehicle_inspection_line l SET is_optional = TRUE
          FROM ksw_vehicle_custody_checklist c
         WHERE l.item_id = c.id AND c.is_optional""")
