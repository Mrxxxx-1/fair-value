"""XBRL tags per concept, in priority order. See docs/DATA.md, "Tag fallbacks".

For each fiscal year, the first tag in the list that has a value wins, so a
company that switches tags (KO: SalesRevenueGoodsNet until 2017, then
Revenues) still yields one continuous series. Lists were built from the data
spike of 2026-10-22; extend them when a company turns up with a gap.
"""

CONCEPTS: dict[str, tuple[str, ...]] = {
    "revenue": (
        "Revenues",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "RegulatedAndUnregulatedOperatingRevenue",
        "SalesRevenueNet",
        "SalesRevenueGoodsNet",
        "RevenuesNetOfInterestExpense",
    ),
    "operating_income": ("OperatingIncomeLoss",),
    "net_income": ("NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"),
    "pretax_income": (
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
    ),
    "income_tax": ("IncomeTaxExpenseBenefit",),
    "interest_expense": (
        "InterestExpense",
        "InterestExpenseNonoperating",
        "InterestExpenseDebt",
        "InterestAndDebtExpense",
    ),
    "d_and_a": (
        "DepreciationDepletionAndAmortization",
        "DepreciationAndAmortization",
        "DepreciationAmortizationAndAccretionNet",
    ),
    "depreciation": ("Depreciation",),
    "amortization": ("AmortizationOfIntangibleAssets",),
    "stockholders_equity": ("StockholdersEquity",),
    "equity_including_nci": (
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    ),
    "minority_interest": ("MinorityInterest",),
    "long_term_debt": ("LongTermDebt", "LongTermDebtNoncurrent"),
    "short_term_debt": ("DebtCurrent", "LongTermDebtCurrent", "ShortTermBorrowings"),
    "cash": (
        "CashAndCashEquivalentsAtCarryingValue",
        "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
    ),
    "goodwill": ("Goodwill",),
    "intangibles": ("IntangibleAssetsNetExcludingGoodwill", "FiniteLivedIntangibleAssetsNet"),
    "eps_diluted": ("EarningsPerShareDiluted",),
    "diluted_shares": ("WeightedAverageNumberOfDilutedSharesOutstanding",),
    "basic_shares": ("WeightedAverageNumberOfSharesOutstandingBasic",),
    "dividends_per_share": (
        "CommonStockDividendsPerShareDeclared",
        "CommonStockDividendsPerShareCashPaid",
    ),
    "operating_lease_liability": ("OperatingLeaseLiability",),
    # Net liability recognized on the balance sheet, already positive when unfunded.
    "pension_liability": (
        "PensionAndOtherPostretirementDefinedBenefitPlansLiabilitiesNoncurrent",
        "DefinedBenefitPensionPlanLiabilitiesNoncurrent",
    ),
    # Funded status: negative when unfunded. Used only when pension_liability is absent.
    "pension_funded_status": ("DefinedBenefitPlanFundedStatusOfPlan",),
    "gain_on_sale_real_estate": (
        "GainLossOnSaleOfRealEstateInvestmentProperty",
        "GainsLossesOnSalesOfInvestmentRealEstate",
        "GainLossOnSaleOfProperties",
        "GainLossOnDispositionOfProperty",
        "GainLossOnDispositionOfAssets1",
    ),
}

# Preferred unit when a tag carries more than one (DATA.md, "Units").
UNIT_PREFERENCE = ("USD", "USD/shares", "shares")
