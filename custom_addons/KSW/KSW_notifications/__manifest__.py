{
    'name': 'KSW - Notifications',
    'version': '19.0.1.1.0',
    'author': 'Mohammed Sadiq',
    'summary': 'One page for every notification, and a choice per app: email now, a daily summary, or Odoo only',
    'description': """
Odoo has one switch for every app: email, or Odoo. Here each kind of
notification ("Client locations to approve", "Workshop requests") has its own.

* The administrator sets the company default per kind and may lock it.
* Each person chooses for himself within that: email immediately, one daily
  summary of what he has not opened, or never. Odoo always keeps it.
* The bell opens one page listing them all, by app, for everyone; core shows
  its inbox only to users whose general setting is "in Odoo".
* A notification clears itself: when its record is opened, when the person
  acts on the record, and when the step it announced was done by someone else.
* "The system is being updated" shows only while it is, to whoever is in Odoo
  at that moment, and closes itself when the update is done.

Applies to every document with a chatter, with no code in the other apps.
    """,
    'license': 'LGPL-3',
    'category': 'Productivity',
    'depends': ['mail', 'KSW_backend_theme'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/notification_types.xml',
        'data/cron.xml',
        'views/notification_views.xml',
        'views/res_users_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'KSW_notifications/static/src/notifications.js',
            'KSW_notifications/static/src/notifications.xml',
            'KSW_notifications/static/src/notifications.scss',
            'KSW_notifications/static/src/system_update.js',
        ],
    },
    'post_init_hook': 'post_init_hook',
    'installable': True,
    'application': False,
}
