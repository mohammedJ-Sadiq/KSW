{
    'name': 'KSW - Learning Centre',
    'version': '19.0.1.1.2',
    'author': 'Mohammed Albadr',
    'summary': 'Short videos, written steps and rules for every app, opened from the screen you are on',
    'description': """
Help at the moment of need, the way SAP Companion, Oracle Guided Learning and
the Dynamics 365 help pane do it: a lesson is ONE situation (a 30 second video,
its written steps, or a rule the system applies), tagged with the app and the
screens it helps on and the roles it is for.

* One help button in the top bar opens the lessons for the app and screen the
  user is on; the Learning Centre app lists everything he may use, his role's
  lessons first, with a search.
* A lesson shows only where its app is on the user's menu, and only once the
  database runs the version it was filmed on. After an update that changes the
  app, the lesson waits for the content editor to check it (Home, Waiting for
  you): a wrong instruction is worse than none.
* Videos are stored in the filestore and streamed, one file per language.
* What people open, and what they searched for and did not find, is counted
  (in total, not per person) so the next lessons are the ones people need.
* Content arrives as a pack (a folder with lessons.json and media) loaded from
  the shell, or is written by hand by a content editor.
    """,
    'license': 'LGPL-3',
    'category': 'Productivity',
    'depends': ['KSW_form_guide', 'KSW_backend_theme', 'KSW_mobile_ui', 'hr'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'views/learning_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'KSW_learning/static/src/centre/centre.js',
            'KSW_learning/static/src/centre/centre.xml',
            'KSW_learning/static/src/centre/centre.scss',
            'KSW_learning/static/src/centre/help_button.js',
            'KSW_learning/static/src/centre/help_button.xml',
        ],
    },
    'installable': True,
    'application': True,
}
