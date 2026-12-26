from datetime import timedelta

from odoo import _, fields, http
from odoo.exceptions import ValidationError
from odoo.http import request


def _date(value, default):
    try:
        return fields.Date.to_date(value) if value else default
    except ValueError:
        return default


def _int(value, default, low, high):
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


class HotelWebsite(http.Controller):

    def _hotels(self):
        return request.env['axh.hotel'].sudo().search([('website_published', '=', True)])

    @http.route('/hotels', type='http', auth='public', website=True, sitemap=True)
    def hotels(self, **kw):
        return request.render('axs_hotel.website_hotels', {'hotels': self._hotels()})

    @http.route('/hotel/<int:hotel_id>', type='http', auth='public', website=True, sitemap=False)
    def hotel(self, hotel_id, checkin=None, checkout=None, adults=None, children=None, **kw):
        hotel = self._hotels().filtered(lambda h: h.id == hotel_id)
        if not hotel:
            raise request.not_found()
        today = fields.Date.context_today(hotel)
        date_from = max(_date(checkin, today), today)
        date_to = _date(checkout, date_from + timedelta(days=1))
        if date_to <= date_from:
            date_to = date_from + timedelta(days=1)
        adults = _int(adults, 2, 1, 20)
        children = _int(children, 0, 0, 20)
        offers = []
        for rtype in hotel.room_type_ids.filtered('website_published'):
            if adults > rtype.max_adults or children > rtype.max_children:
                continue
            available = rtype._capacity_left(date_from, date_to) > 0
            line = request.env['axh.booking.line'].sudo().new({
                'room_type_id': rtype.id, 'date_from': date_from, 'date_to': date_to, 'adults': adults,
                'children': children})
            offers.append({'type': rtype, 'available': available, 'total': line.amount,
                           'nights': (date_to - date_from).days})
        return request.render('axs_hotel.website_hotel', {
            'hotel': hotel, 'offers': offers, 'checkin': date_from, 'checkout': date_to, 'adults': adults,
            'children': children, 'error': kw.get('error')})

    @http.route('/hotel/room/<int:type_id>', type='http', auth='public', website=True, sitemap=False)
    def room_type(self, type_id, **kw):
        rtype = request.env['axh.room.type'].sudo().browse(type_id).exists()
        if not rtype or not rtype.website_published or not rtype.hotel_id.website_published:
            raise request.not_found()
        rtype.visit_count += 1
        return request.render('axs_hotel.website_room_type', {'rtype': rtype, 'hotel': rtype.hotel_id})

    @http.route('/hotel/book', type='http', auth='public', website=True, methods=['POST'], sitemap=False)
    def book(self, **post):
        rtype = request.env['axh.room.type'].sudo().browse(_int(post.get('room_type_id'), 0, 0, 2 ** 31)).exists()
        hotel = rtype.hotel_id
        if not rtype or not hotel.website_published or not rtype.website_published:
            raise request.not_found()
        name = (post.get('name') or '').strip()
        email = (post.get('email') or '').strip()
        today = fields.Date.context_today(hotel)
        date_from = _date(post.get('checkin'), today)
        date_to = _date(post.get('checkout'), date_from + timedelta(days=1))
        back = '/hotel/%s?checkin=%s&checkout=%s' % (hotel.id, date_from, date_to)
        if not name or '@' not in email or date_from < today or date_to <= date_from:
            return request.redirect(back + '&error=details')
        try:
            booking = request.env['axh.booking'].sudo()._website_book(
                hotel, rtype, date_from, date_to, _int(post.get('adults'), 1, 1, 20),
                _int(post.get('children'), 0, 0, 20), name, email, (post.get('phone') or '').strip(),
                (post.get('note') or '').strip())
        except ValidationError:
            return request.redirect(back + '&error=availability')
        return request.render('axs_hotel.website_booking_done', {'booking': booking, 'hotel': hotel})

    @http.route('/hotel/rating/<string:token>', type='http', auth='public', website=True, methods=['GET', 'POST'],
                sitemap=False, csrf=True)
    def rating(self, token, **post):
        booking = request.env['axh.booking'].sudo().search([('rating_token', '=', token)], limit=1) if token else None
        if not booking or booking.state != 'checked_out':
            raise request.not_found()
        if request.httprequest.method == 'POST' and not booking.rating:
            value = _int(post.get('rating'), 0, 0, 5)
            if value:
                booking._set_rating(value, (post.get('comment') or '').strip()[:2000])
        return request.render('axs_hotel.website_rating', {'booking': booking})
