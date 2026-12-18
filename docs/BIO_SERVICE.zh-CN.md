# BioVLLM 单机 HTTP 服务评测

## 4.1 进入条件与证据

本地服务使用 Scientist 的 FastAPI 应用和真实 BioRuntime。仅在同一 Linux
主机的回环网络测量，时钟为系统单调纳秒。入口只允许本次进程的随机会话标识。每个输出目录必须新建。正式复算从原件重新审核每个请求。

| 候选    | 入口核查                                                                | 本次承诺                                         |
| ------- | ----------------------------------------------------------------------- | ------------------------------------------------ |
| ProGen2 | `runtime/server.py` 的 `/generate`，原生 `NativeAdmission` 支持增量提交 | 单卡、确定性、单提示词、固定长度、完整非流式返回 |
| ESM2    | 编码模式可用 `/encode`，输出为张量                                      | 需要张量验证与传输体积协议，待验                 |
| scGPT   | 已有原生单细胞驱动与 worker                                             | 现有通用 HTTP 入口未覆盖原始计数契约，待验       |

ProGen2 沿用注册的短、长用例和生成参数。一个 HTTP 请求对应一次单输入提交。固定参考来自已通过独立复算的离线目录，包含原始 token、作者参考模型逐位置 argmax 与选中 token
对数概率，要求生成 token 完全一致且最大绝对误差不超过注册阈值。只支持这个输出契约。导入前应校验可信的上游封存摘要。

```bash
bio-benchmark service fixture --reference "$START" --model "$MODEL" \
  --case progen_greedy_short --case progen_greedy_long --output "$OUT/fixture.json"
bio-benchmark service probe --model "$MODEL" --fixture "$OUT/fixture.json" --output "$OUT/probe"
bio-benchmark service verify --run "$OUT/probe" --sha256 "$SEAL"
```

`START` 指向已验证的档案内某个正常启动目录。设备采集沿用已有的固定依赖和干净源码，设置 `BENCHMARK_SCIENTIST_ROOT` 并从同一环境运行。输出摘要需另存到可信位置。独立的
`verify` 只需安装 Benchmark 的 Bio 依赖。

系统记录服务就绪、入口收到请求、入队、提交引擎、原生结果交回、服务响应和客户端读完的时刻。引擎区间包含内部调度与执行，不是设备内核时间。客户端以请求写完为已发，延迟从调用开始计至完整响应；并行区间不相加。预期拒绝、客户端超时、客户端主动断开和恢复请求分别核对。主动断开不代表引擎取消，服务端仍完成的工作单列。该入口不报告流式首
token 延迟。采样器在测量窗口外读取工作进程内存，设备遥测独立保留。

## 4.2 固定并发与固定到达率

```bash
bio-benchmark service capacity --model "$MODEL" --fixture "$OUT/fixture.json" \
  --cpus auto --limit 8 --concurrency 1 2 4 8 --calls 6 \
  --rates 1 2 3 4 6 10 --seconds 12 --repeats 2 --confirm 4 40 \
  --slo-ms 1500 --output "$OUT/capacity"
bio-benchmark service render --run "$OUT/capacity" --output "$OUT/views"
```

示例将 1500 ms
作为本轮实验目标，业务目标由使用方设定。负载为短、长输入交替。两条预热请求独立记录。固定并发时每路收到返回后才发下一条；固定到达按预定间隔独立发送，重复时反转顺序，最后另测指定确认点。入口上限是评测
HTTP 层的保护策略，上限外返回 429。不要将该拒绝阈值描述为模型物理容量。限流器、请求观测和完整响应序列化开销保留。

按计划到达的请求计入迟发和未发。固定到达的迟发阈值为 50
ms。按实际写完的请求计算窗口内互斥终态和截止时在途数，另存排空后的终态。成功延迟统计包含排空期，固定到达从计划时刻算起。仅成功且数值合格、在窗口内完成且符合延迟目标的请求计入达标吞吐。分位数使用最近秩，p99
要求本窗口至少 100 条成功记录且持续至少 30 秒。每档均需排空后全成功、无迟发与漏发、p95
达标。按从低到高连续达标的最高档报告，任一轮或确认窗口未通过则该档不能通过。另报超时、拒绝、错误、取消比例及在途峰值。该结果适用于有限测试窗口，持续承载还需长时间验证。

## 4.3 持续负载、恢复与校准

```bash
bio-benchmark service stability --model "$MODEL" --fixture "$OUT/fixture.json" \
  --pairs 2 --seed 20261218 --seconds 300 --rate 4 --limit 8 --slo-ms 1500 \
  --output "$OUT/stability"
bio-benchmark service render --run "$OUT/stability" --output "$OUT/stability-view"
bio-benchmark study stability --cpus auto --experiment "$OUT/esm-aa"
```

服务诊断每对独立冷启动包含一次默认主机范围、一次拓扑限定范围。按随机种子安排相同数量的正反序对。预热后分别执行两轮长短交替，比较每次启动同一用例的中位数。每次启动都发送一个预期拒绝，再在同一工作进程复测有效请求。仅在最后一次本地
CPU 条件下加入不中断的持续窗口，独立记录后续排空。该窗口不加入两种 CPU
策略的配对比值。按计划时间等分成五段报告漂移。首末段比值仅作诊断。启动间内存有不同的基线，各自报告工作进程的分配和预留峰值及窗口末值。不能用预留增长单独认定泄漏。

`threads.jsonl` 采样当前工作进程每条线程的 TID、出生时钟、最近 CPU、掩码索引及用户加内核 CPU 时间。每次采样按 PID 与进程出生时钟核对，不跟踪其他进程。最近 CPU
仅是离散采样，节点来自 Linux sysfs，无法推断完整的线程驻留时间或内存归属。活跃线程按相邻读取的累计 CPU 时间是否增长标记。插件的绑定告警与主机掩码分开记录。诊断不自动推荐性能改动。

另用原有离线 `study stability` 对同版本的 ESM2 短、长、混合用例重新校准，4 对完整启动，沿用原先 95%
区间、顺序检查及规划可测降幅判据。标记需复核的用例不得据此自动裁决小幅变化。
