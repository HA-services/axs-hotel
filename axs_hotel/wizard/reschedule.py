from odoo import _, api, fields, models
from odoo.exceptions import UserError


class Reschedule(models.TransientModel):
    _name = 'axh.reschedule'
    _description = 'Reschedule a Stay'

    booking_id = fields.Many2one('axh.booking', required=True, readonly=True)
    state = fields.Selection(related='booking_id.state')
    checkin_date = fields.Date('New Check-in', required=True)
    checkout_date = fields.Date('New Check-out', required=True)
    old_amount = fields.Monetary(related='booking_id.amount_untaxed', string='Current Total')
    currency_id = fields.Many2one(related='booking_id.currency_id')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        booking = self.env['axh.booking'].browse(self.env.context.get('active_id'))
        if booking:
            res.update({'booking_id': booking.id, 'checkin_date': booking.checkin_date,
                        'checkout_date': booking.checkout_date})
        return res

    def action_apply(self):
        self.ensure_one()
        booking = self.booking_id
        if booking.state in ('checked_out', 'cancel'):
            raise UserError(_('Closed bookings cannot be rescheduled.'))
        if self.checkout_date <= self.checkin_date:
            raise UserError(_('Check-out must be after check-in.'))
        if booking.state == 'checked_in' and self.checkin_date != booking.checkin_date:
            raise UserError(_('The guest has checked in: only the departure can change.'))
        if booking.state == 'checked_in' and self.checkout_date <= fields.Date.context_today(self):
            raise UserError(_('Use Check Out for a departure today.'))
        old = (booking.checkin_date, booking.checkout_date, booking.amount_untaxed)
        booking.write({'checkin_date': self.checkin_date, 'checkout_date': self.checkout_date})
        if booking.state != 'draft':
            booking.line_ids._check_capacity()
        booking.message_post(body=_(
            'Stay rescheduled from %(old_in)s - %(old_out)s to %(new_in)s - %(new_out)s. '
            'Total before taxes: %(old)s to %(new)s.', old_in=old[0], old_out=old[1], new_in=booking.checkin_date,
            new_out=booking.checkout_date, old=old[2], new=booking.amount_untaxed))
        return {'type': 'ir.actions.act_window_close'}
