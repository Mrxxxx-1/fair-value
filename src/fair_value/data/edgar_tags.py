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
    # Debt parts (DATA.md S10). They overlap: LongTermDebt includes the current
    # portion; DebtCurrent includes current maturities and short-term borrowings;
    # ShortTermBorrowings includes commercial paper. valuation/bridge.py combines
    # them by formula, never by adding everything that's tagged.
    "debt_total": ("DebtLongtermAndShorttermCombinedAmount", "DebtAndCapitalLeaseObligations"),
    "long_term_debt": ("LongTermDebt",),
    "long_term_debt_noncurrent": (
        "LongTermDebtNoncurrent",
        "LongTermDebtAndCapitalLeaseObligations",
    ),
    "long_term_debt_current": (
        "LongTermDebtCurrent",
        "LongTermDebtAndCapitalLeaseObligationsCurrent",
    ),
    "debt_current": ("DebtCurrent",),
    "short_term_borrowings": ("ShortTermBorrowings",),
    # Parts of short-term borrowings, used when ShortTermBorrowings isn't tagged.
    "commercial_paper": ("CommercialPaper",),
    "other_short_term_borrowings": (
        "OtherShortTermBorrowings",
        "ShortTermBankLoansAndNotesPayable",
    ),
    "cash": (
        "CashAndCashEquivalentsAtCarryingValue",
        "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
    ),
    # Cash including short-term marketable securities (DATA.md S11).
    "cash_and_short_term_investments": ("CashCashEquivalentsAndShortTermInvestments",),
    "short_term_investments": (
        "ShortTermInvestments",
        "MarketableSecuritiesCurrent",
        "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
    ),
    # Interest income for net interest in normalized EPS (DATA.md S12).
    "interest_income": (
        "InvestmentIncomeInterest",
        "InterestIncomeOther",
        "InvestmentIncomeInterestAndDividend",
    ),
    "goodwill": ("Goodwill",),
    # Intangibles excluding goodwill, for the Graham test. The total tag includes
    # indefinite-lived assets; without it, valuation/graham.py adds the parts.
    "intangibles": ("IntangibleAssetsNetExcludingGoodwill",),
    "intangibles_finite": ("FiniteLivedIntangibleAssetsNet",),
    # Trademarks alone (IndefiniteLivedTrademarks) are only part of this, so not a fallback.
    "intangibles_indefinite": ("IndefiniteLivedIntangibleAssetsExcludingGoodwill",),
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
