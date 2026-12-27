{
    'name': 'KSW - Substitutes for Approvers: TAMM',
    'version': '19.0.1.0.0',
    'author': 'Mohammed Sadiq',
    'category': 'Human Resources',
    'summary': 'The TAMM operator is a duty a substitute can stand in for',
    'description': """
Bridge: installs itself where both apps are. The substitutes app must not bring
TAMM with it (it is not installed everywhere).
    """,
    'license': 'LGPL-3',
    'depends': ['KSW_substitutes', 'KSW_tamm'],
    'data': ['data/approval_duties.xml'],
    'installable': True,
    'auto_install': True,
}
