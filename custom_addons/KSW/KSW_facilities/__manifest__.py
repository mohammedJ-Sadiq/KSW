{
    'name': 'KSW Facilities',
    'version': '19.0.1.1.0',
    'author': 'Mohammed Albadr',
    'category': 'Human Resources',
    'summary': 'Wells, filling stations, plants, compound buildings and branch premises, '
               'and the licences each one holds in the document register',
    'description': """
A licence belongs to the place it licenses: an SWA licence to a filling
station, a MEWA water-use permit to a well, a Balady or Civil Defense
certificate to a building. The document register knew the company, a
vehicle and an employee; this module adds the facility as a fourth owner,
with the document types a facility of each kind must hold, so a missing or
expired licence shows on the facility and in the register's alerts.

Requests revision (design review 2.1, Dec 2026).
""",
    'depends': ['KSW_documents', 'KSW_base_security'],
    'data': [
        'security/ir.model.access.csv',
        'data/document_types.xml',
        'views/facility_views.xml',
        'views/document_views.xml',
    ],
    'installable': True,
    'license': 'LGPL-3',
}
