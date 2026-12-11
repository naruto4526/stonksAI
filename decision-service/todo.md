### Issues to be fixed eventually

- Event matching logic has gaps
    1. ISIN not found, the company name is stored without ISIN. Download BSE Securities list to help with this.
    2. If company name on BSE does not match with the company name on the NSE, then the ISIN might not be found and events might not match. This is an issue.
    3. Incorrect event types can be flagged.
    4. Events from the same company code within 30 minutes of each other (NSE and BSE filings) are grouped into the same event regardless of event type. So only one LLM Decison call would be made for this. (Currently)

- Live decisions have gaps (found 11 Dec 2026)
    - **A. Same-story race:** two threads (or two worker containers) can decide two filings of the same company and session at the same moment, and both buy, because each checks the one-action rule before the other has recorded its answer. Fix: before a buy or sell, reserve "company + session" in a table that allows one row per pair; only the first reservation acts, later ones become none ("already acting on this company this session").
    - **B. Shared retry time:** the "try again after a minute" time for an unreadable document lives in the process's memory, so another worker container can pick the event up early and defer it again. Fix: keep that time on the event in the database.
    - **C. Faster recovery on shutdown:** on Ctrl+C, events still being decided after the 30-second wait stay in `deciding` for 10 minutes before going back to the queue. Fix: put this process's unfinished events back to `new` as it exits.
    - **D. Keep decisions through a rebuild:** `events --rebuild` renumbers events, so it refuses while decisions refer to them, and `--force` deletes those decisions. Fix: move each decision and its stored document to the new event that holds the same filing.
    - **E. Dry runs use up events:** events decided by `--decide-model fake` are marked `decided`, so a real run started afterwards doesn't decide them. Fix: put them back to `new` when the fake run stops. Open question: automatically, or only on request (e.g. `worker --requeue-fake`)?
    - **F. Indexes for the live queries:** the sweep's two queries (events waiting as `new`, and claims stuck in `deciding`) read the whole events table every few seconds: 0.5 ms on today's 3,510 events, but about 19 ms at a year's 300,000. Fix: a partial index that lists only open events, `CREATE INDEX events_open ON events (status, session_date) WHERE status IN ('new', 'deciding')` (16 kB at that size; the query drops to 0.04 ms). Also an index on decisions `(mode, started_at)` for the daily budget check before every model call.
