package com.award.log.mcp.tools;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;

import com.award.log.mcp.MinPrivilegeExecutor;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.Optional;
import java.util.concurrent.ExecutorService;
import org.junit.jupiter.api.Test;

/** terminateProcess：不得结束自身/祖先/关键进程，且被拒时绝不下发 kill。 */
class ProcessToolKillGuardTest {

    private final ObjectMapper mapper = new ObjectMapper();

    @Test
    void ownPidAndAncestorsAreRejected() {
        long self = ProcessHandle.current().pid();
        assertNotNull(ProcessTool.rejectKillTarget(self));
        Optional<ProcessHandle> parent = ProcessHandle.current().parent();
        if (parent.isPresent() && parent.get().pid() > 10) {
            assertNotNull(ProcessTool.rejectKillTarget(parent.get().pid()));
        }
        // 一个几乎不可能存在的 PID 不拦截，保持原有行为
        assertNull(ProcessTool.rejectKillTarget(4_000_000L));
    }

    @Test
    void protectedNamesCoverCriticalInfrastructure() {
        for (String n : new String[] {"sshd", "dockerd", "mysqld", "postgres", "systemd", "containerd"}) {
            assertTrue(ProcessTool.PROTECTED_PROCESS_NAMES.contains(n), n);
        }
        assertFalse(ProcessTool.PROTECTED_PROCESS_NAMES.contains("nginx"));
    }

    @Test
    void rejectedTargetNeverReachesKillEvenWhenConfirmed() throws Exception {
        MinPrivilegeExecutor min = mock(MinPrivilegeExecutor.class);
        ProcessTool tool = new ProcessTool(mock(ExecutorService.class), mapper, min);
        int self = (int) ProcessHandle.current().pid();

        JsonNode real = mapper.readTree(tool.terminateProcess(self, "KILL", false, true));
        JsonNode preview = mapper.readTree(tool.terminateProcess(self, "TERM", true, null));

        assertFalse(real.path("success").asBoolean(true), real.toString());
        assertFalse(preview.path("success").asBoolean(true), preview.toString());
        verify(min, never()).executeSafely(anyList());
        verify(min, never()).executeSafely(anyList(), anyLong());
    }
}
