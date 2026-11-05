package db.migration;

import com.award.log.migration.MigrationSupport;
import org.flywaydb.core.api.migration.BaseJavaMigration;
import org.flywaydb.core.api.migration.Context;
import java.sql.Connection;
import java.sql.SQLException;

/** Align the FK-free runtime key to the existing task key without rewriting V1-V7. */
public class V8__Align_log_task_id_collation extends BaseJavaMigration {
    @Override public Integer getChecksum() { return MigrationSupport.checksum(getClass()); }

    @Override public void migrate(Context context) throws Exception {
        Connection connection = context.getConnection();
        if (MigrationSupport.h2(connection)) return;
        String[] source = column(connection, "log_analysis_task");
        String[] target = column(connection, "log_task_runtime");
        if (source[0].equals(target[0]) && source[1].equals(target[1])) return;
        // Identifiers come only from server metadata; still validate before using DDL.
        if (!source[0].matches("[A-Za-z0-9_]+") || !source[1].matches("[A-Za-z0-9_]+")) {
            throw new SQLException("Unexpected task_id charset/collation metadata");
        }
        try (var statement = connection.createStatement()) {
            statement.execute("ALTER TABLE log_task_runtime MODIFY COLUMN task_id VARCHAR(64) "
                    + "CHARACTER SET " + source[0] + " COLLATE " + source[1] + " NOT NULL");
        }
    }

    private String[] column(Connection connection, String table) throws SQLException {
        try (var statement = connection.prepareStatement(
                "SELECT CHARACTER_SET_NAME,COLLATION_NAME,DATA_TYPE,CHARACTER_MAXIMUM_LENGTH "
                + "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() "
                + "AND TABLE_NAME=? AND COLUMN_NAME='task_id'")) {
            statement.setString(1, table);
            try (var result = statement.executeQuery()) {
                if (!result.next() || !"varchar".equalsIgnoreCase(result.getString(3)) || result.getLong(4) != 64) {
                    throw new SQLException("Expected " + table + ".task_id VARCHAR(64); refusing implicit conversion");
                }
                return new String[]{result.getString(1), result.getString(2)};
            }
        }
    }
}
