package com.award.log.security.effect;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.award.log.governance.OpsGovernanceProperties;
import com.award.log.governance.OpsGovernanceService;
import java.util.HashMap;
import java.util.Map;
import org.junit.jupiter.api.Test;

/** 容器 restart/stop：必须进入治理准入，并按 RESTART 参与 PlanEffectGate 的核心重启计数。 */
class ContainerEffectGovernanceTest {

    private final ToolEffectResolver resolver = new ToolEffectResolver();

    @Test
    void dockerWriteKindReadsOperationOrConfirmFlags() {
        assertEquals("restart", ToolOperationPolicy.dockerWriteKind(Map.of("operation", "restart")));
        assertEquals("stop", ToolOperationPolicy.dockerWriteKind(Map.of("op", "STOP")));
        assertEquals("restart", ToolOperationPolicy.dockerWriteKind(Map.of("action", "重启")));
        assertNull(ToolOperationPolicy.dockerWriteKind(Map.of("operation", "inspect")));
        assertNull(ToolOperationPolicy.dockerWriteKind(Map.of("operation", "list")));
        assertNull(ToolOperationPolicy.dockerWriteKind(Map.of()));
        assertNull(ToolOperationPolicy.dockerWriteKind(null));

        Map<String, Object> direct = new HashMap<>();
        direct.put("containerName", "api");
        direct.put("dryRun", true);
        direct.put("confirmRestart", null);
        assertEquals("restart", ToolOperationPolicy.dockerWriteKind(direct));
        Map<String, Object> directStop = new HashMap<>();
        directStop.put("containerName", "api");
        directStop.put("confirmStop", Boolean.TRUE);
        assertEquals("stop", ToolOperationPolicy.dockerWriteKind(directStop));
    }

    @Test
    void containerRestartIsModelledAsRestartNotKill() {
        ToolEffect restart = resolver.resolve("DockerTool",
                Map.of("operation", "restart", "containerName", "api", "dryRun", false, "confirmRestart", true));
        assertEquals(EffectAction.RESTART, restart.action());
        assertTrue(restart.writeEffect());

        ToolEffect stop = resolver.resolve("DockerTool",
                Map.of("operation", "stop", "containerName", "api", "dryRun", false, "confirmStop", true));
        assertEquals(EffectAction.KILL, stop.action());

        assertFalse(resolver.resolve("DockerTool", Map.of("operation", "inspect", "containerName", "api")).writeEffect());
    }

    @Test
    void governanceNowEvaluatesContainerRestartInsteadOfBypassing() {
        OpsGovernanceProperties props = new OpsGovernanceProperties();
        props.setEnabled(true);
        OpsGovernanceService gov = new OpsGovernanceService(props);

        Map<String, Object> step = gov.toGovernanceStep("DockerTool",
                Map.of("operation", "restart", "containerName", "nginx"));
        assertNotNull(step, "容器重启此前直接返回 null（绕过治理）");
        assertEquals("RESTART_SERVICE", step.get("kind"));
        assertEquals("nginx", step.get("serviceName"));

        assertNull(gov.toGovernanceStep("DockerTool", Map.of("operation", "inspect", "containerName", "nginx")));
        assertNull(gov.toGovernanceStep("DockerTool", Map.of("operation", "list")));
    }
}
