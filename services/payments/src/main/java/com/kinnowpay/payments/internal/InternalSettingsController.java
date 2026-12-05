package com.kinnowpay.payments.internal;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Map;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * The runtime settings over HTTP:
 * GET /internal/settings (the current values), PATCH (change some), DELETE (all back to defaults).
 *
 * <p>Internal only (PROJECT.md D49): the port is not published and the gateway does not route
 * here, and every call must carry the X-Internal-Token header matching INTERNAL_TOKEN. With no
 * INTERNAL_TOKEN set, everything is refused. The OpenTelemetry Collector drops these requests'
 * spans and metric points, and nothing here logs.
 */
@RestController
@RequestMapping("/internal/settings")
public class InternalSettingsController {

    private final RuntimeSettings settings;
    private final byte[] token;

    public InternalSettingsController(RuntimeSettings settings, @Value("${internal.token:}") String token) {
        this.settings = settings;
        this.token = token.getBytes(StandardCharsets.UTF_8);
    }

    @GetMapping
    public ResponseEntity<Map<String, Object>> read(@RequestHeader(name = "X-Internal-Token", required = false) String given) {
        if (!allowed(given)) {
            return ResponseEntity.status(HttpStatus.FORBIDDEN).build();
        }
        return ResponseEntity.ok(settings.all());
    }

    @PatchMapping
    public ResponseEntity<Map<String, Object>> change(
            @RequestHeader(name = "X-Internal-Token", required = false) String given,
            @RequestBody Map<String, Object> changes) {
        if (!allowed(given)) {
            return ResponseEntity.status(HttpStatus.FORBIDDEN).build();
        }
        try {
            settings.change(changes);
        } catch (IllegalArgumentException refused) {
            return ResponseEntity.badRequest().body(Map.of("detail", refused.getMessage()));
        }
        return ResponseEntity.ok(settings.all());
    }

    @DeleteMapping
    public ResponseEntity<Map<String, Object>> reset(@RequestHeader(name = "X-Internal-Token", required = false) String given) {
        if (!allowed(given)) {
            return ResponseEntity.status(HttpStatus.FORBIDDEN).build();
        }
        settings.reset();
        return ResponseEntity.ok(settings.all());
    }

    /** isEqual takes the same time however much matches, so timing gives nothing away. */
    private boolean allowed(String given) {
        return token.length > 0
                && given != null
                && MessageDigest.isEqual(token, given.getBytes(StandardCharsets.UTF_8));
    }
}
