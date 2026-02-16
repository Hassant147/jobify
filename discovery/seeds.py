from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SeedEntry:
    url: str
    seed_source: str
    seed_type: str
    notes: str | None = None
    enabled: bool = True


# Initial discovery seeds. Extend this list over time without code changes elsewhere.
DEFAULT_SEEDS: list[SeedEntry] = [
    # Core job portals and commissions.
    SeedEntry(url="https://njp.gov.pk/", seed_source="seed:portal:njp", seed_type="portal"),
    SeedEntry(url="https://www.fpsc.gov.pk/", seed_source="seed:psc:fpsc", seed_type="psc"),
    SeedEntry(url="https://www.ppsc.gop.pk/", seed_source="seed:psc:ppsc", seed_type="psc"),
    SeedEntry(url="https://www.spsc.gov.pk/", seed_source="seed:psc:spsc", seed_type="psc"),
    SeedEntry(url="https://www.kppsc.gov.pk/", seed_source="seed:psc:kppsc", seed_type="psc"),
    SeedEntry(url="https://www.bpsc.gob.pk/", seed_source="seed:psc:bpsc", seed_type="psc"),
    SeedEntry(url="https://www.hec.gov.pk/", seed_source="seed:portal:hec", seed_type="portal"),
    SeedEntry(url="https://careers.hec.gov.pk/", seed_source="seed:portal:hec-careers", seed_type="portal"),
    # Federal ministry/division entry points.
    SeedEntry(
        url="https://www.pakistan.gov.pk/",
        seed_source="seed:ministry-index:pakistan-portal",
        seed_type="ministry_index",
    ),
    SeedEntry(
        url="https://cabinet.gov.pk/",
        seed_source="seed:ministry-index:cabinet-division",
        seed_type="ministry_index",
    ),
    SeedEntry(
        url="https://www.finance.gov.pk/",
        seed_source="seed:ministry-index:finance-division",
        seed_type="ministry_index",
    ),
    SeedEntry(
        url="https://www.establishment.gov.pk/",
        seed_source="seed:ministry-index:establishment-division",
        seed_type="ministry_index",
    ),
    SeedEntry(
        url="https://www.pmo.gov.pk/",
        seed_source="seed:ministry-index:pmo",
        seed_type="ministry_index",
    ),
    SeedEntry(
        url="https://www.moitt.gov.pk/",
        seed_source="seed:ministry-index:moitt",
        seed_type="ministry_index",
        notes="High-value federal ministry starter.",
    ),
    SeedEntry(
        url="https://www.interior.gov.pk/",
        seed_source="seed:ministry-index:interior",
        seed_type="ministry_index",
    ),
    # Regulators.
    SeedEntry(url="https://www.secp.gov.pk/", seed_source="seed:regulator:secp", seed_type="regulator"),
    SeedEntry(url="https://nepra.org.pk/", seed_source="seed:regulator:nepra", seed_type="regulator"),
    SeedEntry(url="https://www.ogra.org.pk/", seed_source="seed:regulator:ogra", seed_type="regulator"),
    SeedEntry(url="https://www.pta.gov.pk/", seed_source="seed:regulator:pta", seed_type="regulator"),
    SeedEntry(url="https://www.sbp.org.pk/", seed_source="seed:regulator:sbp", seed_type="regulator"),
    # SOEs and government companies.
    SeedEntry(url="https://www.wapda.gov.pk/", seed_source="seed:soe:wapda", seed_type="soe"),
    SeedEntry(url="https://www.ogdcl.com/", seed_source="seed:soe:ogdcl", seed_type="soe"),
    SeedEntry(url="https://www.nadra.gov.pk/", seed_source="seed:soe:nadra", seed_type="soe"),
    SeedEntry(url="https://careers.nadra.gov.pk/", seed_source="seed:soe:nadra-careers", seed_type="soe"),
    SeedEntry(
        url="https://www.pakrail.gov.pk/",
        seed_source="seed:soe:pakistan-railways",
        seed_type="soe",
    ),
    SeedEntry(url="https://www.pia.com.pk/", seed_source="seed:soe:pia", seed_type="soe"),
    SeedEntry(url="https://www.nespak.com.pk/", seed_source="seed:soe:nespak", seed_type="soe"),
    SeedEntry(url="https://nha.gov.pk/", seed_source="seed:soe:nha", seed_type="soe"),
    # Provincial main portals.
    SeedEntry(
        url="https://www.punjab.gov.pk/",
        seed_source="seed:province:punjab",
        seed_type="province_portal",
    ),
    SeedEntry(
        url="https://www.sindh.gov.pk/",
        seed_source="seed:province:sindh",
        seed_type="province_portal",
    ),
    SeedEntry(
        url="https://kp.gov.pk/",
        seed_source="seed:province:kpk",
        seed_type="province_portal",
    ),
    SeedEntry(
        url="https://www.balochistan.gov.pk/",
        seed_source="seed:province:balochistan",
        seed_type="province_portal",
    ),
    # Placeholders / easily swappable starters (disabled until reviewed).
    SeedEntry(
        url="https://www.gov.pk/",
        seed_source="seed:ministry-index:placeholder-govpk",
        seed_type="ministry_index",
        notes="Placeholder for official federal directory pages if needed.",
        enabled=False,
    ),
]


def get_seed_entries(include_disabled: bool = False) -> list[SeedEntry]:
    if include_disabled:
        return list(DEFAULT_SEEDS)
    return [entry for entry in DEFAULT_SEEDS if entry.enabled]
