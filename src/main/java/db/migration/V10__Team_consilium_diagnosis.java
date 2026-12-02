package db.migration;

import com.award.log.migration.MigrationSupport;
import org.flywaydb.core.api.migration.BaseJavaMigration;
import org.flywaydb.core.api.migration.Context;

public class V10__Team_consilium_diagnosis extends BaseJavaMigration {
    private static final String SCRIPT = "db/changes/consilium-diagnosis.sql";

    @Override public Integer getChecksum() { return MigrationSupport.checksum(getClass(), SCRIPT); }
    @Override public void migrate(Context context) { MigrationSupport.script(context.getConnection(), SCRIPT); }
}
