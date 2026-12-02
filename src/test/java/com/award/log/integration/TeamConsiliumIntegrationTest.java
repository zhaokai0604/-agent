package com.award.log.integration;

import com.award.log.agent.team.TeamRunStore;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;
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
               "final":{"observed_target":{"unit":"fixture.service"},"write_authorized":false,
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
