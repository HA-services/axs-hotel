import re
from datetime import timedelta

from odoo import Command, fields
from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install', 'axs_hotel')
class TestWebsitePages(HttpCase):

    def test_pages(self):
        today = fields.Date.context_today(self.env.user)
        hotel = self.env['axh.hotel'].create({'name': 'Web Test Hotel', 'website_published': True})
        rtype = self.env['axh.room.type'].create({'name': 'Garden Room', 'hotel_id': hotel.id, 'list_price': 80,
                                                  'room_ids': [Command.create({'name': 'G1'})]})
        response = self.url_open('/hotels')
        self.assertEqual(response.status_code, 200)
        self.assertIn('Web Test Hotel', response.text)
        start = today + timedelta(days=5)
        url = '/hotel/%s?checkin=%s&checkout=%s&adults=2' % (hotel.id, start, start + timedelta(days=2))
        page = self.url_open(url)
        self.assertIn('Garden Room', page.text)
        self.assertIn('160', page.text)
        token = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
        response = self.url_open('/hotel/book', data={
            'csrf_token': token, 'room_type_id': rtype.id, 'checkin': start, 'checkout': start + timedelta(days=2),
            'adults': 2, 'children': 0, 'name': 'Page Guest', 'email': 'page.guest@example.com', 'phone': '',
            'note': 'Quiet room'})
        self.assertEqual(response.status_code, 200)
        booking = self.env['axh.booking'].search([('partner_id.email', '=', 'page.guest@example.com')])
        self.assertEqual(len(booking), 1)
        self.assertIn(booking.name, response.text)
        self.url_open('/hotel/room/%s' % rtype.id)
        self.assertEqual(rtype.visit_count, 1)
        self.assertEqual(self.url_open('/hotel/rating/not-a-token').status_code, 404)
