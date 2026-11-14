# ENV_CHECKLIST：AIOS 多智能体赛题当前环境与复现清单

记录时间：2026-11-07  
适用目录：competition/aios-multiagent  
用途：核对当前可运行环境、冻结的上游版本、本地适配改动和一条受控观测复现路径。  
本清单区分“当前机器实测”“冻结清单记录”和“尚未验证”，不会把环境配置值当成运行证据。

## 1. 当前机器实测环境

| 项目 | 实测值 | 证据与边界 |
|---|---|---|
| 宿主环境 | Windows 主机上的 WSL2 | WSL 报告 Linux 6.6.87.2-microsoft-standard-WSL2，x86_64；不是独立物理 Linux。 |
| 发行版 | Ubuntu 22.04.5 LTS | WSL 的 /etc/os-release。 |
| GPU | NVIDIA GeForce RTX 5060 Ti | WSL 可见 GPU。 |
| GPU 显存 | 总量 16,311 MiB；检查时剩余 8,411 MiB | nvidia-smi 采样值，会随模型占用变化。 |
| Python | 3.10.12 | /home/dministrator/aios-minimal/.venv/bin/python。 |
| Java | OpenJDK 17.0.20.1 | WSL 中实际 java -version 输出。 |
| MariaDB | 10.6.23 | WSL 中实际 mariadb --version 输出。 |
| Ollama | 0.40.11 | 隔离服务监听宿主网关 172.23.0.1:11435。 |
| 模型 | qwen2.5:7b | Ollama /api/tags 可见，/api/ps 在检查时显示该模型运行。 |
| Ollama 并行数 | OLLAMA_NUM_PARALLEL=4 | 以 2026-11-07 20:28:09 的 Ollama 启动日志 server config 为准；T3/T5 环境记录也写有 4。 |
| 上下文长度 | 尚未核实 | T5 environment.json 将 context_length 记为 4096，但 Ollama 启动日志为 OLLAMA_CONTEXT_LENGTH:0，模型调用没有显式传 num_ctx。不能据此说实际生效窗口是 4096。 |
| ThreshCore 后端 | WSL Linux Java 服务，127.0.0.1:8091/award-log | WSL 内 GET 返回 HTTP 302 到 /award-log/；策略和工具实测在 T3、T5、T6 运行记录中。Windows 侧 localhost:8091 拒绝连接符合服务只监听 WSL 回环地址。 |
| ThreshCore 日志 | /home/dministrator/threshcore-g1fresh_a/logs/backend.log | 当前路径可读；后端 PathPolicy 对日志路径有限制，不能任意换到 /tmp。 |
| AIOS Kernel | 本地集成入口 integration/kernel.py | T5/T6 实测 SHA-256：4afeb1dfbd201d529d832f2c119d7166bfdc0df598ae26cf06cbcb4d39276239。T4/T5/T6 Kernel 均报告 write_enabled=false、role_acl_enabled=true。 |
| 当前复现端口 | 8007 | T6 脚本运行期间启用，退出时验证并停止了脚本自启的 PID。8005、8006 后续也通过归属检查安全停止。 |
| 旧记录目录 | integration/runs 共 51 个文件 | 与 T3 保存的 legacy_runs_after_wsl.sha256 清单逐文件比较，51 项完全相同；旧记录没有被本轮追加或覆盖。 |

### 实时配置证据

- Ollama 版本、模型列表和运行模型：T6 执行前 GET /api/version、/api/tags、/api/ps。
- OLLAMA_NUM_PARALLEL：validation_20261107/T3_host_injection/202611070003/ollama.err.log 的 server config 行。
- GPU 型号和显存：T6 期间 WSL nvidia-smi 查询。可用显存是当时采样值，不是机器常量。
- 只读状态与 Kernel SHA：validation_20261107/T6_repro_20261107_222343_29513/kernel_status.json。
- 当前主机的只读端到端复现：validation_20261107/T6_repro_20261107_222343_29513/workflow/live-workflow-20261107-222400-82a6a8.json。

## 2. 上游 AIOS / Cerebrum 版本

AIOS 和 Cerebrum 源码位于 /home/dministrator/aios-minimal/src。当前目录没有 Git 元数据，因此以下 commit 来自项目冻结清单 integration/runs/upstream-lock.json 的上游文件比对，不是本次对该目录运行 git rev-parse 的结果。

| 项目 | 冻结 commit | 上游文件比对 | 当前验证方式 |
|---|---|---|---|
| AIOS | 292d98f78c835499df18cdb6de6325bba1895862 | 匹配 251 个文件，modified_files=[]，missing_files=[] | upstream-lock.json；当前目录无 .git |
| Cerebrum | ab7e434aa9cf3109ffd819779c06c08569218c71 | 匹配 763 个文件，modified_files=[]，missing_files=[] | upstream-lock.json；当前目录无 .git |

integration/runs/upstream-lock.json 内的 integration_kernel_sha256 为旧版 9330b7abd6632404d2875469385baf132c345d0a292a9195397c71615f721beb；它不是 T4、T5、T6 使用的当前 Kernel 哈希。当前本地集成 Kernel 的哈希以各次环境记录和 kernel_status.json 为准。

ThreshCore 仓库目录本身也没有 .git，因此本清单不能提供 ThreshCore 主工程的 Git commit 或工作树干净状态。关键本地文件用 SHA-256 列出，便于逐文件冻结。

## 3. 本地适配和应用层改动清单

上游 AIOS/Cerebrum 文件不直接承载本项目的角色白名单和 ThreshCore 业务 DAG。项目适配位于竞赛目录及 ThreshCore 后端代码中。

| 文件 | SHA-256 | 职责 |
|---|---|---|
| competition/aios-multiagent/integration/kernel.py | 4afeb1dfbd201d529d832f2c119d7166bfdc0df598ae26cf06cbcb4d39276239 | 本地 Kernel 兼容入口；转发模型/工具调用；读取 ThreshCore 只读工具；绑定 Agent 注册身份和 action ACL；写运行事件；write_enabled=false。 |
| competition/aios-multiagent/adapter/client.py | 70f7e3b904e4d71f1c7c2537c68ab1ab2caf57896c7aab040d2dee314b495356 | 调用 ThreshCore 工具目录和只读执行入口，按工具权限失败关闭。 |
| competition/aios-multiagent/integration/role_access.py | 61a7547990b64474c3a9934932465eef9eca5fbf323e3bf98e6f395db80edb17 | Agent ID 与角色绑定；按 disk/log/service/safety 强制 action 白名单。 |
| competition/aios-multiagent/integration/agents.py | 8200e0c4b1797ddfa4163c4ca8054344c8abb75dac2e5d5a46c015fd2be61dd2 | 四个独立 Agent 对象、独立 AIOS Agent ID、上下文、消息箱和调用记录。 |
| competition/aios-multiagent/integration/workflow.py | 2c6639913528758cbb879302ff3e9a64c600c42494b14b4 | 应用层 DAG 调度、前置依赖、任务状态和双向消息。 |
| competition/aios-multiagent/integration/live_workflow.py | 7dd49dff33ac4ad930c365d93fea91a519d0261dbac4c5ec9b9397e4bdda8afb | 四角色真实 Linux 证据采集、三组交叉复核、analysis_only 汇总。 |
| competition/aios-multiagent/integration/start_kernel.sh | 441d23bf5161d54620c5d3510ef8ae346e0929aa979106f3dce54893ab8564ff | 接受 AIOS_ROOT、AIOS_SOURCE_DIR、AIOS_PYTHON 环境配置，默认值保持兼容旧路径。 |
| competition/aios-multiagent/integration/start_kernel_validation.sh | e98d7d29be9bf20130b19d00caaf8846468549505ffa95349be485167f987a54 | 限定验证端口 8004–8007；阻止写入旧 integration/runs。 |
| competition/aios-multiagent/integration/stop_kernel_validation.sh | c55495402e14488252a6b4fad3b9cd2596555bf34270f9f243c3765a281e5cbd | 仅在端口、uvicorn 命令行和 AIOS_RUN_DIR 都匹配时停止验证 Kernel。 |
| competition/aios-multiagent/integration/stop_kernel_validation.ps1 | 3421510fec7728288675162ef793bf2bb99bd2a932e87e139b5f5539f0b520c4 | Windows 侧安全停止包装器，验证证据目录后调用 WSL 清理。 |
| competition/aios-multiagent/integration/requirements.freeze.txt | 879ee7a0c262594ddaee6a4bcc18dd779d60a5e69b54262d3973a475d9790166 | 当前虚拟环境依赖锁定快照；原文件包含本机绝对 editable 路径，repro.sh 会移除该行并从锁定 Cerebrum 路径安装。 |
| competition/aios-multiagent/integration/runs/upstream-lock.json | 33f6ebd439c7b642b8ac2682c62fcb7d4443ce02977e75113ceaa0696224b6a0 | 上游 commit 和文件比对快照；其中 Kernel SHA 属于旧版，不能用来替代当前运行哈希。 |
| competition/aios-multiagent/scripts/repro.sh | 1f6cf6b76992f29234e9331f4c93bad0e3546ed3a70b4b7a3fa110eb84925307 | T6 一键运行器：必要时拉取冻结的 AIOS/Cerebrum commit 并建立 Python 环境；检查 Ollama、ThreshCore；启用只读工具 action 的 Kernel，跑 live_workflow.py，保存记录并按归属安全停止 Kernel。完整运行会触发隔离测试账号注册，不能称为零写入。 |

ThreshCore 后端侧相关文件：

| 文件 | SHA-256 | 作用 |
|---|---|---|
| src/main/java/com/award/log/mcp/tools/LogAnalysisTool.java | bf9dafcc7b7499da109011752d1af30326e9d49b28d81613463b8f8f5930832a | 增加 evidence-only 取证流程，避免比赛只读路由在后端内再次调用模型。 |
| src/main/java/com/award/log/mcp/dispatch/McpToolDispatcher.java | e5800079bc07de98d6bf9c868b47fb9213bc0274c85f7433ae171e13f9c7e2a5 | 将 evidence 操作路由到受限取证分支。 |
| src/main/java/db/migration/V8__Align_log_task_id_collation.java | 29f5a499c63a000f3aa25f7eab9b04162261762378f4156074029a5923d82dc1 | G1 空库安装复现的排序规则对齐迁移。 |

上述适配不代表官方 AIOS 默认内核已经原生具备本项目的工具 ACL、ThreshCore 路由或业务 DAG；DAG 仍由应用层负责，模型和工具 syscall 经过本地 Kernel 兼容入口。

## 4. 一键最小流程

### 4.1 一条命令运行

将项目仓库放在 WSL 可访问路径，确认 WSL 主机已经具备：

1. Python 3.10；如果 AIOS 源码或 venv 缺失，repro.sh 会按冻结 commit 拉取源码，并依据 requirements.freeze.txt 建立 venv。
2. Ollama API 可访问，已安装 qwen2.5:7b。脚本不会自动下载数 GB 模型；当前端点需要由环境变量指定为 Windows WSL 网关的 11435。
3. 独立 Linux ThreshCore 测试实例已启动，/award-log 入口可读；后端测试库、JDK、MariaDB 和路径策略按 G1 隔离实例说明预先设置。
4. 后端日志路径由运行该服务的 Linux 进程可读，并符合 ThreshCore PathPolicy。

在 WSL 项目根目录执行：

~~~bash
export AIOS_OLLAMA_HOST_OVERRIDE=http://172.23.0.1:11435
export THRESHCORE_INTEGRATION_BASE=http://127.0.0.1:8091/award-log
export THRESHCORE_LOG_PATH=/home/dministrator/threshcore-g1fresh_a/logs/backend.log
export THRESHCORE_FIXTURE_ROOT=/home/dministrator/threshcore-g1fresh_a
bash competition/aios-multiagent/scripts/repro.sh --preflight
bash competition/aios-multiagent/scripts/repro.sh run
~~~

在新 Linux 上按本机真实路径替换四个服务变量。脚本默认从系统路由推断 Ollama 主机并连接 11434；当前机器使用隔离 11435，所以显式传入 endpoint。若项目 AIOS 源码和 Python venv 不存在，运行模式会从 upstream-lock.json 取 frozen commit 并配置依赖。

### 4.2 脚本安全与产物

- 默认输出到 competition/aios-multiagent/validation_<日期>/T6_repro_<时间戳>_<PID>，每次新建目录；目录已存在就退出。
- 拒绝向 integration/runs 或其子目录写入。日志、Kernel 运行事件、Kernel 状态和 live-workflow JSON 均留在新证据目录。
- 运行前检查模型列表、ThreshCore HTTP 入口、日志可读性和验证端口；Kernel 状态必须是 role_acl_enabled=true、write_enabled=false。
- 业务工具只运行只读 action；不调用 propose、approve、写 execute 或恢复路由。运行时角色注册令牌在进程环境中临时生成，不写入证据文件。
- 通过端口、Kernel 命令行和 AIOS_RUN_DIR 核验后停止本脚本自己的 Kernel。旧 8003 Kernel、8091 测试后端和 Ollama 11435 不由脚本停止。
- --preflight 创建预检记录并只做 GET 检查，不启动 Kernel、不调用 ThreshCore 工具。首次两次预检失败记录仍保留在 T6_repro_20261107_222047_29384 和 T6_repro_20261107_222217_29425；成功预检及完整运行见 T6_repro_20261107_222256_29480 和 T6_repro_20261107_222343_29513。

### 4.3 认证初始化副作用（严格只读例外）

对 `integration/kernel.py` 的 `client()` 做运行后审计发现：每个新 Kernel 进程第一次访问 ThreshCore 时，如果该进程尚无内存会话，会向隔离后端发送 `POST /admin/user/register` 创建随机 `aios_it_*` 测试账号，再发送 `POST /admin/user/login` 建立会话。账号密码只在进程内存中，不写入运行文件；账号记录会留在 `g1fresh_a` 隔离测试数据库中。

本轮验证目录的 `tool-events.jsonl` 共见到 5 次 `test_account` 事件：T3 的路径拒绝尝试和正式运行各 1 次、T4 1 次、T5 1 次、T6 1 次。T5 还记录 2 次会话刷新。没有调用 ThreshCore 写工具、`propose`、审批、写执行或恢复接口；但注册账号是后端数据库状态变更，因此不能声称本轮满足“任何请求都不改变状态”的严格零写入要求。未删除账号，以免在只读约束下再做数据库写操作。

`--preflight` 本身只做 GET 和本机读取检查，不触发该账号注册；完整 `run` 会触发。若后续要求严格零写入，应先改为接收预置只读测试身份/会话并 fail closed，再在不创建账号的前提下复测；本轮尚未验证这一改造。

## 5. 当前验证和不能声称的结论

T6 实际完整运行记录 validation_20261107/T6_repro_20261107_222343_29513/workflow/live-workflow-20261107-222400-82a6a8.json：

- 四个角色 Agent 各执行一次真实只读工具调用；四个基础任务、三次双向复核、确定性汇总均成功，消息数 6，模型调用数 7。
- 整体耗时 16.929588 秒；最终 confirmed_root_cause 为 null，write_authorized 为 false。
- Kernel 启动和停止日志、preflight.json、kernel_status.json 同目录留存。端口 8007 在退出后确认为关闭。

这是已有 WSL2 环境上的一键运行复现，不是“全新 WSL 从零安装”实测。脚本可引导补齐 AIOS/Cerebrum 源码和 Python 依赖，但不自动安装 Ollama、不下载模型、不安装 MariaDB、不构建或初始化 ThreshCore 隔离数据库。要把“全新 WSL 一键从零部署”作为已验收结论，还需要在干净 WSL 快照上补齐这些安装自动化并做一次干净环境复测。

### 新环境还需补录的字段

- 新机器的 CPU 型号和线程数。
- 新机器实际 Ollama 版本、模型 digest、模型是否驻留 GPU，以及 OLLAMA_NUM_PARALLEL 启动日志。
- Ollama 运行时实际 context window，当前 4096 元数据不够。
- 新机器 AIOS/Cerebrum Git commit（若使用 Git checkout）和每次运行完整源码清单哈希。
- ThreshCore 新隔离实例数据库 schema 版本、JAR 哈希、路径策略允许的日志路径。
- 一台干净 WSL2/Linux 上脚本从克隆/安装到首次 live workflow 的完整日志。

