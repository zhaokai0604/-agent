package com.award.log.integration;

import com.award.log.agent.team.TeamRunStore;
import com.award.log.agent.team.TeamDataPolicy;
import com.award.log.agent.team.TeamRoleModel;
import com.award.log.agent.team.TeamToolGateway;
import com.award.log.agent.skill.SkillCatalogLoader;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;
import static com.award.log.agent.team.TeamProtocol.*;
import static org.awaitility.Awaitility.await;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

class TeamConsiliumIntegrationTest extends IntegrationTestBase {
    private static final String REMOTE_ID = "9799e8f02824457d8adb8e566ff61d0d";
    private static final HttpServer CONSILIUM = server();
    private static final AtomicInteger STARTS = new AtomicInteger();
    private static volatile int startStatus;
    private static volatile String requestBody;
    private static volatile String snapshot;

    @Autowired MockMvc mvc;
    @Autowired JdbcTemplate jdbc;
    @Autowired TeamRunStore runs;
    @Autowired ObjectMapper json;
    @Autowired TeamDataPolicy data;
    @Autowired SkillCatalogLoader skills;
    @MockBean TeamRoleModel model;
    @MockBean TeamToolGateway tools;
    private MockHttpSession owner;
    private int ownerId;

    @DynamicPropertySource
    static void configure(DynamicPropertyRegistry props) {
        props.add("agent.teams.consilium.url", () -> "http://127.0.0.1:" + CONSILIUM.getAddress().getPort());
        props.add("agent.teams.consilium.allowed-units", () -> "fixture.service");
    }

    @BeforeEach void prepare() throws Exception {
        var user = login(1);
        owner = user.session();
        ownerId = user.id();
        STARTS.set(0);
        requestBody = null;
        startStatus = 202;
        snapshot = """
                {"run_id":"%s","source":"live","status":"running","report":null,"events":[]}
                """.formatted(REMOTE_ID);
    }

    @AfterAll static void stop() { CONSILIUM.stop(0); }

    @Test void handsOffEvidenceAndRequiresApprovalBeforeExecution() throws Exception {
        String task = planningTask();
        var proposed = restartPlan("fixture");
        stubPlanning(proposed);
        int revision = runs.get(task).revision();
        requestPlan(task,revision,"another-run").andExpect(status().isConflict());
        requestPlan(task,revision,REMOTE_ID).andExpect(status().isOk());
        await().atMost(Duration.ofSeconds(6)).until(() -> "WAITING_APPROVAL".equals(runs.get(task).state()));
        requestPlan(task,revision,REMOTE_ID).andExpect(status().isConflict());
        verify(tools,never()).execute(any(),any(),anyMap());
        assertTrue(runs.events(task).stream().anyMatch(event ->
                "CONSILIUM_HANDOFF".equals(event.get("kind")) && event.get("payload").toString().contains(REMOTE_ID)));
        verify(model).call(eq("PLANNER"),argThat(input -> input instanceof Map<?,?> map
                && map.get("consiliumEvidence") instanceof com.award.log.agent.team.TeamConsiliumDiagnosis.Handoff handoff
                && handoff.evidenceRefs().equals(List.of("E3"))),any());

        var plan = runs.get(task);
        var staleApproval = post("/api/agent-teams/" + task + "/approve").contentType("application/json")
                .content(data.encode(Map.of("revision",revision,"planHash",plan.planHash(),"confirmCode","确认执行")));
        mvc.perform(IntegrationTestSupport.withSession(staleApproval,owner)).andExpect(status().isConflict());
        verify(tools,never()).execute(any(),any(),anyMap());

        var approval = post("/api/agent-teams/" + task + "/approve").contentType("application/json")
                .content(data.encode(Map.of("revision",plan.revision(),"planHash",plan.planHash(),"confirmCode","确认执行")));
        mvc.perform(IntegrationTestSupport.withSession(approval,owner)).andExpect(status().isOk());
        await().atMost(Duration.ofSeconds(6)).until(() -> "COMPLETED".equals(runs.get(task).state()));
        verify(tools).execute(any(),eq(proposed.steps().get(0)),anyMap());
        verify(tools).observe(any(),eq(proposed.verification().get(0)),eq("post-1"));
    }

    @Test void blocksAPlanThatWritesToAnotherService() throws Exception {
        String task = planningTask();
        stubPlanning(restartPlan("another"));
        requestPlan(task,runs.get(task).revision(),REMOTE_ID).andExpect(status().isOk());
        await().atMost(Duration.ofSeconds(6)).until(() -> "ROLE_OR_TOOL_CONTRACT_INVALID".equals(runs.get(task).error()));
        verify(tools,never()).prepare(any(),any());
        verify(tools,never()).execute(any(),any(),anyMap());
    }

    @Test void leavesUnresolvedDiagnosisInReview() throws Exception {
        String task = planningTask(completed(false).replace("\"needs_human_review\":false","\"needs_human_review\":true"));
        requestPlan(task,runs.get(task).revision(),REMOTE_ID).andExpect(status().isConflict());
        assertEquals("NEEDS_HUMAN",runs.get(task).state());
        verifyNoInteractions(model,tools);
    }

    private String planningTask() throws Exception {
        return planningTask(completed(false));
    }

    private String planningTask(String report) throws Exception {
        String id=UUID.randomUUID().toString();
        var skill=skills.find("service-restart");
        var run=runs.create(id,ownerId,UUID.randomUUID().toString(),"Investigate fixture",skill.id(),
                String.valueOf(skills.status().get("catalogFingerprint")),data.encode(skill),
                data.encode(List.of(new Probe("ServiceRestartTool",Map.of("serviceName","fixture")))));
        runs.pause(id,run.execution(),"NEEDS_HUMAN","DIAGNOSIS_NEEDS_EVIDENCE");
        start(id,owner).andExpect(jsonPath("$.data.status").value("RUNNING"));
        snapshot=report;
        read(id,owner).andExpect(jsonPath("$.data.status").value("COMPLETED"));
        return id;
    }

    private Plan restartPlan(String unit) {
        return new Plan("Recover service",List.of(new Step("ServiceRestartTool",Map.of("serviceName",unit),"active")),
                List.of(new Probe("SystemdTool",Map.of("operation","status","serviceName","fixture.service"))),List.of("stop on mismatch"));
    }

    private void stubPlanning(Plan plan) {
        when(tools.writes(any())).thenAnswer(call -> "ServiceRestartTool".equals(((Probe)call.getArgument(0)).tool()));
        when(tools.observe(any(),any(),anyString())).thenAnswer(call ->
                new Evidence(call.getArgument(2),((Probe)call.getArgument(1)).tool(),"fixture observation"));
        when(tools.prepare(any(),any())).thenReturn(new TeamToolGateway.Prepared(
                plan,List.of(Map.of("success",true)),List.of(Map.of()),System.currentTimeMillis()+60000));
        when(tools.resources(any())).thenReturn(Set.of("fixture"));
        when(tools.execute(any(),any(),anyMap())).thenReturn(Map.of("success",true,"verifyOutcome","VERIFIED"));
        when(model.call(anyString(),any(),any())).thenAnswer(call -> new ModelReply(data.encode(switch ((String)call.getArgument(0)) {
            case "DIAGNOSIS" -> new Diagnosis("Corroborated",List.of("pre-1","pre-2"),false);
            case "PLANNER" -> plan;
            case "VERIFIER" -> new Verification("Service active",List.of("post-1"),"VERIFIED");
            default -> throw new AssertionError();
        }),"fixture",1));
    }

    private org.springframework.test.web.servlet.ResultActions requestPlan(String task,int revision,String diagnosticRunId) throws Exception {
        var request=post("/api/agent-teams/" + task + "/consilium/plan").contentType("application/json")
                .content(data.encode(Map.of("revision",revision,"diagnosticRunId",diagnosticRunId)));
        return mvc.perform(IntegrationTestSupport.withSession(request,owner));
    }

    @Test void bindsTheApprovedUnitAndPersistsTheAuditAfterRefresh() throws Exception {
        String task = task("fixture");
        start(task, owner).andExpect(jsonPath("$.data.status").value("RUNNING"));
        start(task, owner).andExpect(jsonPath("$.data.status").value("RUNNING"));
        assertEquals(1, STARTS.get());
        var request = json.readTree(requestBody);
        assertEquals("fixture.service", request.path("diagnosis").path("target_unit").asText());
        assertEquals("service", request.path("diagnosis").path("domains").get(0).asText());
        snapshot = completed(false);
        read(task, owner).andExpect(jsonPath("$.data.status").value("COMPLETED"))
                .andExpect(jsonPath("$.data.audit.report.final.evidence_refs[0]").value("E3"))
                .andExpect(jsonPath("$.data.audit.events[0].evidence.id").value("E3"))
                .andExpect(jsonPath("$.data.audit.report.final.proposed_plan").doesNotExist())
                .andExpect(jsonPath("$.data.audit.events[0].evidence.facts.authorization").value("[REDACTED]"));
        snapshot = "";
        read(task, owner).andExpect(jsonPath("$.data.status").value("COMPLETED"));
    }

    @Test void rejectsOutOfScopeUnitsAndOtherUsers() throws Exception {
        String approved = task("fixture");
        String otherUnit = task("other");
        var stranger = login(0).session();
        mvc.perform(get("/api/agent-teams/" + approved).param("diagnosis", "consilium").session(stranger))
                .andExpect(status().isNotFound());
        int denied = mvc.perform(IntegrationTestSupport.withSession(
                post("/api/agent-teams/" + approved + "/consilium"), stranger)).andReturn().getResponse().getStatus();
        assertTrue(denied == 403 || denied == 404, "Access must be denied by role or ownership");
        mvc.perform(IntegrationTestSupport.withSession(post("/api/agent-teams/" + otherUnit + "/consilium"), owner))
                .andExpect(status().isUnprocessableEntity());
        assertEquals(0, STARTS.get());
    }

    @Test void handlesUpstreamFailureBusyTimeoutAndCancellation() throws Exception {
        String task = task("fixture");
        startStatus = 503;
        start(task, owner).andExpect(jsonPath("$.data.status").value("UNAVAILABLE"));
        startStatus = 409;
        start(task, owner).andExpect(jsonPath("$.data.status").value("BUSY"));
        startStatus = 202;
        start(task, owner).andExpect(jsonPath("$.data.status").value("RUNNING"));
        jdbc.update("UPDATE ops_team_consilium_diagnosis SET started_at=? WHERE team_run_id=?",
                java.sql.Timestamp.from(java.time.Instant.now().minusSeconds(151)), task);
        read(task, owner).andExpect(jsonPath("$.data.status").value("TIMED_OUT"));
        start(task, owner).andExpect(jsonPath("$.data.status").value("RUNNING"));
        mvc.perform(IntegrationTestSupport.withSession(post("/api/agent-teams/" + task + "/consilium/cancel"), owner))
                .andExpect(status().isOk()).andExpect(jsonPath("$.data.status").value("CANCELLED"));
        snapshot = completed(false);
        read(task, owner).andExpect(jsonPath("$.data.status").value("CANCELLED"))
                .andExpect(jsonPath("$.data.audit").isEmpty());
    }

    @Test void refusesResultsFromWriteEnabledRuntime() throws Exception {
        String task = task("fixture");
        start(task, owner).andExpect(jsonPath("$.data.status").value("RUNNING"));
        snapshot = completed(true);
        read(task, owner).andExpect(jsonPath("$.data.status").value("FAILED"))
                .andExpect(jsonPath("$.data.audit").isEmpty());
    }

    private org.springframework.test.web.servlet.ResultActions start(String task, MockHttpSession session) throws Exception {
        return mvc.perform(IntegrationTestSupport.withSession(post("/api/agent-teams/" + task + "/consilium"), session))
                .andExpect(status().isOk());
    }

    private org.springframework.test.web.servlet.ResultActions read(String task, MockHttpSession session) throws Exception {
        return mvc.perform(get("/api/agent-teams/" + task).param("diagnosis", "consilium").session(session))
                .andExpect(status().isOk());
    }

    private String task(String service) {
        String task = UUID.randomUUID().toString();
        runs.create(task, ownerId, UUID.randomUUID().toString(), "Investigate fixture", "service-restart", "test", "{}",
                """
                [{"tool":"ServiceRestartTool","parameters":{"serviceName":"%s"}}]
                """.formatted(service));
        return task;
    }

    private record TestUser(int id, MockHttpSession session) {}

    private TestUser login(int role) throws Exception {
        String name = "it_" + UUID.randomUUID().toString().replace("-", "");
        String password = "TestPass123!";
        jdbc.update("INSERT INTO sys_user (username,password,role) VALUES (?,?,?)",
                name, new BCryptPasswordEncoder().encode(password), role);
        var result = mvc.perform(IntegrationTestSupport.withSession(post("/admin/user/login")
                        .with(request -> { request.setRemoteAddr("test-" + name); return request; })
                        .contentType("application/json")
                        .content(json.writeValueAsString(java.util.Map.of("username", name, "password", password))),
                new MockHttpSession())).andExpect(status().isOk()).andExpect(jsonPath("$.code").value(200)).andReturn();
        int id = jdbc.queryForObject("SELECT user_id FROM sys_user WHERE username=?", Integer.class, name);
        return new TestUser(id, (MockHttpSession) result.getRequest().getSession(false));
    }

    private String completed(boolean writeEnabled) {
        return """
               {"run_id":"%s","source":"live","status":"passed","report":{"kernel":{"write_enabled":%s,"role_acl_enabled":true},
               "final":{"observed_target":{"unit":"fixture.service","status":"failed"},"write_authorized":false,
               "cause_status":"supported","needs_human_review":false,
               "summary":"Parent path is a file","evidence_refs":["E3"],"proposed_plan":"not imported"}},
               "events":[{"event":"EVIDENCE","evidence":{"id":"E3","facts":{"errno":20,"authorization":"sensitive"}}}]}
               """.formatted(REMOTE_ID, writeEnabled);
    }

    private static HttpServer server() {
        try {
            HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
            server.createContext("/api/runs", exchange -> {
                try (exchange) {
                    if (exchange.getRequestHeaders().containsKey("Upgrade")) {
                        exchange.sendResponseHeaders(400, -1);
                        return;
                    }
                    boolean start = "POST".equals(exchange.getRequestMethod());
                    if (start) {
                        STARTS.incrementAndGet();
                        requestBody = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
                    }
                    byte[] body = (start ? "{\"run_id\":\"" + REMOTE_ID + "\"}" : snapshot)
                            .getBytes(StandardCharsets.UTF_8);
                    exchange.getResponseHeaders().add("Content-Type", "application/json");
                    exchange.sendResponseHeaders(start ? startStatus : 200, body.length);
                    exchange.getResponseBody().write(body);
                }
            });
            server.start();
            return server;
        } catch (IOException ex) {
            throw new IllegalStateException(ex);
        }
    }
}
