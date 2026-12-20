"""Requests revision: switch on "Raise a Renewal Request" for the company and
facility licences. The data file sets it on install; it is noupdate (HR may
switch a type off), so a database upgrading from 1.0 gets it here, once."""
from odoo import SUPERUSER_ID, api

TYPES = ('KSW_documents.type_commercial_registration', 'KSW_documents.type_company_transport_licence',
         'KSW_facilities.type_swa_station_licence', 'KSW_facilities.type_mewa_well_permit',
         'KSW_facilities.type_balady_licence', 'KSW_facilities.type_civil_defense_certificate',
         'KSW_facilities.type_chamber_membership', 'KSW_facilities.type_zakat_certificate',
         'KSW_facilities.type_gosi_company_certificate')


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    types = env['ksw.document.type']
    for xmlid in TYPES:
        types |= env.ref(xmlid, raise_if_not_found=False) or types
    types.write({'x_raise_renewal_request': True})
