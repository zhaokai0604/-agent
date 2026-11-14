package com.award.log.mcp.tools;

import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyLong;

import com.award.log.mcp.MinPrivilegeExecutor;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.concurrent.ExecutorService;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

/** docker restart/stop 的目标准入：受保护容器与允许清单。 */
class DockerToolWriteTargetPolicyTest {

    private DockerTool tool(MinPrivilegeExecutor min) {
        return new DockerTool(mock(ExecutorService.class), new ObjectMapper(), min);
    }

    @Test
    void protectedContainersAreRejectedByDefault() {
        DockerTool t = tool(mock(MinPrivilegeExecutor.class));
        for (String n : new String[] {"mysql", "my-mysql-1", "prod_redis", "postgres-db", "award-log", "threshcore", "etcd0"}) {
            assertNotNull(t.rejectWriteTarget(n), "应受保护: " + n);
        }
        for (String n : new String[] {"api", "web-1", "worker_2", "nginx"}) {
            assertNull(t.rejectWriteTarget(n), "应放行: " + n);
        }
    }

    @Test
    void allowListRestrictsWhenConfigured() {
        DockerTool t = tool(mock(MinPrivilegeExecutor.class));
        ReflectionTestUtils.setField(t, "allowedContainers", "api, Worker");
        assertNull(t.rejectWriteTarget("api"));
        assertNull(t.rejectWriteTarget("worker"));
        assertNotNull(t.rejectWriteTarget("web-1"));
        assertNotNull(t.rejectWriteTarget("mysql"), "受保护优先于允许清单");
    }

    @Test
    void protectedContainerNeverReachesDockerEvenInPreview() throws Exception {
        MinPrivilegeExecutor min = mock(MinPrivilegeExecutor.class);
        DockerTool t = tool(min);

        String restart = t.restartDockerContainer("mysql", false, true);
        String stop = t.stopDockerContainer("redis", false, true);
        String preview = t.restartDockerContainer("mysql", true, null);

        assertTrue(restart.contains("受保护容器"), restart);
        assertTrue(stop.contains("受保护容器"), stop);
        assertTrue(preview.contains("受保护容器"), preview);
        verify(min, never()).executeSafely(anyList());
        verify(min, never()).executeSafely(anyList(), anyLong());
    }
}
