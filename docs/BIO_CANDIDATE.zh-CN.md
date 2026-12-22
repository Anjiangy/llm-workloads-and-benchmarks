# 核对候选版本的证据

`bio-benchmark candidate` 是 R3 的首个入口，用于核对封存的 R2 实验和请求中的版本。**退出码 0 只表示证据绑定核验成功。**
该命令不签发合入或发布许可。只有已完成独立复核的 R2 记录可使用这个入口。

## 使用方法

从独立保存的复核记录获取可信摘要，按以下字段编写 request.json。禁止根据待核对的目录临时生成信任锚。完整提交号须包含 40 个十六进制字符，摘要须包含 64 个。

| 字段 | 含义 | | --- | --- | | base | 期望的基线提交 | | candidate | 待检查的候选提交 | | protocol | 冻结采集协议的规范化
SHA-256 | | receipt_sha256 | 已独立保存的 R2-receipt.json 文件 SHA-256 | | max_age_seconds |
可选的正整数，由评估方事前确定。未提供时标记时效未配置 |

```bash
bio-benchmark candidate "$BUNDLE" --request request.json --historical
bio-benchmark candidate "$BUNDLE" --request request.json
```

第一条使用复核回执的 UTC 时刻，第二条重新读取当前时钟。证据年龄从最后一对正式比较的完成时刻算起。旧候选的通过结果不能为新版本提供授权。旧版服务包通过原有
`bio-benchmark service rebuild` 命令重放，仅供查看历史决定。

## 结果解释

- `binding=verified` 表示回执、原件清单、计划、协议、实际执行版本和请求一致。仍应核对 `review_required`、`exploratory_only` 和候选发布范围。
- `binding=blocked` 时退出码为 1，保留不匹配的字段或材料路径，不展示不属于本次候选的性能观测。
- 请求格式错误退出码为 2。证据中的绝对路径只做溯源，核验读取封存目录下的相对路径。
- 新版本的完整质量、资源和服务承诺由后续判定器统一处理。当前 `release_authorized` 和 `merge_authorized` 始终为 false。
