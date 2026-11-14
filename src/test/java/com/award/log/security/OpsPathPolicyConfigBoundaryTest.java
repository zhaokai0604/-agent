package com.award.log.security;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.award.log.config.AgentOpsProperties;
import java.util.List;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

/** 配置检查路径白名单：目录型前缀按目录边界匹配，文件/词干前缀保持原语义。 */
class OpsPathPolicyConfigBoundaryTest {

    private OpsPathPolicy policy;

    @BeforeEach
    void setUp() {
        Assumptions.assumeFalse(System.getProperty("os.name", "").toLowerCase().contains("win"));
        AgentOpsProperties props = new AgentOpsProperties();
        AgentOpsProperties.Paths paths = new AgentOpsProperties.Paths();
        paths.setConfigPrefixes(List.of("/etc/nginx/", "/etc/crontab", "/etc/cron.", "/etc/my.cnf"));
        paths.setDeniedSubstrings(List.of("/etc/shadow"));
        props.setPaths(paths);
        policy = new OpsPathPolicy(props);
        ReflectionTestUtils.setField(policy, "logCollectorFilePath", "");
        policy.applyFrom(paths);
    }

    @Test
    void directoryPrefixRespectsBoundary() {
        assertTrue(policy.isAllowedConfigCheckPath("/etc/nginx/nginx.conf"));
        assertTrue(policy.isAllowedConfigCheckPath("/etc/nginx/conf.d/a.conf"));
        assertFalse(policy.isAllowedConfigCheckPath("/etc/nginxevil/x.conf"));
        assertFalse(policy.isAllowedConfigCheckPath("/etc/nginx-old/x.conf"));
    }

    @Test
    void fileAndStemPrefixesKeepStartsWithSemantics() {
        assertTrue(policy.isAllowedConfigCheckPath("/etc/crontab"));
        assertTrue(policy.isAllowedConfigCheckPath("/etc/cron.d/job"));
        assertTrue(policy.isAllowedConfigCheckPath("/etc/cron.daily/logrotate"));
        assertTrue(policy.isAllowedConfigCheckPath("/etc/my.cnf"));
        assertTrue(policy.isAllowedConfigCheckPath("/etc/my.cnf.d/x.cnf"));
    }

    @Test
    void traversalAndDeniedStillRejected() {
        assertFalse(policy.isAllowedConfigCheckPath("/etc/nginx/../shadow"));
        assertFalse(policy.isAllowedConfigCheckPath("/etc/shadow"));
        assertFalse(policy.isAllowedConfigCheckPath("/tmp/x.conf"));
    }
}
