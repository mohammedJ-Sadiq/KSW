from datetime import datetime

from odoo import SUPERUSER_ID, api

from odoo.addons.KSW_fleet_trips.models import fuel_analysis


def migrate(cr, version):
    """Trips and events older than the days the job reads again: from the stored readings, no GPS asked."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    Trip, Event, Reading = env['ksw.water.trip'], env['ksw.fuel.event'], env['ksw.eagle.engine.reading']
    for event in Event.search([('odometer_km', '=', 0), ('kind', '!=', 'trip')]):
        reading = Reading.search([('asset_id', '=', event.vehicle_id.x_eagle_asset_id.id), ('reading_time', '=', event.end_time)], limit=1)
        event.odometer_km = reading.odometer_km
    trips = Trip.search([('fuel_measured', '=', True)], order='start_time')
    for trip in trips:
        gauge = Event._gauge(trip.vehicle_id, trip.start_time, trip.end_time or datetime.max)
        if fuel_analysis.near_full_km(gauge) > fuel_analysis.NEAR_FULL_KM:
            trip.write({'fuel_unclear': True, 'fuel_split': False})
    for vehicle in trips.vehicle_id:
        trips.filtered(lambda t: t.vehicle_id == vehicle)._compare_fuel()
