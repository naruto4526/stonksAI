package com.stonksai.trading.db;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;

class AdvisoryLockTest {

    @Test
    void keysMatchTheDecisionServices() {
        // From Python: int.from_bytes(hashlib.sha256(b"stonks:poller").digest()[:8], "big", signed=True)
        assertEquals(4253925936020459255L, AdvisoryLock.key("poller"));
        assertEquals(9086355954987266872L, AdvisoryLock.key("trader"));
    }
}
