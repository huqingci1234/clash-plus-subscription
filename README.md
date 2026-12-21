# Clash Plus 多来源订阅聚合

独立于主网站运行。系统会自动收集最近 15 天仍有更新的公开 Clash/Mihomo YAML 源，合并、按连接参数去重，再使用 Mihomo 对节点进行实际连通性测试。

## 固定订阅地址

```text
https://raw.githubusercontent.com/huqingci1234/clash-plus-subscription/main/output/config.yaml
```

Clash Plus 中只需添加这一个地址。地址固定不变，后台会持续更新内容。

## 当前纳入的来源

来源清单见 [sources.json](sources.json)。当前包含：

- haiwanai/free-nodes：每日实测节点
- Barabama/FreeNodes：14 天过期源剔除后的合并清单
- v2raydog-node/free-nodes：定时更新的 Clash YAML
- jifeng250/free-nodes：自动聚合 Clash YAML

每轮运行都会查询各源对应文件的 GitHub 最近提交时间；超过 15 天未更新的源自动跳过。抓取失败的单个源不会阻断其他来源。

## 自动整理规则

1. 收集最近 15 天内有更新的来源。
2. 合并 Clash YAML 节点，并按连接参数去重。
3. 使用 Mihomo 核心逐个测试节点。
4. 只发布延迟大于 0 且不超过 5000ms 的节点。
5. 自动生成「节点选择」和「自动测速」分组。
6. 所有来源均失效或本轮无可用节点时，保留上一次成功订阅，不覆盖为空文件。

## 状态与更新记录

- [最新汇总与节点检测状态](output/status.json)
- [自动更新任务](../../actions/workflows/update.yml)

## 更新频率

每 3 小时自动运行一次，也支持手动触发。每轮动态判断来源最近更新时间。

## 重要说明

公开免费节点可能随时失效。GitHub Actions 的检测结果不保证你当前网络环境也能连接；陌生节点的运营者可能观察经过其线路的流量，请勿用于网银、支付、主邮箱或其他敏感账号。客户端需支持 Mihomo/Clash Meta 配置格式。
