"""How many wrong links one address may open before it has to wait."""

from datetime import timedelta

# Only failures count, so a customer can open a good link as often as they like. Phones of one
# carrier can share an address, which is why the limit is not lower.
MAX_FAILED_LOOKUPS = 30
LOOKUP_WINDOW = timedelta(minutes=15)
