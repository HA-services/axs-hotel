from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class Hotel(models.Model):
    _name = 'axh.hotel'
    _description = 'Hotel'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'image.mixin']
    _order = 'sequence, name'

    name = fields.Char(required=True, tracking=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    partner_id = fields.Many2one('res.partner', 'Address', help='Contact used for the address and phone of the hotel.')
    street = fields.Char(related='partner_id.street')
    city = fields.Char(related='partner_id.city')
    phone = fields.Char(related='partner_id.phone')
    email = fields.Char(related='partner_id.email')
    manager_id = fields.Many2one('res.users', 'Manager', default=lambda self: self.env.user)
    description = fields.Html(translate=True)
    amenity_ids = fields.Many2many('axh.amenity', string='Facilities', domain=[('kind', '=', 'hotel')])
    room_type_ids = fields.One2many('axh.room.type', 'hotel_id', 'Room Types')
    room_ids = fields.One2many('axh.room', 'hotel_id', 'Rooms')
    room_count = fields.Integer(compute='_compute_counts')
    booking_count = fields.Integer(compute='_compute_counts')

    checkin_time = fields.Float('Check-in Time', default=14.0)
    checkout_time = fields.Float('Check-out Time', default=12.0)
    block_early_checkin = fields.Boolean(
        'Block Check-in Before Time', help='Rooms can only be allotted from the check-in time of the arrival day.')
    auto_assign_room = fields.Boolean(
        'Assign Rooms on Confirmation', default=True,
        help='Free rooms of the booked type are assigned automatically when the booking is confirmed.')
    auto_invoice = fields.Boolean('Invoice at Check-out', default=True,
                                  help='The final invoice is created and posted when the guest checks out.')
    advance_percent = fields.Float(
        'Advance Payment (%)', help='Share of the booking total to be paid before confirmation. 0 means none.')
    advance_deadline_hours = fields.Integer(
        'Cancel Unpaid After (hours)', help='Bookings waiting for their advance are cancelled after this number of '
                                            'hours. 0 means never.')
    require_documents = fields.Boolean(
        'Require Guest Documents', help='Each room needs a guest with an identity document before check-in.')
    housekeeping_mode = fields.Selection([
        ('daily', 'Every day for occupied rooms'),
        ('checkout', 'At check-out'),
        ('both', 'Every day and at check-out'),
        ('manual', 'Manually'),
    ], 'Cleaning Tasks', default='both', required=True)
    housekeeper_ids = fields.Many2many('res.users', string='Housekeeping Team')
    cleaning_item_ids = fields.Many2many('axh.cleaning.item', string='Cleaning Checklist')
    extra_charge_ids = fields.One2many('axh.extra.charge', 'hotel_id', 'Extra Guest Charges')
    mail_confirm = fields.Boolean('Confirmation Email', default=True)
    mail_checkin = fields.Boolean('Room Allotment Email', default=True)
    mail_cancel = fields.Boolean('Cancellation Email', default=True)
    mail_advance = fields.Boolean('Advance Payment Email', default=True)
    mail_checkout = fields.Boolean('Check-out Email', default=True)
    rating_request = fields.Boolean('Ask for a Rating at Check-out', default=True)
    website_published = fields.Boolean('Bookable on the Website', copy=False)

    _advance_percent_range = models.Constraint(
        'CHECK(advance_percent >= 0 AND advance_percent <= 100)',
        'The advance payment must be between 0 and 100 percent.',
    )

    @api.constrains('checkin_time', 'checkout_time')
    def _check_times(self):
        for hotel in self:
            if not (0 <= hotel.checkin_time < 24 and 0 <= hotel.checkout_time < 24):
                raise ValidationError(_('Check-in and check-out times must be between 00:00 and 23:59.'))

    def _compute_counts(self):
        for hotel in self:
            hotel.room_count = self.env['axh.room'].search_count([('hotel_id', '=', hotel.id)])
            hotel.booking_count = self.env['axh.booking'].search_count([('hotel_id', '=', hotel.id)])

    def _extra_rule(self, category):
        self.ensure_one()
        return self.extra_charge_ids.filtered(lambda r: r.category == category)[:1]

    def action_open_rooms(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('axs_hotel.action_room')
        action['domain'] = [('hotel_id', '=', self.id)]
        action['context'] = {'default_hotel_id': self.id}
        return action

    def action_open_bookings(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('axs_hotel.action_booking')
        action['domain'] = [('hotel_id', '=', self.id)]
        action['context'] = {'default_hotel_id': self.id}
        return action


class Amenity(models.Model):
    _name = 'axh.amenity'
    _description = 'Amenity or Facility'
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    kind = fields.Selection([('room', 'Room Amenity'), ('hotel', 'Hotel Facility')], required=True, default='room')
    icon = fields.Char('Icon', default='fa-check', help='Font Awesome icon class, for example fa-wifi.')


class CleaningItem(models.Model):
    _name = 'axh.cleaning.item'
    _description = 'Cleaning Checklist Item'
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)


class ExtraCharge(models.Model):
    _name = 'axh.extra.charge'
    _description = 'Extra Guest Charge'
    _order = 'category'

    hotel_id = fields.Many2one('axh.hotel', required=True, ondelete='cascade')
    category = fields.Selection([('adult', 'Adult'), ('teen', 'Teenager'), ('child', 'Child'), ('infant', 'Infant')],
                                required=True)
    charge_type = fields.Selection([('fixed', 'Fixed per night'), ('percent', 'Percent of the night price')],
                                   required=True, default='fixed')
    amount = fields.Float(required=True)

    _category_unique = models.Constraint(
        'UNIQUE(hotel_id, category)',
        'One rule per guest category and hotel.',
    )
    _amount_positive = models.Constraint(
        'CHECK(amount >= 0)',
        'The extra charge cannot be negative.',
    )
