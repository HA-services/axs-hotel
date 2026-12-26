from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .tools import product_vals


class RoomType(models.Model):
    _name = 'axh.room.type'
    _description = 'Room Type'
    _inherit = ['image.mixin']
    _order = 'hotel_id, sequence, name'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    hotel_id = fields.Many2one('axh.hotel', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='hotel_id.company_id', store=True)
    currency_id = fields.Many2one(related='hotel_id.currency_id')
    product_id = fields.Many2one('product.product', 'Invoicing Product', readonly=True, copy=False,
                                 help='Service product used on invoices; its taxes and income account apply.')
    list_price = fields.Monetary('Price per Night', required=True, default=0.0)
    base_occupancy = fields.Integer('Guests Included', default=2,
                                    help='Guests included in the night price. Extra guests are charged by category.')
    max_adults = fields.Integer('Maximum Adults', default=2)
    max_children = fields.Integer('Maximum Children', default=2, help='Teenagers, children and infants together.')
    amenity_ids = fields.Many2many('axh.amenity', string='Amenities', domain=[('kind', '=', 'room')])
    description = fields.Html(translate=True)
    room_ids = fields.One2many('axh.room', 'room_type_id', 'Rooms')
    room_count = fields.Integer(compute='_compute_room_count')
    website_published = fields.Boolean('On the Website', default=True)
    visit_count = fields.Integer('Website Visits', readonly=True, copy=False)

    _price_positive = models.Constraint(
        'CHECK(list_price >= 0)',
        'The night price cannot be negative.',
    )

    @api.constrains('base_occupancy', 'max_adults', 'max_children')
    def _check_occupancy(self):
        for rtype in self:
            if rtype.max_adults < 1:
                raise ValidationError(_('A room type takes at least one adult.'))
            if rtype.base_occupancy < 1 or rtype.base_occupancy > rtype.max_adults + rtype.max_children:
                raise ValidationError(_('Guests included must be between 1 and the maximum occupancy.'))

    def _compute_room_count(self):
        for rtype in self:
            rtype.room_count = len(rtype.room_ids)

    @api.model_create_multi
    def create(self, vals_list):
        types = super().create(vals_list)
        for rtype in types:
            rtype.product_id = self.env['product.product'].sudo().create(product_vals(
                self.env, '%s (%s)' % (rtype.name, rtype.hotel_id.name), rtype.list_price))
        return types

    def write(self, vals):
        res = super().write(vals)
        if 'list_price' in vals or 'name' in vals:
            for rtype in self.filtered('product_id'):
                rtype.product_id.sudo().write({'list_price': rtype.list_price,
                                               'name': '%s (%s)' % (rtype.name, rtype.hotel_id.name)})
        return res

    def _night_prices(self, date_from, date_to):
        """[(night, price, season)] for each night of the stay: the first matching season, else the base price."""
        self.ensure_one()
        nights = []
        if not date_from or not date_to or date_to <= date_from:
            return nights
        seasons = self.env['axh.season']._for_stay(self.hotel_id, date_from, date_to)
        day = date_from
        while day < date_to:
            season = seasons._match(self, day)
            if not season:
                price = self.list_price
            elif season.adjust_type == 'fixed':
                price = season.value
            else:
                price = round(self.list_price * (1 + season.value / 100.0), 2)
            nights.append((day, price, season))
            day += timedelta(days=1)
        return nights

    def _capacity_left(self, date_from, date_to, exclude=None, extra=None):
        """Rooms of this type still free on the busiest night of the stay (negative when overbooked).

        Stays of the type count whether or not a room is assigned yet; ``extra`` are stays being added.
        """
        self.ensure_one()
        rooms = len(self.room_ids.filtered(lambda r: r.status == 'available'))
        lines = self.env['axh.booking.line']._active_overlapping(self.hotel_id, date_from, date_to, exclude)
        lines = lines.filtered(lambda l: l.room_type_id == self) | (extra or self.env['axh.booking.line'])
        worst = 0
        day = date_from
        while day < date_to:
            worst = max(worst, len(lines.filtered(lambda l: l.date_from <= day < l.date_to)))
            day += timedelta(days=1)
        return rooms - worst

    def _free_rooms(self, date_from, date_to, exclude_lines=None):
        """Rooms of this type with no confirmed or occupied stay overlapping [date_from, date_to)."""
        self.ensure_one()
        busy = self.env['axh.booking.line']._busy_rooms(self.hotel_id, date_from, date_to, exclude_lines)
        return self.room_ids.filtered(lambda r: r.status == 'available' and r not in busy)


class Room(models.Model):
    _name = 'axh.room'
    _description = 'Room'
    _order = 'hotel_id, floor, name'

    name = fields.Char('Room', required=True)
    active = fields.Boolean(default=True)
    room_type_id = fields.Many2one('axh.room.type', required=True, ondelete='restrict', index=True)
    hotel_id = fields.Many2one(related='room_type_id.hotel_id', store=True, index=True)
    company_id = fields.Many2one(related='hotel_id.company_id', store=True)
    floor = fields.Char()
    status = fields.Selection([('available', 'In Service'), ('maintenance', 'Out of Order')], default='available',
                              required=True, help='Out of order rooms are never offered or assigned.')
    cleaning_state = fields.Selection([('clean', 'Clean'), ('dirty', 'To Clean')], default='clean', required=True)
    note = fields.Text()
    occupied = fields.Boolean(compute='_compute_occupancy')
    current_booking_id = fields.Many2one('axh.booking', compute='_compute_occupancy')

    _name_unique = models.Constraint(
        'UNIQUE(room_type_id, name)',
        'Room numbers must be unique per room type.',
    )

    @api.constrains('name', 'room_type_id')
    def _check_unique_in_hotel(self):
        for room in self:
            if self.search_count([('hotel_id', '=', room.hotel_id.id), ('name', '=', room.name), ('id', '!=', room.id)]):
                raise ValidationError(_('Room %s already exists in this hotel.', room.name))

    def _compute_occupancy(self):
        today = fields.Date.context_today(self)
        lines = self.env['axh.booking.line'].search([
            ('room_id', 'in', self.ids), ('state', '=', 'checked_in'),
            ('date_from', '<=', today), ('date_to', '>', today)])
        current = {line.room_id.id: line.booking_id for line in lines}
        for room in self:
            room.current_booking_id = current.get(room.id, False)
            room.occupied = bool(room.current_booking_id)

    def action_mark_clean(self):
        self.write({'cleaning_state': 'clean'})

    def action_mark_dirty(self):
        self.write({'cleaning_state': 'dirty'})
