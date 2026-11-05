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

当前仅完成只读接入和合成协作原型。真实 Linux 靶机取证、完整根因正确性评测、人工批准与受控写执行不在本轮完成范围。
