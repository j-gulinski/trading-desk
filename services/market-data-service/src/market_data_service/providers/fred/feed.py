from market_data_service.config import settings
from market_data_service.curve_feed import CurveBuilder, CurveFeed
from market_data_service.provider_runtime import ProviderRuntime
from market_data_service.providers.fred.client import FredClient
from market_data_service.providers.fred.curves import DGS_SERIES, build_usd_government_curve
from desk_domain.curves import USD_GOVERNMENT_BONDS
from desk_domain.providers import FRED

curve_feed = CurveFeed(
    FRED,
    ProviderRuntime(
        FRED,
        bool(settings.fred_api_key),
        per_minute=settings.fred_budget_per_minute,
        provider_minute_limit=settings.fred_provider_limit_per_minute,
    ),
    FredClient(settings.fred_api_key),
    (
        CurveBuilder(
            USD_GOVERNMENT_BONDS,
            build_usd_government_curve,
            request_cost=len(DGS_SERIES),
        ),
    ),
)
