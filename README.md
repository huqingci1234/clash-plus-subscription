# Clash Plus 订阅自动更新

独立于主网站运行。GitHub Actions 每 3 小时拉取上游配置，使用 Mihomo 核心逐个进行真实代理延迟测试，只发布本轮通过检测的节点。

## 固定订阅地址

```text
https://raw.githubusercontent.com/huqingci1234/clash-plus-subscription/main/output/config.yaml
```

在 Clash Plus 中添加订阅时使用上面的地址。地址固定不变，仓库会自动更新文件内容。

## 状态与更新记录

- [最新节点检测状态](output/status.json)
- [自动更新任务](../../actions/workflows/update.yml)

## 当前策略

- 上游：`https://raw.githubusercontent.com/haiwanai/free-nodes/main/sub.yaml`
- 更新频率：每 3 小时一次，并支持手动触发。
- 检测核心：每轮自动下载 Mihomo 最新兼容版。
- 检测方式：逐个节点通过 Mihomo 延迟 API 请求 `https://www.gstatic.com/generate_204`。
- 过滤规则：只保留本轮延迟大于 0 且不超过 5000ms 的节点。
- 安全保护：上游格式异常、没有节点或本轮全部失败时，任务会报错并保留上一次成功发布的订阅，不会用空文件覆盖。

## 重要说明

免费节点来源不稳定，检测通过只代表 GitHub Actions 所在网络在检测时可连通，不保证你本地网络也能连接或长期在线。请勿使用免费节点登录重要账号或传输敏感信息。请确认你的客户端核心支持 Mihomo/Clash Meta 配置格式。
