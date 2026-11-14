package com.award.log.mcp.tools;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.award.log.mcp.AbstractCommandExecutor;
import com.award.log.mcp.MinPrivilegeExecutor;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.concurrent.ExecutorService;
import org.junit.jupiter.api.Test;

/** NetworkTool / PrivilegeTool：选项注入（以 - 开头）与异常字符必须在执行命令前被拒绝。 */
class ToolArgumentInjectionTest {

    private final ObjectMapper mapper = new ObjectMapper();

    @Test
    void networkToolRejectsOptionLikeAndMetacharTargets() throws Exception {
        MinPrivilegeExecutor min = mock(MinPrivilegeExecutor.class);
        NetworkTool tool = new NetworkTool(mock(ExecutorService.class), mapper, min);

        for (String bad : new String[] {"-f", "--help", "-c 1000000 127.0.0.1", "host;id", "a b", "x\"y", "$(id)"}) {
            String out = tool.diagnoseNetwork(bad, "ping", 1);
            assertTrue(out.contains("目标地址格式无效"), "应拒绝: " + bad + " -> " + out);
            String trace = tool.diagnoseNetwork(bad, "traceroute", 1);
            assertTrue(trace.contains("目标地址格式无效"), "应拒绝: " + bad);
        }
        verify(min, never()).executeSafely(anyList());
        verify(min, never()).executeSafely(anyList(), anyLong());
    }

    @Test
    void networkToolAcceptsNormalHostsAndAddresses() {
        assertTrue(NetworkTool.SAFE_HOST.matcher("example.com").matches());
        assertTrue(NetworkTool.SAFE_HOST.matcher("10.0.0.1").matches());
        assertTrue(NetworkTool.SAFE_HOST.matcher("::1").matches());
        assertTrue(NetworkTool.SAFE_HOST.matcher("fe80::1%eth0").matches());
        assertFalse(NetworkTool.SAFE_HOST.matcher("-evil").matches());
    }

    @Test
    void privilegeToolRejectsOptionLikeCommandNames() throws Exception {
        MinPrivilegeExecutor min = mock(MinPrivilegeExecutor.class);
        when(min.executeSafely(anyList()))
                .thenReturn(new AbstractCommandExecutor.CommandResult(true, "agent", null, 0, false));
        PrivilegeTool tool = new PrivilegeTool(
                mock(ExecutorService.class), mapper, min, McpToolsTestFixtures.opsPathPolicy());

        for (String bad : new String[] {"-a", "--version", "ls;id", "ls id", "$(id)"}) {
            JsonNode n = mapper.readTree(tool.checkPrivilege(bad, "execute"));
            assertFalse(n.path("success").asBoolean(true), "应拒绝: " + bad);
        }
        // 只允许 whoami，不得出现 which / where.exe 调用
        verify(min, never()).executeSafely(org.mockito.ArgumentMatchers.argThat(
                (java.util.List<String> c) -> c.contains("which") || c.contains("where.exe")));
    }
}
