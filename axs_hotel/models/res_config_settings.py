from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    axh_inquiry_to_crm = fields.Boolean('Website Requests to CRM', default=True)


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    axh_inquiry_to_crm = fields.Boolean(related='company_id.axh_inquiry_to_crm', readonly=False)
    axh_crm_installed = fields.Boolean(compute='_compute_axh_crm_installed')
    module_crm = fields.Boolean('CRM')

    def _compute_axh_crm_installed(self):
        installed = 'crm.lead' in self.env
        for settings in self:
            settings.axh_crm_installed = installed
