{
    'name': 'KSW - Form Guide',
    'version': '19.0.1.0.0',
    'author': 'Mohammed Sadiq',
    'category': 'Hidden',
    'summary': 'A message about a missing field takes the user to that field',
    'description': """
"Choose the driver." is only half an answer: the user still has to find where.
A module raises the same message with the field it is about:

    from odoo.addons.KSW_form_guide import at_field
    raise at_field(UserError(_('Choose the driver.')), wizard, 'employee_id')

and the page opens the right tab, scrolls to the field, marks it and puts the
cursor in it. Away from that page (a list, a phone card) the message carries a
button that opens the record at the field.
    """,
    'license': 'LGPL-3',
    'depends': ['web'],
    'assets': {
        'web.assets_backend': ['KSW_form_guide/static/src/**/*'],
    },
    'installable': True,
    'application': False,
}
