package com.award.log.agent.team;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

import java.io.IOException;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import java.util.stream.Collectors;

@Service
public class TeamConsiliumDiagnosis {
    private static final Set<String> RETRYABLE = Set.of("UNAVAILABLE", "BUSY", "TIMED_OUT", "CANCELLED", "FAILED");
    private static final Set<String> ACTIVE = Set.of("STARTING", "RUNNING");
    private final JdbcTemplate jdbc;
    private final TeamDataPolicy data;
    private final ConsiliumDiagnosticClient client;
    private final Set<String> allowedUnits;

    public record View(boolean enabled, String targetUnit, String status, JsonNode audit) {}
    public record Handoff(String runId, String targetUnit, String summary, List<String> evidenceRefs,
                          List<JsonNode> evidence) {}
    private record Attempt(String id, String unit, String remoteId, String state, Instant started, String audit) {}

    TeamConsiliumDiagnosis(JdbcTemplate jdbc, TeamDataPolicy data, ConsiliumDiagnosticClient client,
                           @Value("${agent.teams.consilium.allowed-units:}") String units) {
        this.jdbc = jdbc;
        this.data = data;
        this.client = client;
        allowedUnits = Arrays.stream(units.split(",")).map(String::strip).filter(s -> !s.isEmpty())
                .map(value -> {
                    String unit = unitName(value);
                    if (unit == null) throw new IllegalArgumentException("Invalid Consilium allowed unit");
                    return unit;
                }).collect(Collectors.toUnmodifiableSet());
    }

    public View get(TeamRunStore.Run run) {
        Attempt current = find(run.id());
        if (current == null || !ACTIVE.contains(current.state())) return view(run, current);
        if (!Objects.equals(current.unit(), target(run))) {
            transition(run.id(), current, "CANCELLED", current.remoteId(), null);
        } else if ("STARTING".equals(current.state())) {
            if (expired(current, 20)) transition(run.id(), current, "TIMED_OUT", null, null);
        } else {
            refresh(run.id(), current);
        }
        return view(run, find(run.id()));
    }

    public View start(TeamRunStore.Run run) {
        String target = target(run);
        if (target == null) throw new ResponseStatusException(HttpStatus.UNPROCESSABLE_ENTITY,
                "任务需要一个已授权的 Linux 服务诊断目标");
        Attempt previous = find(run.id());
        if (previous != null && !RETRYABLE.contains(previous.state())) return view(run, previous);

        String attempt = UUID.randomUUID().toString();
        Timestamp now = Timestamp.from(Instant.now());
        if (previous == null) {
            try {
                jdbc.update("INSERT INTO ops_team_consilium_diagnosis "
                                + "(team_run_id,attempt_id,target_unit,state,started_at,updated_at) VALUES (?,?,?,'STARTING',?,?)",
                        run.id(), attempt, target, now, now);
            } catch (DuplicateKeyException ex) {
                return view(run, find(run.id()));
            }
        } else if (jdbc.update("UPDATE ops_team_consilium_diagnosis SET attempt_id=?,target_unit=?,"
                        + "remote_run_id=NULL,state='STARTING',started_at=?,updated_at=?,audit_json=NULL "
                        + "WHERE team_run_id=? AND attempt_id=? AND state=?",
                attempt, target, now, now, run.id(), previous.id(), previous.state()) != 1) {
            return view(run, find(run.id()));
        }

        var started = new Attempt(attempt, target, null, "STARTING", now.toInstant(), null);
        try {
            transition(run.id(), started, "RUNNING", client.start(target), null);
        } catch (ConsiliumDiagnosticClient.Busy ex) {
            transition(run.id(), started, "BUSY", null, null);
        } catch (IOException ex) {
            transition(run.id(), started, "UNAVAILABLE", null, null);
        } catch (InterruptedException ex) {
            Thread.currentThread().interrupt();
            transition(run.id(), started, "UNAVAILABLE", null, null);
        }
        return view(run, find(run.id()));
    }

    public View cancel(TeamRunStore.Run run) {
        Attempt current = find(run.id());
        if (current != null && ACTIVE.contains(current.state())) {
            transition(run.id(), current, "CANCELLED", current.remoteId(), null);
            Attempt latest = find(run.id());
            if (latest != null && latest.id().equals(current.id()) && ACTIVE.contains(latest.state())) {
                transition(run.id(), latest, "CANCELLED", latest.remoteId(), null);
            }
        }
        return view(run, find(run.id()));
    }

    public Handoff handoff(TeamRunStore.Run run, String diagnosticRunId) {
        Attempt current = find(run.id());
        if (diagnosticRunId == null || !"service-restart".equals(run.skillId()) || current == null
                || !"COMPLETED".equals(current.state()) || current.audit() == null
                || !Objects.equals(current.unit(), target(run))
                || !Objects.equals(current.remoteId(), diagnosticRunId)) {
            throw new IllegalStateException("Consilium report is not current for this task");
        }
        JsonNode audit = data.tree(current.audit());
        JsonNode result = audit.path("report").path("final");
        String summary = result.path("summary").asText();
        if (!"supported".equals(result.path("cause_status").asText())
                || !"failed".equals(result.path("observed_target").path("status").asText())
                || result.path("needs_human_review").asBoolean(true)
                || summary.isBlank() || result.path("evidence_refs").isEmpty()
                || !validReferences(audit, result)) {
            throw new IllegalStateException("Consilium report does not support a scoped handoff");
        }
        var refs = new ArrayList<String>();
        result.path("evidence_refs").forEach(ref -> refs.add(ref.asText()));
        var evidence = new ArrayList<JsonNode>();
        for (JsonNode event : audit.path("events")) {
            JsonNode item = event.path("evidence");
            if (refs.contains(item.path("id").asText())) evidence.add(item);
        }
        var handoff = new Handoff(current.remoteId(), current.unit(), summary, List.copyOf(refs), List.copyOf(evidence));
        data.bounded(data.safe(handoff), 18000);
        return handoff;
    }

    private void refresh(String runId, Attempt current) {
        try {
            JsonNode snapshot = client.get(current.remoteId());
            switch (snapshot.path("status").asText()) {
                case "running" -> {
                    if (expired(current, 150)) transition(runId, current, "TIMED_OUT", current.remoteId(), null);
                }
                case "passed" -> {
                    JsonNode report = snapshot.path("report");
                    JsonNode result = report.path("final");
                    boolean valid = report.path("kernel").path("write_enabled").isBoolean()
                            && !report.path("kernel").path("write_enabled").asBoolean()
                            && report.path("kernel").path("role_acl_enabled").asBoolean(false)
                            && result.path("write_authorized").isBoolean() && !result.path("write_authorized").asBoolean()
                            && current.unit().equals(result.path("observed_target").path("unit").asText())
                            && validReferences(snapshot, result);
                    transition(runId, current, valid ? "COMPLETED" : "FAILED", current.remoteId(),
                            valid ? audit(snapshot) : null);
                }
                default -> transition(runId, current, "FAILED", current.remoteId(), null);
            }
        } catch (IOException ex) {
            if (expired(current, 150)) transition(runId, current, "TIMED_OUT", current.remoteId(), null);
        } catch (InterruptedException ex) {
            Thread.currentThread().interrupt();
        } catch (IllegalArgumentException ex) {
            transition(runId, current, "FAILED", current.remoteId(), null);
        }
    }

    private boolean validReferences(JsonNode snapshot, JsonNode result) {
        var known = new HashSet<String>();
        for (JsonNode event : snapshot.path("events")) {
            String id = event.path("evidence").path("id").asText();
            if ("EVIDENCE".equals(event.path("event").asText()) && !id.isBlank()) known.add(id);
        }
        JsonNode refs = result.path("evidence_refs");
        if (!refs.isArray()) return false;
        for (JsonNode ref : refs) {
            if (!ref.isTextual() || !known.contains(ref.asText())) return false;
        }
        return true;
    }

    private String audit(JsonNode snapshot) {
        var payload = (ObjectNode) snapshot.deepCopy();
        payload.retain("run_id", "source", "status", "report");
        var report = (ObjectNode) payload.path("report");
        var result = (ObjectNode) report.path("final");
        result.remove("proposed_plan");
        report.retain("kernel", "final", "strategy", "started_at", "finished_at");
        var events = payload.putArray("events");
        for (JsonNode event : snapshot.path("events")) {
            if (List.of("EVIDENCE", "MESSAGE", "START", "SUCCEEDED", "FAILED").contains(event.path("event").asText())) {
                events.add(event);
            }
        }
        return data.safe(payload);
    }

    private Attempt find(String runId) {
        return jdbc.query("SELECT attempt_id,target_unit,remote_run_id,state,started_at,audit_json "
                        + "FROM ops_team_consilium_diagnosis WHERE team_run_id=?",
                (rs, row) -> new Attempt(rs.getString(1), rs.getString(2), rs.getString(3),
                        rs.getString(4), rs.getTimestamp(5).toInstant(), rs.getString(6)), runId)
                .stream().findFirst().orElse(null);
    }

    private void transition(String runId, Attempt current, String state, String remoteId, String audit) {
        jdbc.update("UPDATE ops_team_consilium_diagnosis SET state=?,remote_run_id=?,audit_json=?,updated_at=? "
                        + "WHERE team_run_id=? AND attempt_id=? AND state=?",
                state, remoteId, audit, Timestamp.from(Instant.now()), runId, current.id(), current.state());
    }

    private boolean expired(Attempt attempt, long seconds) {
        return !attempt.started().plusSeconds(seconds).isAfter(Instant.now());
    }

    private View view(TeamRunStore.Run run, Attempt current) {
        String unit = target(run);
        return current == null ? new View(unit != null, unit, "IDLE", null)
                : new View(unit != null, current.unit(), current.state(),
                        current.audit() == null ? null : data.tree(current.audit()));
    }

    private String target(TeamRunStore.Run run) {
        if (!client.enabled() || "CANCELLED".equals(run.state())) return null;
        var units = new HashSet<String>();
        for (JsonNode probe : data.tree(run.probesJson())) {
            if ("ServiceRestartTool".equals(probe.path("tool").asText())) {
                units.add(unitName(probe.path("parameters").path("serviceName").asText()));
            }
        }
        if (units.size() != 1) return null;
        String unit = units.iterator().next();
        return unit != null && allowedUnits.contains(unit) ? unit : null;
    }

    static String unitName(String raw) {
        raw = raw.strip();
        String name = raw.endsWith(".service") ? raw : raw + ".service";
        return name.matches("[A-Za-z0-9][A-Za-z0-9_.@-]{0,118}\\.service") ? name : null;
    }
}
