package com.kinnowpay.payments.internal;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.util.Map;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.WebMvcTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.context.annotation.Bean;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;

/** The token check, and what may be changed. Two example settings stand in for real ones. */
@WebMvcTest(controllers = InternalSettingsController.class, properties = "internal.token=test-token")
class InternalSettingsControllerTest {

    @TestConfiguration
    static class ExampleSettings {
        @Bean
        RuntimeSettings settings() {
            return new RuntimeSettings(Map.of("slow_mode", false, "batch_size", 10));
        }
    }

    @Autowired
    private MockMvc mvc;

    @Autowired
    private RuntimeSettings settings;

    @Test
    void readingNeedsTheRightToken() throws Exception {
        mvc.perform(get("/internal/settings")).andExpect(status().isForbidden());
        mvc.perform(get("/internal/settings").header("X-Internal-Token", "wrong")).andExpect(status().isForbidden());
        mvc.perform(get("/internal/settings").header("X-Internal-Token", "test-token"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.slow_mode").value(false))
                .andExpect(jsonPath("$.batch_size").value(10));
    }

    @Test
    void aChangeAppliesAndAResetRestoresTheDefaults() throws Exception {
        mvc.perform(patch("/internal/settings")
                        .header("X-Internal-Token", "test-token")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"slow_mode\": true}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.slow_mode").value(true));
        assertTrue(settings.flag("slow_mode"));

        mvc.perform(delete("/internal/settings").header("X-Internal-Token", "test-token"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.slow_mode").value(false));
    }

    @Test
    void unknownSettingsAndWrongTypesAreRefusedWhole() throws Exception {
        for (String body : new String[] {
                "{\"no_such_setting\": 1}",
                "{\"slow_mode\": 1}",
                "{\"batch_size\": true}",
                "{\"slow_mode\": true, \"batch_size\": \"10\"}"}) {
            mvc.perform(patch("/internal/settings")
                            .header("X-Internal-Token", "test-token")
                            .contentType(MediaType.APPLICATION_JSON)
                            .content(body))
                    .andExpect(status().isBadRequest());
        }
        assertFalse(settings.flag("slow_mode"));
        assertEquals(10, settings.number("batch_size"));
    }
}
