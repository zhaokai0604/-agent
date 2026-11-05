# AIOS 多智能体竞赛适配器

当前目录承载竞赛专用适配代码，与 ThreshCore 生产 Java 主链保持隔离。第一步只完成 ThreshCore 工具目录、只读调用和写操作提案准备；此版本**不提供确认或写入执行方法**。

## 当前状态

- `adapter/client.py`：标准库 HTTP 客户端，按 `/api/mcp/tools` 的 `operationPermissions` 失败关闭；只读调用走 `/api/mcp/execute`。
- 写操作提案走 `/api/mcp/propose`。该入口在服务端强制执行 `preview → propose`，本身不执行写操作。
- 提案凭证保存在 `WriteProposal` 的隐藏字段中。交给模型时只能调用 `public_view()`，不得序列化、记录或发送审批凭证。
- 人工审批界面可用 `approval_binding()` 取得 `confirmationId`、预览哈希和有效期；这组非秘密标识用于把批准人、计划版本与 ThreshCore 审计记录关联起来。
- 人工批准事件、哈希链审计、经批准后确认执行、AIOS SDK 注册和 DAG 尚未接入。

## 配置

使用 Python 3.10 或 3.11，在部署主机配置：

```text
THRESHCORE_BASE_URL=https://threshcore.example/award-log
THRESHCORE_SESSION_COOKIE=<由登录适配器安全注入，不写入仓库>
THRESHCORE_TIMEOUT_SECONDS=15
```

`THRESHCORE_BASE_URL` 必须包含真实 context-path，并指向管理端口。远程地址强制 HTTPS；明文 HTTP 只允许回环地址用于本机开发。项目 API Key 目前是只读能力，不能假设它能执行 POST 写操作。密钥通过环境安全注入，不写进命令历史、日志或 Git。

## 接口边界

```python
from adapter import ThreshCoreClient

client = ThreshCoreClient.from_env()
tools = client.list_tools()
observation = client.invoke_read(
    "DiskTool",
    {"operation": "usage"},
    operation="usage",
)
proposal = client.propose_write(
    "CleanTempTool",
    {"path": "/srv/threshcore-demo/candidates", "dryRun": False},
)
agent_view = proposal.public_view()
```

调用提案方法只会得到人工审批材料和私有令牌，不会执行写操作。`agent_view` 经过凭证字段移除，可以用于给智能体展示预览；真正的人工认证、审批事件持久化和执行释放器会在下一阶段实现。
