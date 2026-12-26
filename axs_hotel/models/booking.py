import uuid
from datetime import datetime, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import format_date

ACTIVE_STATES = ('waiting', 'confirmed', 'checked_in')


class Booking(models.Model):
    _name = 'axh.booking'
    _description = 'Hotel Booking'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'checkin_date desc, id desc'

    name = fields.Char('Reference', required=True, copy=False, readonly=True, default='/', index=True)
    hotel_id = fields.Many2one('axh.hotel', required=True, index=True, tracking=True,
                               default=lambda self: self.env['axh.hotel'].search([], limit=1))
    company_id = fields.Many2one(related='hotel_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='hotel_id.currency_id')
    partner_id = fields.Many2one('res.partner', 'Guest', required=True, tracking=True, index=True)
    partner_image = fields.Binary(related='partner_id.avatar_128')
    phone = fields.Char(related='partner_id.phone')
    email = fields.Char(related='partner_id.email')
    checkin_date = fields.Date('Check-in', required=True, tracking=True, default=fields.Date.context_today)
    checkout_date = fields.Date('Check-out', required=True, tracking=True,
                                default=lambda self: fields.Date.context_today(self) + timedelta(days=1))
    nights = fields.Integer(compute='_compute_nights', store=True)
    state = fields.Selection([
        ('draft', 'Draft'),
        ('waiting', 'Awaiting Advance'),
        ('confirmed', 'Confirmed'),
        ('checked_in', 'Checked In'),
        ('checked_out', 'Checked Out'),
        ('cancel', 'Cancelled'),
    ], default='draft', required=True, tracking=True, copy=False, index=True)
    source = fields.Selection([('backend', 'Front Desk'), ('website', 'Website')], default='backend', required=True)
    line_ids = fields.One2many('axh.booking.line', 'booking_id', 'Rooms', copy=True)
    service_ids = fields.One2many('axh.booking.service', 'booking_id', 'Services')
    meal_ids = fields.One2many('axh.booking.meal', 'booking_id', 'Meals', copy=True)
    guest_ids = fields.One2many('axh.booking.guest', 'booking_id', 'Guests')
    room_names = fields.Char('Rooms Assigned', compute='_compute_room_names')
    adults = fields.Integer(compute='_compute_guests', store=True)
    children = fields.Integer('Children', compute='_compute_guests', store=True,
                              help='Teenagers, children and infants.')
    note = fields.Text('Notes')
    user_id = fields.Many2one('res.users', 'Taken By', default=lambda self: self.env.user)

    amount_rooms = fields.Monetary('Rooms Amount', compute='_compute_amounts', store=True)
    amount_extra = fields.Monetary('Extra Guests', compute='_compute_amounts', store=True)
    amount_services = fields.Monetary('Services Amount', compute='_compute_amounts', store=True)
    amount_meals = fields.Monetary('Meals Amount', compute='_compute_amounts', store=True)
    amount_untaxed = fields.Monetary('Total', compute='_compute_amounts', store=True,
                                     help='Before taxes. The taxes of the products apply on the invoice.')

    advance_amount = fields.Monetary('Advance Required', compute='_compute_advance', store=True)
    advance_invoice_id = fields.Many2one('account.move', 'Advance Invoice', copy=False, readonly=True)
    advance_paid = fields.Boolean(compute='_compute_advance_paid')
    invoice_ids = fields.One2many('account.move', 'axh_booking_id', 'Invoices')
    invoice_count = fields.Integer(compute='_compute_invoice_count')
    invoiced = fields.Boolean(compute='_compute_invoice_count', store=False)

    agent_id = fields.Many2one('res.partner', 'Agent', domain=[('axh_is_agent', '=', True)], tracking=True)
    commission_amount = fields.Monetary(compute='_compute_commission', store=True)
    commission_bill_id = fields.Many2one('account.move', 'Commission Bill', copy=False, readonly=True)

    checked_in_at = fields.Datetime(readonly=True, copy=False)
    checked_out_at = fields.Datetime(readonly=True, copy=False)
    cancel_reason = fields.Char(copy=False)
    rating = fields.Selection([('1', '1'), ('2', '2'), ('3', '3'), ('4', '4'), ('5', '5')], readonly=True, copy=False)
    rating_comment = fields.Text(readonly=True, copy=False)
    rating_date = fields.Datetime(readonly=True, copy=False)
    rating_token = fields.Char(copy=False, readonly=True, index=True, groups='axs_hotel.group_axh_receptionist')
    lead_ref = fields.Integer('Opportunity', copy=False, readonly=True)

    _dates = models.Constraint(
        'CHECK(checkout_date > checkin_date)',
        'Check-out must be after check-in.',
    )

    # ------------------------------------------------------------------ computes
    @api.depends('checkin_date', 'checkout_date')
    def _compute_nights(self):
        for booking in self:
            booking.nights = (booking.checkout_date - booking.checkin_date).days if (
                booking.checkin_date and booking.checkout_date) else 0

    @api.depends('line_ids.room_id')
    def _compute_room_names(self):
        for booking in self:
            booking.room_names = ', '.join(booking.line_ids.room_id.mapped('name'))

    @api.depends('line_ids.adults', 'line_ids.teens', 'line_ids.children', 'line_ids.infants')
    def _compute_guests(self):
        for booking in self:
            booking.adults = sum(booking.line_ids.mapped('adults'))
            booking.children = sum(line.teens + line.children + line.infants for line in booking.line_ids)

    @api.depends('line_ids.amount_room', 'line_ids.amount_extra', 'service_ids.amount', 'meal_ids.amount')
    def _compute_amounts(self):
        for booking in self:
            booking.amount_rooms = sum(booking.line_ids.mapped('amount_room'))
            booking.amount_extra = sum(booking.line_ids.mapped('amount_extra'))
            booking.amount_services = sum(booking.service_ids.mapped('amount'))
            booking.amount_meals = sum(booking.meal_ids.mapped('amount'))
            booking.amount_untaxed = (booking.amount_rooms + booking.amount_extra + booking.amount_services
                                      + booking.amount_meals)

    @api.depends('amount_untaxed', 'hotel_id.advance_percent', 'advance_invoice_id')
    def _compute_advance(self):
        for booking in self:
            if booking.advance_invoice_id:
                # The advance is fixed once it has been invoiced: later price or policy changes do not move it.
                booking.advance_amount = booking.advance_amount
                continue
            booking.advance_amount = booking.currency_id.round(
                booking.amount_untaxed * booking.hotel_id.advance_percent / 100.0) if booking.currency_id else 0.0

    def _compute_advance_paid(self):
        for booking in self:
            booking.advance_paid = booking.sudo().advance_invoice_id.payment_state in ('paid', 'in_payment')

    def _compute_invoice_count(self):
        for booking in self:
            invoices = booking.sudo().invoice_ids   # front desk and service staff may lack invoicing rights
            finals = invoices.filtered(lambda m: not m.axh_is_advance and m.state != 'cancel')
            booking.invoice_count = len(invoices)
            booking.invoiced = bool(finals)

    @api.depends('agent_id', 'agent_id.axh_commission_type', 'agent_id.axh_commission_value', 'amount_untaxed')
    def _compute_commission(self):
        for booking in self:
            agent = booking.agent_id
            if not agent:
                booking.commission_amount = 0.0
            elif agent.axh_commission_type == 'fixed':
                booking.commission_amount = agent.axh_commission_value
            else:
                booking.commission_amount = booking.amount_untaxed * agent.axh_commission_value / 100.0

    # ------------------------------------------------------------------ create / write
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', '/') == '/':
                vals['name'] = self.env['ir.sequence'].next_by_code('axh.booking') or '/'
        return super().create(vals_list)

    def write(self, vals):
        moved = {}
        if 'checkin_date' in vals or 'checkout_date' in vals:
            moved = {b.id: (b.checkin_date, b.checkout_date) for b in self}
        res = super().write(vals)
        for booking in self.filtered(lambda b: b.id in moved):
            booking._sync_line_dates(*moved[booking.id])
        return res

    def _sync_line_dates(self, old_from, old_to):
        """Lines that started at the arrival or ended at the departure follow the new booking dates."""
        for line in self.line_ids:
            vals = {}
            if line.date_from == old_from or line.date_from < self.checkin_date:
                vals['date_from'] = self.checkin_date
            if line.date_to == old_to or line.date_to > self.checkout_date:
                vals['date_to'] = self.checkout_date
            if vals:
                line.write(vals)

    @api.onchange('checkin_date', 'checkout_date')
    def _onchange_dates(self):
        for line in self.line_ids:
            line.date_from = self.checkin_date
            line.date_to = self.checkout_date

    def unlink(self):
        if any(b.state not in ('draft', 'cancel') for b in self):
            raise UserError(_('Only draft or cancelled bookings can be deleted.'))
        return super().unlink()

    # ------------------------------------------------------------------ availability
    def _check_rules(self):
        for booking in self:
            if not booking.line_ids:
                raise UserError(_('Add at least one room to %s.', booking.name))
            for line in booking.line_ids:
                line._check_occupancy()
                if line.room_id and line.room_id.status != 'available':
                    raise UserError(_('Room %s is out of order.', line.room_id.name))
            seasons = self.env['axh.season']._for_stay(booking.hotel_id, booking.checkin_date, booking.checkout_date)
            for season in seasons.filtered('min_nights'):
                types = booking.line_ids.room_type_id
                if (not season.room_type_ids or season.room_type_ids & types) and booking.nights < season.min_nights:
                    raise UserError(_('%(season)s requires a stay of at least %(nights)s nights.',
                                      season=season.name, nights=season.min_nights))
            booking.line_ids._check_capacity()

    # ------------------------------------------------------------------ workflow
    def action_confirm(self):
        for booking in self:
            if booking.state not in ('draft', 'waiting'):
                raise UserError(_('Only draft bookings can be confirmed.'))
            booking._check_rules()
            if booking.hotel_id.advance_percent and booking.advance_amount and not booking.advance_paid \
                    and not self.env.context.get('axh_skip_advance'):
                booking._request_advance()
                continue
            booking._do_confirm()
        return True

    def action_confirm_without_advance(self):
        if not self.env.user.has_group('axs_hotel.group_axh_manager'):
            raise UserError(_('Only hotel managers can confirm a booking without its advance payment.'))
        self.message_post(body=_('Confirmed without the advance payment by %s.', self.env.user.name))
        return self.with_context(axh_skip_advance=True).action_confirm()

    def _do_confirm(self):
        self.ensure_one()
        self.state = 'confirmed'
        if self.hotel_id.auto_assign_room:
            self.action_assign_rooms()
        self._send_mail('mail_confirm', 'axs_hotel.mail_booking_confirmed')

    def _request_advance(self):
        self.ensure_one()
        if not self.advance_invoice_id or self.advance_invoice_id.state == 'cancel':
            product = self.env.ref('axs_hotel.product_advance')
            invoice = self.env['account.move'].sudo().create({
                'move_type': 'out_invoice',
                'partner_id': self.partner_id.id,
                'company_id': self.company_id.id,
                'invoice_origin': self.name,
                'axh_booking_id': self.id,
                'axh_is_advance': True,
                'invoice_line_ids': [(0, 0, {
                    'product_id': product.id,
                    'name': _('Advance payment for booking %s', self.name),
                    'quantity': 1,
                    'price_unit': self.advance_amount,
                    'tax_ids': [(6, 0, [])],
                })],
            })
            invoice.action_post()
            self.advance_invoice_id = invoice
        self.state = 'waiting'
        self._send_mail('mail_advance', 'axs_hotel.mail_booking_advance')

    def _on_advance_paid(self):
        for booking in self.filtered(lambda b: b.state == 'waiting'):
            booking.message_post(body=_('Advance payment received.'))
            booking._do_confirm()

    def action_update_prices(self):
        """Apply the current rates, seasons and extra charges to draft bookings."""
        self.filtered(lambda b: b.state == 'draft').line_ids.action_update_prices()
        return True

    def action_assign_rooms(self):
        for booking in self:
            taken = self.env['axh.room']
            for line in booking.line_ids.filtered(lambda l: not l.room_id):
                free = line.room_type_id._free_rooms(line.date_from, line.date_to, booking.line_ids) - taken
                free -= booking.line_ids.room_id
                if not free:
                    raise UserError(_('No free %(type)s room from %(start)s to %(end)s.', type=line.room_type_id.name,
                                      start=line.date_from, end=line.date_to))
                room = free.sorted(lambda r: (r.cleaning_state != 'clean', r.floor or '', r.name))[0]
                line.room_id = room
                taken |= room
        return True

    def _hotel_now(self):
        tz = pytz.timezone(self.env.user.tz or 'UTC')
        return datetime.now(pytz.utc).astimezone(tz)

    def action_check_in(self):
        for booking in self:
            if booking.state != 'confirmed':
                raise UserError(_('Only confirmed bookings can be checked in.'))
            today = fields.Date.context_today(booking)
            if today < booking.checkin_date:
                raise UserError(_('This booking arrives on %s.', booking.checkin_date))
            if today >= booking.checkout_date:
                raise UserError(_('The stay of this booking is over; reschedule it first.'))
            if booking.hotel_id.block_early_checkin and today == booking.checkin_date:
                now = booking._hotel_now()
                if now.hour + now.minute / 60.0 < booking.hotel_id.checkin_time:
                    hours, minutes = divmod(int(round(booking.hotel_id.checkin_time * 60)), 60)
                    raise UserError(_('Rooms are allotted from %02d:%02d.') % (hours, minutes))
            if booking.line_ids.filtered(lambda l: not l.room_id):
                booking.action_assign_rooms()
            booking.line_ids._check_capacity()
            if booking.hotel_id.require_documents:
                for line in booking.line_ids:
                    if not line.guest_ids.filtered('document'):
                        raise UserError(_('Room %s needs a guest with an identity document before check-in.',
                                          line.room_id.name))
            booking.write({'state': 'checked_in', 'checked_in_at': fields.Datetime.now()})
            booking._send_mail('mail_checkin', 'axs_hotel.mail_booking_checkin')
        return True

    def action_check_out(self):
        for booking in self:
            if booking.state != 'checked_in':
                raise UserError(_('Only checked-in bookings can be checked out.'))
            today = fields.Date.context_today(booking)
            if today < booking.checkout_date:
                # Early departure: the stay ends today (at least one night is charged).
                new_end = max(today, booking.checkin_date + timedelta(days=1))
                if new_end < booking.checkout_date:
                    booking.message_post(body=_('Early check-out: departure moved from %(old)s to %(new)s.',
                                                old=booking.checkout_date, new=new_end))
                    booking.line_ids.filtered(lambda l: l.date_from >= new_end).unlink()
                    booking.checkout_date = new_end
            booking.write({'state': 'checked_out', 'checked_out_at': fields.Datetime.now(),
                           'rating_token': booking.rating_token or uuid.uuid4().hex})
            rooms = booking.line_ids.room_id
            rooms.write({'cleaning_state': 'dirty'})
            if booking.hotel_id.housekeeping_mode in ('checkout', 'both'):
                self.env['axh.housekeeping.task']._create_for_rooms(rooms, 'checkout', booking)
            if booking.hotel_id.auto_invoice and not booking.invoiced:
                invoice = booking._create_invoice()
                invoice.action_post()
            booking._send_mail('mail_checkout', 'axs_hotel.mail_booking_checkout')
        return True

    def action_cancel(self):
        for booking in self:
            if booking.state in ('checked_in', 'checked_out'):
                raise UserError(_('A booking that has checked in cannot be cancelled.'))
            advance = booking.advance_invoice_id
            if advance and advance.payment_state == 'not_paid' and advance.state == 'posted':
                advance.sudo().button_draft()
                advance.sudo().button_cancel()
            elif advance and advance.state == 'posted':
                booking.message_post(body=_('The advance payment was received: refund it with a credit note if due.'))
            booking.state = 'cancel'
            booking._send_mail('mail_cancel', 'axs_hotel.mail_booking_cancelled')
        return True

    def action_draft(self):
        for booking in self:
            if booking.state not in ('cancel', 'confirmed', 'waiting'):
                raise UserError(_('Only cancelled, waiting or confirmed bookings can be reset to draft.'))
            booking.write({'state': 'draft', 'cancel_reason': False})
            if booking.advance_invoice_id.state == 'cancel':
                booking.advance_invoice_id = False
        return True

    # ------------------------------------------------------------------ invoicing
    def _invoice_line_vals(self):
        self.ensure_one()
        vals = []
        for line in self.line_ids:
            vals += line._invoice_line_vals()
        for service in self.service_ids:
            vals.append({'product_id': service.service_id.product_id.id, 'quantity': service.quantity,
                         'price_unit': service.price_unit,
                         'name': _('%(service)s on %(date)s', service=service.service_id.name,
                                   date=format_date(self.env, service.date or self.checkin_date))})
        for meal in self.meal_ids:
            vals.append({'product_id': meal.meal_id.product_id.id, 'quantity': meal.quantity,
                         'price_unit': meal.price_unit,
                         'name': _('%(meal)s: %(persons)s persons, %(days)s days',
                                   meal=meal.meal_id.name, persons=meal.persons, days=meal.days)})
        advance = self.advance_invoice_id
        if advance and advance.state == 'posted':
            vals.append({'product_id': self.env.ref('axs_hotel.product_advance').id, 'quantity': 1,
                         'price_unit': -advance.amount_untaxed, 'tax_ids': [(6, 0, [])],
                         'name': _('Advance paid with %s', advance.name)})
        return vals

    def _create_invoice(self):
        self.ensure_one()
        if self.state != 'checked_out' and not self.env.context.get('axh_invoice_any'):
            if self.state not in ('confirmed', 'checked_in'):
                raise UserError(_('Only confirmed, checked-in or checked-out bookings can be invoiced.'))
        if self.invoiced:
            raise UserError(_('%s is already invoiced.', self.name))
        return self.env['account.move'].sudo().create({
            'move_type': 'out_invoice',
            'partner_id': self.partner_id.id,
            'company_id': self.company_id.id,
            'invoice_origin': self.name,
            'axh_booking_id': self.id,
            'invoice_line_ids': [(0, 0, vals) for vals in self._invoice_line_vals()],
        })

    def action_create_invoice(self):
        self.ensure_one()
        invoice = self._create_invoice()
        return self._open_moves(invoice)

    def action_view_invoices(self):
        self.ensure_one()
        return self._open_moves(self.invoice_ids)

    def _open_moves(self, moves):
        action = self.env['ir.actions.act_window']._for_xml_id('account.action_move_out_invoice_type')
        if len(moves) == 1:
            action.update({'views': [(False, 'form')], 'res_id': moves.id})
        else:
            action['domain'] = [('id', 'in', moves.ids)]
        action['context'] = {'default_move_type': 'out_invoice'}
        return action

    def action_create_commission_bill(self):
        self.ensure_one()
        if not self.agent_id or not self.commission_amount:
            raise UserError(_('This booking has no agent commission.'))
        if self.commission_bill_id and self.commission_bill_id.state != 'cancel':
            raise UserError(_('The commission of this booking is already billed.'))
        bill = self.env['account.move'].sudo().create({
            'move_type': 'in_invoice',
            'partner_id': self.agent_id.id,
            'company_id': self.company_id.id,
            'invoice_date': fields.Date.context_today(self),
            'invoice_origin': self.name,
            'invoice_line_ids': [(0, 0, {
                'product_id': self.env.ref('axs_hotel.product_commission').id,
                'name': _('Commission for booking %s', self.name),
                'quantity': 1,
                'price_unit': self.commission_amount,
                'tax_ids': [(6, 0, [])],
            })],
        })
        self.commission_bill_id = bill
        action = self.env['ir.actions.act_window']._for_xml_id('account.action_move_in_invoice_type')
        action.update({'views': [(False, 'form')], 'res_id': bill.id})
        return action

    # ------------------------------------------------------------------ communication
    def _post_template(self, template):
        """Send a mail template to the guest and keep it in the chatter."""
        self.ensure_one()
        if hasattr(self, 'message_post_with_source'):          # Odoo 17 and later
            self.message_post_with_source(template, subtype_xmlid='mail.mt_comment')
        else:
            self.message_post_with_template(template.id, composition_mode='comment')

    def _send_mail(self, flag, template_xmlid):
        template = self.env.ref(template_xmlid, raise_if_not_found=False)
        for booking in self:
            if template and booking.hotel_id[flag] and booking.partner_id.email:
                booking._post_template(template)

    def _rating_url(self):
        self.ensure_one()
        if not self.sudo().rating_token:
            self.sudo().rating_token = uuid.uuid4().hex
        base = self.get_base_url()
        return '%s/hotel/rating/%s' % (base, self.sudo().rating_token)

    def action_send_rating_request(self):
        for booking in self:
            if booking.state != 'checked_out':
                raise UserError(_('Ratings are requested after check-out.'))
            booking._post_template(self.env.ref('axs_hotel.mail_booking_rating'))
        return True

    def _set_rating(self, value, comment):
        self.ensure_one()
        if self.state != 'checked_out':
            raise UserError(_('Ratings are accepted after check-out.'))
        self.sudo().write({'rating': str(value), 'rating_comment': comment or False,
                           'rating_date': fields.Datetime.now()})
        self.sudo().message_post(body=_('Guest rating: %(value)s/5. %(comment)s', value=value, comment=comment or ''))

    # ------------------------------------------------------------------ scheduled actions
    @api.model
    def _cron_cancel_unpaid(self):
        now = fields.Datetime.now()
        for booking in self.search([('state', '=', 'waiting')]):
            hours = booking.hotel_id.advance_deadline_hours
            invoice = booking.advance_invoice_id
            if hours and invoice and not booking.advance_paid and invoice.create_date + timedelta(hours=hours) < now:
                booking.cancel_reason = _('Advance not paid in time')
                booking.action_cancel()

    # ------------------------------------------------------------------ website
    @api.model
    def _website_book(self, hotel, room_type, date_from, date_to, adults, children, name, email, phone, note):
        """Create a draft booking from the website, and an opportunity when CRM is installed."""
        Partner = self.env['res.partner'].sudo()
        partner = Partner.search([('email', '=ilike', email)], limit=1) or Partner.create(
            {'name': name, 'email': email, 'phone': phone})
        if room_type.sudo()._capacity_left(date_from, date_to) < 1:
            raise ValidationError(_('This room type is no longer available for these dates.'))
        booking = self.sudo().create({
            'hotel_id': hotel.id, 'partner_id': partner.id, 'checkin_date': date_from, 'checkout_date': date_to,
            'source': 'website', 'note': note,
            'user_id': hotel.manager_id.id or self.env.ref('base.user_admin').id,
            'line_ids': [(0, 0, {'room_type_id': room_type.id, 'date_from': date_from, 'date_to': date_to,
                                 'adults': adults, 'children': children})],
        })
        booking.line_ids._check_occupancy()
        if 'crm.lead' in self.env and self.env.company.sudo().axh_inquiry_to_crm:
            lead = self.env['crm.lead'].sudo().create({
                'name': _('Booking request %(ref)s: %(type)s, %(start)s to %(end)s',
                          ref=booking.name, type=room_type.name, start=date_from, end=date_to),
                'type': 'opportunity', 'partner_id': partner.id, 'email_from': email, 'phone': phone,
                'expected_revenue': booking.amount_untaxed,
                'description': note or '',
                'user_id': booking.user_id.id,
                'company_id': hotel.company_id.id,
            })
            booking.lead_ref = lead.id
        booking.message_post(body=_('Booking request received from the website.'))
        return booking

    def action_open_lead(self):
        self.ensure_one()
        if not self.lead_ref or 'crm.lead' not in self.env:
            raise UserError(_('No opportunity is linked to this booking.'))
        return {'type': 'ir.actions.act_window', 'res_model': 'crm.lead', 'res_id': self.lead_ref,
                'views': [(False, 'form')]}

    # ------------------------------------------------------------------ reporting helpers
    def _nightly_breakdown(self):
        """Night, room and price rows for the confirmation document."""
        rows = []
        for line in self.line_ids:
            for night, price, season in line.room_type_id._night_prices(line.date_from, line.date_to):
                rows.append({'night': night, 'room': line.room_id.name or line.room_type_id.name,
                             'price': price * (1 - line.discount / 100.0), 'season': season.name or ''})
        return sorted(rows, key=lambda r: (r['night'], r['room']))
