package com.award.log.controller;

import com.award.log.governance.OpsExecutionPipeline;
import com.award.log.mcp.McpToolCatalog;
import com.award.log.security.HttpAuditSubject;
import com.award.log.service.mcp.McpSecurityService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import java.util.LinkedHashMap;
import java.util.Map;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class McpProposeControllerTest {
    private OpsExecutionPipeline pipeline;
    private McpExecuteController controller;

    @BeforeEach void setup() {
        pipeline = mock(OpsExecutionPipeline.class);
        var subject = mock(HttpAuditSubject.class);
        when(subject.currentOperatorId()).thenReturn("fixture-owner");
        controller = new McpExecuteController(mock(McpToolCatalog.class), mock(McpSecurityService.class), subject, pipeline);
    }

    private OpsExecutionPipeline.PipelineResult result(Map<String,Object> body, String preview) {
        return new OpsExecutionPipeline.PipelineResult(new LinkedHashMap<>(body), "fixture-trace", 0,
                "CleanTempTool", null, "fixture-fingerprint", preview);
    }

    private Map<String,Object> request() {
        return Map.of("toolName", "CleanTempTool", "parameters", Map.of("path", "/tmp/fixture", "dryRun", false),
                "userMessage", "fixture proposal", "sessionId", "fixture-session");
    }

    @Test void readOnlyToolNeverReachesPipeline() {
        assertEquals(false, controller.proposeTool(Map.of("toolName", "DiskTool")).get("success"));
        verifyNoInteractions(pipeline);
    }

    @Test void failedPreviewCannotIssueProposal() {
        when(pipeline.preview(anyString(), anyMap(), anyString(), anyString()))
                .thenReturn(result(Map.of("success", false, "error", "denied"), ""));
        assertEquals(false, controller.proposeTool(request()).get("success"));
        verify(pipeline).preview(eq("CleanTempTool"), anyMap(), eq("fixture proposal"), eq("fixture-owner"));
        verifyNoMoreInteractions(pipeline);
    }

    @Test void validProposalUsesPreviewThenOwnerBoundProposalAndNeverExecutes() {
        when(pipeline.preview(anyString(), anyMap(), anyString(), anyString()))
                .thenReturn(result(Map.of("success", true), "fixture-preview"));
        when(pipeline.propose(anyString(), anyMap(), anyString(), anyString(), anyString(), anyString()))
                .thenReturn(result(Map.of("needConfirm", true, "confirmationId", "fixture-id",
                    "capabilityToken", "fixture-cap", "confirmToken", "fixture-confirm",
                    "dryRunPreviewHash", "fixture-hash", "expiresAtMs", 123L), "fixture-preview"));
        var body = controller.proposeTool(request());
        assertEquals(true, body.get("success"));
        assertEquals(true, body.get("needConfirm"));
        assertEquals("approval", body.get("phase"));
        assertTrue(body.containsKey("approvalTicket"));
        assertEquals("", body.get("capabilityToken")); // shared envelope has an empty compatibility field
        var order = inOrder(pipeline);
        order.verify(pipeline).preview(eq("CleanTempTool"), anyMap(), eq("fixture proposal"), eq("fixture-owner"));
        order.verify(pipeline).propose(eq("CleanTempTool"), anyMap(), eq("fixture proposal"),
                eq("fixture-owner"), eq("fixture-preview"), eq("fixture-session"));
        verifyNoMoreInteractions(pipeline);
    }

    @Test void incompleteCredentialsFailClosed() {
        when(pipeline.preview(anyString(), anyMap(), anyString(), anyString()))
                .thenReturn(result(Map.of("success", true), "fixture-preview"));
        when(pipeline.propose(anyString(), anyMap(), anyString(), anyString(), anyString(), anyString()))
                .thenReturn(result(Map.of("needConfirm", true), "fixture-preview"));
        var body = controller.proposeTool(request());
        assertEquals(false, body.get("success"));
        assertFalse(body.containsKey("approvalTicket"));
        verify(pipeline, never()).executeDirect(anyString(), anyMap(), anyString(), anyString());
        verify(pipeline, never()).executeConfirmed(anyString(), anyString(), anyString(), anyString(), anyString(), anyString());
    }
}
