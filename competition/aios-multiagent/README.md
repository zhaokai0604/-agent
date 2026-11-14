# AIOS × ThreshCore 四角色多智能体协作

本目录是 ThreshCore 原项目中的比赛实现与实验材料，面向 2026 年操作系统设计赛“智能体操作系统中的多智能体协作技术”。它使用 AIOS 管理模型与工具调用，在 Python 应用层编排四角色协作流程，并通过 ThreshCore 读取 Linux 主机证据。

> Ollama 模型文件不存放在仓库中。当前实验使用本机 Ollama 提供的 `qwen2.5:7b`；提交代码时只记录模型名称、服务配置和复现方法，不提交模型权重。

## 系统做什么

系统面向磁盘、日志、服务状态和安全策略相互关联的运维事件，组织四个独立角色：

| Agent | 职责 | 允许的工具 action |
|---|---|---|
| `disk` | 检查磁盘和挂载状态 | `disk` |
| `log` | 检查日志事实和异常 | `log`、`log_anomaly`、`log_healthy` |
| `service` | 检查服务状态与失败原因 | `service`、`service_fixture` |
| `safety` | 核查证据范围和处置权限 | `policy` |

四项基础取证任务可并行执行；随后由 disk/log、log/service、service/safety 三组角色进行双向复核；最后汇总证据、依赖状态与不确定性。证据不足时保持 `analysis_only`，不编造根因。

## 架构与边界

```text
Python 应用工作流：角色分派、DAG 依赖、双向消息、汇总
        │ LLM 与工具请求
        ▼
Cerebrum SDK → AIOS Kernel（本地 `/query` 兼容入口、角色/action ACL）
        │ 只读工具 syscall
        ▼
Adapter → Linux ThreshCore 后端 → 磁盘、日志、systemd 与策略证据
        ▲
        └── AIOS 模型请求 → Ollama `qwen2.5:7b`
```

- **业务 DAG 由应用层 Python 工作流管理**；AIOS Kernel 承载模型和工具 syscall。不要把业务流程描述成 AIOS 上游 Kernel 原生调度。
- 本地 Kernel 在进入 ThreshCore Adapter 前按 Agent 角色校验 action；越权请求返回 HTTP 403 并记审计事件。
- 业务工具 action 为只读；当前 Kernel 状态报告 `write_enabled=false`。比赛流程没有接入 ThreshCore 写提案、审批、写执行或恢复链路。
- 四 Agent、角色 ACL、工作流、Adapter 和 ThreshCore 相关支持代码位于本比赛目录及原项目的少量后端文件中；AIOS/Cerebrum 上游版本与本地适配清单见 [`ENV_CHECKLIST.md`](ENV_CHECKLIST.md)。

## 当前实测环境

已验证的组合是 Windows 主机上的 Ubuntu 22.04 WSL2：AIOS 和 Linux ThreshCore 后端运行在 WSL2 中；Ollama 在 Windows 主机运行，WSL 通过主机网关访问。当前实验使用 `qwen2.5:7b`，并发基准使用 `OLLAMA_NUM_PARALLEL=4`。

模型权重不在仓库中。新环境需自行安装 Ollama 并准备 `qwen2.5:7b`，再通过 `AIOS_OLLAMA_HOST_OVERRIDE` 配置 AIOS 可访问的模型服务地址。此结果不是原生物理 Linux、麒麟或 LoongArch 环境验收。

## 复现最小工作流

在 WSL 项目根目录设置实际 Linux ThreshCore 地址和可读日志路径：

```bash
export AIOS_OLLAMA_HOST_OVERRIDE=http://<Ollama服务地址>:11434
export THRESHCORE_INTEGRATION_BASE=http://127.0.0.1:8091/award-log
export THRESHCORE_LOG_PATH=<ThreshCore策略允许读取的Linux日志路径>
export THRESHCORE_FIXTURE_ROOT=<隔离测试根目录>

bash competition/aios-multiagent/scripts/repro.sh --preflight
bash competition/aios-multiagent/scripts/repro.sh run
```

脚本为每次运行创建新的 `validation_<日期>/T6_repro_<批次>/` 目录，拒绝覆盖旧证据目录，也拒绝把新输出写入历史 `integration/runs/`。复现前应查看 [环境清单](ENV_CHECKLIST.md)；实验结果和已知限制见 [T1–T6 综合验证报告](validation_20261107/REPORT_2026-11-07.md)。

## 当前实验结果

- T2：三个固定 fixture 的最后一轮均通过；早期轮次保留了 schema 不合格和评分失败记录。
- T3：16 MiB tmpfs 实际写满，systemd 测试服务因 ENOSPC 失败；同一故障现场重复运行 10 轮，根因链检查 10/10 支持，工作流 9/10 通过。
- T4：角色/action 越权用例被拒绝，HTTP 403，拒绝请求未进入 Adapter。
- T5：三个 fixture、三种执行条件、每组 10 次，共 90 次端到端运行；`multi4` 相对 `multi1` 的中位耗时下降 45.20%–48.30%，bootstrap 区间下界均超过 20%。最终场景答案正确 80/90，不能把工作流成功等同于结论正确。
- T6：四 Agent 流程在当前 WSL2 环境运行成功；完整运行记录和时间见综合报告。

上述数据只适用于报告所述模型、配置、fixture 和 WSL2 主机；不代表开放场景正确率或其他硬件上的性能。

## 严格只读限制

运行后审计发现，当前 `integration/kernel.py` 在每个新 Kernel 进程首次访问 ThreshCore 时会尝试注册一个随机隔离测试账号，再登录取得会话。本轮记录到 5 次测试账号注册事件，账号留在隔离测试数据库中。因此，虽然没有调用业务写工具或写入审批接口，**当前版本仍不能宣称满足严格的零数据库写入要求**。该问题及对应记录见综合验证报告；修复并复测前，部署复现仅应使用隔离测试环境。

## 报告与证据

- 分阶段记录：`integration/` 下的首次联调、G0、G1、G2 报告。
- T1–T6 总报告：`validation_20261107/REPORT_2026-11-07.md`。
- T2–T5 分项报告：`validation_20261107/T2_multiscenario/`、`T3_host_injection/`、`T4_role_acl_attempt_02/`、`T5_benchmark/`。
- T1 运行记录聚合：`validation_20261107/T6_final/T1_aggregate/`。

公开提交前需从证据副本中移除本机用户名、临时路径、测试账号标识和注册令牌；本地原始运行记录应保留，不要直接把整个 `validation_20261107/` 或 `integration/runs/` 无差别公开。
