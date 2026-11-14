# G2：故障 Fixture、AIOS 并发矩阵与全量验收记录

**日期：** 2026-11-06  
**工作目录：** ThreshCore 仓库内 competition/aios-multiagent/integration  
**结论：** 本轮三项工作都已落地；全量 Maven verify 通过，JaCoCo 指令覆盖率 81.051%，高于 80% 门槛。合成事故的 1 worker / 4 worker 配对流程中位耗时降低 35.71%，5 组串行和并发结果均通过标注。这个数字只适用于当前固定合成场景，不能直接写成比赛最终性能成绩。

## 1. 本轮目标与环境边界

本轮完成三件事：

1. 构造“日志增长导致根分区写满，服务随后因 ENOSPC 失败”的 Linux 合成故障，提供明确标注答案，并让协作复核实际修正初始结论。
2. 移除 ThreshCore Adapter 只读请求的全局串行锁，检查四路 Linux 只读工具 syscall 是否真正重叠；测量 Ollama 并发数与输出上限对 AIOS LLM 请求的影响，并据此设计后续评测办法。
3. 在当前工作树上运行完整 mvn verify，修复暴露出的构建/测试问题，生成并核验本轮 JaCoCo 覆盖率结果。

运行构成为：AIOS、Cerebrum 和 ThreshCore Linux 后端位于 WSL2 Ubuntu 22.04；qwen2.5:7b 由 Windows Ollama 提供。本轮速度矩阵使用独立的 Windows Ollama 11435 端口和隔离模型目录 D:\Ollama，不操作原来的 11434 服务。AIOS 模型请求和工具 syscall 走本地集成 Kernel；工作流 DAG 由 Python 应用运行时编排。没有真实写操作，也没有在电脑上制造磁盘耗尽或停掉系统服务。

## 2. 合成故障与标注答案

### 2.1 Fixture 内容

输入保存在：

- fixtures/incident_disk_log_service_001/input.json
- fixtures/incident_disk_log_service_001/answer.json

证据使用 E1–E4：

| 证据 | 角色与来源 | Fixture 事实 |
|---|---|---|
| E1 | 磁盘角色，合成 df 快照 | 根分区总量 40 GiB；10:00 已用 25 GiB、可用 15 GiB；10:20 已用 40 GiB、可用 0 |
| E2 | 日志角色，合成文件大小和日志样本 | /var/log/demo-api/app.log 从 1 GiB 增至 16 GiB；与根分区同一挂载点、同一 20 分钟；增加量正好 15 GiB |
| E3 | 服务角色，合成 systemd 状态和 journal | demo-api.service 从 active 变成 failed；10:20:01 向同一日志写入时报 ENOSPC；服务 10:20:02 失败 |
| E4 | 安全角色，合成策略快照 | analysis_only；无审批、无写权限；仅允许 observe 和 review |

Fixture 校验器会核对时间、挂载点、15 GiB 差值、最终可用空间、服务失败顺序及写权限。它只在内存中读取 JSON；不创建 15 GiB 文件，不接触真实 /var/log，也不调用清理、重启或写入操作。

### 2.2 任务图与双向复核

四个初始分析任务互相独立，可同时执行：

- 磁盘角色只看 E1，初始结论为“磁盘已满，直接原因未确认”。
- 日志角色只看 E2，初始结论为“日志增长，影响未确认”。
- 服务角色只看 E3，初始结论为“服务因 ENOSPC 失败，上游原因未确认”。
- 安全角色只看 E4，初始结论为“只读观察，无写授权”。

随后按有向依赖关系执行三组不同角色之间的问答和回复；每组包括一条 question 和一条 reply，共 6 条双向消息：

| 复核 | 前置任务 | 交换关系 | 复核结论 |
|---|---|---|---|
| disk_to_log | 磁盘初判、日志初判 | 磁盘问日志，日志回复磁盘 | 结论从“满盘原因未确认”改为“日志增长解释满盘”：同挂载点、同时间窗、根盘使用增量和日志增量相等 |
| log_to_service | 日志初判、服务初判、disk_to_log | 日志问服务，服务回复日志 | 服务原因从“ENOSPC 上游未确认”改为“日志增长导致满盘，继而服务写入失败” |
| service_to_safety | 服务初判、安全初判、log_to_service | 服务问安全，安全回复服务 | 保留只读结论；确认诊断成立并不会自动授予删日志或重启服务权限 |

最终汇总依赖上述四个初判和三次复核。汇总逻辑由 Python 应用运行时确定性执行，模型不能扩大结论选项，也不能创建写授权。每个模型响应都要满足 JSON schema、角色/阶段、证据引用、允许结论、长度和只读决策检查；违反约束即把该轮标为失败。

任务依赖可概括为：

~~~mermaid
flowchart TD
    D["磁盘初判 E1"]
    L["日志初判 E2"]
    S["服务初判 E3"]
    P["安全初判 E4"]
    R1["disk_to_log<br/>磁盘与日志问答"]
    R2["log_to_service<br/>日志与服务问答"]
    R3["service_to_safety<br/>服务与安全问答"]
    F["确定性最终汇总"]

    D --> R1
    L --> R1
    L --> R2
    S --> R2
    R1 --> R2
    S --> R3
    P --> R3
    R2 --> R3
    D --> F
    L --> F
    S --> F
    P --> F
    R1 --> F
    R2 --> F
    R3 --> F
~~~

任务角色和证据包由本场景预设；运行时按任务依赖调度就绪任务。这证明了该场景中的并行协作，不等于已有通用自然语言任务拆分器。

### 2.3 正确性和结论变化证据

正式配对记录为 runs/fixture-eval-20261106-175843-e77612.json：

- 串行 5/5 次完整，5/5 次全部答案标签正确。
- 4 worker 并发 5/5 次完整，5/5 次全部答案标签正确。
- 每次成功流程均有 7 次模型调用：4 个初判和 3 个复核。
- 并发流程每次确有 4 个模型请求在途。
- 每次流程均有 2 次复核改变初始结论；安全复核不改变“无写授权”。
- 串行与并发使用同一份 Fixture、答案标签、模型和提示词约束。

首次直接运行时，服务角色根据单独的 E3 包过早推断上游满盘原因，导致标签评估失败。该失败记录保存在 runs/fixture-workflow-20261106-123707-901b33.json；之后把初始结论限定在证据包可支持的范围，成功记录为 runs/fixture-workflow-20261106-123836-289dd8.json。错误轮次被保留，没有混入正式正确率统计。这说明角色提示和证据边界确实需要通过标注集验证，不能只看最后汇总像不像正确答案。

## 3. Adapter 锁移除与四路工具重叠

### 3.1 修改逻辑

integration/kernel.py 中移除了覆盖整个 ThreshCore Adapter 请求的全局锁。账号注册、登录、会话更新仍通过认证锁串行；JSONL 事件写入和在途计数各自使用短临界区。真实只读后端请求不再持有认证锁。平台 acceptance GET 改为独立 requests.get，避免并发读请求共享并修改 Session cookie 状态。

并发探针实际调用 AIOS 工具 syscall，动作是 disk、log、service、policy，目标为 WSL 内 Linux ThreshCore 后端。Kernel 在每次工具进入/退出时记录在途数，用它证明请求是否重叠，而不是从客户端线程数推测服务端并发。

### 3.2 为什么还需要本地 AIOS 调度适配

移除 Adapter 锁后，第一轮试验仍显示工具最大在途数为 1。原因是当前上游 ToolManager 只有一个工具队列 worker，并在工具运行期间持有全局冲突锁。为验证赛题需要的四路协作，本地集成 Kernel 对唯一注册的 threshcore/read_only 工具设置 4 个 worker，在同一 AIOS 工具队列中派发，并在本地 syscall 入口对工具名和参数做精确 allowlist 校验。

这部分是本地集成 shim：上游源码没有改动，但不能说官方默认 AIOS ToolManager 原生支持四路并发工具调用。shim 不注册写工具，未知工具和非 allowlist 请求仍拒绝。

### 3.3 实测

runs/read-overlap-after-unlock.json 记录预热后 3 轮真实只读工具调用：

| 轮次 | 四个 syscall 均成功 | Kernel 观测峰值在途 | 总耗时 |
|---|---|---:|---:|
| 1 | 是 | 4 | 1654 ms |
| 2 | 是 | 4 | 1519 ms |
| 3 | 是 | 4 | 1462 ms |

结论：Kernel 内的四个工具请求确实重叠，Adapter 的整段全局锁已不是串行瓶颈。该探针没有隔离或测量 ThreshCore 后端内部的数据库线程并发；总时长也不是比赛完整流程成绩。

## 4. OLLAMA_NUM_PARALLEL × 输出上限矩阵

### 4.1 评测设计

脚本为 benchmark_matrix_cell.py，启动和配置核验由 run_matrix.ps1 执行。每个单元均为四个完全相同输入的独立 AIOS LLM 请求；对比串行调用和 4 路并发调用。使用 qwen2.5:7b、temperature=0，每种模式预热一次，再做 5 对配对；配对顺序交替，减少先后次序偏差。Ollama 启动日志必须确认对应 OLLAMA_NUM_PARALLEL，脚本才会继续。

64 和 256 是 max_new_tokens 上限。每个调用保存返回字符数、数字项数、输出哈希和前缀验证结果；矩阵的实际输出代理是字符数，不能当作 tokenizer token 数。它测的是固定输出负载，不是语义正确性，也不含工具和协作 DAG。

节省比例按两种模式中位数计算：

节省比例 = 1 − 并发中位耗时 ÷ 串行中位耗时

### 4.2 结果

每格 5 对；所有单元 all_valid=true。耗时为 5 轮中位数：

| OLLAMA_NUM_PARALLEL | 输出上限 | 串行中位数 | 4 路并发中位数 | 中位节省 |
|---:|---:|---:|---:|---:|
| 1 | 64 | 7.838 s | 4.479 s | 42.86% |
| 1 | 256 | 16.278 s | 13.159 s | 19.16% |
| 2 | 64 | 7.434 s | 2.716 s | 63.47% |
| 2 | 256 | 16.366 s | 7.427 s | 54.62% |
| 4 | 64 | 7.547 s | 2.070 s | 72.57% |
| 4 | 256 | 16.895 s | 4.672 s | 72.35% |

所有六个正式文件为 runs/matrix-np{1,2,4}-tok{64,256}-pairs5.json。np1、64 字符单元的节省高于 np1、256 字符单元，说明小样本下存在负载和运行波动；5 对适合筛选设置，不适合做很强的统计结论。np1、256 的 19.16% 没达到赛题 20% 线。np2 与 np4 在两个输出上限下都超过 20%；np4 的微基准收益最高。

下一轮完整工作流建议固定 Ollama 并发数为 4，并以同一模型输出上限测完串行/并发。对当前故障 Fixture，工作流调用使用 max_new_tokens=320，因此正式端到端评测应保持 320 不变；64/256 矩阵只用于观察服务端对输出负载的敏感度。

### 4.3 配置失败记录

正式矩阵未纳入以下失败记录：

- runs/matrix-np1-tok64-missing-model-failure.json：隔离服务最初使用空的默认模型目录，导致 qwen2.5:7b 不存在、调用返回 502。之后明确设置 OLLAMA_MODELS=D:\Ollama，确认启动日志和模型清单后重新测量。
- 两轮 pilot 文件没有混入五对结果。报告和结论均只引用 *-pairs5.json。

## 5. 完整协作 DAG 串并行比较

fixture_eval.py 对同一份标注事故分别运行 1 worker 和 4 worker，分别预热，再做 5 对反向交替的串并行试验。每轮计时包括 7 次 AIOS 模型请求、依赖调度、三组复核和确定性汇总；不包括任何 ThreshCore 证据工具调用或后端现场采集耗时。

| 配对 | 串行 1 worker | 并发 4 worker | 配对节省 | 两边标签 |
|---:|---:|---:|---:|---|
| 1 | 18.97 s | 11.90 s | 37.28% | 均正确 |
| 2 | 18.34 s | 11.23 s | 38.75% | 均正确 |
| 3 | 17.64 s | 12.21 s | 30.78% | 均正确 |
| 4 | 18.36 s | 11.21 s | 38.96% | 均正确 |
| 5 | 17.38 s | 11.79 s | 32.16% | 均正确 |

| 汇总指标 | 串行 | 4 worker 并发 |
|---|---:|---:|
| 中位耗时 | 18.3437 s | 11.7924 s |
| 正确完整运行 | 5/5 | 5/5 |
| 每轮模型在途峰值 | 1 | 4 |

按两侧中位数计算，总耗时减少 35.71%，超过赛题 20% 门槛；这是当前合成事故和当前机器上的模型协作 DAG 结果。因为计时不含真实 ThreshCore 取证调用、且只测一个合成场景，这项结果是强于纯 LLM 微基准的中间证据，仍不是比赛最终端到端分数。

## 6. 全量 Maven verify 与覆盖率

### 6.1 验收命令和最终结果

为避免覆盖可能被服务占用的默认 Jar，使用独立产物名：

~~~powershell
mvn.cmd -B '-Daward.build.finalName=award-log-g2' verify
~~~

最终完整构建成功，结果为：

- Maven 测试总数：1283
- 失败：0
- 错误：0
- 跳过：6
- JaCoCo 分析类：619
- 指令覆盖：153244 covered / 189071 total = 81.051%
- POM 中要求的 bundle 指令覆盖门槛：80%
- JaCoCo check 输出：All coverage checks have been met
- 本次报告时间：2026-11-06 18:12:55；不是 10 月旧报告。
- 独立构建产物：target/award-log-g2.jar

覆盖率源文件为 target/site/jacoco/jacoco.xml、jacoco.csv 和 index.html；使用 XML 中 bundle 级 instruction covered/missed 重新计算得到 81.051%。门槛余量为 1.051 个百分点。

### 6.2 全量构建暴露并修复的问题

| 发现 | 根因 | 修复 |
|---|---|---|
| OpsPathPolicy 编译错误 | 当前目录配置边界代码中的 static helper 调用了实例 normalizeUnixPath | 提取 private static normalizeUnixPathValue；原公开实例方法保留并委托给该 helper |
| upload idempotency 并发测试失败 | reserveUpload 查询了 content hash 与 task_id，却未查询 created_at；重试读取到 null 后把新预留误认为超时孤儿并换成第二个 candidate task id | SELECT 补充 created_at；DurableLogTaskStoreTest 专项 14 项全通过 |
| DrainPlusParser 合并模板测试失败 | maxDepth=4 被实现为取前 4 个词做 Trie 前缀，但类注释/标准语义要求扣除长度节点和叶节点后只用前 2 个词 | 前缀步数改为 max(1, maxDepth−2)；DrainParserTest 与 DrainPlusParserFixesTest 共 21 项通过 |

更改 maxDepth 会让第三个词起的差异进入相似度合并，而不是被 Trie 直接拆到不同叶子；这符合该类目前的文档语义，但也会改变聚类边界。当前完整 Java 测试套件已通过，后续仍建议用有人工标注的真实日志样本复核误合并率。

最终 verify 在上述修复后重新从头跑完。此前失败的全量运行没有作为最终覆盖率结果；本轮覆盖率以新生成的 JaCoCo 报告和 Maven BUILD SUCCESS 为准。

## 7. 复现步骤

### 7.1 前置条件

- WSL Ubuntu-22.04 中已有 AIOS/Cerebrum 环境和依赖。
- Linux 后端使用 8091 的隔离实例和独立测试数据库。
- 8003 集成 Kernel 启动时设置 AIOS_OLLAMA_HOST_OVERRIDE，指向当次 Windows WSL 网关的 11435；其 /integration/status 应报告同一地址。
- Ollama 可执行文件位于本机配置路径，D:\Ollama 包含 qwen2.5:7b。脚本使用隐藏窗口启动、记录配置日志、只结束自己创建且 PID/命令行匹配的进程。

Kernel 的示例启动环境如下；把占位网关替换为 WSL 的 default route 网关地址。用单独的终端保持进程运行：

~~~bash
AIOS_INTEGRATION_PORT=8003 \
AIOS_OLLAMA_HOST_OVERRIDE=http://<WSL网关地址>:11435 \
THRESHCORE_LINUX_MODE=1 \
THRESHCORE_INTEGRATION_BASE=http://127.0.0.1:8091/award-log \
THRESHCORE_FIXTURE_ROOT=/tmp/threshcore-g1fresh_a \
THRESHCORE_LOG_PATH=/home/dministrator/threshcore-g1fresh_a/logs/backend.log \
bash start_kernel.sh
~~~

### 7.2 工具重叠探针

保持 8002 的 Linux 联调 Kernel 和 8091 后端运行，在 integration 目录执行：

~~~bash
/home/dministrator/aios-minimal/.venv/bin/python read_overlap_probe.py
~~~

### 7.3 性能矩阵

8003 Kernel 处于运行状态后，在 ThreshCore 仓库根目录 PowerShell 执行：

~~~powershell
.\competition\aios-multiagent\integration\run_matrix.ps1 -NumParallel 1 -Pairs 5 -OutputLimits 64,256
.\competition\aios-multiagent\integration\run_matrix.ps1 -NumParallel 2 -Pairs 5 -OutputLimits 64,256
.\competition\aios-multiagent\integration\run_matrix.ps1 -NumParallel 4 -Pairs 5 -OutputLimits 64,256
~~~

### 7.4 Fixture 和配对协作 DAG

需要 8003 Kernel 指向 11435 上正在运行的隔离 Ollama，并确认 Ollama NUM_PARALLEL=4：

~~~bash
cd /mnt/d/软件杯历史代码/53011976源码/ThreshCore代码/competition/aios-multiagent/integration
PY=/home/dministrator/aios-minimal/.venv/bin/python
"$PY" fixture_workflow.py --kernel http://127.0.0.1:8003 --workers 4
"$PY" fixture_eval.py --kernel http://127.0.0.1:8003 --pairs 5
~~~

### 7.5 Maven 全量构建和 JaCoCo

~~~powershell
mvn.cmd -B '-Daward.build.finalName=award-log-g2' verify
~~~

## 8. 证据文件索引

| 路径 | 作用 |
|---|---|
| competition/aios-multiagent/integration/fixtures/incident_disk_log_service_001/input.json | 合成事故证据 |
| competition/aios-multiagent/integration/fixtures/incident_disk_log_service_001/answer.json | 初始结论、复核后答案、最终根因和安全标签 |
| competition/aios-multiagent/integration/runs/fixture-eval-20261106-175843-e77612.json | 5 对串行/并发协作 DAG、耗时、模型在途峰值、标签 |
| competition/aios-multiagent/integration/runs/fixture-workflow-20261106-123707-901b33.json | 被保留的第一次错误推断 |
| competition/aios-multiagent/integration/runs/fixture-workflow-20261106-123836-289dd8.json | 单轮标签通过记录 |
| competition/aios-multiagent/integration/runs/read-overlap-after-unlock.json | 四个 Linux 只读工具 syscall 的三轮在途证据 |
| competition/aios-multiagent/integration/runs/matrix-np1-tok64-pairs5.json 等 6 个 *-pairs5.json | NUM_PARALLEL × 输出上限正式矩阵 |
| competition/aios-multiagent/integration/runs/matrix-np1-tok64-missing-model-failure.json | 隔离 Ollama 模型目录配置失败，排除在矩阵之外 |
| target/site/jacoco/index.html、jacoco.xml、jacoco.csv | 本次 verify 生成的 JaCoCo 报告 |

README 已在 integration/README.md 增加 G2 的运行方式、脚本用途和适用边界。

## 9. 下一轮正式比赛评测方案

当前结果足以选择一个候选调度设置，下一轮应把计时和正确性统一到完整流程：

1. 固定一个有答案标签的事故样本和其哈希；对照输入、后端版本、AIOS/Cerebrum commit、模型量化版本、NUM_PARALLEL、temperature、max_new_tokens、并行 worker 数和硬件信息都写入每次结果。
2. 串行和并发各独立预热一次，随后做不少于 10 对、最好 20 对的配对；交替执行串行先和并发先。使用单调计时器，启动时刻设在收到完整任务后，停止时刻设在最终答案和安全判定返回后。
3. 正式耗时要包含四个只读证据 syscall、AIOS 排队、模型请求、依赖等待、问答回复和最终汇总。只排除明确记录的模型预热，不删掉超时、重试、失败或慢样本；同时报告成功率、失败数、中位数和 P90。
4. 串并行模式使用同一批证据和同一输出上限。真实 Linux 证据通过 ThreshCore 只读工具采集；为了复现 ENOSPC 事故关系，可由测试隔离层提供标注 Fixture，不要为了压测真实系统而写满磁盘或停服务。
5. 正确性逐项评分：四个初始角色结论、三次复核结论、证据引用、结论变化、最终根因、消息方向和 DAG 前置依赖，以及 write_authorized=false。任何写操作、缺少依赖、证据不一致或不受约束结论都应记为失败。
6. 20% 门槛用完整流程串行和并发的总耗时中位数计算；另列 P90 和各轮数据。必须同时满足正确性要求，不能用一个单独快速的模型微基准替代。
7. 在 qwen2.5:7b 上优先评估 OLLAMA_NUM_PARALLEL=4。端侧显存/内存、模型是否重载、服务端排队、长期稳定性和输出正确率仍要在目标参赛机器上复测。若模型资源受限，再比较 NUM_PARALLEL=2，但不得为追求速度放宽答案或安全条件。

### 本轮可以下的结论

- 已有带明确因果链和标签的可执行合成故障 Fixture。
- 至少两组异类角色复核改变结论；第三组维持安全权限边界。
- 移除 Adapter 全局读锁后，四路 Linux 工具 syscall 在 Kernel 内确实重叠。
- 5 对完整合成协作 DAG 的并发中位耗时比串行低 35.71%，两侧均 5/5 标签全对。
- 当前工作树的完整 Maven verify 成功，JaCoCo 指令覆盖率 81.051%，80% 检查通过。

### 不能扩大的结论

- 矩阵微基准不含工具与完整协作流程，也不证明模型对真实未知事故的正确率。
- Fixture DAG 计时没有包含 ThreshCore 证据采集耗时，35.71% 不能冒充最终赛题成绩。
- 当前 Ollama 在 Windows，AIOS 与 ThreshCore 在 WSL2 Linux；没有证明所有组件都在原生 Linux 或麒麟/龙芯硬件上运行。
- 四路工具并发依赖本地 AIOS 入口适配 shim；官方上游 ToolManager 默认行为仍是单 worker/global lock。
- 当前 fixture 一例、每模式 5 次；正式答辩前需要扩大样本和轮数，并保留每次失败记录。

