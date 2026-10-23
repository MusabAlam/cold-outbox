"""Niche presets: search phrases for DuckDuckGo + OpenStreetMap tags.

Any niche not listed here still works -- it is searched as free text on
DuckDuckGo, with no OpenStreetMap pass.
"""

NICHES = {
    "msp": {
        "label": "Managed IT / MSP",
        "queries": ["managed IT services", "IT support company", "managed service provider"],
        "osm": [("office", "it"), ("shop", "computer"), ("craft", "computer")],
    },
    "lawyer": {
        "label": "Law firms",
        "queries": ["law firm", "attorney office"],
        "osm": [("office", "lawyer")],
    },
    "accountant": {
        "label": "Accountants / CPAs",
        "queries": ["accounting firm", "CPA firm", "bookkeeping services"],
        "osm": [("office", "accountant"), ("office", "tax_advisor")],
    },
    "dentist": {
        "label": "Dental clinics",
        "queries": ["dentist", "dental clinic"],
        "osm": [("amenity", "dentist"), ("healthcare", "dentist")],
    },
    "realestate": {
        "label": "Real estate agencies",
        "queries": ["real estate agency", "realtor"],
        "osm": [("office", "estate_agent")],
    },
    "property": {
        "label": "Property management",
        "queries": ["property management company"],
        "osm": [("office", "property_management")],
    },
    "medspa": {
        "label": "Med spas / aesthetics",
        "queries": ["med spa", "aesthetics clinic"],
        "osm": [("shop", "beauty"), ("amenity", "clinic"), ("healthcare", "clinic")],
        "name_filter": r"spa|aesthetic|esthetic|skin|laser|botox|inject|derm|wellness|beauty|rejuven",
    },
    "salon": {
        "label": "Hair salons / barbers",
        "queries": ["hair salon", "barber shop"],
        "osm": [("shop", "hairdresser")],
    },
    "roofing": {
        "label": "Roofing contractors",
        "queries": ["roofing contractor", "roofing company"],
        "osm": [("craft", "roofer")],
    },
    "plumber": {
        "label": "Plumbers",
        "queries": ["plumber", "plumbing company"],
        "osm": [("craft", "plumber")],
    },
    "hvac": {
        "label": "HVAC",
        "queries": ["HVAC contractor", "heating and air conditioning"],
        "osm": [("craft", "hvac")],
    },
    "electrician": {
        "label": "Electricians",
        "queries": ["electrician", "electrical contractor"],
        "osm": [("craft", "electrician")],
    },
    "construction": {
        "label": "Builders / general contractors",
        "queries": ["general contractor", "construction company", "home builder"],
        "osm": [("craft", "builder"), ("office", "construction_company")],
    },
    "autorepair": {
        "label": "Auto repair",
        "queries": ["auto repair shop", "mechanic"],
        "osm": [("shop", "car_repair")],
    },
    "restaurant": {
        "label": "Restaurants",
        "queries": ["restaurant"],
        "osm": [("amenity", "restaurant")],
    },
    "gym": {
        "label": "Gyms / fitness studios",
        "queries": ["gym", "fitness studio"],
        "osm": [("leisure", "fitness_centre")],
    },
    "vet": {
        "label": "Veterinary clinics",
        "queries": ["veterinary clinic"],
        "osm": [("amenity", "veterinary")],
    },
    "chiropractor": {
        "label": "Chiropractors / physio",
        "queries": ["chiropractor", "physical therapy clinic"],
        "osm": [("healthcare", "physiotherapist"), ("healthcare", "chiropractor")],
    },
}


def resolve(niche: str) -> dict:
    key = niche.strip().lower().replace(" ", "").replace("-", "")
    if key in NICHES:
        return NICHES[key]
    return {"label": niche, "queries": [niche], "osm": []}
