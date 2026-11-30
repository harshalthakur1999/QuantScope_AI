from decimal import Decimal
from app.pipelines.xbrl_filing_parser import parse_ind_as_xbrl_bytes


def test_parse_ind_as_xbrl_normalizes_rupees_to_crores():
    sample_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"
                xmlns:in-bse-fin="http://www.bseindia.com/xbrl/fin/2020-03-31/in-bse-fin">
        <in-bse-fin:Symbol>TCS</in-bse-fin:Symbol>
        <in-bse-fin:DateOfEndOfReportingPeriod>2025-03-31</in-bse-fin:DateOfEndOfReportingPeriod>
        <in-bse-fin:NatureOfReportStandaloneConsolidated>Consolidated</in-bse-fin:NatureOfReportStandaloneConsolidated>
        <in-bse-fin:RevenueFromOperations>2553240000000</in-bse-fin:RevenueFromOperations>
        <in-bse-fin:ProfitLossForPeriod>485530000000</in-bse-fin:ProfitLossForPeriod>
        <in-bse-fin:BasicEarningsLossPerShareFromContinuingOperations>134.19</in-bse-fin:BasicEarningsLossPerShareFromContinuingOperations>
        <in-bse-fin:EquityShareCapital>3618000000</in-bse-fin:EquityShareCapital>
        <in-bse-fin:OtherEquity>943942000000</in-bse-fin:OtherEquity>
        <in-bse-fin:LongTermBorrowings>0</in-bse-fin:LongTermBorrowings>
        <in-bse-fin:ShortTermBorrowings>93920000000</in-bse-fin:ShortTermBorrowings>
    </xbrli:xbrl>
    """
    parsed = parse_ind_as_xbrl_bytes(sample_xml)
    assert parsed["symbol"] == "TCS"
    assert parsed["revenue"] == Decimal("255324.0000")
    assert parsed["net_profit_pat"] == Decimal("48553.0000")
    assert parsed["eps"] == Decimal("134.1900")
    assert parsed["total_debt"] == Decimal("9392.0000")