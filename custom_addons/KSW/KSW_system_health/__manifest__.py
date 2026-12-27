{
    'name': 'KSW - System Health',
    'version': '19.0.1.0.0',
    'author': 'Mohammed Sadiq',
    'category': 'Administration',
    'summary': 'Says when a job that runs outside Odoo (the backup) has stopped',
    'description': """
A job that fails silently is found when it is needed. Each check here is one
job with the longest time it may go without succeeding. The job reports its own
success; when it does not, the people named on the check get a message and the
check waits on their Home until it succeeds again.

The backup scripts on the server report with one SQL statement (see the brain
note "Backups (KSWCO)"):

    UPDATE ksw_health_check SET last_success = now() AT TIME ZONE 'utc', last_note = '...' WHERE code = 'backup_full'
    """,
    'license': 'LGPL-3',
    'depends': ['mail', 'KSW_backend_theme'],
    'data': [
        'security/ir.model.access.csv',
        'security/rules.xml',
        'data/health_checks.xml',
        'data/cron.xml',
        'views/health_check_views.xml',
    ],
    'installable': True,
    'application': False,
}
