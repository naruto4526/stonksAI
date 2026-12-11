### Issues to be fixed eventually

- Event matching logic has gaps
    1. ISIN not found, the company name is stored without ISIN. Download BSE Securities list to help with this.
    2. If company name on BSE does not match with the company name on the NSE, then the ISIN might not be found and events might not match. This is an issue.
    3. Incorrect event types can be flagged.
    4. Events from the same company code within 30 minutes of each other (NSE and BSE filings) are grouped into the same event regardless of event type. So only one LLM Decison call would be made for this. (Currently)

- Live decisions have gaps (found 11 Dec 2026)
    - **A. Same-story race:** two threads (or two worker containers) can decide two filings of the same company and session at the same moment, and both buy, because each checks the one-action rule before the other has recorded its answer. Fix: before a buy or sell, reserve "company + session" in a table that allows one row per pair; only the first reservation acts, later ones become none ("already acting on this company this session").
    - **B. Shared retry time:** the "try again after a minute" time for an unreadable document lives in the process's memory, so another worker container can pick the event up early and defer it again. Fix: keep that time on the event in the database.
    - **C. Faster recovery on shutdown:** on Ctrl+C or `docker compose stop` (SIGTERM), events still being decided after the 30-second wait stay in `deciding` for 10 minutes before going back to the queue. Fix: put this process's unfinished events back to `new` as it exits.
    - **D. Keep decisions through a rebuild:** `events --rebuild` renumbers events, so it refuses while decisions refer to them, and `--force` deletes those decisions. Fix: move each decision and its stored document to the new event that holds the same filing.
    - **E. Dry runs use up events:** events decided by `--decide-model fake` are marked `decided`, so a real run started afterwards doesn't decide them. Fix: put them back to `new` when the fake run stops. Open question: automatically, or only on request (e.g. `worker --requeue-fake`)?
    - **F. Indexes for the live queries:** the sweep's two queries (events waiting as `new`, and claims stuck in `deciding`) read the whole events table every few seconds: 0.5 ms on today's 3,510 events, but about 19 ms at a year's 300,000. Fix: a partial index that lists only open events, `CREATE INDEX events_open ON events (status, session_date) WHERE status IN ('new', 'deciding')` (16 kB at that size; the query drops to 0.04 ms). Also an index on decisions `(mode, started_at)` for the daily budget check before every model call.

- Running as a service (planned 11 Dec 2026, with the move to Docker)
    - **G. Reference data goes stale:** the containers read the security lists, the Nifty 500, the AMFI sizes and the holidays only at start. New listings are missed until a restart; the Nifty 500 changes in March and September; AMFI publishes in January and July; NSE's 2027 holidays must be added before 1 January. Fix: a scheduled refresh (download, then restart or reload the services).
    - **H. Data growth:** the `polls` table gets a row per poll, about 25,000 a day (NSE every 5 s), roughly 9 million a year; the document cache grows by about 1 MB per decided event. Fix: retention rules, e.g. keep polls for 30 days.
    - **I. Status table and alerts:** each container only touches a health file, and compose only reports "unhealthy" without restarting it. Fix: a small status table that each service updates (last successful poll, last decision, last error), for monitoring and alerts.
    - **J. Runs:** a poller that runs for weeks is one long run, and the source-comparison report is per run. Consider a new run each trading day.
    - **K. Exact package versions:** `requirements.txt` has lower bounds only, so a rebuild can pick up newer packages. Fix: a lock file with exact versions, generated from a working image.
    - **L. Kubernetes:** the API key and the database password as Secrets; the poller as 1 replica, with an update strategy that stops the old pod before starting the new one (the database lock also refuses a second poller); a non-root user and a volume with the right permissions instead of running as root; the data folder as a shared volume or object storage.
    - **M. NSE from the cloud:** NSE may block data-centre IP addresses. Test the feeds from an AWS machine early, before building the Kubernetes setup around them.
