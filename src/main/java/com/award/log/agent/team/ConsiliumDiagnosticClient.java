package com.award.log.agent.team;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.net.Proxy;
import java.net.ProxySelector;
import java.net.SocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.Map;

@Component
class ConsiliumDiagnosticClient {
    private static final int RESPONSE_LIMIT = 512 * 1024;
    private final HttpClient http = HttpClient.newBuilder().version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(2))
            .proxy(new ProxySelector() {
                @Override public List<Proxy> select(URI uri) { return List.of(Proxy.NO_PROXY); }
                @Override public void connectFailed(URI uri, SocketAddress address, IOException error) { }
            }).build();
    private final ObjectMapper json;
    private final URI endpoint;

    ConsiliumDiagnosticClient(ObjectMapper json, @Value("${agent.teams.consilium.url:}") String url) {
        this.json = json;
        endpoint = url.isBlank() ? null : URI.create(url.strip());
        if (endpoint != null && (!"http".equals(endpoint.getScheme())
                || !List.of("127.0.0.1", "localhost").contains(String.valueOf(endpoint.getHost()))
                || endpoint.getPort() < 1 || endpoint.getPort() > 65535 || endpoint.getRawUserInfo() != null
                || !endpoint.getRawPath().isEmpty() && !"/".equals(endpoint.getRawPath())
                || endpoint.getRawQuery() != null || endpoint.getRawFragment() != null)) {
            throw new IllegalArgumentException("Consilium requires a loopback HTTP origin with an explicit port");
        }
    }

    boolean enabled() { return endpoint != null; }

    String start(String unit) throws IOException, InterruptedException {
        var request = Map.of("scenario_id", "live", "diagnosis",
                Map.of("target_unit", unit, "domains", List.of("service"), "time_seconds", 120));
        var response = send(request("/api/runs")
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(json.writeValueAsString(request))).build());
        String id = response.path("run_id").asText();
        if (!validRunId(id)) throw new IOException("Invalid Consilium run identifier");
        return id;
    }

    JsonNode get(String id) throws IOException, InterruptedException {
        if (!validRunId(id)) throw new IOException("Invalid Consilium run identifier");
        JsonNode response = send(request("/api/runs/" + id).GET().build());
        if (!id.equals(response.path("run_id").asText()) || !"live".equals(response.path("source").asText())) {
            throw new IOException("Unexpected Consilium run");
        }
        return response;
    }

    private boolean validRunId(String id) { return id.matches("[0-9a-f]{32}"); }

    private HttpRequest.Builder request(String path) {
        return HttpRequest.newBuilder(endpoint.resolve(path)).timeout(Duration.ofSeconds(4))
                .header("Accept", "application/json");
    }

    private JsonNode send(HttpRequest request) throws IOException, InterruptedException {
        var response = http.send(request, HttpResponse.BodyHandlers.ofByteArray());
        if (response.statusCode() == 409) throw new Busy();
        if (response.statusCode() != 200 && response.statusCode() != 202) {
            throw new IOException("Consilium HTTP " + response.statusCode());
        }
        if (response.body().length > RESPONSE_LIMIT) throw new IOException("Consilium response exceeds the size limit");
        JsonNode body = json.readTree(new String(response.body(), StandardCharsets.UTF_8));
        if (body == null || !body.isObject()) throw new IOException("Invalid Consilium response");
        return body;
    }

    static class Busy extends IOException { }
}
