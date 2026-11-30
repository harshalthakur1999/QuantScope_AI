from decimal import Decimal
import polars as pl
from app.pipelines.corporate_actions import compute_adjustment_factor
from app.pipelines.nse_bhavcopy_loader import validate_bhavcopy_dataframe


def test_split_and_bonus_adjustment_factors():
    split_factor = compute_adjustment_factor("SPLIT", Decimal("5"), Decimal("1"))
    assert split_factor == Decimal("0.20000000")

    bonus_factor = compute_adjustment_factor("BONUS", Decimal("1"), Decimal("1"))
    assert bonus_factor == Decimal("0.50000000")


def test_bhavcopy_validation_catches_corrupt_ohlc():
    raw_df = pl.DataFrame({
        "ISIN": ["INE002A01018", "INE009A01021"],
        "TckrSymb": ["RELIANCE", "INFY"],
        "SctySrs": ["EQ", "EQ"],
        "TradDt": ["2026-11-27", "2026-11-27"],
        "OpnPric": ["1300.00", "1850.00"],
        "HghPric": ["1320.00", "1800.00"],
        "LwPric": ["1295.00", "1840.00"],
        "ClsPric": ["1315.00", "1845.00"],
        "PrvsClsgPric": ["1298.00", "1842.00"],
        "TtlTradgVol": ["5000000", "3200000"],
        "TtlTrfVal": ["6550000000", "5900000000"],
    })

    isin_map = {"INE002A01018": 1, "INE009A01021": 2}
    result = validate_bhavcopy_dataframe(raw_df, isin_map)

    assert len(result.valid_rows) == 1
    assert result.valid_rows[0]["company_id"] == 1
    assert len(result.rejected_rows) == 1
    assert result.rejected_rows[0]["rule_violated"] == "OHLC_RANGE_VIOLATION"