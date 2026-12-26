import odoo

MAJOR = int(odoo.release.version_info[0])

GUEST_CATEGORIES = [('adult', 'Adult'), ('teen', 'Teenager'), ('child', 'Child'), ('infant', 'Infant')]
MEAL_TIMES = [('breakfast', 'Breakfast'), ('lunch', 'Lunch'), ('dinner', 'Dinner')]


def product_vals(env, name, price, sale=True):
    """Values for the service product behind a room type, a meal or a hotel service."""
    vals = {'name': name, 'list_price': price, 'sale_ok': sale, 'purchase_ok': False, 'type': 'service'}
    if 'detailed_type' in env['product.template']._fields:     # Odoo 16 and 17
        vals['detailed_type'] = 'service'
    return vals
