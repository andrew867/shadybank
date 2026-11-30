"""Private product namespace metadata for six-digit terminal selectors.

This is a classification catalogue only, not a card allocator, credential
validator or authorization decision.
"""

PRODUCT_PREFIX_RANGES = (
    ('magnetic', '696900', '696909'),
    ('stored_value', '696910', '696919'),
    ('contact_application', '696920', '696929'),
)


def product_for_selector(selector):
    """Look up a six-digit configured prefix; never accept full card data."""
    if not isinstance(selector, str) or len(selector) != 6 or not selector.isascii() or not selector.isdecimal():
        raise ValueError('A six-digit ASCII selector is required')
    return next((product for product, first, last in PRODUCT_PREFIX_RANGES
                 if first <= selector <= last), None)
