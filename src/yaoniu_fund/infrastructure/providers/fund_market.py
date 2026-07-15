"""AkShare adapter used by portfolio application services."""

import akshare as ak


class AkshareFundMarketProvider:
    """Thin external adapter; retries and business caching stay in the application layer."""

    def fetch_nav_history(self, code):
        return ak.fund_open_fund_info_em(symbol=str(code).strip(), indicator="单位净值走势")

    def fetch_fund_names(self):
        return ak.fund_name_em()
