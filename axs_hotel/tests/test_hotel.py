import base64
from datetime import timedelta
from time import perf_counter

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install', 'axs_hotel')
class HotelCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, mail_notrack=True))
        cls.today = fields.Date.context_today(cls.env.user)
        cls.hotel = cls.env['axh.hotel'].create({
            'name': 'Test Harbour Hotel', 'auto_assign_room': True, 'auto_invoice': True,
            'housekeeping_mode': 'both', 'checkin_time': 0.0,
            'cleaning_item_ids': [Command.set(cls.env['axh.cleaning.item'].search([], limit=3).ids)],
            'extra_charge_ids': [Command.create({'category': 'adult', 'charge_type': 'fixed', 'amount': 30}),
                                 Command.create({'category': 'child', 'charge_type': 'percent', 'amount': 20})],
        })
        cls.standard = cls.env['axh.room.type'].create({
            'name': 'Standard', 'hotel_id': cls.hotel.id, 'list_price': 100, 'base_occupancy': 2,
            'max_adults': 3, 'max_children': 2})
        cls.suite = cls.env['axh.room.type'].create({
            'name': 'Suite', 'hotel_id': cls.hotel.id, 'list_price': 200, 'base_occupancy': 2,
            'max_adults': 4, 'max_children': 3})
        cls.r101, cls.r102 = cls.env['axh.room'].create([
            {'name': '101', 'room_type_id': cls.standard.id, 'floor': '1'},
            {'name': '102', 'room_type_id': cls.standard.id, 'floor': '1'}])
        cls.r201 = cls.env['axh.room'].create({'name': '201', 'room_type_id': cls.suite.id, 'floor': '2'})
        cls.guest = cls.env['res.partner'].create({'name': 'Ada Guest', 'email': 'ada@example.com'})
        cls.laundry = cls.env['axh.service'].create({'name': 'Laundry Bag', 'category': 'laundry', 'price': 15})
        cls.breakfast = cls.env['axh.meal'].create({'name': 'Breakfast Buffet', 'hotel_id': cls.hotel.id,
                                                    'meal_time': 'breakfast', 'price': 12})
        cls.dinner = cls.env['axh.meal'].create({'name': 'Set Dinner', 'hotel_id': cls.hotel.id,
                                                 'meal_time': 'dinner', 'price': 25})

    def _book(self, start=10, nights=3, rtype=None, adults=2, children=0, partner=None, **kw):
        date_from = self.today + timedelta(days=start)
        return self.env['axh.booking'].create(dict({
            'hotel_id': self.hotel.id, 'partner_id': (partner or self.guest).id,
            'checkin_date': date_from, 'checkout_date': date_from + timedelta(days=nights),
            'line_ids': [Command.create({'room_type_id': (rtype or self.standard).id, 'adults': adults,
                                         'children': children})],
        }, **kw))

    def _pay(self, invoice):
        register = self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=invoice.ids).create({})
        register._create_payments()

    def _user(self, login, *groups):
        field = 'group_ids' if 'group_ids' in self.env['res.users']._fields else 'groups_id'
        return self.env['res.users'].create({
            'name': login, 'login': login, 'email': '%s@example.com' % login,
            field: [Command.set([self.env.ref('base.group_user').id] + [self.env.ref(g).id for g in groups])]})


@tagged('post_install', '-at_install', 'axs_hotel')
class TestPricing(HotelCase):

    def test_01_base_and_seasonal_prices(self):
        booking = self._book(nights=3)
        self.assertEqual(booking.nights, 3)
        self.assertEqual(booking.amount_rooms, 300)
        start = booking.checkin_date
        self.env['axh.season'].create({'name': 'Festival', 'hotel_id': self.hotel.id, 'date_from': start + timedelta(days=1),
                                       'date_to': start + timedelta(days=1), 'adjust_type': 'percent', 'value': 50})
        self.env['axh.season'].create({'name': 'Suite deal', 'hotel_id': self.hotel.id, 'date_from': start,
                                       'date_to': start + timedelta(days=5), 'adjust_type': 'fixed', 'value': 150,
                                       'room_type_ids': [Command.set(self.suite.ids)]})
        booking.action_update_prices()
        self.assertEqual(booking.amount_rooms, 350)
        suite = self._book(start=10, nights=2, rtype=self.suite)
        self.assertEqual(suite.amount_rooms, 300)
        names = [vals['name'] for vals in booking.line_ids._invoice_line_vals()]
        self.assertEqual(len(names), 2, names)
        self.assertTrue(any('Festival' in name for name in names))

    def test_02_extra_guests_and_occupancy(self):
        booking = self._book(nights=2, adults=3, children=1)
        # base 2 guests; 1 extra adult at 30 per night, 1 child at 20 percent of 100 per night
        self.assertEqual(booking.amount_extra, 2 * 30 + 2 * 20)
        self.assertEqual(booking.amount_untaxed, 200 + 100)
        vals = booking.line_ids._invoice_line_vals()
        self.assertEqual(sum(v['quantity'] * v['price_unit'] for v in vals), 300)
        with self.assertRaises(ValidationError):
            self._book(adults=4).action_confirm()

    def test_03_minimum_stay(self):
        start = self.today + timedelta(days=10)
        self.env['axh.season'].create({'name': 'High', 'hotel_id': self.hotel.id, 'date_from': start,
                                       'date_to': start + timedelta(days=10), 'adjust_type': 'percent', 'value': 10,
                                       'min_nights': 3})
        with self.assertRaises(UserError):
            self._book(nights=2).action_confirm()
        self._book(nights=3).action_confirm()

    def test_04_meals_and_services(self):
        booking = self._book(nights=2)
        booking.meal_ids = [Command.create({'meal_id': self.breakfast.id, 'persons': 2}),
                            Command.create({'meal_id': self.dinner.id, 'persons': 2})]
        self.assertEqual(booking.amount_meals, 2 * 2 * 12 + 2 * 2 * 25)
        booking.action_confirm()
        Meal = self.env['axh.meal']
        start = booking.checkin_date
        self.assertEqual(dict((m.name, p) for m, p in Meal._to_prepare(self.hotel, start)), {'Set Dinner': 2})
        self.assertEqual(dict((m.name, p) for m, p in Meal._to_prepare(self.hotel, start + timedelta(days=1))),
                         {'Breakfast Buffet': 2, 'Set Dinner': 2})
        self.assertEqual(dict((m.name, p) for m, p in Meal._to_prepare(self.hotel, start + timedelta(days=2))),
                         {'Breakfast Buffet': 2})
        report = self.env['axh.meal.report'].create({'hotel_id': self.hotel.id, 'date': start + timedelta(days=1)})
        self.assertEqual(len(report._rows()), 2)
        html = self.env['ir.actions.report']._render_qweb_html('axs_hotel.action_report_meals', report.ids)[0]
        self.assertIn(b'Breakfast Buffet', html)
        self.env['axh.booking.service'].create({'booking_id': booking.id, 'service_id': self.laundry.id, 'quantity': 2})
        self.assertEqual(booking.amount_services, 30)


@tagged('post_install', '-at_install', 'axs_hotel')
class TestAvailability(HotelCase):

    def test_05_assignment_and_capacity(self):
        first, second = self._book(), self._book()
        first.action_confirm()
        second.action_confirm()
        self.assertEqual(first.state, 'confirmed')
        self.assertEqual({first.line_ids.room_id, second.line_ids.room_id}, {self.r101, self.r102})
        with self.assertRaises(UserError):
            self._book(start=11, nights=1).action_confirm()
        later = self._book(start=13, nights=2)
        later.action_confirm()
        self.assertTrue(later.line_ids.room_id)
        self.assertEqual(self.standard._capacity_left(first.checkin_date, first.checkout_date), 0)
        self.r101.status = 'maintenance'
        self.assertEqual(self.standard._capacity_left(later.checkout_date, later.checkout_date + timedelta(days=1)), 1)

    def test_06_manual_double_booking(self):
        self.hotel.auto_assign_room = False
        first = self._book()
        first.line_ids.room_id = self.r101
        first.action_confirm()
        second = self._book(start=11, nights=1)
        second.line_ids.room_id = self.r101
        with self.assertRaises(UserError):
            second.action_confirm()
        unassigned = self._book(start=11, nights=1)
        unassigned.action_confirm()
        self.assertFalse(unassigned.line_ids.room_id)

    def test_07_reschedule_and_exchange(self):
        booking = self._book(start=0, nights=3)
        booking.action_confirm()
        booking.action_check_in()
        wizard = self.env['axh.reschedule'].with_context(active_id=booking.id).create({})
        wizard.checkout_date = booking.checkout_date + timedelta(days=1)
        wizard.action_apply()
        self.assertEqual(booking.nights, 4)
        self.assertEqual(booking.amount_rooms, 400)
        self.assertEqual(booking.line_ids.date_to, booking.checkout_date)
        exchange = self.env['axh.room.exchange'].with_context(active_id=booking.id).create({
            'room_id': self.r201.id, 'date': self.today + timedelta(days=1)})
        old_room = booking.line_ids.room_id
        self.assertEqual(booking.line_ids.display_name, 'Room %s (%s)' % (old_room.name, old_room.room_type_id.name))
        exchange.action_apply()
        self.assertEqual(len(booking.line_ids), 2)
        self.assertEqual(booking.amount_rooms, 100 + 3 * 200)
        self.assertEqual(old_room.cleaning_state, 'dirty')
        wizard = self.env['axh.reschedule'].with_context(active_id=booking.id).create({})
        wizard.checkin_date = booking.checkin_date + timedelta(days=1)
        with self.assertRaises(UserError):
            wizard.action_apply()

    def test_08_reschedule_blocked_by_capacity(self):
        self._book(start=13, nights=2).action_confirm()
        self._book(start=13, nights=2).action_confirm()
        booking = self._book(start=10, nights=3)
        booking.action_confirm()
        wizard = self.env['axh.reschedule'].with_context(active_id=booking.id).create({})
        wizard.checkout_date = booking.checkout_date + timedelta(days=1)
        with self.assertRaises(UserError):
            wizard.action_apply()


@tagged('post_install', '-at_install', 'axs_hotel')
class TestStay(HotelCase):

    def test_09_advance_payment_flow(self):
        self.hotel.advance_percent = 30
        booking = self._book(nights=2)
        booking.action_confirm()
        self.assertEqual(booking.state, 'waiting')
        advance = booking.advance_invoice_id
        self.assertEqual(advance.state, 'posted')
        self.assertAlmostEqual(advance.amount_untaxed, 60)
        # Changing the hotel policy or the stay does not move an advance already invoiced.
        self.hotel.advance_percent = 0
        booking.meal_ids = [Command.create({'meal_id': self.breakfast.id, 'persons': 1})]
        self.assertAlmostEqual(booking.advance_amount, 60)
        self._pay(advance)
        self.assertIn(advance.payment_state, ('paid', 'in_payment'))
        self.assertEqual(booking.state, 'confirmed')
        invoice = booking.with_context(axh_invoice_any=True)._create_invoice()
        deduction = invoice.invoice_line_ids.filtered(lambda l: l.price_unit < 0)
        self.assertAlmostEqual(deduction.price_subtotal, -60)

    def test_10_confirm_without_advance_needs_manager(self):
        self.hotel.advance_percent = 50
        booking = self._book()
        booking.action_confirm()
        receptionist = self._user('frontdesk1', 'axs_hotel.group_axh_receptionist')
        with self.assertRaises(UserError):
            booking.with_user(receptionist).action_confirm_without_advance()
        booking.action_confirm_without_advance()
        self.assertEqual(booking.state, 'confirmed')

    def test_11_check_in_rules(self):
        future = self._book(start=2)
        future.action_confirm()
        with self.assertRaises(UserError):
            future.action_check_in()
        self.hotel.require_documents = True
        booking = self._book(start=0, nights=2)
        booking.action_confirm()
        with self.assertRaises(UserError):
            booking.action_check_in()
        self.env['axh.booking.guest'].create({
            'booking_id': booking.id, 'line_id': booking.line_ids.id, 'name': 'Ada Guest', 'id_type': 'passport',
            'id_number': 'X123', 'document': base64.b64encode(b'%PDF-1.4 id').decode(), 'document_name': 'id.pdf'})
        booking.action_check_in()
        self.assertEqual(booking.state, 'checked_in')
        self.assertTrue(booking.line_ids.room_id.occupied)

    def test_12_block_early_check_in(self):
        now = self.env['axh.booking']._hotel_now()
        if now.hour >= 23:
            self.skipTest('Too late in the day to test the check-in time')
        self.hotel.write({'block_early_checkin': True, 'checkin_time': 23.9})
        booking = self._book(start=0, nights=1)
        booking.action_confirm()
        with self.assertRaises(UserError):
            booking.action_check_in()

    def test_13_check_out_invoice_and_housekeeping(self):
        booking = self._book(start=0, nights=2)
        booking.meal_ids = [Command.create({'meal_id': self.breakfast.id, 'persons': 2})]
        booking.action_confirm()
        booking.action_check_in()
        self.env['axh.booking.service'].create({'booking_id': booking.id, 'service_id': self.laundry.id})
        room = booking.line_ids.room_id
        booking.action_check_out()
        self.assertEqual(booking.state, 'checked_out')
        self.assertEqual(booking.checkout_date, self.today + timedelta(days=1))   # early departure
        self.assertEqual(booking.nights, 1)
        invoice = booking.invoice_ids
        self.assertEqual(invoice.state, 'posted')
        self.assertAlmostEqual(invoice.amount_untaxed, 100 + 15 + 2 * 12)
        self.assertEqual(room.cleaning_state, 'dirty')
        task = self.env['axh.housekeeping.task'].search([('room_id', '=', room.id), ('task_type', '=', 'checkout')])
        self.assertEqual(len(task), 1)
        self.assertEqual(len(task.line_ids), 3)
        task.action_done()
        self.assertEqual(room.cleaning_state, 'clean')
        self.assertTrue(booking._rating_url().endswith(booking.sudo().rating_token))
        with self.assertRaises(UserError):
            self.env['axh.booking.service'].create({'booking_id': booking.id, 'service_id': self.laundry.id})
        html = self.env['ir.actions.report']._render_qweb_html('axs_hotel.action_report_booking', booking.ids)[0]
        self.assertIn(booking.name.encode(), html)

    def test_14_emails(self):
        booking = self._book(start=0, nights=1)
        count = len(booking.message_ids)
        booking.action_confirm()
        booking.action_check_in()
        booking.action_check_out()
        mails = booking.message_ids[:len(booking.message_ids) - count]
        subjects = ' '.join(mails.mapped('subject') + mails.mapped(lambda m: m.body or ''))
        self.assertIn('is confirmed', subjects)
        self.assertIn('Welcome', subjects)
        self.assertIn('Thank you for staying', subjects)
        self.assertTrue(all(self.guest in m.partner_ids for m in mails.filtered('subject')))
        self.hotel.mail_cancel = False
        other = self._book()
        other.action_confirm()
        before = len(other.message_ids)
        other.action_cancel()
        self.assertFalse(other.message_ids[:len(other.message_ids) - before].filtered('subject'))

    def test_15_cancel_and_reset(self):
        self.hotel.advance_percent = 20
        booking = self._book()
        booking.action_confirm()
        advance = booking.advance_invoice_id
        booking.action_cancel()
        self.assertEqual(booking.state, 'cancel')
        self.assertEqual(advance.state, 'cancel')
        booking.action_draft()
        self.assertEqual(booking.state, 'draft')
        self.assertFalse(booking.advance_invoice_id)
        booking.action_confirm()
        self.assertEqual(booking.state, 'waiting')
        self.assertNotEqual(booking.advance_invoice_id, advance)

    def test_16_unpaid_advance_cancelled(self):
        self.hotel.write({'advance_percent': 25, 'advance_deadline_hours': 2})
        booking = self._book()
        booking.action_confirm()
        self.env.cr.execute('UPDATE account_move SET create_date = %s WHERE id = %s',
                            (fields.Datetime.now() - timedelta(hours=3), booking.advance_invoice_id.id))
        booking.advance_invoice_id.invalidate_recordset(['create_date'])
        self.env['axh.booking']._cron_cancel_unpaid()
        self.assertEqual(booking.state, 'cancel')

    def test_17_agent_commission(self):
        agent = self.env['res.partner'].create({'name': 'Travel Desk', 'axh_is_agent': True,
                                                'axh_commission_type': 'percent', 'axh_commission_value': 10})
        booking = self._book(start=0, nights=2, agent_id=agent.id)
        self.assertEqual(booking.commission_amount, 20)
        booking.action_confirm()
        booking.action_check_in()
        booking.action_check_out()
        booking.action_create_commission_bill()
        self.assertEqual(booking.commission_bill_id.move_type, 'in_invoice')
        self.assertAlmostEqual(booking.commission_bill_id.amount_untaxed, booking.commission_amount)
        with self.assertRaises(UserError):
            booking.action_create_commission_bill()
        agent.axh_commission_type = 'fixed'
        agent.axh_commission_value = 25
        self.assertEqual(booking.commission_amount, 25)


@tagged('post_install', '-at_install', 'axs_hotel')
class TestOperations(HotelCase):

    def test_18_daily_housekeeping_and_rules(self):
        booking = self._book(start=-1, nights=3)
        booking.with_context(axh_skip_advance=True).action_confirm()
        booking.write({'state': 'checked_in'})
        self.env['axh.housekeeping.task']._cron_daily()
        task = self.env['axh.housekeeping.task'].search([('room_id', '=', booking.line_ids.room_id.id),
                                                         ('task_type', '=', 'daily')])
        self.assertEqual(len(task), 1)
        self.env['axh.housekeeping.task']._cron_daily()
        self.assertEqual(self.env['axh.housekeeping.task'].search_count([('room_id', '=', booking.line_ids.room_id.id),
                                                                         ('task_type', '=', 'daily')]), 1)
        keeper = self._user('keeper1', 'axs_hotel.group_axh_housekeeper')
        other = self._user('keeper2', 'axs_hotel.group_axh_housekeeper')
        task.user_id = other
        mine = self.env['axh.housekeeping.task'].create({'room_id': self.r201.id, 'user_id': keeper.id})
        visible = self.env['axh.housekeeping.task'].with_user(keeper).search([])
        self.assertIn(mine, visible)
        self.assertNotIn(task, visible)
        mine.with_user(keeper).action_done()
        self.assertEqual(mine.state, 'done')
        html = self.env['ir.actions.report']._render_qweb_html('axs_hotel.action_report_tasks', (mine | task).ids)[0]
        self.assertIn(b'Cleaning To-Do List', html)

    def test_19_access_rights(self):
        keeper = self._user('keeper3', 'axs_hotel.group_axh_housekeeper')
        service = self._user('waiter1', 'axs_hotel.group_axh_service')
        receptionist = self._user('frontdesk2', 'axs_hotel.group_axh_receptionist')
        with self.assertRaises(AccessError):
            self.env['axh.booking'].with_user(keeper).create({'hotel_id': self.hotel.id, 'partner_id': self.guest.id})
        booking = self._book(start=0, nights=2)
        booking.with_user(receptionist).action_confirm()
        booking.with_user(receptionist).action_check_in()
        self.env['axh.booking.service'].with_user(service).create({'booking_id': booking.id,
                                                                    'service_id': self.laundry.id})
        with self.assertRaises(AccessError):
            booking.with_user(service).action_check_out()
        with self.assertRaises(AccessError):
            self.env['axh.room.type'].with_user(receptionist).create({'name': 'X', 'hotel_id': self.hotel.id,
                                                                       'list_price': 1})
        booking.with_user(receptionist).action_check_out()
        self.assertEqual(booking.invoice_ids.state, 'posted')
        other_company = self.env['res.company'].create({'name': 'Hotel Other Co'})
        foreign = self.env['axh.hotel'].create({'name': 'Elsewhere', 'company_id': other_company.id})
        self.assertNotIn(foreign, self.env['axh.hotel'].with_user(receptionist).search([]))

    def test_20_dashboard(self):
        booking = self._book(start=0, nights=2)
        booking.action_confirm()
        booking.action_check_in()
        data = self.env['axh.dashboard'].get_data(self.hotel.id, None, 14)
        self.assertEqual(len(data['dates']), 14)
        room = next(r for r in data['rooms'] if r['id'] == booking.line_ids.room_id.id)
        self.assertEqual(room['stays'][0]['booking_id'], booking.id)
        self.assertEqual(data['kpi']['in_house'], 1)
        self.assertEqual(data['kpi']['rooms'], 3)
        self.assertTrue(data['owner'])
        self.assertEqual(data['owner']['nights'], 2)
        self.assertAlmostEqual(data['owner']['revenue'], 200)
        receptionist = self._user('frontdesk3', 'axs_hotel.group_axh_receptionist')
        self.assertFalse(self.env['axh.dashboard'].with_user(receptionist).get_data(self.hotel.id, None, 7)['owner'])

    def test_21_large_dataset(self):
        rooms = self.env['axh.room'].create([{'name': 'L%03d' % i, 'room_type_id': self.standard.id} for i in range(60)])
        start = perf_counter()
        bookings = self.env['axh.booking'].create([{
            'hotel_id': self.hotel.id, 'partner_id': self.guest.id,
            'checkin_date': self.today + timedelta(days=i % 20), 'checkout_date': self.today + timedelta(days=i % 20 + 2),
            'line_ids': [Command.create({'room_type_id': self.standard.id})]} for i in range(300)])
        bookings[:200].action_confirm()
        self.assertTrue(all(b.line_ids.room_id for b in bookings[:200]))
        data = self.env['axh.dashboard'].get_data(self.hotel.id, None, 30)
        self.assertEqual(len(data['rooms']), 63)
        self.assertLess(perf_counter() - start, 120)
        self.assertTrue(rooms)


@tagged('post_install', '-at_install', 'axs_hotel')
class TestWebsiteFlow(HotelCase):

    def test_22_website_booking_and_rating(self):
        self.hotel.website_published = True
        start = self.today + timedelta(days=20)
        booking = self.env['axh.booking']._website_book(
            self.hotel, self.standard, start, start + timedelta(days=2), 2, 0, 'Web Guest', 'web.guest@example.com',
            '+100', 'Late arrival')
        self.assertEqual((booking.state, booking.source, booking.amount_rooms), ('draft', 'website', 200))
        if 'crm.lead' in self.env:
            lead = self.env['crm.lead'].browse(booking.lead_ref)
            self.assertTrue(lead.exists())
            self.assertIn(booking.name, lead.name)
        booking.action_confirm()
        booking.write({'checkin_date': self.today, 'checkout_date': self.today + timedelta(days=1)})
        booking.action_check_in()
        booking.action_check_out()
        booking._set_rating(4, 'Great view')
        self.assertEqual(booking.rating, '4')
        self.standard.website_published = True
        for _i in range(2):
            self._book(start=20, nights=2).action_confirm()
        with self.assertRaises(ValidationError):
            self.env['axh.booking']._website_book(self.hotel, self.standard, start, start + timedelta(days=2), 2, 0,
                                                  'Late', 'late@example.com', '', '')
