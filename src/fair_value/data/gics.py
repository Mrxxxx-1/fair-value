"""GICS sub-industry → industry map, checked in from the published structure.

Source: MSCI / S&P Dow Jones Indices, "GICS structure effective close of March 17,
2023" (msci.com, GICS sub-industry definitions and structure workbook), retrieved
2026-10-23. Discontinued rows were dropped and change markers such as "(New Name)"
and "*" stripped, leaving the 163 sub-industries in 74 industries.

Keys are the sub-industry names exactly as Wikipedia's constituents table writes
them. Peer sets widen from sub-industry to the 6-digit industry, then to the sector
(SPEC.md, "Sector multiples"). `check_constituents` stops a run when Wikipedia uses
a string that isn't here, or puts it in a different sector (DATA.md, "GICS industry").
"""

from collections.abc import Iterable
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:  # keeps this static map free of the network imports in universe.py
    from fair_value.data.universe import Constituent


class GicsSubIndustry(NamedTuple):
    code: str  # 8-digit sub-industry code
    industry_code: str  # 6-digit industry code
    industry: str
    sector: str


class GicsMapError(RuntimeError):
    """Constituent GICS strings the static map can't place. Update the map, then rerun."""


SUB_INDUSTRIES: dict[str, GicsSubIndustry] = {
    "Oil & Gas Drilling": GicsSubIndustry(
        "10101010", "101010", "Energy Equipment & Services", "Energy"
    ),
    "Oil & Gas Equipment & Services": GicsSubIndustry(
        "10101020", "101010", "Energy Equipment & Services", "Energy"
    ),
    "Integrated Oil & Gas": GicsSubIndustry(
        "10102010", "101020", "Oil, Gas & Consumable Fuels", "Energy"
    ),
    "Oil & Gas Exploration & Production": GicsSubIndustry(
        "10102020", "101020", "Oil, Gas & Consumable Fuels", "Energy"
    ),
    "Oil & Gas Refining & Marketing": GicsSubIndustry(
        "10102030", "101020", "Oil, Gas & Consumable Fuels", "Energy"
    ),
    "Oil & Gas Storage & Transportation": GicsSubIndustry(
        "10102040", "101020", "Oil, Gas & Consumable Fuels", "Energy"
    ),
    "Coal & Consumable Fuels": GicsSubIndustry(
        "10102050", "101020", "Oil, Gas & Consumable Fuels", "Energy"
    ),
    "Commodity Chemicals": GicsSubIndustry("15101010", "151010", "Chemicals", "Materials"),
    "Diversified Chemicals": GicsSubIndustry("15101020", "151010", "Chemicals", "Materials"),
    "Fertilizers & Agricultural Chemicals": GicsSubIndustry(
        "15101030", "151010", "Chemicals", "Materials"
    ),
    "Industrial Gases": GicsSubIndustry("15101040", "151010", "Chemicals", "Materials"),
    "Specialty Chemicals": GicsSubIndustry("15101050", "151010", "Chemicals", "Materials"),
    "Construction Materials": GicsSubIndustry(
        "15102010", "151020", "Construction Materials", "Materials"
    ),
    "Metal, Glass & Plastic Containers": GicsSubIndustry(
        "15103010", "151030", "Containers & Packaging", "Materials"
    ),
    "Paper & Plastic Packaging Products & Materials": GicsSubIndustry(
        "15103020", "151030", "Containers & Packaging", "Materials"
    ),
    "Aluminum": GicsSubIndustry("15104010", "151040", "Metals & Mining", "Materials"),
    "Diversified Metals & Mining": GicsSubIndustry(
        "15104020", "151040", "Metals & Mining", "Materials"
    ),
    "Copper": GicsSubIndustry("15104025", "151040", "Metals & Mining", "Materials"),
    "Gold": GicsSubIndustry("15104030", "151040", "Metals & Mining", "Materials"),
    "Precious Metals & Minerals": GicsSubIndustry(
        "15104040", "151040", "Metals & Mining", "Materials"
    ),
    "Silver": GicsSubIndustry("15104045", "151040", "Metals & Mining", "Materials"),
    "Steel": GicsSubIndustry("15104050", "151040", "Metals & Mining", "Materials"),
    "Forest Products": GicsSubIndustry(
        "15105010", "151050", "Paper & Forest Products", "Materials"
    ),
    "Paper Products": GicsSubIndustry("15105020", "151050", "Paper & Forest Products", "Materials"),
    "Aerospace & Defense": GicsSubIndustry(
        "20101010", "201010", "Aerospace & Defense", "Industrials"
    ),
    "Building Products": GicsSubIndustry("20102010", "201020", "Building Products", "Industrials"),
    "Construction & Engineering": GicsSubIndustry(
        "20103010", "201030", "Construction & Engineering", "Industrials"
    ),
    "Electrical Components & Equipment": GicsSubIndustry(
        "20104010", "201040", "Electrical Equipment", "Industrials"
    ),
    "Heavy Electrical Equipment": GicsSubIndustry(
        "20104020", "201040", "Electrical Equipment", "Industrials"
    ),
    "Industrial Conglomerates": GicsSubIndustry(
        "20105010", "201050", "Industrial Conglomerates", "Industrials"
    ),
    "Construction Machinery & Heavy Transportation Equipment": GicsSubIndustry(
        "20106010", "201060", "Machinery", "Industrials"
    ),
    "Agricultural & Farm Machinery": GicsSubIndustry(
        "20106015", "201060", "Machinery", "Industrials"
    ),
    "Industrial Machinery & Supplies & Components": GicsSubIndustry(
        "20106020", "201060", "Machinery", "Industrials"
    ),
    "Trading Companies & Distributors": GicsSubIndustry(
        "20107010", "201070", "Trading Companies & Distributors", "Industrials"
    ),
    "Commercial Printing": GicsSubIndustry(
        "20201010", "202010", "Commercial Services & Supplies", "Industrials"
    ),
    "Environmental & Facilities Services": GicsSubIndustry(
        "20201050", "202010", "Commercial Services & Supplies", "Industrials"
    ),
    "Office Services & Supplies": GicsSubIndustry(
        "20201060", "202010", "Commercial Services & Supplies", "Industrials"
    ),
    "Diversified Support Services": GicsSubIndustry(
        "20201070", "202010", "Commercial Services & Supplies", "Industrials"
    ),
    "Security & Alarm Services": GicsSubIndustry(
        "20201080", "202010", "Commercial Services & Supplies", "Industrials"
    ),
    "Human Resource & Employment Services": GicsSubIndustry(
        "20202010", "202020", "Professional Services", "Industrials"
    ),
    "Research & Consulting Services": GicsSubIndustry(
        "20202020", "202020", "Professional Services", "Industrials"
    ),
    "Data Processing & Outsourced Services": GicsSubIndustry(
        "20202030", "202020", "Professional Services", "Industrials"
    ),
    "Air Freight & Logistics": GicsSubIndustry(
        "20301010", "203010", "Air Freight & Logistics", "Industrials"
    ),
    "Passenger Airlines": GicsSubIndustry(
        "20302010", "203020", "Passenger Airlines", "Industrials"
    ),
    "Marine Transportation": GicsSubIndustry(
        "20303010", "203030", "Marine Transportation", "Industrials"
    ),
    "Rail Transportation": GicsSubIndustry(
        "20304010", "203040", "Ground Transportation", "Industrials"
    ),
    "Cargo Ground Transportation": GicsSubIndustry(
        "20304030", "203040", "Ground Transportation", "Industrials"
    ),
    "Passenger Ground Transportation": GicsSubIndustry(
        "20304040", "203040", "Ground Transportation", "Industrials"
    ),
    "Airport Services": GicsSubIndustry(
        "20305010", "203050", "Transportation Infrastructure", "Industrials"
    ),
    "Highways & Railtracks": GicsSubIndustry(
        "20305020", "203050", "Transportation Infrastructure", "Industrials"
    ),
    "Marine Ports & Services": GicsSubIndustry(
        "20305030", "203050", "Transportation Infrastructure", "Industrials"
    ),
    "Automotive Parts & Equipment": GicsSubIndustry(
        "25101010", "251010", "Automobile Components", "Consumer Discretionary"
    ),
    "Tires & Rubber": GicsSubIndustry(
        "25101020", "251010", "Automobile Components", "Consumer Discretionary"
    ),
    "Automobile Manufacturers": GicsSubIndustry(
        "25102010", "251020", "Automobiles", "Consumer Discretionary"
    ),
    "Motorcycle Manufacturers": GicsSubIndustry(
        "25102020", "251020", "Automobiles", "Consumer Discretionary"
    ),
    "Consumer Electronics": GicsSubIndustry(
        "25201010", "252010", "Household Durables", "Consumer Discretionary"
    ),
    "Home Furnishings": GicsSubIndustry(
        "25201020", "252010", "Household Durables", "Consumer Discretionary"
    ),
    "Homebuilding": GicsSubIndustry(
        "25201030", "252010", "Household Durables", "Consumer Discretionary"
    ),
    "Household Appliances": GicsSubIndustry(
        "25201040", "252010", "Household Durables", "Consumer Discretionary"
    ),
    "Housewares & Specialties": GicsSubIndustry(
        "25201050", "252010", "Household Durables", "Consumer Discretionary"
    ),
    "Leisure Products": GicsSubIndustry(
        "25202010", "252020", "Leisure Products", "Consumer Discretionary"
    ),
    "Apparel, Accessories & Luxury Goods": GicsSubIndustry(
        "25203010", "252030", "Textiles, Apparel & Luxury Goods", "Consumer Discretionary"
    ),
    "Footwear": GicsSubIndustry(
        "25203020", "252030", "Textiles, Apparel & Luxury Goods", "Consumer Discretionary"
    ),
    "Textiles": GicsSubIndustry(
        "25203030", "252030", "Textiles, Apparel & Luxury Goods", "Consumer Discretionary"
    ),
    "Casinos & Gaming": GicsSubIndustry(
        "25301010", "253010", "Hotels, Restaurants & Leisure", "Consumer Discretionary"
    ),
    "Hotels, Resorts & Cruise Lines": GicsSubIndustry(
        "25301020", "253010", "Hotels, Restaurants & Leisure", "Consumer Discretionary"
    ),
    "Leisure Facilities": GicsSubIndustry(
        "25301030", "253010", "Hotels, Restaurants & Leisure", "Consumer Discretionary"
    ),
    "Restaurants": GicsSubIndustry(
        "25301040", "253010", "Hotels, Restaurants & Leisure", "Consumer Discretionary"
    ),
    "Education Services": GicsSubIndustry(
        "25302010", "253020", "Diversified Consumer Services", "Consumer Discretionary"
    ),
    "Specialized Consumer Services": GicsSubIndustry(
        "25302020", "253020", "Diversified Consumer Services", "Consumer Discretionary"
    ),
    "Distributors": GicsSubIndustry("25501010", "255010", "Distributors", "Consumer Discretionary"),
    "Broadline Retail": GicsSubIndustry(
        "25503030", "255030", "Broadline Retail", "Consumer Discretionary"
    ),
    "Apparel Retail": GicsSubIndustry(
        "25504010", "255040", "Specialty Retail", "Consumer Discretionary"
    ),
    "Computer & Electronics Retail": GicsSubIndustry(
        "25504020", "255040", "Specialty Retail", "Consumer Discretionary"
    ),
    "Home Improvement Retail": GicsSubIndustry(
        "25504030", "255040", "Specialty Retail", "Consumer Discretionary"
    ),
    "Other Specialty Retail": GicsSubIndustry(
        "25504040", "255040", "Specialty Retail", "Consumer Discretionary"
    ),
    "Automotive Retail": GicsSubIndustry(
        "25504050", "255040", "Specialty Retail", "Consumer Discretionary"
    ),
    "Homefurnishing Retail": GicsSubIndustry(
        "25504060", "255040", "Specialty Retail", "Consumer Discretionary"
    ),
    "Drug Retail": GicsSubIndustry(
        "30101010", "301010", "Consumer Staples Distribution & Retail", "Consumer Staples"
    ),
    "Food Distributors": GicsSubIndustry(
        "30101020", "301010", "Consumer Staples Distribution & Retail", "Consumer Staples"
    ),
    "Food Retail": GicsSubIndustry(
        "30101030", "301010", "Consumer Staples Distribution & Retail", "Consumer Staples"
    ),
    "Consumer Staples Merchandise Retail": GicsSubIndustry(
        "30101040", "301010", "Consumer Staples Distribution & Retail", "Consumer Staples"
    ),
    "Brewers": GicsSubIndustry("30201010", "302010", "Beverages", "Consumer Staples"),
    "Distillers & Vintners": GicsSubIndustry("30201020", "302010", "Beverages", "Consumer Staples"),
    "Soft Drinks & Non-alcoholic Beverages": GicsSubIndustry(
        "30201030", "302010", "Beverages", "Consumer Staples"
    ),
    "Agricultural Products & Services": GicsSubIndustry(
        "30202010", "302020", "Food Products", "Consumer Staples"
    ),
    "Packaged Foods & Meats": GicsSubIndustry(
        "30202030", "302020", "Food Products", "Consumer Staples"
    ),
    "Tobacco": GicsSubIndustry("30203010", "302030", "Tobacco", "Consumer Staples"),
    "Household Products": GicsSubIndustry(
        "30301010", "303010", "Household Products", "Consumer Staples"
    ),
    "Personal Care Products": GicsSubIndustry(
        "30302010", "303020", "Personal Care Products", "Consumer Staples"
    ),
    "Health Care Equipment": GicsSubIndustry(
        "35101010", "351010", "Health Care Equipment & Supplies", "Health Care"
    ),
    "Health Care Supplies": GicsSubIndustry(
        "35101020", "351010", "Health Care Equipment & Supplies", "Health Care"
    ),
    "Health Care Distributors": GicsSubIndustry(
        "35102010", "351020", "Health Care Providers & Services", "Health Care"
    ),
    "Health Care Services": GicsSubIndustry(
        "35102015", "351020", "Health Care Providers & Services", "Health Care"
    ),
    "Health Care Facilities": GicsSubIndustry(
        "35102020", "351020", "Health Care Providers & Services", "Health Care"
    ),
    "Managed Health Care": GicsSubIndustry(
        "35102030", "351020", "Health Care Providers & Services", "Health Care"
    ),
    "Health Care Technology": GicsSubIndustry(
        "35103010", "351030", "Health Care Technology", "Health Care"
    ),
    "Biotechnology": GicsSubIndustry("35201010", "352010", "Biotechnology", "Health Care"),
    "Pharmaceuticals": GicsSubIndustry("35202010", "352020", "Pharmaceuticals", "Health Care"),
    "Life Sciences Tools & Services": GicsSubIndustry(
        "35203010", "352030", "Life Sciences Tools & Services", "Health Care"
    ),
    "Diversified Banks": GicsSubIndustry("40101010", "401010", "Banks", "Financials"),
    "Regional Banks": GicsSubIndustry("40101015", "401010", "Banks", "Financials"),
    "Diversified Financial Services": GicsSubIndustry(
        "40201020", "402010", "Financial Services", "Financials"
    ),
    "Multi-Sector Holdings": GicsSubIndustry(
        "40201030", "402010", "Financial Services", "Financials"
    ),
    "Specialized Finance": GicsSubIndustry(
        "40201040", "402010", "Financial Services", "Financials"
    ),
    "Commercial & Residential Mortgage Finance": GicsSubIndustry(
        "40201050", "402010", "Financial Services", "Financials"
    ),
    "Transaction & Payment Processing Services": GicsSubIndustry(
        "40201060", "402010", "Financial Services", "Financials"
    ),
    "Consumer Finance": GicsSubIndustry("40202010", "402020", "Consumer Finance", "Financials"),
    "Asset Management & Custody Banks": GicsSubIndustry(
        "40203010", "402030", "Capital Markets", "Financials"
    ),
    "Investment Banking & Brokerage": GicsSubIndustry(
        "40203020", "402030", "Capital Markets", "Financials"
    ),
    "Diversified Capital Markets": GicsSubIndustry(
        "40203030", "402030", "Capital Markets", "Financials"
    ),
    "Financial Exchanges & Data": GicsSubIndustry(
        "40203040", "402030", "Capital Markets", "Financials"
    ),
    "Mortgage REITs": GicsSubIndustry(
        "40204010", "402040", "Mortgage Real Estate Investment Trusts", "Financials"
    ),
    "Insurance Brokers": GicsSubIndustry("40301010", "403010", "Insurance", "Financials"),
    "Life & Health Insurance": GicsSubIndustry("40301020", "403010", "Insurance", "Financials"),
    "Multi-line Insurance": GicsSubIndustry("40301030", "403010", "Insurance", "Financials"),
    "Property & Casualty Insurance": GicsSubIndustry(
        "40301040", "403010", "Insurance", "Financials"
    ),
    "Reinsurance": GicsSubIndustry("40301050", "403010", "Insurance", "Financials"),
    "IT Consulting & Other Services": GicsSubIndustry(
        "45102010", "451020", "IT Services", "Information Technology"
    ),
    "Internet Services & Infrastructure": GicsSubIndustry(
        "45102030", "451020", "IT Services", "Information Technology"
    ),
    "Application Software": GicsSubIndustry(
        "45103010", "451030", "Software", "Information Technology"
    ),
    "Systems Software": GicsSubIndustry("45103020", "451030", "Software", "Information Technology"),
    "Communications Equipment": GicsSubIndustry(
        "45201020", "452010", "Communications Equipment", "Information Technology"
    ),
    "Technology Hardware, Storage & Peripherals": GicsSubIndustry(
        "45202030", "452020", "Technology Hardware, Storage & Peripherals", "Information Technology"
    ),
    "Electronic Equipment & Instruments": GicsSubIndustry(
        "45203010",
        "452030",
        "Electronic Equipment, Instruments & Components",
        "Information Technology",
    ),
    "Electronic Components": GicsSubIndustry(
        "45203015",
        "452030",
        "Electronic Equipment, Instruments & Components",
        "Information Technology",
    ),
    "Electronic Manufacturing Services": GicsSubIndustry(
        "45203020",
        "452030",
        "Electronic Equipment, Instruments & Components",
        "Information Technology",
    ),
    "Technology Distributors": GicsSubIndustry(
        "45203030",
        "452030",
        "Electronic Equipment, Instruments & Components",
        "Information Technology",
    ),
    "Semiconductor Materials & Equipment": GicsSubIndustry(
        "45301010", "453010", "Semiconductors & Semiconductor Equipment", "Information Technology"
    ),
    "Semiconductors": GicsSubIndustry(
        "45301020", "453010", "Semiconductors & Semiconductor Equipment", "Information Technology"
    ),
    "Alternative Carriers": GicsSubIndustry(
        "50101010", "501010", "Diversified Telecommunication Services", "Communication Services"
    ),
    "Integrated Telecommunication Services": GicsSubIndustry(
        "50101020", "501010", "Diversified Telecommunication Services", "Communication Services"
    ),
    "Wireless Telecommunication Services": GicsSubIndustry(
        "50102010", "501020", "Wireless Telecommunication Services", "Communication Services"
    ),
    "Advertising": GicsSubIndustry("50201010", "502010", "Media", "Communication Services"),
    "Broadcasting": GicsSubIndustry("50201020", "502010", "Media", "Communication Services"),
    "Cable & Satellite": GicsSubIndustry("50201030", "502010", "Media", "Communication Services"),
    "Publishing": GicsSubIndustry("50201040", "502010", "Media", "Communication Services"),
    "Movies & Entertainment": GicsSubIndustry(
        "50202010", "502020", "Entertainment", "Communication Services"
    ),
    "Interactive Home Entertainment": GicsSubIndustry(
        "50202020", "502020", "Entertainment", "Communication Services"
    ),
    "Interactive Media & Services": GicsSubIndustry(
        "50203010", "502030", "Interactive Media & Services", "Communication Services"
    ),
    "Electric Utilities": GicsSubIndustry("55101010", "551010", "Electric Utilities", "Utilities"),
    "Gas Utilities": GicsSubIndustry("55102010", "551020", "Gas Utilities", "Utilities"),
    "Multi-Utilities": GicsSubIndustry("55103010", "551030", "Multi-Utilities", "Utilities"),
    "Water Utilities": GicsSubIndustry("55104010", "551040", "Water Utilities", "Utilities"),
    "Independent Power Producers & Energy Traders": GicsSubIndustry(
        "55105010", "551050", "Independent Power and Renewable Electricity Producers", "Utilities"
    ),
    "Renewable Electricity": GicsSubIndustry(
        "55105020", "551050", "Independent Power and Renewable Electricity Producers", "Utilities"
    ),
    "Diversified REITs": GicsSubIndustry("60101010", "601010", "Diversified REITs", "Real Estate"),
    "Industrial REITs": GicsSubIndustry("60102510", "601025", "Industrial REITs", "Real Estate"),
    "Hotel & Resort REITs": GicsSubIndustry(
        "60103010", "601030", "Hotel & Resort REITs", "Real Estate"
    ),
    "Office REITs": GicsSubIndustry("60104010", "601040", "Office REITs", "Real Estate"),
    "Health Care REITs": GicsSubIndustry("60105010", "601050", "Health Care REITs", "Real Estate"),
    "Multi-Family Residential REITs": GicsSubIndustry(
        "60106010", "601060", "Residential REITs", "Real Estate"
    ),
    "Single-Family Residential REITs": GicsSubIndustry(
        "60106020", "601060", "Residential REITs", "Real Estate"
    ),
    "Retail REITs": GicsSubIndustry("60107010", "601070", "Retail REITs", "Real Estate"),
    "Other Specialized REITs": GicsSubIndustry(
        "60108010", "601080", "Specialized REITs", "Real Estate"
    ),
    "Self-Storage REITs": GicsSubIndustry("60108020", "601080", "Specialized REITs", "Real Estate"),
    "Telecom Tower REITs": GicsSubIndustry(
        "60108030", "601080", "Specialized REITs", "Real Estate"
    ),
    "Timber REITs": GicsSubIndustry("60108040", "601080", "Specialized REITs", "Real Estate"),
    "Data Center REITs": GicsSubIndustry("60108050", "601080", "Specialized REITs", "Real Estate"),
    "Diversified Real Estate Activities": GicsSubIndustry(
        "60201010", "602010", "Real Estate Management & Development", "Real Estate"
    ),
    "Real Estate Operating Companies": GicsSubIndustry(
        "60201020", "602010", "Real Estate Management & Development", "Real Estate"
    ),
    "Real Estate Development": GicsSubIndustry(
        "60201030", "602010", "Real Estate Management & Development", "Real Estate"
    ),
    "Real Estate Services": GicsSubIndustry(
        "60201040", "602010", "Real Estate Management & Development", "Real Estate"
    ),
}


def check_constituents(constituents: Iterable["Constituent"]) -> None:
    """Raise GicsMapError listing every sub-industry string that is missing from the
    map or whose map sector differs from Wikipedia's. Call before any valuation."""
    missing: set[str] = set()
    mismatched: set[str] = set()
    for c in constituents:
        entry = SUB_INDUSTRIES.get(c.sub_industry)
        if entry is None:
            missing.add(c.sub_industry)
        elif entry.sector != c.sector:
            mismatched.add(f"{c.sub_industry!r}: Wikipedia {c.sector!r}, map {entry.sector!r}")
    if missing or mismatched:
        parts = []
        if missing:
            parts.append("not in the GICS map: " + ", ".join(repr(s) for s in sorted(missing)))
        if mismatched:
            parts.append("sector differs: " + "; ".join(sorted(mismatched)))
        raise GicsMapError("GICS check failed. " + " | ".join(parts))


def industry_code(sub_industry: str) -> str:
    """The 6-digit GICS industry code for a Wikipedia sub-industry string."""
    return SUB_INDUSTRIES[sub_industry].industry_code
