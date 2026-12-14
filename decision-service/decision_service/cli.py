"""Command line: list sources, poll them, and report on a run.

    python -m decision_service sources
    python -m decision_service poll --duration 6h30m
    python -m decision_service report
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import signal
import sys
import time
from datetime import timedelta
from pathlib import Path

from . import __version__
from . import companysize as companysize_mod
from . import documents as documents_mod
from . import holidays as holidays_mod
from .fileutil import atomic_write
from . import securities as securities_mod
from .events import EventTracker, rebuild_events
from .http import DEFAULT_USER_AGENT, HttpClient
from .poller import Poller
from .report import build_report, format_report
from .sources import DEFAULT_SOURCES, SOURCES, Source
from .store import TABLES, Store, copy_database, describe_target, is_postgres_url
from .timeutil import fmt_ist, from_iso, to_iso, utcnow

DEFAULT_DB = Path("data") / "sources.sqlite"
DB_HELP = "SQLite file or postgresql:// URL (default: STONKS_DB from the environment or .env, else data/sources.sqlite)"


def load_env_file(path: str | Path | None = None) -> None:
    """Read KEY=VALUE lines from a .env file into the environment, without overriding what is set.

    Without a path: .env in the current folder, else in its parent. The repository keeps one .env
    at its root, beside docker-compose.yml, so commands run from decision-service find it there.
    """
    if path is None:
        for candidate in (Path(".env"), Path("..") / ".env"):
            if candidate.is_file():
                load_env_file(candidate)
                return
        return
    path = Path(path)
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def default_db() -> str:
    return os.environ.get("STONKS_DB") or str(DEFAULT_DB)


def require_db(target: str, hint: str = " Run the 'poll' command first.") -> None:
    if not is_postgres_url(target) and not Path(target).exists():
        raise SystemExit(f"No database at {target}.{hint}")

UNOFFICIAL_WARNING = """\
WARNING: you enabled unofficial sources ({names}).
These are the undocumented JSON endpoints behind the NSE/BSE websites. NSE's terms
of use prohibit systematic or automated data collection from its website, and
either exchange can block your IP address without notice. Use them only for a
short, low-rate comparison, and never on the server that places your orders.
"""

_DURATION_PART = re.compile(r"(\d+(?:\.\d+)?)([hms])")


def parse_duration(text: str) -> float:
    """'90' -> 90 s, '45s', '30m', '6h30m'."""
    text = text.strip().lower()
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return float(text)
    parts = _DURATION_PART.findall(text)
    if not parts or "".join(n + u for n, u in parts) != text:
        raise argparse.ArgumentTypeError(f"bad duration {text!r}; use e.g. 45s, 30m, 6h30m")
    scale = {"h": 3600, "m": 60, "s": 1}
    return sum(float(number) * scale[unit] for number, unit in parts)


MIN_CONFIDENCE_HELP = ("the lowest model confidence, 0-100, that buys or sells; below it the action is none "
                       "(default 70)")
LOW_CONFIDENCE_NOTE = ("Below 50 the prompt calls the model's confidence a guess: buys and sells that low are for "
                       "paper-trading data, to find the threshold for real money.")


def parse_confidence(text: str) -> int:
    """A confidence threshold: a whole number from 0 to 100."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"bad confidence {text!r}; use a whole number from 0 to 100") from None
    if not 0 <= value <= 100:
        raise argparse.ArgumentTypeError(f"confidence must be from 0 to 100, got {value}")
    return value


def _rules(args):
    """The rules that turn a decision into an action, with --min-confidence if given."""
    from .decide.rules import RuleConfig

    return RuleConfig() if args.min_confidence is None else RuleConfig(min_confidence=args.min_confidence)


def parse_assignments(values: list[str] | None, what: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for value in values or []:
        for item in value.split(","):
            if not item.strip():
                continue
            name, sep, setting = item.partition("=")
            if not sep or not name.strip() or not setting.strip():
                raise SystemExit(f"--{what} expects NAME=VALUE, got {item!r}")
            result[name.strip()] = setting.strip()
    return result


def build_sources(
    names: list[str],
    intervals: dict[str, str],
    urls: dict[str, str],
    user_agent: str,
    allow_unofficial: bool,
) -> list[Source]:
    unknown = [n for n in [*names, *intervals, *urls] if n not in SOURCES]
    if unknown:
        raise SystemExit(f"Unknown source(s): {', '.join(sorted(set(unknown)))}. Run 'sources' to list them.")
    blocked = [n for n in names if not SOURCES[n].official and not allow_unofficial]
    if blocked:
        raise SystemExit(
            f"{', '.join(blocked)} {'is' if len(blocked) == 1 else 'are'} unofficial. "
            "Add --allow-unofficial if you accept the terms-of-use risk (see README)."
        )
    sources = []
    for name in names:
        interval = float(intervals[name]) if name in intervals else None
        source = SOURCES[name](url=urls.get(name), interval=interval)
        source.client.user_agent = user_agent
        sources.append(source)
    return sources


# Commands ------------------------------------------------------------------------

def cmd_sources(_args) -> int:
    for name, cls in SOURCES.items():
        default = " (default)" if name in DEFAULT_SOURCES else ""
        kind = "official" if cls.official else "UNOFFICIAL"
        print(f"{name}{default}  [{cls.exchange}, {kind}, every {cls.default_interval:g}s]")
        print(f"    {cls.default_url}")
        print(f"    {cls.description}")
    return 0


def _build_live(args):
    """A LiveDecider with its own database connection, or SystemExit saying what's missing.
    Built before polling starts, so a missing key or package stops the command at once."""
    missing = _decide_imports()
    from .decide.graph import Deps
    from .decide.live import LiveConfig, LiveDecider, format_result
    from .decide.model import API_KEY_MISSING, AnthropicModel, FakeModel
    from .decide.pricing import MODELS

    universe = None
    if args.universe != "all":
        if not Path(args.universe).exists():
            raise SystemExit(f"No universe file at {args.universe}. Pass --universe all to decide for every company.")
        universe = documents_mod.load_universe(args.universe)
    if args.model == "fake":
        model = FakeModel()
    else:
        if "anthropic" in missing:
            raise SystemExit(DECIDE_MISSING)
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise SystemExit(API_KEY_MISSING)
        model = AnthropicModel(MODELS[args.model], effort=None if args.effort == "default" else args.effort)
    sizes = companysize_mod.CompanySizes.load_dir(args.amfi_dir)
    securities = securities_mod.SecurityMaster.load_dir(args.securities_dir)
    rules = _rules(args)
    deps = Deps(
        store=Store(args.db),  # its own connection, so deciding never waits on the poller's
        model=model, securities=securities, universe=universe,
        client=HttpClient(user_agent=args.user_agent, timeout=60.0), out_dir=args.documents_dir, sizes=sizes,
        max_lag=timedelta(seconds=args.max_lag) if args.max_lag else None, ignore_timing=args.ignore_timing,
        rules=rules,
    )
    config = LiveConfig(workers=args.workers, daily_budget=args.daily_budget or None)

    def show(event, state):
        print(format_result(event, state, deps.clock()), flush=True)

    decider = LiveDecider(deps, config, on_result=show)
    scope = "every company" if universe is None else f"{len(universe):,} companies in {args.universe}"
    budget = f"up to ${args.daily_budget:g} a day" if args.daily_budget else "no daily cap"
    lag = f"in-session news older than {args.max_lag / 60:g} min is skipped" if args.max_lag else "no stale limit"
    print(f"Deciding live with {model.name} (prompt {_prompt_version()}), {args.workers} workers, {budget}; "
          f"{scope}; {lag}; buys and sells at {rules.min_confidence}% confidence or more.")
    if rules.min_confidence < 50:
        print(LOW_CONFIDENCE_NOTE)
    if args.ignore_timing:
        print(IGNORE_TIMING_NOTE)
    if not len(sizes):
        print(f"No company sizes in {args.amfi_dir}: run 'py -m decision_service companysize'.")
    warning = holidays_mod.missing_year_warning(utcnow().date())
    if warning:
        print(warning)
    return decider


IGNORE_TIMING_NOTE = ("Timing checks are off (--ignore-timing): late and stale news goes to the model too, "
                      "but is never acted on; its action is none, saying what it would have done.")
IGNORE_TIMING_HELP = ("decide news that is too late or stale too (to try the model outside market hours); "
                      "such decisions are never acted on")


def _prompt_version() -> str:
    from .decide.prompt import PROMPT_VERSION

    return PROMPT_VERSION


def _add_live_options(p, prefix: str) -> None:
    """Options for live deciding; prefix is 'decide-' on poll ('--decide-model') and '' on worker."""
    from .decide.pricing import MODELS

    p.add_argument(f"--{prefix}model", dest="model", choices=sorted(MODELS), default="haiku",
                   help="haiku (default), sonnet, or fake (no API call: a dry run)")
    p.add_argument(f"--{prefix}effort", dest="effort", choices=["low", "medium", "high", "default"], default="medium",
                   help="how much the model thinks first (default medium)")
    p.add_argument(f"--{prefix}workers", dest="workers", type=int, default=3, help="decisions in parallel (default 3)")
    p.add_argument(f"--{prefix}min-confidence", dest="min_confidence", type=parse_confidence, default=None,
                   help=MIN_CONFIDENCE_HELP)
    p.add_argument("--daily-budget", type=float, default=2.0,
                   help="US dollars of live model calls per day; then events are skipped (default 2; 0 for no cap)")
    p.add_argument("--max-lag", type=parse_duration, default=1800.0,
                   help="skip in-session news decided longer than this after it could first be traded "
                        "(default 30m; 0 for no limit)")
    p.add_argument("--ignore-timing", action="store_true", help=IGNORE_TIMING_HELP)
    p.add_argument("--universe", default=str(documents_mod.DEFAULT_UNIVERSE),
                   help="file of ISINs to decide for, or 'all' (default: the Nifty 500 list)")
    p.add_argument("--amfi-dir", default=str(companysize_mod.DEFAULT_DIR), help="folder with the imported AMFI sizes")
    p.add_argument("--documents-dir", default=str(documents_mod.DEFAULT_OUT), help="folder for downloaded documents")


def _live_summary(decider, since: str) -> str:
    from .decide.live import summarize_live

    return summarize_live(decider.deps.store, decider.deps.model.name, since)


EXIT_DB_LOST = 3  # the long-running commands exit with this when the database connection is gone
DB_LOST = ("Lost the database connection; exiting, so Docker (restart policy) or you can start a fresh "
           "process once the database is back.")
HEALTH_EVERY = 15.0  # seconds between touches of the --health-file


def _supervise(stores, duration, heartbeat_every, heartbeat_line, health_file=None, healthy=lambda: True) -> str:
    """Wait while the threads work: until `duration` seconds pass ("done"), Ctrl+C or SIGTERM
    ("stopped"), or a database connection is lost ("lost"). Meanwhile prints the heartbeat line
    and, while healthy() says so, touches health_file for the container's health check."""
    deadline = time.monotonic() + duration if duration else None
    next_beat = time.monotonic() + heartbeat_every if heartbeat_every else None
    next_health = 0.0
    try:
        while deadline is None or time.monotonic() < deadline:
            time.sleep(0.2)
            if any(getattr(store, "lost", False) for store in stores):
                return "lost"
            now = time.monotonic()
            if health_file and now >= next_health:
                next_health = now + HEALTH_EVERY
                if healthy():
                    Path(health_file).touch()
            if next_beat is not None and now >= next_beat:
                next_beat += heartbeat_every
                print(f"{fmt_ist(utcnow())}  heartbeat | {heartbeat_line()}", flush=True)
    except KeyboardInterrupt:
        print("\nStopping...", flush=True)
        return "stopped"
    return "done"


def _stop_on_sigterm() -> None:
    """Docker and Kubernetes stop a container with SIGTERM: stop the same way as on Ctrl+C."""
    def handler(signum, frame):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)  # once is enough: let the shutdown finish
        raise KeyboardInterrupt

    try:
        signal.signal(signal.SIGTERM, handler)
    except (AttributeError, ValueError, OSError):  # no SIGTERM here, or not the main thread
        pass


def cmd_health(args) -> int:
    """Exit 0 if the health file was touched in the last --max-age seconds (the container's health check)."""
    path = Path(args.file)
    if not path.exists():
        print(f"unhealthy: {path} doesn't exist (yet)")
        return 1
    age = time.time() - path.stat().st_mtime
    if age > args.max_age:
        print(f"unhealthy: last sign of life {age:.0f} s ago (limit {args.max_age:g} s)")
        return 1
    print(f"healthy: last sign of life {age:.0f} s ago")
    return 0


def cmd_init(args) -> int:
    """Create or upgrade the database's tables, once, before the services start."""
    deadline = time.monotonic() + args.wait
    while True:
        try:
            store = Store(args.db)
            break
        except RuntimeError:  # e.g. the PostgreSQL driver isn't installed: waiting won't help
            raise
        except Exception as exc:
            if time.monotonic() >= deadline:
                raise SystemExit(f"Can't reach the database at {describe_target(args.db)}: {exc}")
            first_line = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
            print(f"Waiting for the database at {describe_target(args.db)}: {first_line}", flush=True)
            time.sleep(2.0)
    counts = ", ".join(f"{table} {store.count(table):,}" for table in TABLES)
    print(f"Database ready at {describe_target(args.db)}: {counts}")
    try:
        for line in write_reference_data(store, args.universe, args.securities_dir, args.holidays):
            print(line)
    finally:
        store.close()
    return 0


def write_reference_data(store: Store, universe_path: str | Path, securities_dir: str | Path,
                         holidays_path: str | Path) -> list[str]:
    """Rewrite the universe and holidays tables, which the trading service reads, from the
    files the decider uses. Returns lines to print. A missing universe file or security list
    leaves the universe table as it was."""
    lines = []
    universe = None
    if not Path(universe_path).exists():
        lines.append(f"Universe: no file at {universe_path}; the universe table is left as it was.")
    else:
        securities = securities_mod.SecurityMaster.load_dir(securities_dir)
        if not len(securities):
            lines.append(f"Universe: no security lists in {securities_dir}; the universe table is left as it was.")
        else:
            universe, unknown = [], []
            for isin in sorted(documents_mod.load_universe(universe_path)):
                security = securities.by_isin.get(isin)
                if security is None or not security.nse_symbol:
                    unknown.append(isin)
                    continue
                universe.append({"isin": isin, "nse_symbol": security.nse_symbol.upper(), "series": security.series,
                                 "company": security.name})
            note = f"; {len(unknown)} without an NSE symbol, left out: {', '.join(unknown[:5])}" if unknown else ""
            if len(unknown) > 5:
                note += ", ..."
            lines.append(f"Universe: {len(universe)} stocks from {universe_path}{note}.")
    holidays_mod.load_file(holidays_path)
    holidays = [{"day": day.isoformat(), "name": name} for day, name in holidays_mod.all_holidays().items()]
    years = sorted({row["day"][:4] for row in holidays})
    lines.append(f"Holidays: {len(holidays)} ({', '.join(years) or 'none'}).")
    warning = holidays_mod.missing_year_warning(utcnow().date())
    if warning:
        lines.append(warning)
    store.replace_reference(universe, holidays)
    return lines


def cmd_worker(args) -> int:
    require_db(args.db)
    decider = _build_live(args)
    since = to_iso(utcnow())
    print("Waiting for new events in " + describe_target(args.db) + ". Press Ctrl+C to stop.", flush=True)
    decider.start()
    outcome = _supervise([decider.deps.store], args.duration, args.heartbeat, decider.status_line,
                         args.health_file, decider.healthy)
    unfinished = decider.stop()
    if outcome == "lost":
        print(DB_LOST, flush=True)
        return EXIT_DB_LOST
    if unfinished:
        print(f"Still deciding events {unfinished}; they go back to the queue after 10 minutes.")
    print()
    print(_live_summary(decider, since))
    decider.deps.store.close()
    return 0


def cmd_poll(args) -> int:
    names = [n.strip() for n in (args.sources or ",".join(DEFAULT_SOURCES)).split(",") if n.strip()]
    sources = build_sources(
        names,
        parse_assignments(args.interval, "interval"),
        parse_assignments(args.url, "url"),
        args.user_agent,
        args.allow_unofficial,
    )
    unofficial = [s.name for s in sources if not s.official]
    if unofficial:
        print(UNOFFICIAL_WARNING.format(names=", ".join(unofficial)), file=sys.stderr)
    decider = None
    if args.decide:
        if args.no_events:
            raise SystemExit("--decide needs events: drop --no-events.")
        decider = _build_live(args)

    store = Store(args.db)
    if not store.hold_lock("poller"):
        store.close()
        raise SystemExit("Another poller is already running against this database, so this one stops: two would "
                         "record every filing twice. Stop the other one first (a poll window, or the poller container).")
    run_id = store.start_run(
        names,
        settings={
            "intervals": {s.name: s.interval for s in sources},
            "urls": {s.name: s.url for s in sources},
            "duration_s": args.duration,
            "user_agent": args.user_agent,
        },
    )

    def on_new(source, result, filings) -> None:
        if decider is not None:
            decider.wake()  # events for these filings are already recorded
        if args.quiet:
            return
        for filing in filings:
            lag = (
                f"{(result.finished_at - filing.published_at).total_seconds():6.1f}s"
                if filing.published_at and result.finished_at
                else "     ?"
            )
            topic = filing.subject or filing.headline or ""
            if filing.event_id is None:
                tag = ""
            elif filing.event_is_new:
                tag = f"  [new {filing.event_type} event #{filing.event_id}]"
            elif filing.event_repeat:
                tag = f"  [same file as event #{filing.event_id}]"
            else:
                tag = f"  [copy of event #{filing.event_id}]"
            print(f"{fmt_ist(result.finished_at)}  {source.name:<14} lag {lag}  {filing.company[:38]:<38}  {topic[:50]}{tag}")

    tracker = None
    if not args.no_events:
        master = securities_mod.SecurityMaster.load_dir(args.securities_dir)
        tracker = EventTracker(store, master, run_id)
        if len(master):
            print(f"Grouping filings into events, {len(master):,} securities loaded from {args.securities_dir}.")
        else:
            print(
                f"Grouping filings into events by company name: no security list in {args.securities_dir}. "
                "Run 'securities --download' to match by ISIN."
            )
    poller = Poller(store, sources, run_id, on_new=on_new, tracker=tracker)
    print(f"Run {run_id}: polling {', '.join(f'{s.name} every {s.interval:g}s' for s in sources)}")
    print(f"Saving to {describe_target(args.db)}. The first poll of each source is a baseline. Press Ctrl+C to stop.")
    since = to_iso(utcnow())
    poller.start()
    if decider is not None:
        decider.start()

    def heartbeat_line() -> str:
        parts = []
        for name, st in poller.stats.items():
            status = st.last_error or st.last_status
            parts.append(f"{name}: {st.polls} polls, {st.not_modified} unchanged, {st.errors} errors, {st.new_filings} new, last {status}")
        if decider is not None:
            parts.append(decider.status_line())
        return " | ".join(parts)

    def healthy() -> bool:
        return poller.healthy() and (decider is None or decider.healthy())

    stores = [store] + ([decider.deps.store] if decider is not None else [])
    try:
        outcome = _supervise(stores, args.duration, args.heartbeat, heartbeat_line, args.health_file, healthy)
    finally:
        poller.stop()
        unfinished = decider.stop() if decider is not None else []
    if outcome == "lost":
        print(DB_LOST, flush=True)
        return EXIT_DB_LOST
    if unfinished:
        print(f"Still deciding events {unfinished}; they go back to the queue after 10 minutes.")

    if not args.no_report:
        print()
        print(format_report(build_report(store, run_id)))
    if decider is not None:
        print()
        print(_live_summary(decider, since))
        decider.deps.store.close()
    store.close()
    return 0


def cmd_report(args) -> int:
    require_db(args.db)
    store = Store(args.db)
    try:
        report = build_report(
            store,
            args.run,
            session_hours=args.session_hours,
            grace_s=args.grace,
            cross_exchange_window_s=args.window,
        )
    except ValueError as exc:
        store.close()
        raise SystemExit(str(exc))
    print(json.dumps(report, indent=2, default=str) if args.json else format_report(report))
    store.close()
    return 0


def cmd_securities(args) -> int:
    if args.download:
        client = HttpClient(user_agent=args.user_agent)
        for filename, rows, detail in securities_mod.download(args.dir, client):
            if rows:
                print(f"{filename}: {rows:,} securities from {detail}")
            else:
                print(f"{filename}: download failed ({detail})")
    for path in args.import_files or []:
        source = Path(path)
        target = Path(args.dir) / source.name
        rows = securities_mod.SecurityMaster().load_file(source)
        if rows == 0:
            raise SystemExit(f"{source}: no rows with an ISIN column; not imported")
        atomic_write(target, source.read_bytes())
        print(f"{source.name}: {rows:,} securities imported")
    master = securities_mod.SecurityMaster.load_dir(args.dir)
    if not master.files:
        print(f"No security lists in {args.dir}. Use --download, or --import a CSV saved from NSE or BSE.")
        return 0
    for name, rows in master.files.items():
        print(f"  {name}: {rows:,}")
    print(
        f"{len(master):,} securities: {len(master.by_symbol):,} NSE symbols, "
        f"{len(master.by_bse_code):,} BSE codes, {len(master.by_name):,} names"
    )
    return 0


def cmd_events(args) -> int:
    require_db(args.db)
    store = Store(args.db)
    if args.rebuild:
        decided = store.decisions_for_runs(args.run)
        if decided and not args.force:
            store.close()
            scope = f"run {args.run} onward" if args.run else "all runs"
            raise SystemExit(f"{decided:,} decisions refer to events of {scope}. Rebuilding renumbers those events, "
                             "so the decisions would point at the wrong ones. Pass --force to rebuild anyway and "
                             "delete those decisions and their documents.")
        if decided:
            print(f"Deleted {store.delete_decisions_for_runs(args.run):,} decisions of the events being rebuilt.")
        master = securities_mod.SecurityMaster.load_dir(args.securities_dir)
        count = rebuild_events(store, master, args.run)
        scope = f"run {args.run} onward" if args.run else "all runs"
        print(f"Rebuilt events for {scope} from {count:,} filings ({len(master):,} securities loaded).")
    rows = store.events(args.run)
    if args.type:
        rows = [r for r in rows if r["event_type"] == args.type]
    if args.multi:
        rows = [r for r in rows if "," in (r["exchanges"] or "")]
    if not args.include_routine:
        rows = [r for r in rows if r["event_type"] != "routine"]
    if args.live:
        rows = [r for r in rows if not r["backlog"]]
    print(f"{len(rows):,} events" + (f" (showing the last {args.limit})" if len(rows) > args.limit else ""))
    for r in (rows[-args.limit:] if args.limit > 0 else []):
        lag = "-"
        if r["first_seen_at"] and r["news_time"]:
            lag = f"{(from_iso(r['first_seen_at']) - from_iso(r['news_time'])).total_seconds():.0f}s"
        ident = r["nse_symbol"] or r["bse_code"] or r["company_id"]
        print(
            f"#{r['id']:<6} {fmt_ist(from_iso(r['news_time']), with_date=True)}  {r['event_type']:<18} "
            f"{ident[:14]:<14} {(r['company'] or '')[:34]:<34} copies {r['copies']:<3} {r['exchanges']:<8} "
            f"first {r['first_source']:<15} lag {lag:<7} {r['status']}"
        )
    store.close()
    return 0


def cmd_documents(args) -> int:
    import importlib.util

    require_db(args.db)
    universe = None
    if args.universe != "all":
        if not Path(args.universe).exists():
            raise SystemExit(f"No universe file at {args.universe}. Pass --universe all to test every company.")
        universe = documents_mod.load_universe(args.universe)
    store = Store(args.db)
    attachments = documents_mod.select_attachments(store, universe, args.limit, args.seed)
    store.close()
    if not attachments:
        print("No attachments to test: no non-routine events with attachments in that universe.")
        return 1
    scope = "every company" if universe is None else f"{len(universe):,} companies in {args.universe}"
    print(f"Testing {len(attachments)} attachments from {len({a.event_id for a in attachments})} non-routine events "
          f"({scope}), one request every {args.delay:g} s. Files are saved in {args.out}.")
    if importlib.util.find_spec("pypdf") is None:
        print(documents_mod.PDF_LIB_MISSING)
    client = HttpClient(user_agent=args.user_agent, timeout=args.timeout)
    records: list[dict] = []
    try:
        documents_mod.run_test(client, attachments, args.out, delay=args.delay, refetch=args.refetch, records=records)
    except KeyboardInterrupt:
        print("\nStopped early: summarising what was tested.")
    if not records:
        return 1
    summary = documents_mod.summarize(records)
    print()
    print(documents_mod.format_summary(summary))
    path = documents_mod.save_report(records, summary, args.out)
    print(f"\nFull results: {path}")
    return 0


def cmd_migrate(args) -> int:
    require_db(args.source, "")
    target = args.target or default_db()
    if target == args.source:
        raise SystemExit("Nothing to do: the source and the target are the same database. Set STONKS_DB or pass --to.")
    source_store, target_store = Store(args.source), Store(target)
    print(f"Copying {describe_target(args.source)}\n     to {describe_target(target)}")
    try:
        counts = copy_database(source_store, target_store, replace=args.replace)
    except ValueError as exc:
        raise SystemExit(f"Not copied: {exc}. Pass --replace to empty the target first.")
    for table, n in counts.items():
        expected = source_store.count(table)
        print(f"  {table:<10} {n:>7,} rows{'' if n == expected else f' (source has {expected:,})'}")
    source_store.close()
    target_store.close()
    return 0


def _timings(fn, n: int) -> list[float]:
    out = []
    for _ in range(n):
        started = time.perf_counter()
        fn()
        out.append((time.perf_counter() - started) * 1000)
    return out


def _ms(values: list[float]) -> str:
    ordered = sorted(values)
    return f"median {ordered[len(ordered) // 2]:,.1f} ms, max {ordered[-1]:,.1f} ms (n={len(values)})"


def cmd_dbcheck(args) -> int:
    """Is the database reachable, what is in it, and how long does a round trip take?"""
    require_db(args.db, "")
    started = time.perf_counter()
    store = Store(args.db)
    opened_ms = (time.perf_counter() - started) * 1000
    print(f"Database: {describe_target(args.db)} (opened in {opened_ms:,.0f} ms)")
    print("  rows: " + ", ".join(f"{table} {store.count(table):,}" for table in TABLES))
    print(f"  query through the store: {_ms(_timings(lambda: store._query('SELECT 1 AS x'), args.n))}")
    store.close()
    if not is_postgres_url(args.db):
        return 0

    import socket
    from urllib.parse import urlsplit

    import psycopg

    parts = urlsplit(args.db)
    variants = [("as configured", args.db)]
    if parts.hostname == "localhost":
        found = sorted({info[4][0] for info in socket.getaddrinfo("localhost", parts.port or 5432, type=socket.SOCK_STREAM)})
        print(f"  localhost resolves to: {', '.join(found)}")
        variants.append(("via 127.0.0.1", args.db.replace("@localhost:", "@127.0.0.1:", 1)))
    connect_ms = {}
    for label, url in variants:
        connects = _timings(lambda: psycopg.connect(url, autocommit=True, connect_timeout=10).close(), 3)
        connect_ms[label] = sorted(connects)[1]
        conn = psycopg.connect(url, autocommit=True, connect_timeout=10)
        row = conn.execute("SELECT current_setting('server_version')").fetchone()
        version = row[0] if isinstance(row, tuple) else next(iter(row.values()))
        selects = _timings(lambda: conn.execute("SELECT 1").fetchall(), args.n)

        def write():  # what every store write costs in round trips: BEGIN, the statement, COMMIT
            with conn.transaction():
                conn.execute("SELECT 1").fetchall()

        writes = _timings(write, args.n)
        conn.close()
        print(f"  {label}: PostgreSQL {version}")
        print(f"    connect: {', '.join(f'{x:,.0f} ms' for x in connects)}")
        print(f"    query round trip: {_ms(selects)}")
        print(f"    write in a transaction: {_ms(writes)}")
    if connect_ms.get("as configured", 0) > 1000 and connect_ms.get("via 127.0.0.1", 1e9) < 200:
        print("  Connecting through localhost is slow here (it tries IPv6 ::1 first). "
              "Use 127.0.0.1 instead of localhost in STONKS_DB.")
    return 0


def cmd_companysize(args) -> int:
    from datetime import date

    if args.download:
        as_of = date.fromisoformat(args.download)
        client = HttpClient(user_agent=args.user_agent, timeout=60.0)
        try:
            pdf = companysize_mod.download(as_of, client, args.out)
        except RuntimeError as exc:
            raise SystemExit(str(exc))
        print(f"Downloaded {pdf}")
    elif args.pdf:
        pdf = Path(args.pdf)
    else:
        pdfs = companysize_mod.find_pdfs(args.out, securities_mod.DEFAULT_DIR)
        if not pdfs:
            raise SystemExit(f"No AMFI list in {args.out} or {securities_mod.DEFAULT_DIR}. Download it with "
                             "--download 2026-12-31 (after AMFI publishes it), or pass --pdf <file>.")
        pdf = pdfs[-1]
    as_of = date.fromisoformat(args.as_of) if args.as_of else None
    try:
        out, rows = companysize_mod.import_pdf(pdf, args.out, as_of)
    except ImportError:
        raise SystemExit('Reading the AMFI PDF needs pypdf: py -m pip install "pypdf[crypto]"')
    except ValueError as exc:
        raise SystemExit(str(exc))
    gaps = companysize_mod.missing_ranks(rows)
    categories = {c: sum(1 for r in rows if r["category"] == c) for c in ("Large", "Mid", "Small")}
    print(f"Read {len(rows):,} companies from {pdf.name}: large cap {categories['Large']}, mid cap {categories['Mid']}, "
          f"small cap {categories['Small']}" + (f"; ranks not read: {gaps[:10]}" if gaps else "; every rank read") + ".")
    print(f"Saved {out}")
    if Path(args.universe).exists():
        universe = documents_mod.load_universe(args.universe)
        securities = securities_mod.SecurityMaster.load_dir(securities_mod.DEFAULT_DIR)
        sizes = companysize_mod.CompanySizes.load_dir(args.out)
        missing = sorted(i for i in universe
                         if sizes.get(i, securities.by_isin[i].nse_symbol if i in securities.by_isin else None) is None)
        print(f"Universe ({args.universe}): {len(universe) - len(missing)} of {len(universe)} have a size"
              + (f"; missing: {', '.join(missing[:10])}" if missing else "."))
    return 0


DECIDE_MISSING = "The decide step needs LangGraph, Pydantic and Anthropic's SDK: py -m pip install langgraph pydantic anthropic"


def _decide_imports():
    import importlib.util

    missing = [name for name in ("langgraph", "pydantic", "anthropic") if importlib.util.find_spec(name) is None]
    if missing and missing != ["anthropic"]:
        raise SystemExit(f"{DECIDE_MISSING}\n(missing: {', '.join(missing)})")
    return missing


def cmd_decide(args) -> int:
    require_db(args.db)
    missing = _decide_imports()
    from .decide.graph import Deps
    from .decide.model import API_KEY_MISSING, AnthropicModel, FakeModel
    from .decide.pricing import MODELS
    from .decide.prompt import PROMPT_VERSION
    from .decide.replay import run, select_events, summarize

    universe = None
    if args.universe != "all":
        if not Path(args.universe).exists():
            raise SystemExit(f"No universe file at {args.universe}. Pass --universe all to decide for every company.")
        universe = documents_mod.load_universe(args.universe)
    if args.model == "fake":
        model = FakeModel()
    else:
        if "anthropic" in missing:
            raise SystemExit(DECIDE_MISSING)
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise SystemExit(API_KEY_MISSING)
        effort = None if args.effort == "default" else args.effort
        model = AnthropicModel(MODELS[args.model], effort=effort, timeout=args.timeout)
    sizes = companysize_mod.CompanySizes.load_dir(args.amfi_dir)
    if not len(sizes):
        print(f"No company sizes in {args.amfi_dir}, so the model is told 'Company size: not given'. "
              "Run: py -m decision_service companysize")
    securities = securities_mod.SecurityMaster.load_dir(args.securities_dir)
    if not len(securities):
        print(f"No security lists in {args.securities_dir}: the series (EQ, BE, ...) will be unknown, so nothing is "
              "tradable. Run: py -m decision_service securities --download")
    store = Store(args.db)
    events = select_events(store, universe, args.limit, args.event)
    if not events:
        print("No events to decide: no non-routine events in that universe.")
        store.close()
        return 1
    scope = "every company" if universe is None else f"{len(universe):,} companies in {args.universe}"
    print(f"Deciding {len(events)} events ({scope}; the newest, in the order they happened) with {model.name}, "
          f"prompt {PROMPT_VERSION}, as of when each was first seen. Spending stops at ${args.max_cost:g}.")
    client = HttpClient(user_agent=args.user_agent, timeout=60.0)
    deps = Deps(store=store, model=model, securities=securities, universe=universe, client=client, out_dir=args.out,
                sizes=sizes, max_lag=timedelta(seconds=args.max_lag) if args.max_lag else None,
                ignore_timing=args.ignore_timing, rules=_rules(args))
    if args.min_confidence is not None:
        print(f"Buys and sells at {args.min_confidence}% confidence or more.")
        if args.min_confidence < 50:
            print(LOW_CONFIDENCE_NOTE)
    if args.ignore_timing:
        print(IGNORE_TIMING_NOTE)
    results: list[dict] = []
    try:
        run(deps, events, mode="replay", again=args.again, results=results, max_cost=args.max_cost)
    except KeyboardInterrupt:
        print("\nStopped early.")
    print()
    print(summarize(store, model.name))
    print("\nRead them with: py -m decision_service decisions" + ("" if args.model == "haiku" else f" --model {args.model}"))
    store.close()
    return 0


def cmd_decisions(args) -> int:
    require_db(args.db)
    _decide_imports()
    from .decide.pricing import MODELS
    from .decide.prompt import PROMPT_VERSION
    from .decide.replay import format_decision, summarize

    model = MODELS.get(args.model, args.model)
    store = Store(args.db)
    if args.summary:
        print(summarize(store, model, args.mode))
        store.close()
        return 0
    rows = [r for r in store.decisions(mode=args.mode, model=model)
            if r["prompt_version"] == PROMPT_VERSION or args.all_prompts]
    if args.event:
        rows = [r for r in rows if r["event_id"] in set(args.event)]
    elif not args.skipped:
        rows = [r for r in rows if not r["skip_reason"]]
    if args.action:
        rows = [r for r in rows if r["action"] in args.action]
    rows = rows[-args.limit:] if args.limit else rows
    if not rows:
        print(f"No {args.mode} decisions to show for {model} (prompt {PROMPT_VERSION}).")
    for row in reversed(rows):
        print(format_decision(row, store.get_event(row["event_id"])))
        print()
    store.close()
    return 0


def cmd_runs(args) -> int:
    require_db(args.db, "")
    store = Store(args.db)
    for run in store.runs():
        print(f"{run['id']:>4}  {run['started_at']}  {run['sources']}")
    store.close()
    return 0


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m decision_service", description="stonksAI announcement-source comparison.")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("-v", "--verbose", action="store_true", help="log every warning and retry")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("sources", help="list the available sources")
    p.set_defaults(func=cmd_sources)

    p = sub.add_parser("poll", help="poll sources and record what each saw")
    p.add_argument("--sources", help=f"comma-separated names (default: {','.join(DEFAULT_SOURCES)})")
    p.add_argument("--duration", type=parse_duration, help="stop after e.g. 30m or 6h30m (default: until Ctrl+C)")
    p.add_argument("--interval", action="append", metavar="NAME=SECONDS", help="override a poll interval, e.g. nse_rss=3")
    p.add_argument("--url", action="append", metavar="NAME=URL", help="override a source URL (for testing)")
    p.add_argument("--db", default=default_db(), help=DB_HELP)
    p.add_argument("--allow-unofficial", action="store_true", help="permit the unofficial JSON endpoints")
    p.add_argument("--user-agent", default=DEFAULT_USER_AGENT)
    p.add_argument("--heartbeat", type=parse_duration, default=60.0, help="status line interval (0 to disable)")
    p.add_argument("--quiet", action="store_true", help="don't print each new filing")
    p.add_argument("--no-report", action="store_true", help="skip the report at the end")
    p.add_argument("--no-events", action="store_true", help="don't group filings into events")
    p.add_argument("--securities-dir", default=str(securities_mod.DEFAULT_DIR), help="folder with security list CSVs")
    p.add_argument("--decide", action="store_true", help="decide new events live with the LLM (see the decide-* options)")
    p.add_argument("--health-file", help="touch this file every 15 s while polling works (for a container health check)")
    _add_live_options(p, "decide-")
    p.set_defaults(func=cmd_poll)

    p = sub.add_parser("worker", help="decide new events live from the database, without polling")
    p.add_argument("--db", default=default_db(), help=DB_HELP)
    p.add_argument("--health-file", help="touch this file every 15 s while deciding works (for a container health check)")
    p.add_argument("--duration", type=parse_duration, help="stop after e.g. 30m (default: until Ctrl+C)")
    p.add_argument("--heartbeat", type=parse_duration, default=60.0, help="status line interval (0 to disable)")
    p.add_argument("--securities-dir", default=str(securities_mod.DEFAULT_DIR), help="folder with security list CSVs")
    p.add_argument("--user-agent", default=DEFAULT_USER_AGENT)
    _add_live_options(p, "")
    p.set_defaults(func=cmd_worker)

    p = sub.add_parser("report", help="compare sources for a recorded run")
    p.add_argument("--db", default=default_db(), help=DB_HELP)
    p.add_argument("--run", type=int, help="run id (default: latest)")
    p.add_argument("--json", action="store_true", help="print the raw numbers as JSON")
    p.add_argument("--session-hours", type=float, default=6.5, help="session length for bandwidth projection")
    p.add_argument("--grace", type=float, default=600.0, help="seconds before a filing counts as missed")
    p.add_argument("--window", type=float, default=900.0, help="seconds allowed between NSE and BSE copies")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("securities", help="download or import the lists that map companies to ISINs")
    p.add_argument("--download", action="store_true", help="fetch NSE's equity and SME lists")
    p.add_argument("--import", dest="import_files", nargs="+", metavar="CSV", help="add a CSV saved from NSE or BSE")
    p.add_argument("--dir", default=str(securities_mod.DEFAULT_DIR))
    p.add_argument("--user-agent", default=DEFAULT_USER_AGENT)
    p.set_defaults(func=cmd_securities)

    p = sub.add_parser("events", help="list events, or rebuild them from recorded filings")
    p.add_argument("--db", default=default_db(), help=DB_HELP)
    p.add_argument("--rebuild", action="store_true", help="regroup recorded filings into events")
    p.add_argument("--force", action="store_true", help="with --rebuild: also when decisions refer to those events")
    p.add_argument("--run", type=int, help="limit to one run")
    p.add_argument("--type", help="only this event type (results, order_win, ...)")
    p.add_argument("--multi", action="store_true", help="only events seen on both exchanges")
    p.add_argument("--live", action="store_true", help="only events first seen after polling started")
    p.add_argument("--include-routine", action="store_true", help="include routine filings")
    p.add_argument("--limit", type=int, default=50, help="how many events to print (default 50)")
    p.add_argument("--securities-dir", default=str(securities_mod.DEFAULT_DIR))
    p.set_defaults(func=cmd_events)

    p = sub.add_parser("documents", help="test downloading and reading the attachments of recorded events")
    p.add_argument("--db", default=default_db(), help=DB_HELP)
    p.add_argument("--limit", type=int, default=100, help="attachments to test (default 100)")
    p.add_argument("--universe", default=str(documents_mod.DEFAULT_UNIVERSE),
                   help="file of ISINs to test, or 'all' (default: the Nifty 500 list)")
    p.add_argument("--out", default=str(documents_mod.DEFAULT_OUT), help="folder for the downloaded files and the report")
    p.add_argument("--delay", type=float, default=1.0, help="seconds between requests (default 1)")
    p.add_argument("--timeout", type=float, default=60.0, help="seconds to wait for one download")
    p.add_argument("--seed", type=int, default=7, help="which random sample to take")
    p.add_argument("--refetch", action="store_true", help="download again even if the file is already saved")
    p.add_argument("--user-agent", default=DEFAULT_USER_AGENT)
    p.set_defaults(func=cmd_documents)

    p = sub.add_parser("migrate", help="copy a SQLite database into PostgreSQL (or any other store)")
    p.add_argument("--from", dest="source", default=str(DEFAULT_DB), help=f"database to copy (default: {DEFAULT_DB})")
    p.add_argument("--to", dest="target", help="database to copy into (default: STONKS_DB)")
    p.add_argument("--replace", action="store_true", help="empty the target's tables first")
    p.set_defaults(func=cmd_migrate)

    p = sub.add_parser("dbcheck", help="check the database: reachable, row counts, round-trip time")
    p.add_argument("--db", default=default_db(), help=DB_HELP)
    p.add_argument("-n", type=int, default=20, help="queries to time (default 20)")
    p.set_defaults(func=cmd_dbcheck)

    from .decide.pricing import MODELS  # a plain dict; needs none of the decide extras

    p = sub.add_parser("decide", help="decide recorded events with the LLM, as of when each was first seen")
    p.add_argument("--db", default=default_db(), help=DB_HELP)
    p.add_argument("--limit", type=int, default=20, help="newest events to decide (default 20)")
    p.add_argument("--event", type=int, action="append", help="decide this event id (repeatable); ignores --limit")
    p.add_argument("--model", choices=sorted(MODELS), default="haiku",
                   help="haiku (Claude Haiku 5.5, default), sonnet (Claude Sonnet 5.5), or fake (no API call)")
    p.add_argument("--effort", choices=["low", "medium", "high", "default"], default="medium",
                   help="how much the model thinks first (default medium; 'default' leaves it to the API)")
    p.add_argument("--universe", default=str(documents_mod.DEFAULT_UNIVERSE),
                   help="file of ISINs to decide for, or 'all' (default: the Nifty 500 list)")
    p.add_argument("--securities-dir", default=str(securities_mod.DEFAULT_DIR), help="folder with the security lists")
    p.add_argument("--amfi-dir", default=str(companysize_mod.DEFAULT_DIR), help="folder with the imported AMFI sizes")
    p.add_argument("--out", default=str(documents_mod.DEFAULT_OUT), help="folder for downloaded documents")
    p.add_argument("--again", action="store_true", help="redo events this model and prompt already decided")
    p.add_argument("--min-confidence", type=parse_confidence, default=None, help=MIN_CONFIDENCE_HELP)
    p.add_argument("--max-lag", type=parse_duration, default=0.0,
                   help="skip in-session news decided longer than this after it could first be traded, as live "
                        "decisions do (default 0: no limit)")
    p.add_argument("--ignore-timing", action="store_true", help=IGNORE_TIMING_HELP)
    p.add_argument("--max-cost", type=float, default=1.0, help="stop once this many US dollars are spent (default 1)")
    p.add_argument("--timeout", type=float, default=120.0, help="seconds to wait for one model answer")
    p.add_argument("--user-agent", default=DEFAULT_USER_AGENT)
    p.set_defaults(func=cmd_decide)

    p = sub.add_parser("companysize", help="import AMFI's half-yearly list of average market caps (company size)")
    p.add_argument("--pdf", help="the AMFI PDF to import (default: the newest in data\\amfi or data\\securities)")
    p.add_argument("--download", metavar="DATE", help="download the list for the half-year ending DATE (2026-12-31)")
    p.add_argument("--as-of", help="the half-year's last day, if the file name doesn't say (2026-06-30)")
    p.add_argument("--out", default=str(companysize_mod.DEFAULT_DIR), help="folder for the CSV (default data\\amfi)")
    p.add_argument("--universe", default=str(documents_mod.DEFAULT_UNIVERSE), help="ISIN list to check coverage for")
    p.add_argument("--user-agent", default=DEFAULT_USER_AGENT)
    p.set_defaults(func=cmd_companysize)

    p = sub.add_parser("decisions", help="read the recorded decisions")
    p.add_argument("--db", default=default_db(), help=DB_HELP)
    p.add_argument("--model", default="haiku", help="haiku, sonnet, fake, or a full model id (default haiku)")
    p.add_argument("--limit", type=int, default=20, help="newest decisions to show (default 20; 0 for all)")
    p.add_argument("--event", type=int, action="append", help="show the decision for this event id (repeatable)")
    p.add_argument("--action", action="append", choices=["buy", "sell", "none"], help="only these actions")
    p.add_argument("--skipped", action="store_true", help="include events the gate or the document step skipped")
    p.add_argument("--all-prompts", action="store_true", help="include decisions made with earlier prompt versions")
    p.add_argument("--summary", action="store_true", help="counts, tokens, cost and time instead of each decision")
    p.add_argument("--mode", choices=["replay", "live"], default="replay",
                   help="replay (the decide command, default) or live (poll --decide and worker)")
    p.set_defaults(func=cmd_decisions)

    p = sub.add_parser("init", help="create or upgrade the database tables (run once before the services start)")
    p.add_argument("--db", default=default_db(), help=DB_HELP)
    p.add_argument("--wait", type=parse_duration, default=60.0,
                   help="keep trying to reach the database this long (default 60s)")
    p.add_argument("--universe", default=str(documents_mod.DEFAULT_UNIVERSE),
                   help="ISIN list written to the universe table, for the trading service (default %(default)s)")
    p.add_argument("--securities-dir", default=str(securities_mod.DEFAULT_DIR),
                   help="security lists that give each ISIN its NSE symbol (default %(default)s)")
    p.add_argument("--holidays", default=str(holidays_mod.HOLIDAYS_FILE),
                   help="extra holidays for the holidays table, besides the built-in ones (default %(default)s)")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("health", help="exit 0 if a --health-file is fresh (a container health check)")
    p.add_argument("file", help="the file poll or worker touches")
    p.add_argument("--max-age", type=float, default=60.0, help="seconds since the last touch to still count (default 60)")
    p.set_defaults(func=cmd_health)

    p = sub.add_parser("runs", help="list recorded runs")
    p.add_argument("--db", default=default_db(), help=DB_HELP)
    p.set_defaults(func=cmd_runs)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # Windows consoles can't print every company name
        except (AttributeError, ValueError):
            pass
    load_env_file()  # STONKS_DB and friends, before the defaults are read
    holidays_mod.load_file()  # holidays NSE has published since this code was written
    args = make_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.ERROR,
        format="%(asctime)s %(levelname)s %(threadName)s %(message)s",
    )
    _stop_on_sigterm()
    try:
        return args.func(args)
    except KeyboardInterrupt:  # Ctrl+C or SIGTERM before a command's own loop began
        print("\nStopped.", flush=True)
        return 130
