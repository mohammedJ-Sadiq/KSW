"""ksw.bas.ledger.line gained entered_date / edited_date. The sync only
re-reads a trailing window, so clear its watermark: the next run re-reads
the fiscal year and fills the two dates on every line (an upsert, nothing is
duplicated)."""


def migrate(cr, version):
    cr.execute("DELETE FROM ir_config_parameter "
               "WHERE key = 'ksw_bas.last_sync_ledger'")
