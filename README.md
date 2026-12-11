# 冷西西指数

冷西西指数是冷西西的量化研究系列，目前公开了两个研究项目的代码与使用方法：**冷西西韭菜50指数**和**冷西西基本面指数 Lite**。代码开源不等于开放指数的商业使用权。

## 1. 冷西西韭菜50指数

用来观察 A 股哪些股票的交易最拥挤。它是一条理论指数，不是一份买入名单。

- **直接看**：到[冷西西指数官网](https://indices-toocoldcc.pages.dev/)切换到「韭菜50」，查看指数走势和最新公开成分。
- **让 AI 查**：从 [Bagholder50 仓库](https://github.com/toocoldcc/bagholder50)安装完整的 [Skill 目录](https://github.com/toocoldcc/bagholder50/tree/main/skills/toocoldcc-bagholder50)，不要只复制 `SKILL.md`。
- **自己复现**：按[安装与使用指南](https://github.com/toocoldcc/bagholder50/blob/main/docs/usage.md)准备数据、运行指数构建程序。

## 2. 冷西西基本面指数 Lite

用来查询公开行业权重，也可以拿历史教学数据做回测、改规则、比较结果。

- **查当前**：把本仓库的 [`SKILL.md`](SKILL.md)交给支持 Skill 的 AI，查询综合、成长或价值指数的当前公开行业权重与调仓信息。不需要安装回测引擎。
- **做回测**：按 Skill 从官网下载脱敏后的历史综合指数行业名额（每期 20 个），再用本仓库的 [`backtest.py`](backtest.py)生成目标权重、模拟交易。需要自行准备行情，见[输入格式和模拟口径](docs/input.md)。历史名额不随仓库分发。
- **先跑个示例**：装好 Python 3.10+，在仓库根目录运行下面两条命令。两条命令分别演示选股和交易模拟，输入均为虚构数据。

```sh
python backtest.py targets examples/candidates.json demo-targets.json --slots examples/demo-slots.json
python backtest.py simulate examples/simulation.json demo-simulation.json
```

Lite 不包含正式策略或实盘交易。由于交易成本、回测框架细节及数据治理不同，教学回测结果可能与官网公开业绩不同。

## 关于冷西西

冷西西是一名量化投资研究者，主要做 A 股基本面、跨资产动量和市场行为研究，也分享策略是怎么设计、验证和改进的。

- **官网**：[冷西西指数](https://indices-toocoldcc.pages.dev/)
- **微信公众号**：微信搜索「冷西西cc」
- **GitHub**：[toocoldcc](https://github.com/toocoldcc)

## 使用范围

- **指数和官方数据仅限非商业研究与教学。** 不得将冷西西指数或其官方数据（包括净值、成分、行业权重和历史教学名额）用于商业产品、收费服务、商业数据分发，或用作商业产品的跟踪标的或业绩基准。
- **开源许可仅适用于软件及其配套文档。** 本仓库的 MIT 许可不授予冷西西指数、官方数据、品牌名称或标识的商业使用权。

指数与模拟结果不构成投资建议。
