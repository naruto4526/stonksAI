package com.stonksai.trading.signals;

import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import org.junit.jupiter.api.Test;

/** The SQL, without a database; PostgresIT runs it for real. */
class SignalStoreTest {

    @Test
    void readsTheDecisionServicesSchemaAndWritesItsOwn() {
        SignalStore store = new SignalStore(null, "public");
        assertTrue(store.pendingSql().contains("FROM public.signals s"));
        assertTrue(store.pendingSql().contains("trading.signal_outcomes"));
        assertTrue(store.recordSql().startsWith("INSERT INTO trading.signal_outcomes"));
        assertTrue(store.recordSql().contains("ON CONFLICT (decision_id) DO NOTHING"));
        assertTrue(new SignalStore(null, "test_1a2b").pendingSql().contains("FROM test_1a2b.signals s"));
    }

    @Test
    void refusesASchemaNameThatIsntPlain() {
        assertThrows(IllegalArgumentException.class, () -> new SignalStore(null, "public; DROP TABLE x"));
        assertThrows(IllegalArgumentException.class, () -> new SignalStore(null, "Public"));
        assertThrows(IllegalArgumentException.class, () -> new SignalStore(null, null));
    }
}
