source("R/saladj_acceleration.R")

saladj_verify_drop_amount <- function(drop, day, current) {
  salary <- as.numeric(drop$SALARY)
  years <- as.integer(drop$YEARS)
  accelerated <- isTRUE(is_marked(drop$ACC))
  if (accelerated != isTRUE(is_marked(current$flags[["ACC"]]))) return(FALSE)
  suspended <- isTRUE(is_marked(drop[["(S)"]]))
  if (suspended != isTRUE(is_marked(current$flags[["(S)"]]))) return(FALSE)
  scale <- if (suspended) 0.5 else 1
  if (isTRUE(is_marked(drop$JT)) ||
      isTRUE(is_marked(drop[["TR/IB"]])) || nzchar(drop[["1.XX+"]])) return(FALSE)
  cents <- function(amount) floor(amount * 100 + 0.5 + 1e-8)
  is_pre_july <- format(day, "%m-%d") < "07-01"
  if (accelerated && !is_pre_july && day >= saladj_acc_start && years > 1) {
    week <- drop[["ACC WK"]]
    if (!saladj_valid_week(week) || !isTRUE(current$acc_week == week)) return(FALSE)
    rate <- saladj_acc_rate(salary, years, isTRUE(is_marked(drop$FG)), suspended, 0, week)
    if (!is.finite(rate)) return(FALSE)
    expected <- c(cents(rate), 0)
  } else if (isTRUE(is_marked(drop$FG))) {
    total <- cents(scale * salary * sum(1.1 ^ seq.int(0L, years - 1L)))
    expected <- if (is_pre_july || accelerated) c(total, 0) else c(ceiling(total / 2), floor(total / 2))
  } else {
    expected <- c(cents(scale * 0.6 * salary), cents(scale * 0.3 * salary * (years - 1L)))
    if (is_pre_july || accelerated) expected <- c(cents(scale * salary * (0.6 + 0.3 * (years - 1L))), 0)
  }
  identical(as.numeric(round(c(as.numeric(current$current), as.numeric(current$future)) * 100)), expected)
}

run_saladj_drop_automation <- function(rows, checks, claims, season, now = Sys.time(), mode = 'preview') {
  source("R/nfl_teams.R")
  checked <- as.POSIXct(checks$DATE_raw, tz = "UTC")
  # Only recent exact MFL events belong in this automatic path.
  claimed <- as.POSIXct(claims$claimed_at_utc, tz = "UTC")
  recently_awarded <- claims$drop_row_key[which(claimed <= now & claimed >= now - 7 * 86400)]
  checks <- checks[!is.na(checked) & checked <= now &
    (checked >= now - 7 * 86400 | checks$row_key %in% recently_awarded) & !duplicated(checks$row_key), , drop = FALSE]
  scope <- Sys.getenv("ADL_SALADJ_DROP_SCOPE")
  if (nzchar(scope)) {
    wanted <- trimws(strsplit(scope, ",", fixed = TRUE)[[1]])
    keys <- paste(checks$franchise_id, checks$player_id, as.numeric(checks$DATE_raw), sep = ":")
    if (!length(wanted) || anyDuplicated(wanted) || !all(wanted %in% keys) ||
        sum(keys %in% wanted) != length(wanted)) stop("Unmatched or ambiguous drop scope")
    checks <- checks[keys %in% wanted, , drop = FALSE]
  }
  if (!nrow(checks)) return(invisible(NULL))
  conn <- connect_adl_mfl(season)
  sheet_id <- Sys.getenv("CONTRACT_ADMIN_SHEET_ID", unset = "1Pyw8qVfiBlXNuX0lW0LdjRnBiijfbo2BXHfZMWwLLaw")
  league <- saladj_mfl_json(conn, season, "league")
  if (!identical(league$id, "60206")) stop("Wrong MFL league for SalAdj")
  conferences <- league$conferences$conference
  free <- tryCatch(saladj_mfl_json(conn, season, "freeAgents")$leagueUnit, error = function(e) list())
  free_agents <- setNames(lapply(conferences, function(conf) {
    unit <- Filter(function(row) identical(row$unit, paste0("CONFERENCE", conf$id)), free)
    if (length(unit) != 1L) return(character())
    vapply(saladj_waiver_nodes(unit[[1]]$player), function(p) as.character(p$id), "")
  }), vapply(conferences, function(conf) conf$name, ""))
  {
    credentials <- get_google_service_account_path()
    if (!nzchar(Sys.getenv("GOOGLE_APPLICATION_CREDENTIALS"))) on.exit(unlink(credentials), add = TRUE)
    googlesheets4::gs4_auth(path = credentials)
  }
  if (mode == 'preview') {
    for (conference in c("AFC", "NFC")) {
      grid <- saladj_contract_grid(sheet_id, conference, season)
      message("Verified ", grid$tab, " column layout")
    }
    invisible(saladj_prepare_mfl_adjustment(conn, season, as.character(checks$franchise_id[[1]]), 1, "Read-only verification"))
    message("Verified authenticated MFL commissioner form without submitting it")
  }
  outcomes <- lapply(seq_len(nrow(checks)), function(i) {
    check <- checks[i, , drop = FALSE]
    timestamp <- as.POSIXct(check$DATE_raw, tz = "UTC")
    date <- paste0(as.integer(format(timestamp, "%m", tz = "America/New_York")), "/",
                   as.integer(format(timestamp, "%d", tz = "America/New_York")),
                   format(timestamp, "/%Y %H:%M:%S", tz = "America/New_York"))
    drop <- rows[which(rows$CONF == check$CONF & rows$DATE == date), , drop = FALSE]
    franchise <- Filter(function(x) identical(x$id, check$franchise_id), league$franchises$franchise)
    if (length(franchise) != 1L) stop("Unverified dropping franchise")
    drop <- drop[which(drop$FRAN == mfl_player_team(franchise[[1]]$abbrev) &
      normalize_player_token(drop$PLAYER) == normalize_player_token(check$PLAYER)), , drop = FALSE]
    if (nrow(drop) != 1L) return(NULL)
    # The Curator applies the exact franchise, date, player and salary match.
    # A commissioner-voided test must never reach staging or an MFL write.
    if (isTRUE(is_marked(drop[["RVSD?"]])) &&
        isTRUE(grepl("COMMISSIONER EXCEPTION [", drop$NOTES, fixed = TRUE))) {
      message("Skipping commissioner-voided salary adjustment for ", drop$FRAN, " / ", drop$PLAYER, ".")
      return(NULL)
    }
    salary <- suppressWarnings(as.numeric(drop$SALARY))
    years <- suppressWarnings(as.numeric(drop$YEARS))
    if (!is.finite(salary) || salary <= 0 || !is.finite(years) || years < 1L || years > 6L ||
        years != trunc(years) || !nzchar(drop$CONTRACT)) return(NULL)
    if (!"ACC" %in% names(drop) || is.na(drop$ACC)) drop$ACC <- ""
    if (is.na(drop[["1.XX+"]])) drop[["1.XX+"]] <- ""
    disposition <- saladj_drop_disposition(check, claims, free_agents, now)
    name <- NA_character_
    day <- as.Date(timestamp, tz = "America/New_York")
    status <- if (mode != 'preview') tryCatch({
      if (disposition != "claimed" && isTRUE(startsWith(drop$NOTES, "REVIEW MFL SUSPENSION:")))
        stop("Verify the MFL designation at release before staging or posting")
      name <- paste0(player_first_initial(drop$PLAYER), ". ", player_last_name(drop$PLAYER))
      date_label <- sub("^0", "", sub("/0", "/", format(day, "%m/%d/%y")))
      description <- paste0(name, " - ", years, if (years == 1) " yr" else " yrs",
                            " at $", format(salary, trim = TRUE, scientific = FALSE),
                            " mil dropped ", date_label, if (isTRUE(is_marked(drop$ACC))) " - accelerated" else "")
      mfl <- saladj_mfl_drop_io(conn, season, check$franchise_id, drop$PLAYER, day, description)
      sheet <- saladj_drop_sheet(sheet_id, season, drop, day, name,
        function(current) saladj_verify_drop_amount(drop, day, current))
      # If a release missed a capture, today's MFL write alone cannot
      # fund the already closed week. Keep claims and existing matches readable.
      post <- function(input) {
        week <- drop[["ACC WK"]]
        if (isTRUE(is_marked(drop$ACC)) && saladj_valid_week(week) &&
            length(saladj_acc_cutoffs(season)) >= week)
          stop("ACC WK already captured. Check snapshot corrections before posting.")
        mfl$post(input)
      }
      if (identical(disposition, "unknown")) {
        sheet$stage()
        if (sheet$settled()) "settled" else "unknown"
      } else saladj_process_drop(disposition, sheet$stage, sheet$reverse, sheet$read, mfl$read, post, sheet$entered,
                          post_cleared = mode == "apply", undo = function(actual) {
        a <- claims[claims$drop_row_key == check$row_key, , drop = FALSE]
        stopifnot(nrow(a) == 1L, isTRUE(a$verified_source), sheet$read()$verified)
        undo_award_penalty(conn, season, a, actual, description, sheet$read()$expected_cents)
      })
    }, error = function(e) paste("review", conditionMessage(e), sep = ": ")) else "dry_run"
    data.frame(conference = check$CONF, franchise = drop$FRAN, player = drop$PLAYER, dropped_at_utc = format(timestamp, tz = "UTC"),
               waiver = disposition, result = status,
               waiver_window = saladj_waiver_window(status, check$waiver_matures_at, now),
               sheet_player = name, input_salary = salary, drop_day = as.character(day))
  })
  result <- do.call(rbind, Filter(Negate(is.null), outcomes))
  if (!is.null(result)) {
    print(result, row.names = FALSE)
    if (mode != 'preview' && any(!result$result %in% c("pending", "unknown", "verified", "reversed", "awaiting_mfl", "settled"))) {
      warning("Some SalAdj writes require commissioner review. See posting results.", call. = FALSE)
    }
  }
  invisible(result)
}
