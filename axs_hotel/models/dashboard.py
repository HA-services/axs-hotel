from datetime import timedelta

from odoo import api, fields, models

from .booking import ACTIVE_STATES

STATE_ORDER = ['waiting', 'confirmed', 'checked_in', 'checked_out']


class HotelDashboard(models.AbstractModel):
    _name = 'axh.dashboard'
    _description = 'Hotel Front Desk Dashboard'

    @api.model
    def get_data(self, hotel_id=None, date_from=None, days=14):
        """Everything the front desk dashboard shows, in one call."""
        hotels = self.env['axh.hotel'].search([])
        hotel = hotels.filtered(lambda h: h.id == hotel_id)[:1] or hotels[:1]
        days = max(1, min(int(days or 14), 62))
        today = fields.Date.context_today(self)
        start = fields.Date.to_date(date_from) if date_from else today
        end = start + timedelta(days=days)
        result = {
            'hotels': [{'id': h.id, 'name': h.name} for h in hotels],
            'hotel_id': hotel.id,
            'date_from': fields.Date.to_string(start),
            'days': days,
            'today': fields.Date.to_string(today),
            'dates': [fields.Date.to_string(start + timedelta(days=i)) for i in range(days)],
            'rooms': [], 'kpi': {}, 'meals': [], 'owner': False,
        }
        if not hotel:
            return result
        Line = self.env['axh.booking.line']
        lines = Line.search([('hotel_id', '=', hotel.id), ('state', 'in', STATE_ORDER),
                             ('date_from', '<', end), ('date_to', '>', start)])
        by_room = {}
        unassigned = []
        for line in lines:
            cell = {'booking_id': line.booking_id.id, 'ref': line.booking_id.name, 'guest': line.partner_id.name,
                    'state': line.state, 'from': fields.Date.to_string(max(line.date_from, start)),
                    'to': fields.Date.to_string(min(line.date_to, end)),
                    'starts_before': line.date_from < start, 'ends_after': line.date_to > end}
            if line.room_id:
                by_room.setdefault(line.room_id.id, []).append(cell)
            else:
                unassigned.append(dict(cell, type=line.room_type_id.name))
        for room in self.env['axh.room'].search([('hotel_id', '=', hotel.id)]):
            result['rooms'].append({'id': room.id, 'name': room.name, 'type': room.room_type_id.name,
                                    'floor': room.floor or '', 'cleaning': room.cleaning_state, 'status': room.status,
                                    'stays': sorted(by_room.get(room.id, []), key=lambda c: c['from'])})
        result['unassigned'] = unassigned
        result['kpi'] = self._kpi(hotel, today)
        result['meals'] = [{'name': meal.name, 'time': meal.meal_time, 'persons': persons}
                           for meal, persons in self.env['axh.meal']._to_prepare(hotel, today)]
        if self.env.user.has_group('axs_hotel.group_axh_manager'):
            result['owner'] = self._owner(hotel, start, end)
        return result

    @api.model
    def _kpi(self, hotel, today):
        Booking = self.env['axh.booking']
        Line = self.env['axh.booking.line']
        base = [('hotel_id', '=', hotel.id)]
        rooms = self.env['axh.room'].search_count(base + [('status', '=', 'available')])
        tonight = Line.search_count(base + [('state', 'in', ACTIVE_STATES), ('date_from', '<=', today),
                                            ('date_to', '>', today)])
        return {
            'arrivals': Booking.search_count(base + [('checkin_date', '=', today), ('state', '=', 'confirmed')]),
            'departures': Booking.search_count(base + [('checkout_date', '=', today), ('state', '=', 'checked_in')]),
            'in_house': Booking.search_count(base + [('state', '=', 'checked_in')]),
            'waiting': Booking.search_count(base + [('state', '=', 'waiting')]),
            'rooms': rooms,
            'free_tonight': max(rooms - tonight, 0),
            'occupancy': round(100.0 * tonight / rooms, 1) if rooms else 0.0,
            'to_clean': self.env['axh.room'].search_count(base + [('cleaning_state', '=', 'dirty')]),
        }

    @api.model
    def _sold(self, hotel, start, end):
        """Room nights sold and room revenue (before taxes) between start and end, by room type."""
        lines = self.env['axh.booking.line'].search([
            ('hotel_id', '=', hotel.id), ('state', 'in', ('confirmed', 'checked_in', 'checked_out')),
            ('date_from', '<', end), ('date_to', '>', start)])
        stats = {}
        for line in lines:
            nights = (min(line.date_to, end) - max(line.date_from, start)).days
            per_night = line.amount / line.nights if line.nights else 0.0
            data = stats.setdefault(line.room_type_id, {'nights': 0, 'revenue': 0.0, 'bookings': set()})
            data['nights'] += nights
            data['revenue'] += per_night * nights
            data['bookings'].add(line.booking_id.id)
        return stats

    @api.model
    def _owner(self, hotel, start, end):
        days = (end - start).days
        stats = self._sold(hotel, start, end)
        previous = self._sold(hotel, start - timedelta(days=days), start)
        room_types = self.env['axh.room.type'].search([('hotel_id', '=', hotel.id)])
        available_nights = sum(len(t.room_ids.filtered(lambda r: r.status == 'available')) for t in room_types) * days
        nights = sum(d['nights'] for d in stats.values())
        revenue = sum(d['revenue'] for d in stats.values())
        Booking = self.env['axh.booking']
        created = [('hotel_id', '=', hotel.id), ('create_date', '>=', fields.Datetime.to_datetime(start)),
                   ('create_date', '<', fields.Datetime.to_datetime(end))]
        rated = Booking.search([('hotel_id', '=', hotel.id), ('rating', '!=', False)])
        trending = []
        for rtype in room_types:
            data = stats.get(rtype, {'nights': 0, 'revenue': 0.0, 'bookings': set()})
            before = len(previous.get(rtype, {'bookings': set()})['bookings'])
            count = len(data['bookings'])
            capacity = len(rtype.room_ids.filtered(lambda r: r.status == 'available')) * days
            ratings = [int(b.rating) for b in rated if rtype in b.line_ids.room_type_id]
            trending.append({
                'name': rtype.name, 'bookings': count,
                'growth': round(100.0 * (count - before) / before, 1) if before else None,
                'occupancy': round(100.0 * data['nights'] / capacity, 1) if capacity else 0.0,
                'revenue': round(data['revenue'], 2),
                'rating': round(sum(ratings) / len(ratings), 1) if ratings else None,
                'visits': rtype.visit_count,
            })
        trending.sort(key=lambda t: (-t['bookings'], -t['occupancy'], t['name']))
        return {
            'currency': hotel.currency_id.symbol or '',
            'revenue': round(revenue, 2),
            'nights': nights,
            'occupancy': round(100.0 * nights / available_nights, 1) if available_nights else 0.0,
            'adr': round(revenue / nights, 2) if nights else 0.0,
            'revpar': round(revenue / available_nights, 2) if available_nights else 0.0,
            'bookings': Booking.search_count(created + [('state', '!=', 'cancel')]),
            'cancelled': Booking.search_count(created + [('state', '=', 'cancel')]),
            'rating': round(sum(int(b.rating) for b in rated) / len(rated), 1) if rated else None,
            'trending': trending,
        }
