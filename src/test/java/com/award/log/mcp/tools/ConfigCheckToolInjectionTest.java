package com.award.log.mcp.tools;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.List;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;

import com.award.log.util.OsRuntime;

/** checkConfig 路径注入回归：路径必须是纯字面量，且命令以 argv 形式构造（不经 sh -c）。 */
class ConfigCheckToolInjectionTest {

    @Test
    void rejectsShellMetacharactersInPath() {
        Assumptions.assumeFalse(OsRuntime.isWindows());
        String[] bad = {
                "/etc/nginx/x; id",
                "/etc/nginx/x && id",
                "/etc/nginx/x|id",
                "/etc/nginx/$(id)",
                "/etc/nginx/`id`",
                "/etc/nginx/x\nid",
                "/etc/nginx/a b.conf",
                "/etc/nginx/x'y",
                "/etc/nginx/x\"y",
                "/etc/nginx/x>out",
                "etc/nginx/relative.conf",
                "-t",
                ""
        };
        for (String p : bad) {
            assertFalse(ConfigCheckTool.isSafeConfigPathLiteral(p), "应拒绝: " + p);
        }
        assertFalse(ConfigCheckTool.isSafeConfigPathLiteral(null));
    }

    @Test
    void acceptsOrdinaryConfigPaths() {
        Assumptions.assumeFalse(OsRuntime.isWindows());
        assertTrue(ConfigCheckTool.isSafeConfigPathLiteral("/etc/nginx/nginx.conf"));
        assertTrue(ConfigCheckTool.isSafeConfigPathLiteral("/etc/ssh/sshd_config"));
        assertTrue(ConfigCheckTool.isSafeConfigPathLiteral("/etc/systemd/system/my-app@1.service"));
    }

    @Test
    void buildsArgvWithoutShell() {
        assertEquals(List.of("nginx", "-t", "-c", "/etc/nginx/nginx.conf"),
                ConfigCheckTool.buildCheckArgv("nginx", "/etc/nginx/nginx.conf"));
        assertEquals(List.of("sshd", "-t", "-f", "/etc/ssh/sshd_config"),
                ConfigCheckTool.buildCheckArgv("sshd", "/etc/ssh/sshd_config"));
        assertEquals(List.of("crontab", "-l"), ConfigCheckTool.buildCheckArgv("crontab", "/etc/crontab"));
        List<String> generic = ConfigCheckTool.buildCheckArgv("generic", "/etc/redis/redis.conf");
        assertEquals(List.of("sh", "-n", "/etc/redis/redis.conf"), generic);
        assertFalse(generic.contains("-c"), "不得再出现 sh -c");
    }

    @Test
    void detectsConfigType() {
        assertEquals("nginx", ConfigCheckTool.detectConfigType("/etc/nginx/nginx.conf"));
        assertEquals("sshd", ConfigCheckTool.detectConfigType("/etc/ssh/sshd_config"));
        assertEquals("crontab", ConfigCheckTool.detectConfigType("/etc/crontab"));
        assertEquals("shell", ConfigCheckTool.detectConfigType("/etc/logrotate.d/run.sh"));
        assertEquals("generic", ConfigCheckTool.detectConfigType("/etc/redis/redis.conf"));
    }
}
