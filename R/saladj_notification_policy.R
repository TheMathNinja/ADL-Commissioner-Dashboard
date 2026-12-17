# Missing Contract Admin rows belong to the digest; entered-row errors belong
# to the checker. Pending MFL work is a Monday-morning snapshot reminder.
saladj_pending_reminder_window <- function(now = Sys.time()) {
  local <- as.POSIXlt(now, tz = "America/New_York")
  local$wday == 1L && local$hour < 12L
}

saladj_checker_email_findings <- function(report, now = Sys.time(), exceptions_only = FALSE) {
  if (!nrow(report)) return(report)
  if (exceptions_only) return(report[which(report$issue != "PENDING_MFL_ENTRY"), , drop = FALSE])
  missing_sheet <- report$issue == "MISSING_ENTRY" &
    report$stage == "SalAdj Curator -> Contract Admin Sal Adj"
  pending <- report$issue == "PENDING_MFL_ENTRY"
  keep <- !missing_sheet & (!pending | saladj_pending_reminder_window(now))
  keep[is.na(keep)] <- FALSE
  result <- report[keep, , drop = FALSE]
  # One reminder per pending issue per Monday, without reissuing actual errors.
  if ("issue_key" %in% names(result)) {
    reminders <- result$issue == "PENDING_MFL_ENTRY"
    result$issue_key[reminders] <- paste0(result$issue_key[reminders],
      "|snapshot-reminder-", format(now, "%Y-%m-%d", tz = "America/New_York"))
  }
  result
}

saladj_contract_admin_status <- function(rows, entries, season = get_current_season(),
                                         cash_correction_dates = read_cash_correction_dates()) {
  if (!nrow(rows)) return(character())
  used <- integer()
  vapply(seq_len(nrow(rows)), function(i) {
    row <- rows[i, , drop = FALSE]
    if ("RVSD?" %in% names(row) && is_marked(row[["RVSD?"]][[1]])) return("reversed")
    player <- as.character(row$PLAYER[[1]])
    franchise <- toupper(trimws(as.character(row$FRAN[[1]])))
    cash <- identical(toupper(trimws(player)), "CASH TRADE")
    amount <- parse_amount(row$SALARY[[1]])
    date <- as.Date(parse_saladj_date(row$DATE[[1]], season), tz = "America/New_York")
    dates <- as.Date(parse_saladj_date(entries$entered_at, season), tz = "America/New_York")
    identity <- vapply(entries$description, function(name) {
      description_matches_expected(name, player, cash) ||
        description_suspected_name_match(name, player, cash)
    }, logical(1))
    amount_matches <- !is.na(entries$input_salary) & !is.na(amount) &
      abs(entries$input_salary - amount) < 0.005
    same_date <- !is.na(dates) & !is.na(date) & dates == date
    # Undated legacy rows need matching salary evidence, not just a name.
    compatible_date <- same_date | ((is.na(dates) | is.na(date)) & amount_matches)
    if (cash) {
      entered_date <- cash_correction_entered_date(cash_correction_dates,
        franchise, amount, transaction_day(row$DATE[[1]]))
      if (!is.na(entered_date)) {
        identity <- normalize_player_token(entries$description) == "CASH TRADE"
        amount_matches <- !is.na(entries$input_salary) & abs(entries$input_salary - amount) < 1e-8
        compatible_date <- transaction_day(entries$entered_at) == entered_date
      }
    }
    candidates <- which(identity & compatible_date & !(seq_len(nrow(entries)) %in% used))
    if (cash) candidates <- candidates[amount_matches[candidates]]
    same_franchise <- candidates[entries$franchise[candidates] == franchise]
    if (length(same_franchise)) {
      used <<- c(used, same_franchise[[1]])
      return("recorded")
    }
    # An exact player/contract/date under the wrong franchise needs correction,
    # not a second entry. Cash amounts alone never establish another trade.
    other <- if (cash) integer() else candidates[same_date[candidates] & amount_matches[candidates]]
    if (length(other) == 1L) {
      used <<- c(used, other[[1]])
      return("recorded_needs_review")
    }
    "missing"
  }, character(1))
}

# Compare the snapshot time, not the later email time. Only a fresh check
# after the Curator's scheduled run can establish an overdue outcome.
saladj_waiver_window <- function(result, deadline, checked_at) {
  known <- is.finite(deadline) & is.finite(checked_at)
  ifelse(!result %in% c("unknown", "pending") | !known, "review",
         ifelse(as.numeric(checked_at) < as.numeric(deadline), "waiting", "due"))
}

saladj_posting_alerts <- function(posting) {
  # A missing deadline or legacy file must never silently hide an exception.
  if (!"waiver_window" %in% names(posting)) posting$waiver_window <- rep("review", nrow(posting))
  waiting <- posting$result %in% "unknown" & posting$waiver_window %in% "waiting"
  posting <- posting[!waiting, , drop = FALSE]
  # Action text is part of the receipt key. A premature legacy notice must
  # not consume the one alert for an unresolved post-deadline check.
  posting$action <- ifelse(posting$result == "unknown",
    ifelse(posting$waiver_window %in% "due",
      "Waiver deadline passed. Verify the unresolved outcome. No MFL charge was submitted.",
      "Verify the waiver outcome. No MFL charge was submitted."),
    paste("Review automatic posting result:", posting$result))
  posting
}

# Keep the full reconciliation CSV. For mail only, omit a pending total
# when every nonzero unchecked entry is a uniquely matched waiver hold.
saladj_defer_waiver_totals <- function(report, sheet, holds, season) {
  pending <- which(report$issue == "PENDING_MFL_ENTRY")
  if (!length(pending) || !nrow(holds)) return(report)
  days <- as.Date(parse_saladj_date(sheet$entered_at, season), tz = "America/New_York")
  held <- rep(FALSE, nrow(sheet))
  for (i in seq_len(nrow(holds))) {
    hit <- which(sheet$franchise == holds$franchise[i] &
      as.character(days) == holds$drop_day[i] &
      normalize_player_token(sheet$player) == normalize_player_token(holds$sheet_player[i]) &
      abs(sheet$input_salary - as.numeric(holds$input_salary[i])) < 0.005)
    if (length(hit) == 1L) held[hit] <- TRUE
  }
  keep <- rep(TRUE, nrow(report))
  for (i in pending) {
    rows <- which(sheet$franchise == report$expected_franchise[i] &
                  !sheet$is_entered & sheet$penalty_amount != 0)
    if (length(rows) && all(held[rows])) keep[i] <- FALSE
    if (any(held[rows]) && !all(held[rows])) {
      due <- rows[!held[rows]]
      details <- paste(sprintf("%s ($%.2f; %s row %s)", sheet$player[due],
        sheet$penalty_amount[due], sheet$sheet_tab[due], sheet$sheet_row[due]), collapse = "; ")
      report$pending_entry_details[i] <- details
      report$action[i] <- paste("Review only these pending MFL entries (waiver holds excluded):", details)
    }
  }
  report[keep, , drop = FALSE]
}
