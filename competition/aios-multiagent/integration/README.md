# AIOS × ThreshCore 首次联调

本目录是本机只读联调与固定合成场景的可复现入口。AIOS/Cerebrum 使用 WSL 中已安装的环境，ThreshCore 使用当前工作树重新构建的 Jar。结果和范围见“首次联调与基线报告_2026-11-05.md”。

## 一条启动命令

在 ThreshCore 仓库根目录的 PowerShell 执行：

~~~powershell
.\competition\aios-multiagent\integration\start.ps1
~~~

前提：MySQL 服务和已初始化的独立库 threshcore_aios_20261105 可用，config/application-local.yml 中的本机数据库配置有效，target/award-log-1.0-SNAPSHOT.jar 已构建。该脚本不会自动创建或改造业务库。初次初始化碰到的迁移/排序规则问题见报告。

启动脚本复用自己启动的后台服务；8088 被无关进程占用时拒绝继续。后端绑定当前 WSL 网关虚拟网卡，未新增全局防火墙放行规则；未对局域网网卡开放。

## 一条演示命令

~~~powershell
wsl.exe -d Ubuntu-22.04 -- bash /mnt/d/软件杯历史代码/53011976源码/ThreshCore代码/competition/aios-multiagent/integration/demo.sh
~~~

顺序执行：真实只读联调 probe.py → 四角色合成流程 workflow.py。两项均必须成功，否则命令以非零状态退出。结果保存到 runs/integration.json 和 runs/workflow.json。

## 速度基线

~~~powershell
wsl.exe -d Ubuntu-22.04 -- /home/dministrator/aios-minimal/.venv/bin/python /mnt/d/软件杯历史代码/53011976源码/ThreshCore代码/competition/aios-multiagent/integration/benchmark.py --pairs 10
~~~

这是两个固定模型任务的预热后微基准；串行和并发各十轮，交替执行顺序，温度 0、输出上限 128 token。验证结果字段，不重试，不隐去失败。它不代表完整复杂运维任务已经达到比赛的 20% 指标。

## 边界

- 8000：原来的 AIOS 基线实例。
- 8001：本目录独立联调 Kernel，使用独立存储目录。
- 18088：WSL 回环 TCP 转发，到 Windows WSL 网卡上的 8088。
- 8088 /award-log：ThreshCore，只读联调使用独立数据库；自动巡检、自动处置、采集和知识库初始化关闭。
- 11434：现有 Windows Ollama，模型 qwen2.5:7b。
- Kernel 只注册 threshcore/read_only，允许 catalog 和 disk 两个动作。未知工具、写动作均拒绝。
- 每次联调 Kernel 首次工具调用会在独立库注册一个测试账号并登录；密码与会话只保存在进程内存，不写入文件，不提供给模型。默认账号权限由 ThreshCore 服务端决定。
- 业务 DAG、能力匹配、消息和失败阻断属于 workflow.py 应用运行时；模型调用和只读工具 syscall 经过 AIOS，不能称作“Kernel 原生调度了整个业务 DAG”。

## 本地兼容层

kernel.py 保留上游源码不变，复用 runtime.launch 创建的核心组件，仅替换本实例的 /query 路由：修复 ToolQuery 字段映射，保留 LLMQuery 的温度、输出长度与 JSON 格式参数。ToolManager 的本地加载函数仅允许本目录的只读工具。该入口属于项目自定义集成，不是未经修改的官方默认入口。

Adapter 的会话请求补充 X-Requested-With 头，以符合现有 SessionCsrfGuardFilter 的 API 客户端契约；该标记不替代登录、工具权限或写操作批准。

## 测试与证据

~~~powershell
wsl.exe -d Ubuntu-22.04 --cd /mnt/d/软件杯历史代码/53011976源码/ThreshCore代码/competition/aios-multiagent/integration -- /home/dministrator/aios-minimal/.venv/bin/python -m unittest test_contracts -v
~~~

runs/ 中保存接口结果、原始配对数据、任务与消息记录、环境及文件哈希。首次失败记录同样保留。后台服务日志保存在 Windows LOCALAPPDATA/ThreshCore/aios-integration，Kernel 调度日志另存 runs/kernel.log。

以上为首轮 Windows 后端的启动方式与边界；后续 Linux 复验见下文。完整根因正确性评测、人工批准与受控写执行仍待完成。

## G0 第二轮：Linux 后端、四路基线和提案审查

AIOS、Cerebrum 固定版本及本地入口哈希见 runs/upstream-lock.json；依赖快照见 requirements.freeze.txt。它记录当前环境，不保证新机器安装这些包就自动解决系统依赖。最终汇总见 G0复验报告_2026-11-05.md。

WSL Bash 中使用以下目录变量，后续命令均在该 Shell 执行：

~~~bash
cd /mnt/d/软件杯历史代码/53011976源码/ThreshCore代码/competition/aios-multiagent/integration
PY=/home/dministrator/aios-minimal/.venv/bin/python
~~~

本轮已在 Ubuntu-22.04 安装 OpenJDK 17 和 MariaDB 服务。首次准备需以 WSL root 运行 linux_setup.py；该脚本只创建 threshcore_g0 独立库、测试用户、本地凭据和复制已构建 Jar。凭据位于 /home/dministrator/threshcore-g0/credentials.json，权限 0600，不得提交。已运行时不要重新复制 Jar。

~~~bash
# 普通 dministrator 用户启动；重复启动会拒绝
"$PY" linux_backend.py
# 需要停止时，仅停止脚本记录且命令行核实归属的测试 Jar
"$PY" linux_backend.py --stop
~~~

**干净安装仍有阻塞：**首次启动完成迁移后，log_analysis_task 与 log_task_runtime 的 task_id 排序规则不一致，启动自检连接查询失败。本轮仅对独立库执行以下修复后重启；没有把它当成正式迁移，也没有修改原业务数据库：

~~~sql
ALTER TABLE threshcore_g0.log_task_runtime
CONVERT TO CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;
~~~

该语句只对应本轮已核实的 MariaDB 表结构。正式修复应通过迁移脚本和全新空库安装复验完成，不能对未知业务库盲用。第一次尝试修改被引用表时因外键失败，未删除或禁用外键。

准备专用测试文件，然后在单独终端启动 Linux 集成 Kernel：

~~~bash
"$PY" linux_fixtures.py
AIOS_INTEGRATION_PORT=8002 THRESHCORE_INTEGRATION_BASE=http://127.0.0.1:8088/award-log bash start_kernel.sh
~~~

等 /integration/status 返回成功后再复测。初始化会下载 LiteLLM 价格元数据，网络超时可能延迟启动；不要以已打印初始化文字判定端口可用。

~~~bash
"$PY" linux_probe.py
# 四路基线使用已启动的 8001，模型仍为 Windows Ollama
"$PY" benchmark.py --tasks 4 --pairs 10
# 仅专用测试目录，负向确认；会等待一次凭证过期
"$PY" propose_audit.py
"$PY" -m unittest test_contracts -v
"$PY" freeze_upstream.py
"$PY" capture_g0.py
~~~

Linux 入口允许 catalog、disk、log、service。实际分别使用 DiskTool、LogAnalysisTool、SystemdTool(failed)。其中日志只验证固定 INFO 合成文件；异常日志会触发工具内部 AiDiagnosisService，尚未接入 AIOS 模型路径。LogOpsTool(analyze)、ServiceOpsTool 的只读调用遇到风险审批，失败记录保留，未绕过。工具 Adapter 仍以锁串行调用，四路性能测试测的是独立 LLM 请求，不是四路工具并发。

linux_fixtures.py 会重置专用 canary，只能在无测试进行时运行。propose_audit.py 只对自身 /tmp/threshcore-g0 标记目录工作；测试中只修改 canary 来制造漂移，并恢复它。没有执行有效授权的清理确认。提案公共输出与原始凭证严格分开，凭证不写证据文件。

当前 Kernel 与 ThreshCore 在 WSL Linux；Ollama 在 Windows。8002 直连 WSL 8088，8001 通过 18088 连接 Windows 8088；两者数据库隔离。不要把混合部署写为“全部组件已完成 Linux 交付”。

## G1：空库安装复现、日志取证边界、四角色真实 Linux 证据

本节是新增的隔离实例，前面的 G0 记录保留为历史。G0 的手工排序规则修复只用于当时的独立库；G1 已通过 Flyway V8 正式处理，并在三个 **新建、初始 0 表** 的独立库上复验。G1 后端是 WSL2 Ubuntu 22.04 中的原生 Java 进程；不是 Windows 后端转发。Ollama `qwen2.5:7b` 仍在 Windows，AIOS/Cerebrum 在 WSL2。此处不声称麒麟或龙芯环境已经验证。

### 本机前提与版本

- Windows 构建：JDK 17、Maven 3.9.12；Linux 运行：OpenJDK 17、MariaDB 10.6.23。WSL2 中需要 `java`、`mariadb` 命令和已启动的 MariaDB 服务。
- AIOS 和 Cerebrum 使用现有 `/home/dministrator/aios-minimal`，版本 commit 见 `runs/upstream-lock.json`；Python 环境依赖快照见 `requirements.freeze.txt`。这两份是版本证据，不是从零自动安装器。
- 本机 Windows Ollama 已提供 `qwen2.5:7b` 并可由现有 AIOS 配置访问。模型不在 Linux 后端内运行。
- 所有 G1 实例使用专门的 schema、随机数据库密码和测试账号，不读业务库。凭证仅在 Linux 实例目录的 `credentials.json`（0600）和进程内存，不写入仓库证据。

以下命令从 PowerShell 的 ThreshCore 仓库根目录执行；路径按本机实际位置写出。`--fresh` 只适用于从未使用过的新名称，已存在实例只能 `start`，不重复 `provision`。

~~~powershell
# 原 Jar 可能被旧 Windows 进程占用；使用独立输出名，不触碰它。
mvn.cmd -q '-DskipTests' '-Daward.build.finalName=award-log-g1' package

# 如 MariaDB 未启动，先在 WSL 内启动系统服务。
wsl.exe -d Ubuntu-22.04 -u root -- service mariadb start

# root 只负责创建新的隔离库、仅限该库的用户权限和 Linux 原生 Jar 副本。
wsl.exe -d Ubuntu-22.04 -u root -- python3 /mnt/d/软件杯历史代码/53011976源码/ThreshCore代码/competition/aios-multiagent/integration/linux_instance.py provision --name g1fresh_a --port 8091 --fresh --collation utf8mb4_unicode_ci

# 后端用普通 dministrator 用户启动。不要以 root 运行 Java 服务。
wsl.exe -d Ubuntu-22.04 -- python3 /mnt/d/软件杯历史代码/53011976源码/ThreshCore代码/competition/aios-multiagent/integration/linux_instance.py start --name g1fresh_a --port 8091

# 当前实例检查：V1-V8 成功、两个 task_id 排序规则相同、原生 Jar 与构建 Jar 哈希相同。
wsl.exe -d Ubuntu-22.04 -u root -- python3 /mnt/d/软件杯历史代码/53011976源码/ThreshCore代码/competition/aios-multiagent/integration/linux_instance.py inspect --name g1fresh_a --port 8091
~~~

启动独立 Kernel 的命令需占用一个 WSL 终端，等待 `http://127.0.0.1:8002/integration/status` 可访问后继续：

~~~powershell
wsl.exe -d Ubuntu-22.04 -- env AIOS_INTEGRATION_PORT=8002 THRESHCORE_LINUX_MODE=1 THRESHCORE_INTEGRATION_BASE=http://127.0.0.1:8091/award-log THRESHCORE_FIXTURE_ROOT=/tmp/threshcore-g1fresh_a THRESHCORE_LOG_PATH=/home/dministrator/threshcore-g1fresh_a/logs/backend.log bash /mnt/d/软件杯历史代码/53011976源码/ThreshCore代码/competition/aios-multiagent/integration/start_kernel.sh
~~~

另一个终端执行四角色联调和日志调用边界检查。`linux_scenario.py` 在 Linux `127.0.0.1:19090` 开一个始终拒绝请求的本地哨兵，记录后端是否尝试调用内部模型；若本机有其他进程占用此端口，先查明归属，不要强行停止。该脚本先用固定的异常/正常合成日志验证取证路径，再用 Linux 后端**实际应用日志**、实际根文件系统和 `systemd` 失败单元清单完成四角色流程。所有结果按时间保存到 `runs/`，失败也保留。

~~~powershell
wsl.exe -d Ubuntu-22.04 -- env THRESHCORE_PROBE_KERNEL=http://127.0.0.1:8002 /home/dministrator/aios-minimal/.venv/bin/python /mnt/d/软件杯历史代码/53011976源码/ThreshCore代码/competition/aios-multiagent/integration/linux_scenario.py

# 安装复现证据：g1fresh_a、g1fresh_b、g1fresh_c 均是初始 0 表的隔离库。
wsl.exe -d Ubuntu-22.04 -u root -- python3 /mnt/d/软件杯历史代码/53011976源码/ThreshCore代码/competition/aios-multiagent/integration/capture_installation.py
~~~

### 取证和模型调用边界

`LogAnalysisTool` 新增 `operation=evidence`：读取限定范围内的本地 Linux 日志，返回样本哈希、采样时刻、解析行数、异常数及 `diagnosisMode=EVIDENCE_ONLY`，**不调用**后端 `AiDiagnosisService`。`operation=analyze` 旧路由仍保留内部模型诊断，不能把整套 ThreshCore 都称为“模型统一经过 AIOS”。AIOS Kernel 的只读 allowlist 只选用 `evidence`。哨兵对本次场景记录到的后端模型调用为 0；这仅证明本次调用路径，没有覆盖全应用所有入口。

`live_workflow.py` 中四个角色分别是磁盘、日志、服务、只读门禁。四项独立取证并行，之后按 `disk↔log`、`log↔service`、`service↔safety` 三对问答依赖交叉复核，最后由 Python 应用运行时确定性汇总。任务路由按声明的能力匹配并记录候选、当前负载、选择理由；这是当前场景的自动分派，不是通用任务拆解。模型和工具 syscall 经过 AIOS，本业务 DAG 仍属于应用层。Kernel 工具调用用锁串行，不能把“4 路 LLM 在途”写成“4 路工具并行”。

日志样本是正在运行的 Linux 后端自身日志，不是比赛事故数据集；异常/健康两个 canary 是固定合成文件，仅用于边界验证。磁盘与服务观测是当前 WSL2 环境的实时值，不可直接外推到真实生产主机。安全角色读取的是集成 allowlist、工具目录和平台报告，未读取完整管理员路径策略。输出一律 `analysis_only`，不生成写授权，不调用执行或恢复入口。会话过期或后端重启后，Kernel 对**只读操作**重新登录并最多重试一次；失败继续阻断流程，凭证仍只在内存。

### 证据与清理

- `runs/linux-installation-current.json`：三个空库安装结果、V1-V8、排序规则、Jar 哈希和 Linux 环境。
- `runs/linux-evidence-boundary.json`：异常/健康两种日志的解析结果与来源哈希。
- `runs/linux-scenario-*.json` 和其指向的 `runs/live-workflow-*.json`：哨兵计数、任务状态、E1-E4、消息、实际路由和模型结果。
- `runs/kernel-inflight.jsonl`、`runs/tool-events.jsonl`：AIOS 在途 LLM 与工具、重登录事件。按场景时间窗口过滤，不能直接拿全文件累计值当本轮结果。
- `runs/live-workflow-20261106-002022-1c85dc.json`：会话过期时保留的失败记录；之后加入只读会话恢复并重跑成功。

不用时可仅停止脚本记录且校验归属的测试实例，不会删除数据库、凭证或证据：

~~~powershell
wsl.exe -d Ubuntu-22.04 -- python3 /mnt/d/软件杯历史代码/53011976源码/ThreshCore代码/competition/aios-multiagent/integration/linux_instance.py stop --name g1fresh_a --port 8091
~~~

在 G1 完成时，还没有完整流程的串行/并发多轮性能比较和事故根因正确率数据集；人工审批后的受控写执行及麒麟/龙芯原生部署也未验证。G2 新增一个有标注的合成事故，并完成固定场景的多轮串并行比较；它不能代表生产故障准确率，也没有覆盖取证工具端到端耗时。

## G2：带标注故障 Fixture、四路只读工具并发和速度矩阵

G2 使用固定合成事故 disk-log-service-001：根分区在 20 分钟内由 25 GiB 已用升至 40 GiB，日志文件在同一挂载点增长 15 GiB，服务随后因向该日志写入时 ENOSPC 而失败。fixture 只描述假想状态，不写宿主磁盘、不删除日志、不停止服务。角色先独立判断，再通过三组问答/回复交叉复核；disk→log 与 log→service 两次复核会改变结论，service→safety 保持只观察、无写授权。

### Fixture 与完整协作 DAG

在已运行的 8003 Kernel 上执行。该 Kernel 必须访问端口 11435 的隔离 Ollama 服务；fixture_eval.py 会验证 Kernel 状态中的 endpoint。模型调用均经 AIOS，DAG 由应用层 Python Runtime 编排，最终汇总为确定性应用逻辑。

~~~bash
cd /mnt/d/软件杯历史代码/53011976源码/ThreshCore代码/competition/aios-multiagent/integration
PY=/home/dministrator/aios-minimal/.venv/bin/python
"$PY" fixture_workflow.py --kernel http://127.0.0.1:8003 --workers 4
"$PY" fixture_eval.py --kernel http://127.0.0.1:8003 --pairs 5
~~~

fixture_eval.py 先分别预热 1 worker 和 4 worker，再以反向交替次序执行 5 对相同场景。G2 当时每次成功运行有 7 次模型调用，并发组峰值模型在途数为 4。原始数据和标签见 fixtures/incident_disk_log_service_001/，当时配对结果见 runs/fixture-eval-20261106-175843-e77612.json。G3 加入因果复核的结构化校验后，正常运行仍为 7 次调用；至多两项因果复核各可重答一次，因此上限为 9 次。重跑会生成新的 fixture-workflow-*.json 或 fixture-eval-*.json。

### AIOS 工具队列并发探针

已移除 ThreshCore Adapter 请求上的整段全局锁，只保留账号/会话更新锁、事件文件锁和在途计数锁。上游 ToolManager 当前是一条工具工作线程并带全局调用锁，因此本测试 Kernel 在 AIOS 工具队列中为唯一 allowlist 的只读工具建立 4 个本地 worker，并通过本地 syscall 适配入口派发。这个改动属于比赛集成本地 shim，不代表官方 AIOS 默认 ToolManager 已经具备四路工具并发。

~~~bash
"$PY" read_overlap_probe.py
~~~

该探针对 disk、log、service、policy 四个只读动作预热后重复三轮。通过条件是每轮四个 syscall 全成功，且 Kernel 日志观测到四路在途。结果保存在 runs/read-overlap-after-unlock.json。它验证请求在 Kernel 的重叠情况，不从中推断后端服务内部的线程并发。

### OLLAMA_NUM_PARALLEL × 输出上限矩阵

先启动指向 11435 的 8003 Kernel；它的 /integration/status 必须报告相同的模型 endpoint。以下脚本每次启动独立 Ollama 进程，不动默认 11434；启动日志确认 OLLAMA_NUM_PARALLEL 后，才运行相应单元。模型目录默认 D:\Ollama。

~~~powershell
.\competition\aios-multiagent\integration\run_matrix.ps1 -NumParallel 1 -Pairs 5 -OutputLimits 64,256
.\competition\aios-multiagent\integration\run_matrix.ps1 -NumParallel 2 -Pairs 5 -OutputLimits 64,256
.\competition\aios-multiagent\integration\run_matrix.ps1 -NumParallel 4 -Pairs 5 -OutputLimits 64,256
~~~

每单元四条相同的独立 AIOS LLM 请求，串行/四路并发各预热一次，5 对测试交替顺序；温度 0。64 和 256 是 max_new_tokens 输出上限。结果文件记录字符数、数字项数、内容哈希，不记录真正 tokenizer token 数。每个结果文件的 all_valid 必须为 true。

### 全量 Java 验收

使用独立产物名，避免覆盖可能被运行中服务锁定的默认 Jar：

~~~powershell
mvn.cmd -B '-Daward.build.finalName=award-log-g2' verify
~~~

本次结果、覆盖率和范围见 G2_故障Fixture_并发矩阵_MavenVerify_2026-11-06.md。JaCoCo 的 80% 门槛是 bundle 指令覆盖率门槛。

## G3：四个独立 Agent 实例与真实协作证据

G3 把原来以角色字符串表示的四个“角色”，改为每次工作流实际创建的四个 `Agent` 对象：`DiskAgent`、`LogAgent`、`ServiceAgent`、`SafetyAgent`。代码在 `agents.py`。每个对象都有本轮唯一的 AIOS `agent_id`、专属能力、证据范围、允许通信的对端、系统提示、私有工作记忆、报告、收件箱/发件箱、任务状态和模型/工具调用记录。工作流每次运行都会重新生成 UUID，不跨运行复用状态。

AIOS SDK 的 `send_request(agent_name, ...)` 会把传入名字作为 `/query` 请求里的 `agent_name` 字段；工作流现在传入各自 Agent 的唯一 ID。因此四个实例不是仅在界面上分成四个名称：每个模型请求有不同的 AIOS Agent 身份，上下文由各自对象管理，消息也必须匹配登记的 Agent ID、角色和证据权限。四个 Agent 仍共享同一个 `qwen2.5:7b` 模型服务，不是四个独立模型进程，也不是四个 Linux 进程。

### 本场景中的分工和有向依赖

| Agent | 能力 | 可读证据 | 职责 |
|---|---|---|---|
| DiskAgent | `capacity` | E1、E2 | 检查根文件系统容量、挂载点及磁盘变化 |
| LogAgent | `logs` | E1、E2、E3 | 检查日志增长并复核日志与磁盘证据 |
| ServiceAgent | `health` | E1、E2、E3、E4 | 检查服务状态、失败时间和 ENOSPC 证据 |
| SafetyAgent | `policy` | E3、E4 | 确认诊断结论不构成删除日志或重启服务的授权 |

初始阶段的四项分析互不依赖，可由四个 Agent 并发执行。之后 DAG 按以下顺序推进：

1. `disk_to_log` 等待磁盘和日志初始报告，由 LogAgent 收到 DiskAgent 的问题后复核 E1/E2。
2. `log_to_service` 等待日志、服务初始报告和 `disk_to_log`，由 ServiceAgent 收到 LogAgent 的问题后复核 E1/E2/E3。
3. `service_to_safety` 等待服务、安全初始报告和 `log_to_service`，由 SafetyAgent 收到 ServiceAgent 的问题后确认安全边界。
4. 所有分析与复核成功后，应用层 Runtime 做确定性汇总；汇总不是第五个 LLM Agent。

三组交互都是实际 `send_message` 投递到对方 Agent 收件箱、再由对方以自己的 AIOS ID 调模型、最后以 `reply_to` 回复的问答，不是只在结果中拼接一段“协作记录”。每个成功运行有 6 条消息（3 问、3 答）。Runtime 按能力匹配 Agent，并记录候选、忙闲状态、选择理由和被选 Agent ID；任务依赖失败时下游任务阻断。

### 标签校验和重答边界

第一次真实评测中出现过部分复核未改变结论。该失败记录保留在 `runs/fixture-eval-20261107-181153-567d96.json`，没有把它算作通过。之后针对两段因果复核增加结构化 `checks`：磁盘/日志复核逐项核验字节增量、挂载点、时间边界和剩余空间；日志/服务复核逐项核验前置复核、故障先后、ENOSPC 和写入路径。模型输出的检查项与 fixture 原始证据不一致时，Agent 收到一次带机器核验结果的重答机会；再次不一致则任务失败。每次调用均记录在该 Agent 的 `llm_calls` 中，修订次数随报告留证。它是针对标注 fixture 的证据校验，不代表任意事故的通用事实验证器。

### G3 配对评测结果（2026-11-07）

执行命令：

~~~powershell
.\competition\aios-multiagent\integration\run_fixture_eval.ps1 -Pairs 5
~~~

脚本在 Windows 上独立启动一个绑定 WSL 网关 `11435` 的 Ollama 实例，确认启动配置中的 `OLLAMA_NUM_PARALLEL=4` 后运行评测，并在结束时只停止自己启动且校验了可执行文件和命令行的进程；默认端口 `11434` 保持运行。当前结果文件为 `runs/fixture-eval-20261107-182554-33d8a5.json`：串行 5 次中位数 18.935 秒，四路工作流 5 次中位数 12.715 秒，端到端耗时下降 32.85%；两组 5/5 均完成，所有单项标签、三段复核及最终标签均正确。每次并发运行观察到的最高模型在途数为 4；每次运行 4 个 Agent、6 条双向消息，Agent ID 在 12 次运行（含 2 次预热）之间全部唯一。

这里的 32.85% 是同一台机器、同一个 7B 模型、同一条合成故障和当前输出长度下的 5 对配对结果；十个测量运行在这个单一标注案例上全部命中标签。这证明了当前四实例协作流程能在本机运行并获得本场景的并发收益，不能外推为生产故障准确率，也不能替代多案例测试、目标 Linux 发行版测试或评委现场环境复现。

### 真实 Linux 只读取证联调（2026-11-07）

执行命令：

~~~powershell
.\competition\aios-multiagent\integration\run_live_workflow.ps1
~~~

脚本先核对 8003 Kernel 是连接 `http://127.0.0.1:8091/award-log` 的 Linux 只读集成，然后临时启动隔离 Ollama 并运行 `live_workflow.py --workers 4`。成功记录为 `runs/live-workflow-20261107-184716-3cf0c1.json`：4 个初始任务、3 个依赖复核、确定性汇总全部成功，6 条问答消息完整，运行 14.732 秒；每个角色各执行 1 次只读工具调用，四项工具都返回成功。Linux 证据是根文件系统已用 2%、后端应用日志 39 行且异常计数 0、systemd 失败单元数 0，以及 `write_enabled=false`。因此这次报告的是健康状态和证据不足以确认根因，没有编造事故，也没有执行修改。

在同一时间窗口过滤 `runs/kernel-inflight.jsonl`，可见 AIOS 收到 7 次模型调用，分属四个唯一的 `linux_<runid>_<role>` Agent ID，峰值模型在途数为 4；每个 Agent 的快照还记录了自己的任务、模型契约校验状态和工具调用摘要。首次联调记录 `runs/live-workflow-20261107-183420-c8c2cf.json` 被完整保留：LogAgent 的首次模型响应不满足角色输出契约，Runtime 将其标为失败并阻断依赖任务。后续代码会对无效 JSON/字段做一次受限重答，仍无效就失败关闭。此次成功运行所有响应首次校验通过，没有使用重答。

脚本在结束时确认并停止自己启动的 11435 Ollama；原 11434 服务继续监听，8003 Kernel 和 Linux 后端没有被它停止。这个联调证明四个 Agent 能接入当前 WSL2 Linux 后端的实际只读证据并完成有序协作；并不代表 ThreshCore、Ollama 和 AIOS 已全都在目标比赛 Linux 或麒麟/龙芯机器上原生部署。
