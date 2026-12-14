package com.stonksai.trading.signals;

import java.time.Instant;

import com.stonksai.trading.market.Market;

/**
 * The decisions agreed on 12 Dec 2026, applied to each signal as it arrives:
 * <ol>
 *   <li>long only: a sell is recorded and skipped (shorts may come later);</li>
 *   <li>after-hours signals (entry at the next open, whether filed after the close or before
 *       09:15) are skipped for now;</li>
 *   <li>a signal read after its session closed (the trader was down, say) has expired.</li>
 * </ol>
 * Everything else is accepted, to wait for the paper broker. The capital, limit and exit checks
 * come with it, in phase 3.
 */
public final class IntakeRules {

    public Outcome classify(Signal signal, Instant now) {
        if (!Signal.BUY.equals(signal.action())) {
            return Outcome.skipped(Signal.SELL.equals(signal.action()) ? SkipReason.LONG_ONLY : SkipReason.UNKNOWN_ACTION);
        }
        if (Signal.NEXT_OPEN.equals(signal.entry())) {
            return Outcome.skipped(SkipReason.AFTER_HOURS);
        }
        if (!Signal.TODAY.equals(signal.entry())) {
            return Outcome.skipped(SkipReason.UNKNOWN_ENTRY);
        }
        if (!now.isBefore(Market.close(signal.sessionDate()))) {
            return Outcome.skipped(SkipReason.EXPIRED);
        }
        return Outcome.accepted();
    }
}
