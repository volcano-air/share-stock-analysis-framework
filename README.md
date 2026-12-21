# 股票研究图表

用 Python 把股票的营收、利润、估值、股息率和回撤画成图。图保存为交互式 HTML，生成后断网也能看。也可以用 `core/` 里的函数画指数、ETF 和跨市场对比图。

## 先试一下

用 Python 3.12，在项目目录运行：

```bash
python -m pip install -r requirements.txt
python research/examples/stock_analysis.py --demo
```

打开 `output/demo/stock-drawdown.html` 就能看。安装依赖需要网络；这张演示图用的是模拟数据，不会联网取行情，也不会碰你的股票清单。分享 HTML 时，旁边的 `_assets/` 一起带上。

## 画自己的图

运行 `python research/examples/stock_analysis.py 600000`，把示例代码换成你要看的 A 股。一次可以填多个代码。经常看同一批股票的话，可以复制 `config.example.json` 为 `config.local.json`，填好代码后运行 `python research/examples/stock_analysis.py --config config.local.json`。不要把你自己的清单提交到 Git。

数据和图表默认存在项目旁边的 `stock-private/`，也可以用环境变量 `SHARE_STOCK_ANALYSIS_HOME` 改位置。进去打开「股票研究图表导航.html」。更新同一标的的同类图时，会清理旧日期的 HTML，想留档的话先复制一份。某张图出错，其他图仍会继续，失败项最后会列出来。

## 看图时注意

- 估值分位是按均值和标准差估出来的正态分位，不是把历史数据直接排名。
- 个股回撤按未复权收盘价算，不含分红，不等于实际持有收益。
- 取数依赖第三方接口，偶尔会缺数据或失败。这里是研究工具，不提供买卖建议。

测试命令：`python -m unittest discover -s tests -q`。单元测试不依赖实时行情。

由 [volcano-air](https://github.com/volcano-air) 发起并维护。项目代码采用 [MIT 许可证](LICENSE)，不包含第三方行情、财报数据或依赖库的授权。
