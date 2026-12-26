from odoo import _, api, fields, models
from odoo.exceptions import UserError


class RoomExchange(models.TransientModel):
    _name = 'axh.room.exchange'
    _description = 'Exchange a Room'

    booking_id = fields.Many2one('axh.booking', required=True, readonly=True)
    hotel_id = fields.Many2one(related='booking_id.hotel_id')
    line_id = fields.Many2one('axh.booking.line', 'Current Room', required=True,
                              domain="[('booking_id', '=', booking_id), ('room_id', '!=', False)]")
    room_id = fields.Many2one('axh.room', 'New Room', required=True,
                              domain="[('hotel_id', '=', hotel_id), ('status', '=', 'available')]")
    date = fields.Date('From', required=True, default=fields.Date.context_today,
                       help='First night in the new room. The new room type price applies from this night.')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        booking = self.env['axh.booking'].browse(self.env.context.get('active_id'))
        if booking:
            res['booking_id'] = booking.id
            res['line_id'] = booking.line_ids.filtered('room_id')[:1].id
        return res

    def action_apply(self):
        self.ensure_one()
        line, booking = self.line_id, self.booking_id
        if booking.state not in ('confirmed', 'checked_in'):
            raise UserError(_('Rooms are exchanged on confirmed or checked-in bookings.'))
        if not line.date_from <= self.date < line.date_to:
            raise UserError(_('The exchange date must be a night of the current room stay.'))
        if self.room_id == line.room_id:
            raise UserError(_('Choose another room.'))
        if self.room_id in self.env['axh.booking.line']._busy_rooms(booking.hotel_id, self.date, line.date_to, line):
            raise UserError(_('Room %s is not free for the rest of the stay.', self.room_id.name))
        old_room = line.room_id
        if self.date == line.date_from:
            line.write({'room_id': self.room_id.id, 'room_type_id': self.room_id.room_type_id.id})
            new_line = line
        else:
            new_line = line.copy({'booking_id': booking.id, 'date_from': self.date, 'date_to': line.date_to,
                                  'room_id': self.room_id.id, 'room_type_id': self.room_id.room_type_id.id})
            line.date_to = self.date
            line.guest_ids.write({'line_id': new_line.id})
        new_line._check_capacity()
        if booking.state == 'checked_in':
            old_room.sudo().cleaning_state = 'dirty'
            if booking.hotel_id.housekeeping_mode in ('checkout', 'both'):
                self.env['axh.housekeeping.task']._create_for_rooms(old_room, 'checkout', booking)
        booking.message_post(body=_('Room exchanged from %(old)s to %(new)s from %(date)s.',
                                    old=old_room.name, new=self.room_id.name, date=self.date))
        return {'type': 'ir.actions.act_window_close'}
