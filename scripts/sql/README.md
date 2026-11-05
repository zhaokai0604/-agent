# 手工 SQL 脚本

历史上用于手工修补数据库结构的一次性脚本，不会被应用自动执行（自动迁移在 `src/main/resources/db/`）。

| 文件 | 作用 |
| --- | --- |
| `add_permission_columns.sql` | 给 `sys_permission` 补 `parent_id`、`description`、`update_time` 列（原根目录 `update_schema.sql` 内容与之完全相同，已合并） |
| `fix_alarm_rule.sql` | 重建 `alarm_rule` 表结构。**会先 `DROP TABLE alarm_rule`，已有告警规则数据会丢失** |
| `migrate_decision_feedback.sql` | 为持续学习功能新增决策反馈相关字段 |

执行前先备份数据库，并确认目标库尚未应用对应变更。
