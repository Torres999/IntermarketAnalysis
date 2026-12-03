# IntermarketAnalysis

## 关于

**A 股跨市场本地看板**：自动抓取股、债、汇、商品等公开数据，存进本机 SQLite，用浏览器看双图对比和简单分析摘要。

- **适合谁**：想自己盯 A 股与周边市场、又不想依赖付费终端或在线图表的人  
- **你能得到**：增量更新的历史序列、归一化折线、快捷预设（宽基 / 期现 / 四腿等）、股债汇与指数 SMT 文字摘要  
- **技术栈**：Python + [Scrapling](https://github.com/D4Vinci/Scrapling) 抓取，内置静态页 + Chart.js，无重型 Web 框架

<p align="center">
  <a href="https://github.com/Torres999/IntermarketAnalysis">
    <img src="docs/images/dashboard.png?v=c6df9f6" alt="A 股跨市场看板：股债汇商品四腿、两融平均担保比例与归一化折线" width="920" />
  </a>
</p>
<p align="center"><sub>上下两块面板默认同屏对比；快捷预设会同步指标，也可分别多选做差异分析。</sub></p>

<p align="center">
  <strong>最快上手</strong>：安装后双击 <code>start.bat</code>（或运行 <code>.\start.ps1</code>），浏览器打开
  <a href="http://127.0.0.1:8765/">http://127.0.0.1:8765/</a>
</p>

## 为何选择 Scrapling 而不是 Crawl4AI

| 维度 | Scrapling | Crawl4AI |
| --- | --- | --- |
| 目标场景 | 结构化抓取、XPath/CSS、并发 Spider、反爬浏览器 | 页面转 Markdown/JSON，服务 LLM/RAG |
| 金融时间序列 | `record_requests` 捕获 XHR/API，适合 TradingView / Investing | 需从 Markdown 再解析，稳定性较差 |
| 反爬 | `StealthyFetcher` / Cloudflare 绕过 | 有 Playwright，但更偏内容抽取 |
| 依赖体积 | 以 curl_cffi + Patchright 为主 | 浏览器栈 + 可选 LLM 相关能力 |

本项目需要**稳定数值序列 + 增量更新 + 本地 SQLite**，Scrapling 更贴合；Crawl4AI 更适合“整页给大模型读”。

Scrapling 源码已 vendored 在 `vendor/scrapling/`，通过 `requirements.txt` 以 editable 方式安装。

## 数据源

| 类别 | series_id | 说明 |
| --- | --- | --- |
| 债券 | `cn10y` / `cn10y_yield` | 10Y 国债价格 / 收益率（四腿预设与摘要均以 **yield** 为主；`cn10y` 价格需浏览器回填） |
| 汇率 | `rmb_cfets` / `rmb_bis` / `rmb_sdr` | 中国货币网人民币汇率指数 |
| 现货指数 | `sse_composite`, `sse50`, `csi300`, … | 东方财富日 K（替代 Investing sbcharts 误曲线） |
| 股指期货 | `future_ih` / `future_if` / `future_ic` / `future_im` | 新浪主连 IH0/IF0/IC0/IM0，约 5 年日 K |
| 大宗 | `comm_au`, `comm_cu`, `comm_sc`, `comm_rb`, `nh_commodity` | 新浪主连 + 本地等权综合指数 |
| 杠杆 | `margin_avg_guarantee_ratio` | [中证数据](https://www.csdata.cn/cmsmc/cgfb/rzrqsj/rzrqscmrsjtj/index.html)《融资融券市场每日数据统计》每日 xlsx（2025-02 起官网披露；历史见「日度历史数据统计」） |

选型与稳定性说明见 [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md)。

部分站点需在图表页选择 **「5 年」** 后再解析接口（见 `intermarket_analysis/scrapers/`）。

## 环境要求

- Python **3.10+**（macOS 请用 `python3.12` 等较新版本创建 venv；系统自带的 3.9 不满足要求）
- **Windows**：推荐 PowerShell，`setup.ps1` / `start.ps1` 一键安装与启动
- **macOS / Linux**：bash/zsh，按下方「手动安装」执行 `pip` + `patchright install chromium`
- 图表使用项目内 vendored 的 Chart.js（`web/static/chart.umd.min.js`）

## 安装

1. 克隆本仓库并进入项目目录  

**Windows（推荐）** — 在项目根目录执行：

```powershell
.\setup.ps1
```

脚本会安装依赖，并把 Patchright Chromium 下载到 `.browsers/`。  
若浏览器下载失败，可设置 `$env:INTERMARKET_REAL_CHROME = "1"` 改用本机 Chrome 再运行 `python main.py scrape`。

**macOS / Linux（手动）** — 示例：

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -U pip && pip install -r requirements.txt
export PLAYWRIGHT_BROWSERS_PATH="$(pwd)/.browsers"
patchright install chromium
export PYTHONPATH="$(pwd)"
```

Investing 等站点不稳定时，可 `export INTERMARKET_REAL_CHROME=1` 使用本机 Chrome。

## 使用

**日常**

- Windows：`.\start.ps1` 或双击 `start.bat`（增量抓取 + 看板）
- macOS / Linux：`source .venv/bin/activate` 后执行 `python main.py start`（建议先 `export PLAYWRIGHT_BROWSERS_PATH` 与 `PYTHONPATH`，同上）

其他常用命令（均在项目根目录、已激活 venv）：

```bash
python main.py scrape          # 仅增量抓取
python main.py backfill-charts # 清空并重抓图表类序列
python main.py analyze         # 刷新多资产分析摘要
python main.py serve           # 仅启动看板
python main.py run             # 抓取 + 看板（同 start）
python main.py start --full-backfill   # 首次全量回填后再启动
```

看板地址：<http://127.0.0.1:8765/> · 数据文件：`data/market.db`（首次抓取后生成，未纳入 Git）

## 增量逻辑

- 每个序列在 `crawl_state` 表记录 `last_obs_date`
- 下次运行从 `last_obs_date - 7 天` 起到今天重新抓取并 upsert，避免漏数据
- 首次无历史时默认回溯 5 年

## 目录结构

```
docs/images/          # README 看板截图
vendor/scrapling/     # Scrapling 源码（editable install）
intermarket_analysis/ # 存储、抓取、分析、HTTP API
web/                  # 静态页面与 Chart.js
data/market.db        # 运行后生成（.gitignore）
main.py               # CLI 入口
```

## 仓库

<https://github.com/Torres999/IntermarketAnalysis>

## 授权

本项目以 [MIT License](LICENSE) 发布。
