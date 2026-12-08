import pandas as pd
import pytest

import reference


@pytest.fixture
def trend_series():
    """Builds the appendix trend series (seed 5) of n bars."""
    def make(n=756, seed=5):
        return pd.Series(reference.simulate_trend(n, seed))
    return make


@pytest.fixture
def range_series():
    """Builds the appendix range series (seed 17) of n bars."""
    def make(n=756, seed=17):
        return pd.Series(reference.simulate_range(n, seed))
    return make
