from odoo.tools.sql import column_exists


def migrate(cr, version):
    """"Checked at Vehicle Handover" (yes / no) becomes a rule with three
    levels: what was checked blocks, as it did. The old column is dropped by
    Odoo at the end of the upgrade."""
    if column_exists(cr, 'ksw_document_type', 'handover_check'):
        cr.execute("""UPDATE ksw_document_type
                         SET handover_rule = CASE WHEN handover_check THEN 'block' ELSE 'none' END""")
    # User, 2026-12-23: the tank licence cannot be had for now (Fahes / Water
    # Authority), and HR does not want it to hold the work up. Still required,
    # so HR keeps following it in Renewals.
    cr.execute("UPDATE ksw_document_type SET handover_rule = 'warn' WHERE code = 'water_tank_licence'")
    # "Document Types" is renamed: a stored translation outlives its source, so
    # the page would keep its old Arabic name.
    for table, name in (('ir_act_window', 'action_ksw_document_type'), ('ir_ui_menu', 'menu_documents_types')):
        cr.execute("""UPDATE %s SET name = name || jsonb_build_object('ar_001', 'الوثائق المطلوبة')
                       WHERE id = (SELECT res_id FROM ir_model_data WHERE module = 'KSW_documents' AND name = %%s)
                         AND name ? 'ar_001'""" % table, [name])
