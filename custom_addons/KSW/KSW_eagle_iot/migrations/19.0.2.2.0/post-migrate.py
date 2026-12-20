"""The sync status moved to ksw.eagle.sync.log: drop the two parameters the
old code rewrote every 30 minutes (each write cleared every worker's caches)."""


def migrate(cr, version):
    cr.execute("DELETE FROM ir_config_parameter WHERE key IN "
               "('KSW_eagle_iot.last_sync', 'KSW_eagle_iot.last_sync_message')")
