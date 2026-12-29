# 数据源选型（官方优先）

本工程只使用 **Scrapling Fetcher（HTTP）** 与 **StealthySession（浏览器抓 Investing/TradingView 图表）**，不引入 Tushare token 等第三方账号。

所有序列优先使用国内官方网站数据。官方数据整体不可用，或官方历史缺少较长区间时，才使用备用数据源补齐。

| 资产类 | 序列 | 官方数据源 | 备用数据源 | 说明 |
| --- | --- | --- | --- | --- |
| **汇** | `rmb_*` | [中国货币网](https://www.chinamoney.com.cn/chinese/bkrmbidx/) Excel POST | 无 | 官方导出接口，纯 HTTP，按年分段拉取 |
| **债** | `cn10y_yield` | [中债](https://yield.chinabond.com.cn/cbweb-pbc-web/pbc/more?locale=cn_ZH) 国债收益率曲线 10 年期 | 中国货币网 `ClsYldCurvHis`、Investing | 中债单次查询最长 1 年，按区间分段拉取 |
| **债** | `cn10y` | [中金所](http://www.cffex.com.cn/cn/rtj.html) 10 年期国债期货 `T` | Investing 国债期货 | 每日持仓量最大合约的结算价 |
| **股** | `sse_composite` / `sse50` / `star50` | [上交所](https://www.sse.com.cn/market/sseindex/overview/) | 中证指数；东方财富、腾讯、新浪 | 日收盘价 |
| **股** | `csi300` / `csi500` / `csi1000` | [中证指数](https://www.csindex.com.cn/) | 上交所；东方财富、腾讯、新浪 | 日收盘价 |
| **股** | `szse_component` / `chinext` | [国证指数](https://www.cnindex.com.cn/) | 深交所（约最近 200 个交易日）；东方财富、腾讯、新浪 | 日收盘价 |
| **股** | `future_ih/if/ic/im` | 中金所每日行情 | 新浪主连 | 每日持仓量最大合约的收盘价 |
| **大宗** | `comm_au/cu/rb` | [上期所](https://www.shfe.com.cn/reports/tradedata/dailyandweeklydata/) 每日行情 | 新浪主连 | 每日持仓量最大合约的收盘价 |
| **大宗** | `comm_sc` | [上期能源](https://www.ine.cn/reports/tradedata/dailyandweeklydata/) 每日行情 | 上期所；新浪主连 | 每日持仓量最大合约的收盘价 |
| **大宗综合** | `nh_commodity` | 中证商品期货综合指数 `H11061` | 本地金/铜/油/螺等权指数 | 已有官方数据时，备用数据按收益率衔接在其后 |
| **杠杆** | `margin_avg_guarantee_ratio` | [中证数据](https://www.csdata.cn/cmsmc/cgfb/rzrqsj/rzrqscmrsjtj/index.html)《融资融券市场每日数据统计》xlsx | 无 | 2025-02 起官网披露；字段「平均维持担保比例」（xlsx 为小数倍率，入库为 %）；T+1 |

期货交易所只发布单个合约的行情。本工程每天选取持仓量最大的合约作为主力合约，换月日期可能与新浪主连略有不同。交易所行情按日下载，首次回填 5 年历史需要几分钟。

## 未采用的数据源

| 来源 | 原因 |
| --- | --- |
| 南华指数官网 API | 无公开 HTTP 历史端点，需商务/API 授权 |
| Tushare / Wind | 需积分或 license，不符合「仅 Scrapling + Python」约束 |
| 东方财富 push2his 期货 | 在本环境对期货主连 `secid` 返回空数据（`rc=100`），稳定性不足 |
| Investing 大宗商品 | 本机对 `cn.investing.com` 连接不稳定 |

## 运维建议

1. **日常**：双击 `start.bat` 或 `.\start.ps1` → 自动增量更新 + 打开浏览器。  
2. **首次或序列缺失**：`python main.py start --full-backfill`（耗时较长）。  
3. 旧数据库中来自原数据源的历史，会在下一次抓取时自动用官方数据重写一次。
