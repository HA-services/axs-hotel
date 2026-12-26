from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class ResPartner(models.Model):
    _inherit = 'res.partner'

    axh_is_agent = fields.Boolean('Booking Agent')
    axh_commission_type = fields.Selection([('percent', 'Percent of the booking'), ('fixed', 'Fixed per booking')],
                                           'Commission Type', default='percent')
    axh_commission_value = fields.Float('Commission')
    axh_booking_count = fields.Integer('Stays', compute='_compute_axh_booking_count')

    @api.constrains('axh_commission_type', 'axh_commission_value')
    def _check_axh_commission(self):
        for partner in self:
            if partner.axh_commission_value < 0 or (
                    partner.axh_commission_type == 'percent' and partner.axh_commission_value > 100):
                raise ValidationError(_('A commission is between 0 and 100 percent, or a positive fixed amount.'))

    def _compute_axh_booking_count(self):
        Booking = self.env['axh.booking']
        allowed = Booking.has_access('read') if hasattr(Booking, 'has_access') else Booking.check_access_rights(
            'read', raise_exception=False)
        if not allowed:
            self.axh_booking_count = 0
            return
        for partner in self:
            partner.axh_booking_count = Booking.search_count([('partner_id', '=', partner.id)])

    def action_axh_bookings(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('axs_hotel.action_booking')
        action['domain'] = [('partner_id', '=', self.id)]
        action['context'] = {'default_partner_id': self.id}
        return action
