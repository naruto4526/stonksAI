package com.stonksai.trading.config;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.math.BigDecimal;
import java.time.Duration;
import java.time.LocalTime;
import java.util.List;

import org.junit.jupiter.api.Test;
import org.springframework.boot.context.properties.bind.Binder;
import org.springframework.boot.context.properties.source.ConfigurationPropertySources;
import org.springframework.boot.env.YamlPropertySourceLoader;
import org.springframework.core.env.PropertySource;
import org.springframework.core.io.ClassPathResource;

class TradingPropertiesTest {

    @Test
    void applicationYmlBindsIntoTheSettings() throws IOException {
        List<PropertySource<?>> yaml = new YamlPropertySourceLoader().load("application", new ClassPathResource("application.yml"));
        TradingProperties settings = new Binder(ConfigurationPropertySources.from(yaml)).bind("trading", TradingProperties.class).get();
        assertEquals("public", settings.decisionSchema());
        assertEquals(Duration.ofSeconds(5), settings.intake().pollInterval());
        assertEquals(200, settings.intake().batchSize());
        assertEquals(Duration.ofSeconds(60), settings.intake().healthyWithin());
        assertEquals(new BigDecimal("100000"), settings.paper().capital());
        assertEquals(3, settings.paper().maxOpenPositions());
        assertEquals(Duration.ofMinutes(60), settings.paper().timeStop());
        assertEquals(LocalTime.of(15, 10), settings.paper().squareOffAt());
        assertEquals(LocalTime.of(14, 30), settings.paper().latestEntryAt());

        TradingProperties.Kite kite = settings.kite();
        assertEquals(LocalTime.of(7, 30), kite.tokenFlushAt());
        assertEquals(LocalTime.of(8, 45), kite.loginReminderFrom());
        assertEquals(LocalTime.of(9, 0), kite.feedFrom());
        assertEquals(LocalTime.of(15, 35), kite.feedUntil());
        assertEquals(120, kite.barsKept());
        assertEquals(Duration.ofSeconds(5), kite.snapshotWait());
        // Read without Spring's placeholder resolution, the key is "${KITE_API_KEY:}": not configured.
        assertFalse(kite.configured());
    }

    static TradingProperties.Kite kite(String key, String secret) {
        return new TradingProperties.Kite(key, secret, LocalTime.of(7, 30), LocalTime.of(8, 45), LocalTime.of(9, 0),
                LocalTime.of(15, 35), 120, Duration.ofSeconds(5));
    }

    @Test
    void theKiteKeysAreTrimmedAndTheSecretNeverPrinted() {
        assertTrue(kite(" key ", "s3cr3t\n").configured());
        assertEquals("key", kite(" key ", "s3cr3t").apiKey());
        assertFalse(kite("key", "").configured());
        assertFalse(kite(null, null).configured());
        assertFalse(kite("key", "s3cr3t").toString().contains("s3cr3t"));
        assertFalse(kite("key", "s3cr3t").toString().contains("key,"));
    }

    @Test
    void badValuesAreRefused() {
        TradingProperties.Intake intake = new TradingProperties.Intake(Duration.ofSeconds(5), 200, Duration.ofSeconds(60));
        TradingProperties.Kite kite = kite("key", "secret");
        TradingProperties.Paper paper = new TradingProperties.Paper(null, null, 0, 0, null, null, null, null, null, null);
        assertThrows(IllegalArgumentException.class, () -> new TradingProperties("public; DROP TABLE signals", intake, kite, paper));
        assertThrows(IllegalArgumentException.class, () -> new TradingProperties.Intake(Duration.ZERO, 200, Duration.ofSeconds(60)));
        assertThrows(IllegalArgumentException.class, () -> new TradingProperties.Intake(Duration.ofSeconds(5), 0, Duration.ofSeconds(60)));
        assertThrows(NullPointerException.class, () -> new TradingProperties("public", null, kite, paper));
        assertThrows(NullPointerException.class, () -> new TradingProperties("public", intake, null, paper));
        assertThrows(IllegalArgumentException.class, () -> new TradingProperties.Kite("k", "s", LocalTime.of(7, 30),
                LocalTime.of(8, 45), LocalTime.of(16, 0), LocalTime.of(15, 35), 120, Duration.ofSeconds(5)));
        assertThrows(IllegalArgumentException.class, () -> new TradingProperties.Kite("k", "s", LocalTime.of(7, 30),
                LocalTime.of(8, 45), LocalTime.of(9, 0), LocalTime.of(15, 35), 0, Duration.ofSeconds(5)));
    }
}
