"""外部长历史 K 线：腾讯分页优先，Baostock 兜底。

独立于本地 TDX，不导入 tdxdata；云端和本地补历史共用。
"""
from __future__ import annotations

import json
import ssl
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from typing import Any, Dict, List

TENCENT_HISTORY_URL = "https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get"
_BAOSTOCK_READY = False


def fetch_long_history(symbol: str, end_date: str, start_date: str = "2018-01-01") -> List[Dict[str, Any]]:
    """腾讯日线分页拉长历史；腾讯失败时用 Baostock 前复权日线。"""
    ctx = ssl._create_unverified_context()
    rows: Dict[str, Dict[str, Any]] = {}
    end = f"{end_date[:4]}-{end_date[4:6]}-{end_date[6:8]}" if len(end_date) == 8 else end_date
    for _ in range(6):
        param = f"{symbol},day,{start_date},{end},800,qfq"
        url = f"{TENCENT_HISTORY_URL}?param={urllib.parse.quote(param, safe=',')}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            payload = json.loads(urllib.request.urlopen(req, timeout=20, context=ctx).read().decode("utf-8"))
            data = (payload.get("data") or {}).get(symbol) or {}
            part = data.get("qfqday") or data.get("day") or []
        except Exception:
            break
        if not part:
            break
        for item in part:
            if item and len(item) >= 5:
                rows[str(item[0])] = {
                    "datetime": str(item[0]).replace("-", ""),
                    "close": float(item[2]),
                    "low": float(item[4]),
                }
        first = str(part[0][0])
        if first <= start_date or len(part) < 800:
            break
        end = (datetime.strptime(first, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    if not rows:
        try:
            import baostock as bs
            global _BAOSTOCK_READY
            if not _BAOSTOCK_READY:
                login = bs.login()
                _BAOSTOCK_READY = login.error_code == "0"
            if _BAOSTOCK_READY:
                code = f"{symbol[:2]}.{symbol[2:]}"
                query = bs.query_history_k_data_plus(
                    code, "date,code,open,high,low,close,volume",
                    start_date=start_date, end_date=end, frequency="d", adjustflag="2",
                )
                while query.next():
                    item = query.get_row_data()
                    if len(item) >= 6:
                        rows[item[0]] = {
                            "datetime": str(item[0]).replace("-", ""),
                            "close": float(item[5]),
                            "low": float(item[4]),
                        }
        except Exception:
            pass
    return [value for _, value in sorted(rows.items())]


__all__ = ["fetch_long_history"]
