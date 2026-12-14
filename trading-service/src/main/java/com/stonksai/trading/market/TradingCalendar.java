package com.stonksai.trading.market;

import java.time.DayOfWeek;
import java.time.LocalDate;
import java.util.Map;
import java.util.Optional;
import java.util.TreeMap;

/** NSE's trading days: weekdays that aren't holidays. Muhurat trading isn't modelled. */
public final class TradingCalendar {

    private final Map<LocalDate, String> holidays;

    public TradingCalendar(Map<LocalDate, String> holidays) {
        this.holidays = new TreeMap<>(holidays);
    }

    /** Before the holidays are read: every weekday counts as a trading day. */
    public static TradingCalendar weekendsOnly() {
        return new TradingCalendar(Map.of());
    }

    public boolean isTradingDay(LocalDate day) {
        return day.getDayOfWeek() != DayOfWeek.SATURDAY && day.getDayOfWeek() != DayOfWeek.SUNDAY && !holidays.containsKey(day);
    }

    public Optional<String> holiday(LocalDate day) {
        return Optional.ofNullable(holidays.get(day));
    }

    /** Whether any holiday is listed for the year: if not, holidays would look like trading days. */
    public boolean covers(int year) {
        return holidays.keySet().stream().anyMatch(day -> day.getYear() == year);
    }

    public int size() {
        return holidays.size();
    }
}
