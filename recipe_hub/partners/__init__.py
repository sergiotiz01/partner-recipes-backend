from recipe_hub.partners.base import PartnerAdapter
from recipe_hub.partners.partner_a import PartnerA
from recipe_hub.partners.partner_b import PartnerB

PARTNERS: dict[str, PartnerAdapter] = {adapter.name: adapter for adapter in (PartnerA(), PartnerB())}
