from collections import defaultdict
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import format_date

from .booking import ACTIVE_STATES
from .tools import GUEST_CATEGORIES, MEAL_TIMES, product_vals

CATEGORY_ORDER = ['adult', 'teen', 'child', 'infant']


class BookingLine(models.Model):
    _name = 'axh.booking.line'
    _description = 'Booked Room'
    _order = 'booking_id, date_from, id'

    name = fields.Char(compute='_compute_name', store=True)
    booking_id = fields.Many2one('axh.booking', required=True, ondelete='cascade', index=True)
    hotel_id = fields.Many2one(related='booking_id.hotel_id', store=True, index=True)
    company_id = fields.Many2one(related='booking_id.company_id', store=True)
    currency_id = fields.Many2one(related='booking_id.currency_id')
    state = fields.Selection(related='booking_id.state', store=True, index=True)
    partner_id = fields.Many2one(related='booking_id.partner_id')
    room_type_id = fields.Many2one('axh.room.type', required=True, index=True,
                                   domain="[('hotel_id', '=', hotel_id)]")
    room_id = fields.Many2one('axh.room', index=True, domain="[('room_type_id', '=', room_type_id), "
                                                             "('status', '=', 'available')]")
    date_from = fields.Date('From', required=True, index=True)
    date_to = fields.Date('To', required=True, index=True)
    nights = fields.Integer(compute='_compute_amounts', store=True)
    adults = fields.Integer(default=1)
    teens = fields.Integer('Teenagers')
    children = fields.Integer()
    infants = fields.Integer()
    discount = fields.Float('Discount (%)')
    amount_room = fields.Monetary('Room Amount', compute='_compute_amounts', store=True)
    amount_extra = fields.Monetary('Extra Guests', compute='_compute_amounts', store=True)
    amount = fields.Monetary(compute='_compute_amounts', store=True)
    guest_ids = fields.One2many('axh.booking.guest', 'line_id', 'Guests')

    _dates = models.Constraint(
        'CHECK(date_to > date_from)',
        'A room is booked for at least one night.',
    )
    _guests = models.Constraint(
        'CHECK(adults >= 1 AND teens >= 0 AND children >= 0 AND infants >= 0)',
        'Each room needs at least one adult.',
    )
    _discount = models.Constraint(
        'CHECK(discount >= 0 AND discount <= 100)',
        'The discount must be between 0 and 100.',
    )

    @api.depends('room_id.name', 'room_type_id.name')
    def _compute_name(self):
        for line in self:
            if line.room_id:
                line.name = _('Room %(room)s (%(type)s)', room=line.room_id.name, type=line.room_type_id.name)
            else:
                line.name = line.room_type_id.name or ''

    @api.model_create_multi
    def create(self, vals_list):
        Booking = self.env['axh.booking']
        for vals in vals_list:
            booking = Booking.browse(vals.get('booking_id'))
            vals.setdefault('date_from', booking.checkin_date)
            vals.setdefault('date_to', booking.checkout_date)
        return super().create(vals_list)

    # ------------------------------------------------------------------ pricing
    def _extra_categories(self):
        persons = ['adult'] * self.adults + ['teen'] * self.teens + ['child'] * self.children + ['infant'] * self.infants
        return persons[self.room_type_id.base_occupancy:]

    def _extra_price(self, category, night_price):
        rule = self.room_type_id.hotel_id._extra_rule(category)
        if not rule:
            return 0.0
        return rule.amount if rule.charge_type == 'fixed' else round(night_price * rule.amount / 100.0, 2)

    @api.depends('room_type_id', 'date_from', 'date_to', 'adults', 'teens', 'children', 'infants', 'discount')
    def _compute_amounts(self):
        for line in self:
            nights = line.room_type_id._night_prices(line.date_from, line.date_to) if line.room_type_id else []
            room = sum(price for _night, price, _season in nights) * (1 - (line.discount or 0) / 100.0)
            extras = line._extra_categories() if line.room_type_id else []
            extra = sum(line._extra_price(cat, price) for _night, price, _season in nights for cat in extras)
            line.nights = len(nights)
            line.amount_room = room
            line.amount_extra = extra
            line.amount = room + extra

    def action_update_prices(self):
        """Recompute the prices of draft bookings after a change of rates or seasons."""
        self.filtered(lambda l: l.state == 'draft')._compute_amounts()
        return True

    def _invoice_line_vals(self):
        self.ensure_one()
        label = _('Room %s', self.room_id.name) if self.room_id else self.room_type_id.name
        groups = defaultdict(list)
        for night, price, season in self.room_type_id._night_prices(self.date_from, self.date_to):
            groups[(price, season.name or '')].append(night)
        vals = []
        for (price, season), nights in sorted(groups.items(), key=lambda item: item[1][0]):
            name = _('%(room)s, %(count)s nights from %(start)s', room=label, count=len(nights),
                     start=format_date(self.env, nights[0]))
            vals.append({'product_id': self.room_type_id.product_id.id, 'quantity': len(nights),
                         'price_unit': price, 'discount': self.discount,
                         'name': '%s, %s' % (name, season) if season else name})
        extras = defaultdict(float)
        for _night, price, _season in self.room_type_id._night_prices(self.date_from, self.date_to):
            for cat in self._extra_categories():
                unit = self._extra_price(cat, price)
                if unit:
                    extras[(cat, unit)] += 1
        labels = dict(GUEST_CATEGORIES)
        for (cat, unit), qty in sorted(extras.items()):
            vals.append({'product_id': self.room_type_id.product_id.id, 'quantity': qty, 'price_unit': unit,
                         'name': _('Extra guest (%(category)s), %(room)s', category=labels[cat], room=label)})
        return vals

    # ------------------------------------------------------------------ availability
    @api.model
    def _active_overlapping(self, hotel, date_from, date_to, exclude=None):
        domain = [('hotel_id', '=', hotel.id), ('state', 'in', ACTIVE_STATES),
                  ('date_from', '<', date_to), ('date_to', '>', date_from)]
        if exclude:
            domain.append(('id', 'not in', exclude.ids))
        return self.sudo().search(domain)

    @api.model
    def _busy_rooms(self, hotel, date_from, date_to, exclude=None):
        return self._active_overlapping(hotel, date_from, date_to, exclude).room_id

    def _check_occupancy(self):
        for line in self:
            rtype = line.room_type_id
            if line.adults > rtype.max_adults:
                raise ValidationError(_('%(type)s takes at most %(count)s adults.', type=rtype.name, count=rtype.max_adults))
            if line.teens + line.children + line.infants > rtype.max_children:
                raise ValidationError(_('%(type)s takes at most %(count)s children.', type=rtype.name,
                                        count=rtype.max_children))

    def _check_capacity(self):
        """No room twice on the same night, and never more stays of a type than rooms in service."""
        for line in self.filtered('room_id'):
            if (self - line).filtered(lambda o: o.room_id == line.room_id and o.date_from < line.date_to
                                      and o.date_to > line.date_from):
                raise UserError(_('Room %s is booked twice in this booking.', line.room_id.name))
            others = self._active_overlapping(line.hotel_id, line.date_from, line.date_to, self)
            clash = others.filtered(lambda o: o.room_id == line.room_id)
            if clash:
                raise UserError(_('Room %(room)s is already booked by %(other)s on these dates.',
                                  room=line.room_id.name, other=clash[0].booking_id.name))
        for rtype in self.room_type_id:
            lines = self.filtered(lambda l: l.room_type_id == rtype)
            start, end = min(lines.mapped('date_from')), max(lines.mapped('date_to'))
            if rtype._capacity_left(start, end, exclude=self, extra=lines) < 0:
                raise UserError(_('Not enough %(type)s rooms between %(start)s and %(end)s.', type=rtype.name,
                                  start=start, end=end))


class BookingGuest(models.Model):
    _name = 'axh.booking.guest'
    _description = 'Booking Guest'

    booking_id = fields.Many2one('axh.booking', required=True, ondelete='cascade', index=True)
    line_id = fields.Many2one('axh.booking.line', 'Room', domain="[('booking_id', '=', booking_id)]",
                              ondelete='cascade')
    name = fields.Char(required=True)
    category = fields.Selection(GUEST_CATEGORIES, required=True, default='adult')
    id_type = fields.Selection([('passport', 'Passport'), ('id_card', 'Identity Card'),
                                ('driving', 'Driving Licence'), ('other', 'Other')], 'Document Type')
    id_number = fields.Char('Document Number')
    document = fields.Binary(attachment=True)
    document_name = fields.Char()
    nationality_id = fields.Many2one('res.country', 'Nationality')


class HotelService(models.Model):
    _name = 'axh.service'
    _description = 'Hotel Service'
    _order = 'category, name'

    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)
    category = fields.Selection([('laundry', 'Laundry'), ('dining', 'Dining'), ('transport', 'Transport'),
                                 ('spa', 'Spa and Wellness'), ('other', 'Other')], required=True, default='other')
    hotel_id = fields.Many2one('axh.hotel', help='Empty means all hotels.')
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company)
    price = fields.Float(required=True, default=0.0)
    product_id = fields.Many2one('product.product', 'Invoicing Product', readonly=True, copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        services = super().create(vals_list)
        for service in services:
            service.product_id = self.env['product.product'].sudo().create(
                product_vals(self.env, service.name, service.price))
        return services

    def write(self, vals):
        res = super().write(vals)
        if 'price' in vals or 'name' in vals:
            for service in self.filtered('product_id'):
                service.product_id.sudo().write({'list_price': service.price, 'name': service.name})
        return res


class BookingService(models.Model):
    _name = 'axh.booking.service'
    _description = 'Service Charged to a Booking'
    _order = 'date desc, id desc'

    booking_id = fields.Many2one('axh.booking', required=True, ondelete='cascade', index=True,
                                 domain=[('state', 'in', ('confirmed', 'checked_in'))])
    company_id = fields.Many2one(related='booking_id.company_id', store=True)
    currency_id = fields.Many2one(related='booking_id.currency_id')
    service_id = fields.Many2one('axh.service', required=True)
    category = fields.Selection(related='service_id.category', store=True)
    date = fields.Date(default=fields.Date.context_today, required=True)
    quantity = fields.Float(default=1.0, required=True)
    price_unit = fields.Float('Unit Price', required=True)
    amount = fields.Monetary(compute='_compute_amount', store=True)
    note = fields.Char()
    user_id = fields.Many2one('res.users', 'Added By', default=lambda self: self.env.user, readonly=True)

    _quantity = models.Constraint(
        'CHECK(quantity > 0)',
        'The quantity must be positive.',
    )

    @api.depends('quantity', 'price_unit')
    def _compute_amount(self):
        for service in self:
            service.amount = service.quantity * service.price_unit

    @api.onchange('service_id')
    def _onchange_service(self):
        if self.service_id:
            self.price_unit = self.service_id.price

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if 'price_unit' not in vals and vals.get('service_id'):
                vals['price_unit'] = self.env['axh.service'].browse(vals['service_id']).price
        services = super().create(vals_list)
        services._check_booking_open()
        return services

    def write(self, vals):
        self._check_booking_open()
        return super().write(vals)

    def unlink(self):
        self._check_booking_open()
        return super().unlink()

    def _check_booking_open(self):
        for service in self:
            if service.booking_id.state in ('checked_out', 'cancel') or service.booking_id.invoiced:
                raise UserError(_('Services cannot be changed on a closed or invoiced booking.'))


class Meal(models.Model):
    _name = 'axh.meal'
    _description = 'Meal Plan'
    _order = 'meal_time, name'

    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)
    hotel_id = fields.Many2one('axh.hotel', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='hotel_id.company_id', store=True)
    meal_time = fields.Selection(MEAL_TIMES, required=True, default='breakfast')
    price = fields.Float('Price per Person', required=True, default=0.0)
    product_id = fields.Many2one('product.product', 'Invoicing Product', readonly=True, copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        meals = super().create(vals_list)
        for meal in meals:
            meal.product_id = self.env['product.product'].sudo().create(
                product_vals(self.env, '%s (%s)' % (meal.name, meal.hotel_id.name), meal.price))
        return meals

    def write(self, vals):
        res = super().write(vals)
        if 'price' in vals or 'name' in vals:
            for meal in self.filtered('product_id'):
                meal.product_id.sudo().write({'list_price': meal.price,
                                              'name': '%s (%s)' % (meal.name, meal.hotel_id.name)})
        return res

    @api.model
    def _to_prepare(self, hotel, day):
        """[(meal, persons)] to prepare on ``day``: breakfast the mornings after each night, lunch and dinner on
        the days of the nights."""
        lines = self.env['axh.booking.meal'].sudo().search([
            ('booking_id.hotel_id', '=', hotel.id), ('booking_id.state', 'in', ('confirmed', 'checked_in')),
            ('booking_id.checkin_date', '<=', day), ('booking_id.checkout_date', '>=', day)])
        totals = defaultdict(int)
        for line in lines:
            booking = line.booking_id
            if line.meal_id.meal_time == 'breakfast':
                served = booking.checkin_date < day <= booking.checkout_date
            else:
                served = booking.checkin_date <= day < booking.checkout_date
            if served:
                totals[line.meal_id] += line.persons
        return sorted(totals.items(), key=lambda item: (MEAL_TIMES.index(
            next(m for m in MEAL_TIMES if m[0] == item[0].meal_time)), item[0].name))


class BookingMeal(models.Model):
    _name = 'axh.booking.meal'
    _description = 'Meal Plan of a Booking'

    booking_id = fields.Many2one('axh.booking', required=True, ondelete='cascade', index=True)
    currency_id = fields.Many2one(related='booking_id.currency_id')
    meal_id = fields.Many2one('axh.meal', required=True, domain="[('hotel_id', '=', parent.hotel_id)]")
    meal_time = fields.Selection(related='meal_id.meal_time', store=True)
    persons = fields.Integer(required=True, default=1)
    days = fields.Integer(compute='_compute_amount', store=True)
    quantity = fields.Float(compute='_compute_amount', store=True)
    price_unit = fields.Float('Price per Person', required=True)
    amount = fields.Monetary(compute='_compute_amount', store=True)

    _persons = models.Constraint(
        'CHECK(persons > 0)',
        'A meal plan is for at least one person.',
    )

    @api.depends('persons', 'price_unit', 'booking_id.nights')
    def _compute_amount(self):
        for meal in self:
            meal.days = meal.booking_id.nights
            meal.quantity = meal.persons * meal.days
            meal.amount = meal.quantity * meal.price_unit

    @api.onchange('meal_id')
    def _onchange_meal(self):
        if self.meal_id:
            self.price_unit = self.meal_id.price
            self.persons = (self.booking_id.adults + self.booking_id.children) or 1

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if 'price_unit' not in vals and vals.get('meal_id'):
                vals['price_unit'] = self.env['axh.meal'].browse(vals['meal_id']).price
        return super().create(vals_list)
