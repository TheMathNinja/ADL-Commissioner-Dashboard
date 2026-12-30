if (!exists("paced_mfl_get", mode = "function")) source("R/saladj_http.R")
library(dplyr)
library(readr)
library(tibble)

source("R/roster_source.R")
source("R/cash_trade_limits.R")
source("R/roster_readiness.R")
source("R/low_snap_lineup_review.R")
source("R/final_lineup_review.R")
source("R/cap_money.R")
source("R/cap_salary_rules.R")

`%||%` <- function(x, y) {
  if (is.null(x) || length(x) == 0 || (length(x) == 1 && is.na(x))) y else x
}

commissioner_alert_dir <- function() {
  Sys.getenv("ADL_ALERT_DIR", unset = file.path("data", "commissioner_alerts"))
}

commissioner_alert_path <- function(name, season = get_current_season(), week = NULL, ext = "csv") {
  dir.create(commissioner_alert_dir(), recursive = TRUE, showWarnings = FALSE)
  week_part <- if (is.null(week) || is.na(week)) "" else paste0("_week", sprintf("%02d", as.integer(week)))
  file.path(commissioner_alert_dir(), paste0(name, "_", season, week_part, ".", ext))
}

commissioner_alert_report_dir <- function() {
  Sys.getenv("ADL_ALERT_REPORT_DIR", unset = file.path("data", "commissioner_alert_reports"))
}

commissioner_alert_report_path <- function(season = get_current_season(), week = NULL, checked_date = Sys.Date()) {
  dir.create(commissioner_alert_report_dir(), recursive = TRUE, showWarnings = FALSE)
  week_part <- if (is.null(week) || is.na(week)) "" else paste0("_week", sprintf("%02d", as.integer(week)))
  file.path(
    commissioner_alert_report_dir(),
    paste0("commissioner_alert_report_", checked_date, "_", season, week_part, ".csv")
  )
}

commissioner_alert_report_metadata_path <- function(season = get_current_season(), week = NULL, checked_date = Sys.Date()) {
  dir.create(commissioner_alert_report_dir(), recursive = TRUE, showWarnings = FALSE)
  week_part <- if (is.null(week) || is.na(week)) "" else paste0("_week", sprintf("%02d", as.integer(week)))
  file.path(
    commissioner_alert_report_dir(),
    paste0("commissioner_alert_report_metadata_", checked_date, "_", season, week_part, ".csv")
  )
}

write_commissioner_alert_report <- function(alerts, season = get_current_season(), week = NULL, checked_at = Sys.time()) {
  checked_at <- as.POSIXct(checked_at, tz = "UTC")
  checked_date <- as.Date(lubridate::with_tz(checked_at, "America/New_York"))
  report_path <- commissioner_alert_report_path(season, week, checked_date = checked_date)
  metadata_path <- commissioner_alert_report_metadata_path(season, week, checked_date = checked_date)

  write_csv(alerts, report_path, na = "")
  write_csv(
    tibble(
      season = season,
      week = week %||% NA_integer_,
      checked_at = format(checked_at, "%Y-%m-%d %H:%M:%S %Z"),
      checked_date = as.character(checked_date),
      report_file = basename(report_path),
      row_count = nrow(alerts)
    ),
    metadata_path,
    na = ""
  )

  report_path
}

commissioner_salary_cap <- function(season = get_current_season()) {
  env_value <- suppressWarnings(as.numeric(Sys.getenv(paste0("ADL_SALARY_CAP_", season), unset = NA_character_)))
  if (!is.na(env_value)) return(env_value)

  caps <- c(
    `2025` = 226.20,
    `2026` = 244.00
  )
  value <- caps[[as.character(season)]]
  if (is.null(value) || is.na(value)) {
    stop("Missing ADL salary cap for ", season, ". Set ADL_SALARY_CAP_", season, ".", call. = FALSE)
  }
  value
}

fetch_mfl_salary_cap_adjustments <- function(season = get_current_season()) {
  conn <- connect_adl_mfl(season)
  franchise_tbl <- tibble::as_tibble(ffscrapr::ff_franchises(conn))
  franchises <- franchise_tbl |>
    transmute(
      franchise_id = as.character(.data$franchise_id),
      franchise_name = as.character(coalesce_col(franchise_tbl, c("franchise_name", "name"))),
      franchise = as.character(coalesce_col(franchise_tbl, c("franchise", "franchise_abbrev", "abbrev"), NA_character_))
    )

  raw <- ffscrapr::mfl_getendpoint(conn, "salaryAdjustments")[["content"]][["salaryAdjustments"]][["salaryAdjustment"]]
  if (is.null(raw) || length(raw) == 0) {
    return(franchises |> mutate(salary_cap_adjustments = 0, adjustment_count = 0L))
  }

  adjustments <- bind_rows(lapply(raw, tibble::as_tibble)) |>
    transmute(
      franchise_id = as.character(.data$franchise_id),
      amount = suppressWarnings(as.numeric(.data$amount))
    ) |>
    group_by(.data$franchise_id) |>
    summarize(
      salary_cap_adjustments = round_cap_money(sum(.data$amount, na.rm = TRUE)),
      adjustment_count = n(),
      .groups = "drop"
    )

  franchises |>
    left_join(adjustments, by = "franchise_id") |>
    mutate(
      salary_cap_adjustments = coalesce(.data$salary_cap_adjustments, 0),
      adjustment_count = coalesce(.data$adjustment_count, 0L)
    )
}

normalize_alert_status <- function(x) {
  x <- toupper(trimws(as.character(x %||% "")))
  dplyr::case_when(
    x %in% c("ROSTER", "ACTIVE", "ACTIVE_ROSTER") ~ "Active",
    x %in% c("TAXI", "TAXI_SQUAD") ~ "Taxi",
    TRUE ~ trimws(as.character(x))
  )
}

active_roster_rows <- function(rosters) {
  rosters |>
    mutate(roster_status = normalize_alert_status(.data$roster_status)) |>
    filter(.data$roster_status == "Active")
}

taxi_roster_rows <- function(rosters) {
  rosters |>
    mutate(roster_status = normalize_alert_status(.data$roster_status)) |>
    filter(.data$roster_status == "Taxi")
}

injured_reserve_rows <- function(rosters) {
  rosters |>
    mutate(roster_status = toupper(normalize_alert_status(.data$roster_status))) |>
    filter(.data$roster_status %in% c("IR", "INJURED_RESERVE", "INJURED RESERVE"))
}

salary_cap_cutoff_date <- function(season = get_current_season()) {
  as.Date(paste0(season, "-07-01"))
}

salary_cap_uses_all_roster_salaries <- function(season = get_current_season(), checked_date = Sys.Date()) {
  as.Date(checked_date) >= salary_cap_cutoff_date(season)
}

salary_cap_suspension_excluded_rows <- function(rosters) {
  roster_tbl <- tibble::as_tibble(rosters)
  status <- toupper(trimws(as.character(coalesce_col(
    roster_tbl,
    c("player_status", "injury_status", "injuryStatus", "injury_status_full", "injury", "inj", "status_code", "status"),
    ""
  ))))
  status %in% c("S", "(S)", "SUSP", "SUSPENDED") | grepl("SUSP", status)
}

roster_ir_designation <- function(x) {
  status <- toupper(trimws(as.character(x %||% "")))
  grepl("\\(I\\)", status) |
    status %in% c(
      "I",
      "INJURED", "INJURED RESERVE", "INJURED_RESERVE",
      "IR", "IR-R", "IR-PUP", "IR-NFI", "PUP", "NFI"
    )
}

roster_move_details_needed <- function(details, needed) {
  details <- as.character(details %||% "")
  parts <- trimws(strsplit(details, ";", fixed = TRUE)[[1]])
  parts <- parts[nzchar(parts)]
  needed <- suppressWarnings(as.integer(needed %||% 0L))
  if (!length(parts) || is.na(needed) || needed <= 0L) return("")
  paste(head(parts, needed), collapse = "; ")
}

adl_sd_minimum <- function(season = get_current_season()) {
  configured <- suppressWarnings(as.numeric(Sys.getenv(paste0("ADL_SD_MIN_", season), unset = NA_character_)))
  if (!is.na(configured)) return(configured)
  mins <- c(
    `2020` = 1.32,
    `2021` = 1.22,
    `2022` = 1.39,
    `2023` = 1.50,
    `2024` = 1.70,
    `2025` = 1.86,
    `2026` = 2.01
  )
  value <- mins[[as.character(season)]]
  if (is.null(value) || is.na(value)) {
    stop("Missing ADL SD minimum for ", season, ". Set ADL_SD_MIN_", season, ".", call. = FALSE)
  }
  value
}

round_up_to_tenth <- function(x) {
  ceiling(as.numeric(x) * 10) / 10
}

read_commissioner_offseason_windows <- function(season = get_current_season()) {
  path <- Sys.getenv("ADL_INACTIVITY_CONFIG", unset = file.path("data", "source", paste0("offseason_inactivity_windows_", season, ".csv")))
  if (!file.exists(path)) return(tibble(event_type = character(), event_name = character(), start_at = character(), end_at = character(), deadline_at = character()))
  read_csv(path, show_col_types = FALSE) |>
    mutate(across(everything(), ~ trimws(as.character(.x))))
}

parse_commissioner_et_datetime <- function(x) {
  x <- trimws(as.character(x %||% ""))
  x[!nzchar(x)] <- NA_character_
  as.POSIXct(x, tz = "America/New_York")
}

commissioner_window_time <- function(season = get_current_season(), event_type, event_name = NULL, field = "end_at", default = NA) {
  windows <- read_commissioner_offseason_windows(season)
  row <- windows |>
    filter(.data$event_type == .env$event_type)
  if (!is.null(event_name)) {
    row <- row |> filter(toupper(.data$event_name) == toupper(.env$event_name))
  }
  row <- row |> slice_head(n = 1)
  if (!nrow(row) || !field %in% names(row)) return(default)
  parsed <- parse_commissioner_et_datetime(row[[field]][[1]])
  if (is.na(parsed)) default else parsed
}

udfa_salary_check_start <- function(season = get_current_season()) {
  commissioner_window_time(
    season = season,
    event_type = "pre_ufa_auction",
    event_name = "UDFA",
    field = "end_at",
    default = as.POSIXct(paste0(season, "-05-15 00:00:00"), tz = "America/New_York")
  )
}

ufa_ng_bid_adjustment_start <- function(season = get_current_season()) {
  ufa_start <- commissioner_window_time(
    season = season,
    event_type = "ufa_auction",
    event_name = "UFA Auction",
    field = "start_at",
    default = NA
  )
  if (is.na(ufa_start)) {
    ufa_start <- commissioner_window_time(
      season = season,
      event_type = "ufa_auction_first_three_days",
      event_name = "UFA",
      field = "start_at",
      default = as.POSIXct(paste0(season, "-06-15 12:00:00"), tz = "America/New_York")
    )
  }
  start_date <- as.Date(lubridate::with_tz(ufa_start, "America/New_York")) + 7
  as.POSIXct(paste0(start_date, " 00:00:01"), tz = "America/New_York")
}

derive_udfa_price <- function(rosters, season = get_current_season()) {
  roster_tbl <- tibble::as_tibble(rosters) |>
    mutate(
      contract = as.character(.data$contract %||% ""),
      prev_salary = suppressWarnings(as.numeric(.data$prev_salary))
    ) |>
    filter(
      grepl(paste0("\\b", .env$season, "\\s+UDFA\\b"), .data$contract, ignore.case = TRUE),
      !is.na(.data$prev_salary),
      .data$prev_salary > 0
    )
  if (!nrow(roster_tbl)) return(NA_real_)

  roster_tbl |>
    count(.data$prev_salary, sort = TRUE) |>
    arrange(desc(.data$n), .data$prev_salary) |>
    slice_head(n = 1) |>
    pull(.data$prev_salary)
}

commissioner_only_alert_types <- function() {
  c("MFL Salary Data Error", "Salary Adjustments", final_lineup_digest_types())
}

final_lineup_digest_types <- function() c("Final Lineup Review", "Final Lineup Review Correction")

is_commissioner_only_alert <- function(alerts) {
  alert_tbl <- tibble::as_tibble(alerts)
  if (!nrow(alert_tbl)) return(logical())
  explicit <- if ("commissioner_only" %in% names(alert_tbl)) {
    coalesce(as.logical(alert_tbl$commissioner_only), FALSE)
  } else {
    rep(FALSE, nrow(alert_tbl))
  }
  explicit | alert_tbl$alert_type %in% commissioner_only_alert_types()
}

empty_adjustment_alert_rows <- function() {
  tibble(
    alert_type = character(),
    severity = character(),
    conference = character(),
    franchise = character(),
    franchise_name = character(),
    rule = character(),
    observed = character(),
    details = character(),
    commissioner_only = logical()
  )
}

evaluate_salary_adjustment_alerts <- function(rosters, season = get_current_season(), checked_at = Sys.time(),
                                              emergency_contracts = tibble()) {
  if (as.POSIXct(checked_at, tz = "America/New_York") < udfa_salary_check_start(season)) {
    return(empty_adjustment_alert_rows())
  }
  roster_tbl <- tibble::as_tibble(rosters) |>
    mutate(prev_salary = suppressWarnings(as.numeric(.data$prev_salary)))

  salary_data_errors <- roster_tbl |>
    filter(!is.finite(.data$prev_salary) | .data$prev_salary <= 0)
  if (nrow(emergency_contracts)) {
    salary_data_errors <- anti_join(salary_data_errors, emergency_contracts,
      by = c("conference", "franchise", "player_id"), na_matches = "never")
  }
  salary_data_errors <- salary_data_errors |>
    transmute(
      alert_type = "MFL Salary Data Error",
      severity = "warning",
      conference,
      franchise,
      franchise_name,
      rule = "Every rostered player must have a valid non-zero MFL salary",
      observed = paste0(.data$player, ": missing or invalid MFL salary"),
      details = "Verify whether this was an emergency add or an accidental or unauthorized add. Resolve the acquisition and contract before the next official cap snapshot.",
      commissioner_only = TRUE
    )

  udfa_price <- derive_udfa_price(rosters, season = season)
  if (is.na(udfa_price)) return(salary_data_errors)

  below_udfa <- roster_tbl |>
    filter(!is.na(.data$prev_salary), .data$prev_salary > 0, .data$prev_salary + 0.0001 < .env$udfa_price) |>
    transmute(
      alert_type = "Salary Adjustments",
      severity = "warning",
      conference,
      franchise = NA_character_,
      franchise_name = NA_character_,
      rule = "Salary adjustment needed",
      observed = paste0(.data$player, " in ", .data$conference, " has salary below UDFA. Please adjust."),
      details = paste0("Current salary: ", format_millions(.data$prev_salary), "; UDFA salary: ", format_millions(.env$udfa_price), "."),
      commissioner_only = TRUE
    )

  bind_rows(salary_data_errors, below_udfa)
}

collect_commissioner_named_records <- function(x, names_any = character()) {
  out <- list()
  visit <- function(value) {
    if (is.null(value)) return(NULL)
    if (inherits(value, "data.frame")) {
      out[[length(out) + 1L]] <<- tibble::as_tibble(value)
      return(NULL)
    }
    if (!is.list(value)) return(NULL)
    value_names <- names(value) %||% character()
    if (length(value_names) && length(intersect(tolower(value_names), tolower(names_any)))) {
      out[[length(out) + 1L]] <<- tibble::as_tibble(as.list(value))
    }
    invisible(lapply(value, visit))
  }
  visit(x)
  if (!length(out)) return(tibble())
  bind_rows(out)
}

normalize_commissioner_auction_records <- function(records, rosters) {
  tbl <- tibble::as_tibble(records)
  if (!nrow(tbl)) {
    return(tibble(player_id = character(), player_name = character(), bid_amount = numeric()))
  }
  player_id <- as.character(coalesce_col(tbl, c("player_id", "playerId", "player", "id"), NA_character_))
  player_name <- as.character(coalesce_col(tbl, c("player_name", "playerName", "name"), NA_character_))
  bid_raw <- as.character(coalesce_col(tbl, c("amount", "bid", "highBid", "currentBid", "current_bid", "price", "salary"), NA_character_))
  player_lookup <- rosters |>
    distinct(.data$player_id, .data$player, .data$player_name, .data$player_team, .data$player_pos)
  tibble(player_id = player_id, player_name = player_name, bid_amount = suppressWarnings(as.numeric(gsub("[$,]", "", bid_raw)))) |>
    filter(!is.na(.data$player_id), nzchar(.data$player_id), !is.na(.data$bid_amount)) |>
    left_join(player_lookup, by = "player_id") |>
    mutate(
      player_label = coalesce(
        .data$player,
        trimws(paste(.data$player_name, .data$player_team, .data$player_pos)),
        .data$player_name,
        .data$player_id
      )
    ) |>
    distinct(.data$player_id, .data$bid_amount, .keep_all = TRUE)
}

fetch_mfl_auction_adjustment_records <- function(season = get_current_season(), rosters) {
  if (!requireNamespace("ffscrapr", quietly = TRUE)) return(tibble())
  conn <- connect_adl_mfl(season)
  payloads <- lapply(c("auctionResults", "auctions", "auction"), function(endpoint) {
    tryCatch(
      ffscrapr::mfl_getendpoint(conn, endpoint)[["content"]],
      error = function(e) NULL
    )
  })
  records <- bind_rows(lapply(payloads, collect_commissioner_named_records, names_any = c("player_id", "playerId", "player", "amount", "bid", "highBid", "currentBid", "price")))
  normalize_commissioner_auction_records(records, rosters)
}

evaluate_bid_adjustment_alerts <- function(rosters, season = get_current_season(), checked_at = Sys.time(), force_live = FALSE) {
  checked_at <- as.POSIXct(checked_at, tz = "America/New_York")
  if (checked_at < ufa_ng_bid_adjustment_start(season) || checked_at >= commissioner_alert_cutdown_datetime(season, "final_roster_cutdown")) {
    return(empty_adjustment_alert_rows())
  }
  if (!isTRUE(force_live)) return(empty_adjustment_alert_rows())

  sd_min <- adl_sd_minimum(season)
  required_bid <- round_up_to_tenth(sd_min)
  auction_records <- tryCatch(
    fetch_mfl_auction_adjustment_records(season = season, rosters = rosters),
    error = function(e) {
      warning("MFL auction records unavailable for bid-adjustment check: ", conditionMessage(e), call. = FALSE)
      tibble()
    }
  )
  if (!nrow(auction_records)) return(empty_adjustment_alert_rows())

  auction_records |>
    filter(.data$bid_amount > 0, .data$bid_amount + 0.0001 < .env$sd_min) |>
    transmute(
      alert_type = "Salary Adjustments",
      severity = "warning",
      conference = NA_character_,
      franchise = NA_character_,
      franchise_name = NA_character_,
      rule = "Bid adjustment needed",
      observed = paste0(.data$player_label, " needs an auction bid adjustment up to an SD minimum bid (", format_millions(.env$required_bid), ")."),
      details = paste0("Current auction bid: ", format_millions(.data$bid_amount), "; SD Minimum: ", format_millions(.env$sd_min), "."),
      commissioner_only = TRUE
    )
}

commissioner_alert_cutdown_datetime <- function(season = get_current_season(), cutdown_id) {
  defaults <- tibble(
    cutdown_id = c("roster_cutdown_1", "final_roster_cutdown"),
    month_day = c("08-31", "09-07"),
    hour = c(12L, 12L),
    minute = c(0L, 0L)
  )

  row <- defaults |> filter(.data$cutdown_id == .env$cutdown_id)
  if (!nrow(row)) stop("Unknown roster cutdown id: ", cutdown_id, call. = FALSE)

  env_name <- paste0("ADL_", toupper(cutdown_id), "_AT")
  configured <- Sys.getenv(env_name, unset = "")
  if (nzchar(configured)) {
    parsed <- as.POSIXct(configured, tz = "America/New_York")
    if (is.na(parsed)) stop(env_name, " must parse as a datetime.", call. = FALSE)
    return(parsed)
  }

  as.POSIXct(
    sprintf("%s-%s %02d:%02d:00", season, row$month_day[[1]], row$hour[[1]], row$minute[[1]]),
    tz = "America/New_York"
  )
}

commissioner_alert_roster_cap_rule <- function(season = get_current_season(), checked_at = Sys.time(), cutdown_id = NULL) {
  cutdown_id <- cutdown_id %||% {
    checked_at <- as.POSIXct(checked_at, tz = "America/New_York")
    if (checked_at >= commissioner_alert_cutdown_datetime(season, "final_roster_cutdown")) {
      "final_roster_cutdown"
    } else if (checked_at >= commissioner_alert_cutdown_datetime(season, "roster_cutdown_1")) {
      "roster_cutdown_1"
    } else {
      "offseason"
    }
  }

  if (identical(cutdown_id, "final_roster_cutdown")) {
    return(list(
      cutdown_id = "final_roster_cutdown",
      report_subject = "ADL Final Roster Cutdown report",
      violation_subject = "ADL Final Roster Cutdown violation",
      min_active = 40L,
      max_active_taxi = NULL,
      max_non_exempt_active_taxi = 45L,
      max_exempt_active_taxi = 2L,
      exempt_statuses = c("SUSPENDED", "HOLDOUT")
    ))
  }

  if (identical(cutdown_id, "roster_cutdown_1")) {
    return(list(
      cutdown_id = "roster_cutdown_1",
      report_subject = "ADL Roster Cutdown 1 report",
      violation_subject = "ADL Roster Cutdown 1 violation",
      min_active = 40L,
      max_active_taxi = 68L,
      max_non_exempt_active_taxi = NULL,
      max_exempt_active_taxi = NULL,
      exempt_statuses = character()
    ))
  }

  list(
    cutdown_id = "offseason",
    report_subject = NULL,
    violation_subject = NULL,
    min_active = 40L,
    max_active_taxi = 75L,
    max_non_exempt_active_taxi = NULL,
    max_exempt_active_taxi = NULL,
    exempt_statuses = character()
  )
}

roster_cutdown_rule <- function(season = get_current_season(), cutdown_id) {
  commissioner_alert_roster_cap_rule(season = season, cutdown_id = cutdown_id)
}

evaluate_roster_cap_alerts <- function(rosters, min_active = NULL, max_active_taxi = NULL, rule = NULL, season = get_current_season(), checked_at = Sys.time()) {
  rule <- rule %||% commissioner_alert_roster_cap_rule(season = season, checked_at = checked_at)
  min_active <- min_active %||% rule$min_active %||% 40L
  max_active_taxi <- max_active_taxi %||% rule$max_active_taxi
  max_non_exempt_active_taxi <- rule$max_non_exempt_active_taxi
  max_exempt_active_taxi <- rule$max_exempt_active_taxi
  exempt_statuses <- toupper(rule$exempt_statuses %||% character())
  roster_tbl <- tibble::as_tibble(rosters)

  roster_counts <- rosters |>
    mutate(
      roster_status = normalize_alert_status(.data$roster_status),
      player_status = as.character(coalesce_col(.env$roster_tbl, c("player_status", "injury_status", "injuryStatus", "injury_status_full", "injury", "inj", "status_code"), NA_character_)),
      player_status_key = toupper(trimws(.data$player_status)),
      player_label = as.character(coalesce_col(.env$roster_tbl, c("player", "player_name", "name", "player_id"), "Unknown player")),
      player_exempt_status = case_when(
        .data$player_status_key %in% c("S", "(S)", "SUSP", "SUSPENDED") | grepl("SUSP", .data$player_status_key) ~ "SUSPENDED",
        .data$player_status_key %in% c("H", "(H)", "HOLDOUT") | grepl("HOLDOUT", .data$player_status_key) ~ "HOLDOUT",
        TRUE ~ NA_character_
      ),
      active_taxi_player = .data$roster_status %in% c("Active", "Taxi"),
      exempt_player = .data$active_taxi_player & .data$player_exempt_status %in% .env$exempt_statuses,
      ir_move_candidate = .data$active_taxi_player & !.data$exempt_player & roster_ir_designation(.data$player_status),
      ir_move_detail = paste0(.data$player_label, " from ", .data$roster_status, " to Injured Reserve")
    ) |>
    group_by(.data$conference, .data$franchise, .data$franchise_name) |>
    summarize(
      active_players = sum(.data$roster_status == "Active", na.rm = TRUE),
      taxi_players = sum(.data$roster_status == "Taxi", na.rm = TRUE),
      active_plus_taxi = sum(.data$roster_status %in% c("Active", "Taxi"), na.rm = TRUE),
      non_exempt_active_players = sum(.data$roster_status == "Active" & !.data$exempt_player, na.rm = TRUE),
      non_exempt_taxi_players = sum(.data$roster_status == "Taxi" & !.data$exempt_player, na.rm = TRUE),
      non_exempt_active_plus_taxi = sum(.data$active_taxi_player & !.data$exempt_player, na.rm = TRUE),
      exempt_active_plus_taxi = sum(.data$exempt_player, na.rm = TRUE),
      ir_movable_active_taxi = sum(.data$ir_move_candidate, na.rm = TRUE),
      ir_move_details = paste(.data$ir_move_detail[.data$ir_move_candidate], collapse = "; "),
      .groups = "drop"
    )

  bind_rows(
    roster_counts |>
      filter(.data$active_players < .env$min_active) |>
      transmute(
        alert_type = "Roster Cap Violation",
        severity = "violation",
        conference,
        franchise,
        franchise_name,
        rule = paste0("At least ", .env$min_active, " players on Active Roster"),
        observed = paste0(.data$active_players, " active players"),
        details = paste0(.env$min_active - .data$active_players, " below minimum")
      ),
    if (!is.null(max_active_taxi)) {
      roster_counts |>
        filter(.data$active_plus_taxi > .env$max_active_taxi, .data$active_plus_taxi - .data$ir_movable_active_taxi > .env$max_active_taxi) |>
        transmute(
          alert_type = "Roster Cap Violation",
          severity = "violation",
          conference,
          franchise,
          franchise_name,
          rule = paste0("Maximum ", .env$max_active_taxi, " players on Active Roster + Taxi Squad"),
          observed = paste0(.data$active_plus_taxi, " active/taxi players"),
          details = paste0(
            .data$active_plus_taxi - .env$max_active_taxi,
            " above maximum (",
            .data$active_players,
            " Active + ",
            .data$taxi_players,
            " Taxi)"
          )
        )
    },
    if (!is.null(max_active_taxi)) {
      roster_counts |>
        filter(.data$active_plus_taxi > .env$max_active_taxi, .data$active_plus_taxi - .data$ir_movable_active_taxi <= .env$max_active_taxi) |>
        transmute(
          alert_type = "Roster Warning",
          severity = "warning",
          conference,
          franchise,
          franchise_name,
          rule = paste0("Maximum ", .env$max_active_taxi, " players on Active Roster + Taxi Squad"),
          observed = paste0(.data$active_plus_taxi, " active/taxi players"),
          details = paste0(
            "Move ",
            unname(mapply(roster_move_details_needed, .data$ir_move_details, .data$active_plus_taxi - .env$max_active_taxi)),
            " to be fully compliant."
          )
        )
    },
    if (!is.null(max_non_exempt_active_taxi)) {
      roster_counts |>
        filter(
          .data$non_exempt_active_plus_taxi > .env$max_non_exempt_active_taxi,
          .data$non_exempt_active_plus_taxi - .data$ir_movable_active_taxi > .env$max_non_exempt_active_taxi
        ) |>
        transmute(
          alert_type = "Roster Cap Violation",
          severity = "violation",
          conference,
          franchise,
          franchise_name,
          rule = paste0("Maximum ", .env$max_non_exempt_active_taxi, " non-suspended/non-holdout players on Active Roster + Taxi Squad"),
          observed = paste0(.data$non_exempt_active_plus_taxi, " non-suspended/non-holdout Active + Taxi players"),
          details = paste0(
            .data$non_exempt_active_plus_taxi - .env$max_non_exempt_active_taxi,
            " above maximum (",
            .data$non_exempt_active_players,
            " Active + ",
            .data$non_exempt_taxi_players,
            " Taxi)"
          )
        )
    },
    if (!is.null(max_non_exempt_active_taxi)) {
      roster_counts |>
        filter(
          .data$non_exempt_active_plus_taxi > .env$max_non_exempt_active_taxi,
          .data$non_exempt_active_plus_taxi - .data$ir_movable_active_taxi <= .env$max_non_exempt_active_taxi
        ) |>
        transmute(
          alert_type = "Roster Warning",
          severity = "warning",
          conference,
          franchise,
          franchise_name,
          rule = paste0("Maximum ", .env$max_non_exempt_active_taxi, " non-suspended/non-holdout players on Active Roster + Taxi Squad"),
          observed = paste0(.data$non_exempt_active_plus_taxi, " non-suspended/non-holdout Active + Taxi players"),
          details = paste0(
            "Move ",
            unname(mapply(roster_move_details_needed, .data$ir_move_details, .data$non_exempt_active_plus_taxi - .env$max_non_exempt_active_taxi)),
            " to be fully compliant."
          )
        )
    },
    if (!is.null(max_exempt_active_taxi)) {
      roster_counts |>
        filter(.data$exempt_active_plus_taxi > .env$max_exempt_active_taxi) |>
        transmute(
          alert_type = "Roster Cap Violation",
          severity = "violation",
          conference,
          franchise,
          franchise_name,
          rule = paste0("Maximum ", .env$max_exempt_active_taxi, " Suspended/Holdout players on Active Roster + Taxi Squad"),
          observed = paste0(.data$exempt_active_plus_taxi, " suspended/holdout players"),
          details = paste0(.data$exempt_active_plus_taxi - .env$max_exempt_active_taxi, " above maximum")
        )
    }
  )
}

commissioner_roster_compliance_summary <- function(rosters, alerts) {
  franchises <- rosters |>
    distinct(.data$conference, .data$franchise, .data$franchise_name)
  violating <- unique(alerts$franchise %||% character())
  violating_teams <- sum(toupper(franchises$franchise) %in% toupper(violating))

  tibble(
    total_teams = nrow(franchises),
    violating_teams = violating_teams,
    compliant_teams = nrow(franchises) - violating_teams
  )
}

evaluate_contract_years_alerts <- function(rosters, max_active_years = 120L) {
  active_roster_rows(rosters) |>
    mutate(prev_years = suppressWarnings(as.numeric(.data$prev_years))) |>
    group_by(.data$conference, .data$franchise, .data$franchise_name) |>
    summarize(
      active_contract_years = sum(.data$prev_years, na.rm = TRUE),
      .groups = "drop"
    ) |>
    filter(.data$active_contract_years > .env$max_active_years) |>
    transmute(
      alert_type = "Contract Years Violation",
      severity = "violation",
      conference,
      franchise,
      franchise_name,
      rule = paste0("Active Roster contract years cannot exceed ", .env$max_active_years),
      observed = paste0(.data$active_contract_years, " active contract years"),
      details = paste0(.data$active_contract_years - .env$max_active_years, " over maximum")
    )
}

evaluate_cash_trade_limit_alerts <- function(
  rosters,
  season = get_current_season(),
  saladj_path = file.path("data", "SalAdjCurator_latest.csv")
) {
  if (!file.exists(saladj_path)) return(tibble::tibble())

  violations <- evaluate_cash_trade_limit(
    readr::read_csv(saladj_path, col_types = readr::cols(.default = readr::col_character()), show_col_types = FALSE),
    season = season
  )
  if (!nrow(violations)) return(tibble::tibble())

  franchise_index <- tibble::as_tibble(rosters) |>
    dplyr::transmute(
      franchise = toupper(as.character(.data$franchise)),
      roster_conference = as.character(.data$conference),
      franchise_name = as.character(.data$franchise_name)
    ) |>
    dplyr::distinct(.data$franchise, .keep_all = TRUE)

  violations |>
    dplyr::left_join(franchise_index, by = "franchise") |>
    dplyr::transmute(
      alert_type = "Cash Trade Limit Violation",
      severity = "violation",
      conference = dplyr::coalesce(.data$roster_conference, .data$conference),
      franchise = .data$franchise,
      franchise_name = dplyr::coalesce(.data$franchise_name, .data$franchise),
      rule = paste0(
        "Net cash given or acquired in trades cannot exceed $",
        sprintf("%.2f", .data$limit), "m in ", .data$season
      ),
      observed = paste0(
        "Net cash ", .data$net_direction, ": $", sprintf("%.2f", .data$net_amount), "m"
      ),
      details = paste0(
        "$", sprintf("%.2f", .data$overage), "m above maximum ($",
        sprintf("%.2f", .data$total_given), "m given; $",
        sprintf("%.2f", .data$total_acquired), "m acquired)"
      )
    )
}

format_signed_millions <- function(x) {
  paste0(ifelse(x >= 0, "+$", "-$"), sprintf("%.2f", abs(x)), "m")
}

format_millions <- function(x) {
  paste0("$", sprintf("%.2f", as.numeric(x)), "m")
}

cap_numeric <- function(x) {
  suppressWarnings(as.numeric(gsub("[$,]", "", as.character(x))))
}

salary_cap_week_one_start <- function(season = get_current_season()) {
  as.Date(Sys.getenv("ADL_WEEK_ONE_START", unset = paste0(season, "-09-10")))
}

salary_cap_snapshot_datetime <- function(season = get_current_season(), week) {
  week_one_start <- salary_cap_week_one_start(season)
  if (is.na(week_one_start) || is.na(suppressWarnings(as.integer(week)))) {
    return(as.POSIXct(NA))
  }
  snapshot_date <- week_one_start + (as.integer(week) - 1L) * 7L + 4L
  as.POSIXct(paste0(snapshot_date, " 23:30:00"), tz = "America/New_York")
}

read_cap_rollover_ledger <- function(season, workbook = Sys.getenv("ADL_CAP_ROLLOVER_WORKBOOK")) {
  if (!nzchar(workbook)) {
    workbook <- tempfile(fileext = ".xlsx")
    on.exit(unlink(workbook), add = TRUE)
    sheet_id <- Sys.getenv("CONTRACT_ADMIN_SHEET_ID", unset = "1Pyw8qVfiBlXNuX0lW0LdjRnBiijfbo2BXHfZMWwLLaw")
    response <- httr::GET(
      paste0("https://docs.google.com/spreadsheets/d/", sheet_id, "/export?format=xlsx"),
      httr::timeout(30)
    )
    httr::stop_for_status(response)
    writeBin(httr::content(response, as = "raw"), workbook)
  }
  sheet <- readxl::read_excel(workbook, sheet = "Cap Rollover", range = "A1:HC34", col_names = FALSE,
    col_types = "text", .name_repair = "minimal")
  pricing <- readxl::read_excel(workbook, sheet = "FT5YO $", range = "L2:L4", col_names = FALSE, .name_repair = "minimal")[[1]]
  finals <- 1L + 12L * seq_len(17L)
  cap_position <- match("FRAN CAP", as.character(sheet[1, ]))
  if (!isTRUE(as.integer(pricing[1]) == season) || !is.finite(cap_numeric(pricing[3])) ||
      is.na(cap_position) || !identical(as.character(sheet[2, finals]), rep("Final", 17L))) {
    stop("Contract Admin Cap Rollover layout or season could not be verified.")
  }
  franchises <- as.character(sheet[[1]][3:34])
  caps <- cap_numeric(sheet[[cap_position]][3:34])
  if (anyNA(franchises) || anyDuplicated(franchises) || any(!is.finite(caps) | caps <= 0)) {
    stop("Contract Admin franchise caps could not be verified.")
  }
  ledger <- tibble(franchise = franchises, franchise_salary_cap = caps)
  ledger[paste0("week_", seq_len(17L))] <- lapply(finals, function(col) cap_numeric(sheet[[col]][3:34]))
  attr(ledger, "league_cap") <- as.numeric(pricing[3])
  ledger
}

available_cap_rollover_ledger <- function(season) {
  tryCatch(read_cap_rollover_ledger(season), error = function(e) {
    warning("Weekly cap compliance is unverified: ", conditionMessage(e), call. = FALSE)
    NULL
  })
}

salary_cap_completed_weeks <- function(season = get_current_season(), checked_at = Sys.time(), weeks = integer()) {
  checked_at <- as.POSIXct(checked_at, tz = "America/New_York")
  weeks <- suppressWarnings(as.integer(weeks))
  weeks <- weeks[!is.na(weeks)]
  weeks[vapply(weeks, function(week) {
    snapshot_at <- salary_cap_snapshot_datetime(season, week)
    !is.na(snapshot_at) && checked_at >= snapshot_at
  }, logical(1))]
}

commissioner_alert_current_week <- function(season = get_current_season(), checked_at = Sys.time()) {
  checked_at <- as.POSIXct(checked_at, tz = "America/New_York")
  week_one_start <- salary_cap_week_one_start(season)
  if (is.na(week_one_start) || as.Date(checked_at, tz = "America/New_York") < week_one_start) {
    return(NA_integer_)
  }
  completed <- salary_cap_completed_weeks(season = season, checked_at = checked_at, weeks = seq_len(17L))
  max(1L, min(17L, length(completed) + 1L))
}

current_cap_accounting_expenditure <- function(rosters, season = get_current_season(), salary_cap_adjustments = NULL) {
  roster_tbl <- rosters |>
    mutate(
      roster_status_calc = toupper(normalize_alert_status(.data$roster_status)),
      salary_num = suppressWarnings(as.numeric(.data$prev_salary)),
      is_taxi_suspended = .data$roster_status_calc == "TAXI" &
        grepl("^(S|H)$|SUSP|HOLDOUT", gsub("[() ]", "", toupper(coalesce(as.character(.data$player_status), ""))))
    )

  current <- roster_tbl |>
    group_by(.data$conference, .data$franchise, .data$franchise_name) |>
    summarize(
      paid = sum(!.data$is_taxi_suspended),
      live_salary = sum(.data$salary_num[!.data$is_taxi_suspended]),
      .groups = "drop"
    )

  if (!is.null(salary_cap_adjustments)) {
    adjustment_tbl <- tibble::as_tibble(salary_cap_adjustments) |>
      transmute(
        franchise = as.character(.data$franchise),
        live_adjustments = suppressWarnings(as.numeric(.data$salary_cap_adjustments))
      )

    current <- current |>
      left_join(adjustment_tbl, by = "franchise")
  } else {
    current$live_adjustments <- 0
  }

  current |>
    mutate(
      live_adjustments = coalesce(.data$live_adjustments, 0),
      vacancy = pmax(0L, 45L - .data$paid) * get_cap_veteran_min(.env$season),
      live_accounting_salary = round_cap_money(.data$live_salary + .data$vacancy + .data$live_adjustments)
    )
}

cap_rollover_balances <- function(ledger, weeks) {
  if (is.null(ledger) || !nrow(ledger)) return(tibble(
    franchise = character(), franchise_salary_cap = numeric(), spending = list(), balances = list()
  ))
  columns <- paste0("week_", weeks)[seq_along(weeks)]
  spending <- lapply(seq_len(nrow(ledger)), function(i) as.numeric(ledger[i, columns]))
  balances <- Map(function(values, cap) round_cap_money(weeks * cap - cumsum(values)),
    spending, ledger$franchise_salary_cap)
  tibble(franchise = ledger$franchise, franchise_salary_cap = ledger$franchise_salary_cap,
    spending = spending, balances = balances)
}

evaluate_salary_cap_average_warnings <- function(
  rosters,
  season = get_current_season(),
  salary_cap_adjustments = NULL,
  ledger = available_cap_rollover_ledger(season),
  checked_at = Sys.time()
) {
  weeks <- salary_cap_completed_weeks(season, checked_at, seq_len(17L))
  if (length(weeks) == 17L || is.null(ledger)) return(tibble())
  current <- current_cap_accounting_expenditure(rosters, season = season, salary_cap_adjustments = salary_cap_adjustments)
  history <- cap_rollover_balances(ledger, weeks) |>
    mutate(cumulative_spending = vapply(.data$spending, sum, numeric(1)))

  current |>
    inner_join(history, by = "franchise") |>
    mutate(
      required_live_salary = round_cap_money(.data$franchise_salary_cap * (length(.env$weeks) + 1L) - .data$cumulative_spending),
      projected_overage = round_cap_money(.data$live_accounting_salary - .data$required_live_salary),
      projected_average = round_cap_money((.data$cumulative_spending + .data$live_accounting_salary) / (length(.env$weeks) + 1L))
    ) |>
    filter(.data$projected_overage > 0) |>
    transmute(
      alert_type = "Salary Cap Warning",
      severity = "warning",
      conference,
      franchise,
      franchise_name,
      rule = paste0("Average weekly salary spending must remain at or below the franchise cap of ", format_millions(.data$franchise_salary_cap), "."),
      observed = paste0("Week ", length(.env$weeks) + 1L, " would be ", format_millions(.data$projected_overage),
        " over its cumulative spending allowance, with a projected weekly average of ", format_millions(.data$projected_average), "."),
      details = paste0("Current spending: ", format_millions(.data$live_accounting_salary), ". Week ",
        length(.env$weeks) + 1L, " spending limit: ", format_millions(.data$required_live_salary), ".")
    )
}

evaluate_salary_cap_alerts <- function(
  rosters,
  season = get_current_season(),
  top_n = 43L,
  cap = commissioner_salary_cap(season),
  salary_cap_adjustments = NULL,
  checked_date = Sys.Date()
) {
  use_all_roster_salaries <- salary_cap_uses_all_roster_salaries(season, checked_date)
  salary_pool_label <- if (use_all_roster_salaries) {
    paste0("Top ", top_n, " Salaries")
  } else {
    paste0("Top ", top_n, " Active Roster Salaries")
  }

  salary_tbl <- if (use_all_roster_salaries) {
    rosters |> mutate(roster_status = normalize_alert_status(.data$roster_status))
  } else {
    active_roster_rows(rosters)
  }
  if (!"franchise_salary_cap" %in% names(salary_tbl)) {
    salary_tbl$franchise_salary_cap <- NA_real_
  }
  salary_tbl <- salary_tbl[!salary_cap_suspension_excluded_rows(salary_tbl), , drop = FALSE]

  salary_summary <- salary_tbl |>
    mutate(prev_salary = suppressWarnings(as.numeric(.data$prev_salary))) |>
    filter(!is.na(.data$prev_salary)) |>
    group_by(.data$conference, .data$franchise, .data$franchise_name) |>
    arrange(desc(.data$prev_salary), .data$player_name, .by_group = TRUE) |>
    slice_head(n = top_n) |>
    summarize(
      top_salary_count = n(),
      top_salary_total = round_cap_money(sum(.data$prev_salary, na.rm = TRUE)),
      franchise_salary_cap = coalesce(
        suppressWarnings(max(as.numeric(.data$franchise_salary_cap), na.rm = TRUE)),
        .env$cap
      ),
      .groups = "drop"
    )

  if (!is.null(salary_cap_adjustments)) {
    adjustment_tbl <- tibble::as_tibble(salary_cap_adjustments) |>
      transmute(
        franchise = as.character(.data$franchise),
        salary_cap_adjustments = suppressWarnings(as.numeric(.data$salary_cap_adjustments))
      )

    salary_summary <- salary_summary |>
      left_join(adjustment_tbl, by = "franchise")
  } else {
    salary_summary$salary_cap_adjustments <- 0
  }

  salary_summary |>
    mutate(
      franchise_salary_cap = if_else(is.infinite(.data$franchise_salary_cap), .env$cap, .data$franchise_salary_cap),
      salary_cap_adjustments = coalesce(.data$salary_cap_adjustments, 0),
      final_expenditure = round_cap_money(.data$top_salary_total + .data$salary_cap_adjustments),
      overage = round_cap_money(.data$final_expenditure - .data$franchise_salary_cap)
    ) |>
    filter(.data$overage > 0) |>
    transmute(
      alert_type = "Salary Cap Violation",
      severity = "violation",
      conference,
      franchise,
      franchise_name,
      rule = paste0(.env$salary_pool_label, " plus cap adjustments exceeds franchise cap of $", sprintf("%.2f", .data$franchise_salary_cap), "m."),
      observed = paste0("$", sprintf("%.2f", .data$final_expenditure), "m"),
      details = paste0(
        .env$salary_pool_label, ": $", sprintf("%.2f", .data$top_salary_total), "m\n",
        "Salary Adjustments: ", format_signed_millions(.data$salary_cap_adjustments), "\n",
        "Total Expenditures: $", sprintf("%.2f", .data$final_expenditure), "m\n",
        "$", sprintf("%.2f", .data$overage), "m over cap."
      )
    )
}

normalize_lineups <- function(starters, franchises = NULL) {
  starters_tbl <- tibble::as_tibble(starters)
  if (!nrow(starters_tbl)) {
    return(tibble(
      franchise_id = character(), franchise = character(), franchise_name = character(),
      player_id = character(), player_name = character(), player_team = character(),
      player_pos = character(), lineup_slot = character(), player_score = numeric(),
      conference = character()
    ))
  }

  lineups <- starters_tbl |>
    transmute(
      franchise_id = as.character(coalesce_col(starters_tbl, c("franchise_id", "franchiseId"))),
      player_id = as.character(coalesce_col(starters_tbl, c("player_id", "playerId", "id"))),
      player_name = as.character(coalesce_col(starters_tbl, c("player_name", "player", "name"))),
      player_team = as.character(coalesce_col(starters_tbl, c("team", "player_team"))),
      player_pos = as.character(coalesce_col(starters_tbl, c("pos", "position", "player_pos"))),
      lineup_slot = as.character(coalesce_col(starters_tbl, c("lineup_slot", "slot", "starter_position", "starter_position"))),
      player_score = suppressWarnings(as.numeric(coalesce_col(starters_tbl, "player_score")))
    )

  if (!is.null(franchises)) {
    franchise_tbl <- tibble::as_tibble(franchises)
    fr <- franchise_tbl |>
      transmute(
        franchise_id = as.character(.data$franchise_id),
        franchise_name = as.character(coalesce_col(franchise_tbl, c("franchise_name", "name"))),
        franchise = as.character(coalesce_col(franchise_tbl, c("franchise", "franchise_abbrev", "abbrev"), NA_character_))
      )
  } else {
    fr <- tibble(franchise_id = character(), franchise_name = character(), franchise = character())
  }

  lineups |>
    left_join(fr, by = "franchise_id") |>
    mutate(
      franchise = coalesce(.data$franchise, franchise_code_from_name(.data$franchise_name)),
      conference = case_when(
        suppressWarnings(as.integer(.data$franchise_id)) <= 16L ~ "NFC",
        suppressWarnings(as.integer(.data$franchise_id)) >= 17L ~ "AFC",
        TRUE ~ NA_character_
      )
    ) |>
    select(conference, franchise, franchise_name, franchise_id, player_id, player_name, player_team, player_pos, lineup_slot, player_score)
}

list_records <- function(x, record_names = character()) {
  if (is.null(x) || length(x) == 0) return(list())
  if (is.data.frame(x)) {
    return(lapply(seq_len(nrow(x)), function(i) x[i, , drop = FALSE]))
  }
  if (is.list(x) && !is.null(names(x)) && any(names(x) %in% record_names)) {
    return(list(x))
  }
  if (is.list(x)) return(x)
  list()
}

record_field <- function(x, name, default = NA_character_) {
  if (is.null(x) || !name %in% names(x)) return(default)
  value <- x[[name]]
  if (is.null(value) || length(value) == 0) return(default)
  if (is.data.frame(value)) return(as.character(value[[1]][[1]] %||% default))
  as.character(value[[1]] %||% default)
}

normalize_mfl_weekly_result_lineups <- function(raw, include_bench = FALSE) {
  matchups <- list_records(raw, record_names = c("franchise"))
  rows <- list()

  for (matchup in matchups) {
    franchises <- list_records(matchup[["franchise"]], record_names = c("id", "player"))
    for (franchise in franchises) {
      franchise_id <- record_field(franchise, "id")
      players <- list_records(franchise[["player"]], record_names = c("id", "status"))
      for (player in players) {
        rows[[length(rows) + 1L]] <- tibble(
          franchise_id = franchise_id,
          player_id = record_field(player, "id"),
          starter_status = record_field(player, "status"),
          should_start = suppressWarnings(as.numeric(record_field(player, "shouldStart", NA_character_))),
          player_score = suppressWarnings(as.numeric(record_field(player, "score", NA_character_)))
        )
      }
    }
  }

  if (!length(rows)) {
    return(tibble(
      franchise_id = character(),
      player_id = character(),
      starter_status = character(),
      should_start = numeric(),
      player_score = numeric()
    ))
  }

  result <- bind_rows(rows) |>
    filter(!is.na(.data$franchise_id), nzchar(.data$franchise_id), !is.na(.data$player_id), nzchar(.data$player_id)) |>
    distinct(.data$franchise_id, .data$player_id, .keep_all = TRUE)

  starter_status_key <- tolower(trimws(result$starter_status %||% character()))
  starter_status_present <- any(nzchar(starter_status_key) & !is.na(starter_status_key))
  if (starter_status_present && !include_bench) {
    result <- result |>
      filter(tolower(trimws(.data$starter_status)) %in% c("starter", "start", "s", "1", "true"))
  }

  result
}

fetch_live_lineups <- function(season = get_current_season(), week, include_bench = FALSE) {
  conn <- retry_commissioner_mfl_read(function() connect_adl_mfl(season))
  franchises <- retry_commissioner_mfl_read(function() ffscrapr::ff_franchises(conn))
  weekly_results <- retry_commissioner_mfl_read(function() {
    ffscrapr::mfl_getendpoint(conn, "weeklyResults", W = week, YEAR = season)
  })[["content"]][["weeklyResults"]][["matchup"]]
  starters <- normalize_mfl_weekly_result_lineups(weekly_results, include_bench = include_bench)
  players_response <- retry_commissioner_mfl_read(function() ffscrapr::mfl_getendpoint(conn, "players"))
  players_raw <- players_response[["content"]][["players"]][["player"]]
  player_records <- list_records(players_raw, record_names = c("id", "name", "team", "position"))
  players <- tibble(
    player_id = vapply(player_records, record_field, character(1), name = "id"),
    player_name = vapply(player_records, record_field, character(1), name = "name"),
    team = vapply(player_records, record_field, character(1), name = "team"),
    pos = vapply(player_records, record_field, character(1), name = "position")
  ) |>
    filter(!is.na(.data$player_id), nzchar(.data$player_id)) |>
    distinct(.data$player_id, .keep_all = TRUE)

  starters <- starters |>
    mutate(player_id = as.character(.data$player_id)) |>
    left_join(players, by = "player_id")

  if (!include_bench) return(normalize_lineups(starters, franchises))
  status <- tolower(trimws(starters$starter_status))
  result <- normalize_lineups(starters[status %in% c("starter", "start", "s", "1", "true"), ], franchises)
  bench <- starters[status %in% "nonstarter", , drop = FALSE]
  attr(result, "mfl_bench") <- normalize_lineups(bench, franchises)
  attr(result, "mfl_players") <- players
  result
}

cache_lineups_snapshot <- function(season = get_current_season(), week, force_live = TRUE) {
  lineups <- if (force_live) {
    fetch_live_lineups(season = season, week = week)
  } else {
    path <- commissioner_alert_path("lineups_snapshot", season, week)
    if (!file.exists(path)) stop("Missing lineup snapshot: ", path)
    read_csv(path, show_col_types = FALSE)
  }

  write_csv(lineups, commissioner_alert_path("lineups_snapshot", season, week), na = "")
  lineups
}

normalize_mfl_injury_designations <- function(raw) {
  if (is.null(raw) || length(raw) == 0) {
    return(tibble(player_id = character(), player_team = character(), player_status = character()))
  }

  raw_tbl <- if (is.data.frame(raw)) {
    tibble::as_tibble(raw)
  } else if (is.list(raw) && !is.null(names(raw)) && all(c("id", "status") %in% names(raw))) {
    tibble::as_tibble(raw)
  } else if (is.list(raw)) {
    bind_rows(lapply(raw, tibble::as_tibble))
  } else {
    tibble()
  }

  id_cols <- intersect(c("id", "player_id", "player.id"), names(raw_tbl))
  if (!length(id_cols) || !"status" %in% names(raw_tbl)) {
    return(tibble(player_id = character(), player_team = character(), player_status = character()))
  }

  raw_tbl |>
    transmute(
      player_id = as.character(coalesce_col(raw_tbl, c("id", "player_id", "player.id"))),
      player_team = mfl_player_team(as.character(coalesce_col(raw_tbl, c("team", "player_team", "player.team"), NA_character_))),
      player_status = as.character(.data$status)
    ) |>
    filter(
      !is.na(.data$player_id),
      nzchar(.data$player_id),
      !is.na(.data$player_status),
      nzchar(.data$player_status)
    ) |>
    distinct(.data$player_id, .data$player_team, .keep_all = TRUE)
}

fetch_mfl_injury_payload <- function(season = get_current_season(), week = NULL) {
  query <- list(
    TYPE = "injuries",
    L = as.integer(get_env_or_default("ADL_LEAGUE_ID", "60206")),
    JSON = 1
  )
  if (!is.null(week) && !is.na(week)) query$W <- as.integer(week)

  response <- NULL
  injury_json <- NULL
  endpoint_error <- NULL
  # The NFL injury export is not league-specific; try its public endpoint before the legacy route.
  routes <- list(
    list(url = "https://api.myfantasyleague.com", query = query[setdiff(names(query), "L")]),
    list(url = "https://api.myfantasyleague.com", query = query),
    list(url = "http://football.myfantasyleague.com", query = query)
  )
  for (route in routes) {
    response <- tryCatch(
      paced_mfl_get(
        url = paste0(route$url, "/", season, "/export"),
        query = route$query,
        httr::user_agent(get_env_or_default("MFL_USER_AGENT", "ADLCommissionerDashboard")),
        httr::timeout(as.numeric(get_env_or_default("ADL_MFL_INJURY_TIMEOUT_SECONDS", "4")))
      ),
      error = function(e) e
    )

    if (inherits(response, "error")) {
      endpoint_error <- conditionMessage(response)
      next
    }

    injury_text <- httr::content(response, "text", encoding = "UTF-8")
    injury_json <- tryCatch(jsonlite::fromJSON(injury_text, flatten = TRUE), error = function(e) e)

    if (inherits(injury_json, "error")) {
      endpoint_error <- conditionMessage(injury_json)
      next
    }

    if ("error" %in% names(injury_json)) {
      endpoint_error <- injury_json$error$`$t` %||% "unknown error"
      next
    }

    if (!is.null(query$W) && !isTRUE(as.integer(injury_json[["injuries"]][["week"]]) == query$W)) {
      endpoint_error <- "MFL did not confirm the requested injury week"
      next
    }
    return(injury_json[["injuries"]][["injury"]])
  }

  warning("MFL injury endpoint returned error: ", endpoint_error %||% "unknown error", call. = FALSE)
  NULL
}

fetch_mfl_weekly_designations <- function(season = get_current_season(), week) {
  raw_payloads <- list(
    fetch_mfl_injury_payload(season = season, week = week),
    fetch_mfl_injury_payload(season = season, week = NULL)
  )

  bind_rows(lapply(raw_payloads, normalize_mfl_injury_designations)) |>
    distinct(.data$player_id, .data$player_team, .keep_all = TRUE)
}

commissioner_alert_status_week <- function(season = get_current_season(), week = NULL, checked_at = Sys.time()) {
  if (!is.null(week) && !is.na(week)) return(as.integer(week))
  status_week <- commissioner_alert_current_week(season = season, checked_at = checked_at)
  if (is.na(status_week)) return(1L)
  status_week
}

supplement_roster_player_statuses <- function(rosters, season = get_current_season(), week = NULL, checked_at = Sys.time()) {
  status_week <- commissioner_alert_status_week(season = season, week = week, checked_at = checked_at)
  designations <- tryCatch(
    fetch_mfl_weekly_designations(season = season, week = status_week),
    error = function(e) {
      warning("MFL roster status supplement unavailable: ", conditionMessage(e), call. = FALSE)
      tibble(player_id = character(), player_team = character(), player_status = character())
    }
  )
  if (!nrow(designations)) return(rosters)

  designations <- designations |>
    mutate(
      is_ir_status = roster_ir_designation(.data$player_status),
      is_suspended_status = salary_cap_suspension_excluded_rows(dplyr::pick(dplyr::everything()))
    ) |>
    arrange(.data$player_id, desc(.data$is_ir_status), desc(.data$is_suspended_status)) |>
    distinct(.data$player_id, .keep_all = TRUE) |>
    select(.data$player_id, .data$player_status)

  rosters |>
    mutate(
      player_id = as.character(.data$player_id),
      player_team = mfl_player_team(as.character(.data$player_team))
    ) |>
    left_join(
      designations |> rename(supplement_player_status = .data$player_status),
      by = "player_id"
    ) |>
    mutate(player_status = coalesce(na_if(.data$supplement_player_status, ""), na_if(.data$player_status, ""))) |>
    select(-supplement_player_status)
}

nfl_schedule_type_col <- function(schedule) {
  dplyr::case_when(
    "season_type" %in% names(schedule) ~ "season_type",
    "game_type" %in% names(schedule) ~ "game_type",
    TRUE ~ NA_character_
  )
}

load_nfl_schedule_csv <- function(seasons) {
  read_csv("https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv",
    col_types = cols(gameday = col_character(), gametime = col_character()),
    show_col_types = FALSE) |> filter(.data$season == .env$seasons)
}

load_verified_nfl_schedule <- function(season, loader = nflreadr::load_schedules,
                                       clear = nflreadr::clear_cache, sleep = Sys.sleep,
                                       fallback = if (missing(loader)) load_nfl_schedule_csv else NULL) {
  reason <- "empty schedule"
  valid <- function(schedule) {
    required <- c("season", "week", "home_team", "away_team")
    if (!is.data.frame(schedule) || !nrow(schedule) || !all(required %in% names(schedule))) return(FALSE)
    type <- nfl_schedule_type_col(schedule)
    if (is.na(type) || (!"game_datetime" %in% names(schedule) &&
        !all(c("gameday", "gametime") %in% names(schedule)))) return(FALSE)
    games <- schedule[which(schedule$season == season & schedule[[type]] == "REG" &
      schedule$week %in% 1:18), , drop = FALSE]
    nrow(games) > 0L && !anyNA(nfl_game_kickoff_at(games))
  }
  for (attempt in seq_len(4)) {
    schedule <- tryCatch(loader(seasons = season), error = function(e) {
      reason <<- conditionMessage(e)
      NULL
    })
    if (valid(schedule)) return(schedule)
    if (!is.null(schedule)) {
      reason <- paste("incomplete schedule schema:", paste(names(schedule), collapse = ", "))
    }
    if (attempt == 1L && !is.null(fallback)) {
      plain <- tryCatch(fallback(seasons = season), error = function(e) NULL)
      if (valid(plain)) return(plain)
    }
    if (attempt < 4) {
      warning(sprintf("NFL schedule read %d/4 invalid (%s); retrying", attempt, reason), call. = FALSE)
      clear()
      sleep(2^attempt)
    }
  }
  stop(paste("Cannot verify NFL kickoff windows after 4 reads:", reason), call. = FALSE)
}

nfl_game_kickoff_at <- function(schedule) {
  if ("game_datetime" %in% names(schedule)) {
    kickoff <- lubridate::ymd_hms(schedule$game_datetime, quiet = TRUE, tz = "UTC")
    if (all(is.na(kickoff))) {
      kickoff <- as.POSIXct(schedule$game_datetime, tz = "UTC")
    }
    return(kickoff)
  }

  if (all(c("gameday", "gametime") %in% names(schedule))) {
    return(as.POSIXct(
      paste(schedule$gameday, schedule$gametime),
      format = "%Y-%m-%d %H:%M",
      tz = "America/New_York"
    ))
  }

  if ("gameday" %in% names(schedule)) {
    return(as.POSIXct(paste(schedule$gameday, "00:00"), format = "%Y-%m-%d %H:%M", tz = "America/New_York"))
  }

  rep(as.POSIXct(NA), nrow(schedule))
}

read_nfl_team_kickoffs <- function(season = get_current_season(), week) {
  if (!requireNamespace("nflreadr", quietly = TRUE)) {
    warning("nflreadr is not installed; kickoff-aware lineup alert severity is unavailable.", call. = FALSE)
    return(tibble(player_team = character(), kickoff_at = as.POSIXct(character())))
  }

  schedule <- load_verified_nfl_schedule(season)
  schedule_type_col <- nfl_schedule_type_col(schedule)
  if (is.na(schedule_type_col)) {
    warning("NFL schedule has no season_type or game_type column; kickoff-aware lineup alert severity is unavailable.", call. = FALSE)
    return(tibble(player_team = character(), kickoff_at = as.POSIXct(character())))
  }

  games <- schedule |>
    filter(.data$season == .env$season, .data[[schedule_type_col]] == "REG", .data$week == .env$week) |>
    mutate(
      kickoff_at = nfl_game_kickoff_at(dplyr::cur_data_all()),
      game_complete = if (all(c("home_score", "away_score") %in% names(schedule))) {
        !is.na(.data$home_score) & !is.na(.data$away_score)
      } else FALSE
    )

  if (!nrow(games)) {
    return(tibble(player_team = character(), kickoff_at = as.POSIXct(character())))
  }

  bind_rows(
    games |> transmute(player_team = mfl_player_team(.data$home_team, strict = TRUE), kickoff_at, game_complete),
    games |> transmute(player_team = mfl_player_team(.data$away_team, strict = TRUE), kickoff_at, game_complete)
  ) |>
    filter(!is.na(.data$kickoff_at), nzchar(.data$player_team)) |>
    distinct(.data$player_team, .keep_all = TRUE)
}

commissioner_alert_designation_snapshot_dir <- function(season = get_current_season(), week = NULL) {
  week_part <- if (is.null(week) || is.na(week)) "weekNA" else paste0("week", sprintf("%02d", as.integer(week)))
  file.path(commissioner_alert_dir(), "designation_snapshots", as.character(season), week_part)
}

commissioner_alert_designation_snapshot_path <- function(season = get_current_season(), week = NULL, snapshot_time = Sys.time()) {
  dir <- commissioner_alert_designation_snapshot_dir(season, week)
  dir.create(dir, recursive = TRUE, showWarnings = FALSE)
  stamp <- format(lubridate::with_tz(snapshot_time, "UTC"), "%Y%m%d_%H%M%S")
  file.path(dir, paste0("designation_snapshot_", season, "_week", sprintf("%02d", as.integer(week)), "_", stamp, ".csv"))
}

cache_designation_snapshot <- function(season = get_current_season(), week = NULL, force_live = TRUE) {
  snapshot_time <- Sys.time()
  rosters <- load_current_rosters(
    force_live = force_live,
    source = if (force_live) "live" else "auto",
    season = season,
    week = week,
    cache_path = commissioner_alert_path("designation_rosters_cache", season, week)
  )

  weekly_designations <- if (force_live && !is.null(week) && !is.na(week)) {
    tryCatch(
      fetch_mfl_weekly_designations(season = season, week = week),
      error = function(e) {
        warning("MFL weekly designations unavailable; using roster player status: ", conditionMessage(e), call. = FALSE)
        tibble(player_id = character(), player_status = character())
      }
    )
  } else {
    tibble(player_id = character(), player_status = character())
  }

  snapshot <- rosters |>
    left_join(
      weekly_designations |> rename(weekly_player_status = player_status),
      by = c("player_id", "player_team")
    ) |>
    transmute(
      captured_at = format(Sys.time(), "%Y-%m-%d %H:%M:%S %Z"),
      snapshot_time = lubridate::with_tz(.env$snapshot_time, "UTC"),
      season = .env$season,
      week = .env$week %||% NA_integer_,
      conference,
      franchise,
      franchise_name,
      player_id,
      player_name,
      player_team,
      player_pos,
      roster_status = normalize_alert_status(.data$roster_status),
      player_status = coalesce(na_if(.data$weekly_player_status, ""), na_if(.data$player_status, ""))
    )

  write_csv(snapshot, commissioner_alert_designation_snapshot_path(season, week, snapshot_time), na = "")
  write_csv(snapshot, commissioner_alert_path("designation_snapshot", season, week), na = "")
  snapshot
}

read_designation_snapshot <- function(season = get_current_season(), week = NULL) {
  path <- commissioner_alert_path("designation_snapshot", season, week)
  if (!file.exists(path)) return(NULL)
  read_csv(path, col_types = cols(.default = col_character()), show_col_types = FALSE) |>
    normalize_designation_snapshot_time()
}

normalize_designation_snapshot_time <- function(snapshot) {
  snapshot <- tibble::as_tibble(snapshot)
  if (!nrow(snapshot)) {
    snapshot$snapshot_time <- as.POSIXct(character())
    return(snapshot)
  }

  if ("snapshot_time" %in% names(snapshot)) {
    parsed <- suppressWarnings(lubridate::ymd_hms(snapshot$snapshot_time, quiet = TRUE, tz = "UTC"))
    needs_fallback <- is.na(parsed)
    parsed[needs_fallback] <- suppressWarnings(as.POSIXct(snapshot$snapshot_time[needs_fallback], tz = "UTC"))
  } else if ("captured_at" %in% names(snapshot)) {
    parsed <- suppressWarnings(lubridate::parse_date_time(
      snapshot$captured_at,
      orders = c("Ymd HMS z", "Ymd HMS", "Ymd HM z", "Ymd HM"),
      tz = "America/New_York"
    ))
  } else {
    parsed <- rep(as.POSIXct(NA), nrow(snapshot))
  }

  snapshot$snapshot_time <- lubridate::with_tz(parsed, "UTC")
  snapshot |>
    mutate(
      across(
        any_of(c(
          "season", "week", "conference", "franchise", "franchise_name",
          "player_id", "player_name", "player_team", "player_pos",
          "roster_status", "player_status", "weekly_player_status"
        )),
        as.character
      )
    )
}

read_mfl_pregame_designations <- function(season, week, history) {
  if (is.null(week) || is.na(week) || !nrow(history)) return(tibble())
  path <- file.path(commissioner_alert_dir(), "mfl_pregame_designations", season, sprintf("week%02d", as.integer(week)))
  if (!dir.exists(path)) return(tibble())
  identity <- history |>
    filter(!is.na(.data$player_team), nzchar(.data$player_team), .data$player_team != "FA") |>
    distinct(.data$conference, .data$player_id, .data$player_team) |>
    group_by(.data$player_id) |>
    filter(n_distinct(.data$player_team) == 1L) |>
    ungroup()
  reports <- bind_rows(lapply(list.files(path, "^mfl_[0-9]{8}T[0-9]{6}Z\\.json$", full.names = TRUE), function(file) {
    doc <- jsonlite::fromJSON(file)
    if (!identical(doc$source, "mfl-injuries") || !isTRUE(doc$season == season) ||
        !isTRUE(doc$week == week) || !is.data.frame(doc$injuries)) stop("Invalid archived MFL pregame designation")
    observed <- lubridate::ymd_hms(doc$observedAt, quiet = TRUE, tz = "UTC")
    slot <- lubridate::ymd_hms(doc$slot, quiet = TRUE, tz = "UTC")
    age <- as.numeric(difftime(observed, slot, units = "mins"))
    if (length(age) != 1L || is.na(age) || age < 0 || age >= 15) stop("Invalid archived MFL observation time")
    as_tibble(doc$injuries) |> transmute(player_id = as.character(.data$player_id),
      player_status = as.character(.data$player_status), snapshot_time = .env$observed)
  }))
  if (!nrow(reports)) return(tibble())
  # The feed has no NFL team or conference. Use the verified weekly roster
  # identity and leave missing/conflicting player identities unverified.
  inner_join(reports, identity, by = "player_id", relationship = "many-to-many")
}

read_designation_snapshot_history <- function(season = get_current_season(), week = NULL) {
  snapshot_dir <- commissioner_alert_designation_snapshot_dir(season, week)
  snapshot_files <- if (dir.exists(snapshot_dir)) {
    list.files(snapshot_dir, pattern = "^designation_snapshot_.*\\.csv$", full.names = TRUE)
  } else {
    character()
  }

  snapshots <- bind_rows(lapply(snapshot_files, function(path) {
    read_csv(path, col_types = cols(.default = col_character()), show_col_types = FALSE) |>
      normalize_designation_snapshot_time()
  }))

  latest_snapshot <- read_designation_snapshot(season, week)
  combined <- bind_rows(snapshots, latest_snapshot)
  if (!nrow(combined)) return(combined)
  combined$roster_observation <- TRUE
  combined <- bind_rows(combined, read_mfl_pregame_designations(season, week, combined))
  combined |>
    filter(!is.na(.data$snapshot_time)) |>
    distinct(.data$conference, .data$player_id, .data$snapshot_time, .keep_all = TRUE)
}

lineup_designation_grace_hours <- function() {
  value <- suppressWarnings(as.numeric(Sys.getenv("ADL_LINEUP_DESIGNATION_GRACE_HOURS", unset = "48")))
  if (is.na(value) || value <= 0) 48 else value
}

select_72h_designations_for_lineup <- function(lineups, designation_history, kickoffs) {
  if (!nrow(lineups) || is.null(designation_history) || !nrow(designation_history) ||
      is.null(kickoffs) || !nrow(kickoffs)) {
    return(tibble(
      conference = character(),
      player_id = character(),
      designation_72h = character(),
      designation_snapshot_time = as.POSIXct(character()),
      kickoff_at = as.POSIXct(character())
    ))
  }

  lineups |>
    transmute(
      conference = as.character(.data$conference),
      player_id = as.character(.data$player_id),
      player_team = mfl_player_team(.data$player_team)
    ) |>
    left_join(kickoffs, by = "player_team") |>
    filter(!is.na(.data$kickoff_at)) |>
    left_join(
      designation_history |>
        transmute(
          conference = as.character(.data$conference),
          player_id = as.character(.data$player_id),
          designation_72h = as.character(coalesce_col(designation_history, c("player_status", "roster_status"), NA_character_)),
          designation_snapshot_time = .data$snapshot_time
        ),
      by = c("conference", "player_id")
    ) |>
    filter(
      !is.na(.data$designation_snapshot_time),
      .data$designation_snapshot_time <= .data$kickoff_at - lubridate::hours(lineup_designation_grace_hours())
    ) |>
    arrange(.data$conference, .data$player_id, desc(.data$designation_snapshot_time)) |>
    group_by(.data$conference, .data$player_id) |>
    slice_head(n = 1L) |>
    ungroup() |>
    select(conference, player_id, designation_72h, designation_snapshot_time, kickoff_at)
}

inactive_designation <- function(x) {
  x <- toupper(trimws(as.character(x %||% "")))
  grepl("\\((S|I|H|O)\\)", x) |
    x %in% c(
      "S", "I", "H", "O",
      "SUSPENDED",
      "INJURED", "INJURED RESERVE", "INJURED_RESERVE",
      "IR", "IR-R", "IR-PUP", "IR-NFI", "PUP", "NFI",
      "HOLDOUT",
      "OUT"
    )
}

lineup_inactive_designation_label <- function(x) {
  x <- toupper(trimws(as.character(x %||% "")))
  dplyr::case_when(
    grepl("\\(S\\)", x) | x %in% c("S", "SUSP", "SUSPENDED") ~ "(S)",
    grepl("\\(H\\)", x) | x %in% c("H", "HOLDOUT") ~ "(H)",
    grepl("\\(O\\)", x) | x %in% c("O", "OUT") ~ "(O)",
    grepl("\\(I\\)", x) | x %in% c(
      "I",
      "INJURED", "INJURED RESERVE", "INJURED_RESERVE",
      "IR", "IR-R", "IR-PUP", "IR-NFI", "PUP", "NFI"
    ) ~ "(I)",
    TRUE ~ paste0("(", x, ")")
  )
}

lineup_inactive_observed <- function(player_name, player_team, player_pos, player_status) {
  player_label <- trimws(paste(player_name, player_team, player_pos))
  paste0(player_label, " is inactive ", lineup_inactive_designation_label(player_status))
}

lineup_alert_severity <- function(kickoff_at, checked_at = Sys.time()) {
  kickoff_at <- as.POSIXct(kickoff_at, tz = "UTC")
  checked_at <- as.POSIXct(checked_at, tz = "UTC")
  ifelse(!is.na(kickoff_at) & checked_at >= kickoff_at, "violation", "warning")
}

lineup_alert_type <- function(severity) {
  ifelse(identical(severity, "warning") | severity == "warning", "Illegal Lineup Warning", "Illegal Lineup")
}

lineup_week_last_kickoff <- function(kickoffs) {
  if (is.null(kickoffs) || !nrow(kickoffs) || !"kickoff_at" %in% names(kickoffs)) return(as.POSIXct(NA))
  values <- as.POSIXct(kickoffs$kickoff_at, tz = "UTC")
  if (anyNA(values)) return(as.POSIXct(NA))
  max(values)
}

lineup_alert_date <- function(x) {
  as.Date(lubridate::with_tz(as.POSIXct(x, tz = "UTC"), "America/New_York"))
}

lineup_week_first_game_date <- function(kickoffs) {
  if (is.null(kickoffs) || !nrow(kickoffs) || !"kickoff_at" %in% names(kickoffs)) {
    return(as.Date(NA))
  }

  kickoff_dates <- lineup_alert_date(kickoffs$kickoff_at)
  kickoff_dates <- kickoff_dates[!is.na(kickoff_dates)]
  if (!length(kickoff_dates)) as.Date(NA) else min(kickoff_dates)
}

franchise_lineup_lock_times <- function(lineups, kickoffs) {
  if (is.null(kickoffs) || !nrow(kickoffs)) {
    return(tibble(franchise_id = unique(lineups$franchise_id), lineup_lock_at = as.POSIXct(NA)))
  }

  lineups |>
    transmute(
      franchise_id = as.character(.data$franchise_id),
      player_team = mfl_player_team(.data$player_team)
    ) |>
    left_join(kickoffs, by = "player_team") |>
    group_by(.data$franchise_id) |>
    summarize(
      lineup_lock_at = {
        kickoff_values <- .data$kickoff_at[!is.na(.data$kickoff_at)]
        if (length(kickoff_values)) min(kickoff_values) else as.POSIXct(NA)
      },
      .groups = "drop"
    )
}

adl_lineup_position_rules <- function() {
  tibble(
    player_pos = c("QB", "RB", "WR", "TE", "PK", "PN", "DT", "DE", "LB", "CB", "S"),
    min_starters = c(1L, 1L, 2L, 1L, 1L, 1L, 2L, 2L, 1L, 2L, 2L),
    max_starters = c(1L, 2L, 4L, 2L, 1L, 1L, 3L, 3L, 3L, 4L, 3L),
    lineup_group = c("OFF", "OFF", "OFF", "OFF", "SPEC", "SPEC", "DEF", "DEF", "DEF", "DEF", "DEF")
  )
}

adl_lineup_group_rules <- function() {
  tibble(
    lineup_group = c("OFF", "DEF"),
    group_label = c("QB/RB/WR/TE", "DT/DE/LB/CB/S"),
    required_starters = c(7L, 12L)
  )
}

format_additional_starters <- function(count, positions) {
  positions <- positions[!is.na(positions) & nzchar(positions)]
  if (!length(positions)) return("below required starter count")
  paste0("Must start ", count, " additional ", paste(positions, collapse = "/"))
}

format_and_list <- function(x) {
  x <- x[!is.na(x) & nzchar(x)]
  if (!length(x)) return("")
  if (length(x) == 1L) return(x)
  paste0(paste(head(x, -1L), collapse = ", "), " and ", tail(x, 1L))
}

replacement_family <- function(player_pos) {
  player_pos <- toupper(trimws(as.character(player_pos %||% "")))
  if (player_pos == "QB") return("QB")
  if (player_pos %in% c("RB", "WR", "TE")) return(c("RB", "WR", "TE"))
  if (player_pos == "PK") return("PK")
  if (player_pos == "PN") return("PN")
  if (player_pos %in% c("DT", "DE", "LB", "CB", "S")) return(c("DT", "DE", "LB", "CB", "S"))
  player_pos
}

format_group_starter_shortage <- function(group_name, short, position_status) {
  group_positions <- position_status |>
    filter(.data$lineup_group == .env$group_name)

  below_minimum <- group_positions |>
    mutate(short = .data$min_starters - .data$starter_count) |>
    filter(.data$short > 0L)

  requirement_parts <- character()
  adjusted_counts <- group_positions

  if (nrow(below_minimum)) {
    requirement_parts <- paste(below_minimum$short, "additional", below_minimum$player_pos)
    adjusted_counts <- adjusted_counts |>
      left_join(
        below_minimum |> transmute(player_pos, min_short = .data$short),
        by = "player_pos"
      ) |>
      mutate(
        min_short = coalesce(.data$min_short, 0L),
        starter_count = .data$starter_count + .data$min_short
      ) |>
      select(-min_short)
  }

  remaining_short <- short - sum(below_minimum$short)
  if (remaining_short > 0L) {
    eligible_positions <- adjusted_counts |>
      filter(.data$starter_count < .data$max_starters) |>
      pull(.data$player_pos)
    requirement_parts <- c(
      requirement_parts,
      paste(remaining_short, "additional", paste(eligible_positions, collapse = "/"))
    )
  }

  paste0("Must start ", format_and_list(requirement_parts))
}

lineup_shortage_requirement_parts <- function(short, position_status) {
  short <- as.integer(short %||% 0L)
  if (short <= 0L) return(character())

  below_minimum <- position_status |>
    mutate(short = .data$min_starters - .data$starter_count) |>
    filter(.data$short > 0L)

  requirement_parts <- character()
  adjusted_counts <- position_status

  if (nrow(below_minimum)) {
    required_min <- sum(below_minimum$short)
    if (required_min >= short) {
      remaining <- short
      for (i in seq_len(nrow(below_minimum))) {
        if (remaining <= 0L) break
        needed <- min(below_minimum$short[[i]], remaining)
        requirement_parts <- c(requirement_parts, paste(needed, "additional", below_minimum$player_pos[[i]]))
        remaining <- remaining - needed
      }
      return(requirement_parts)
    }

    requirement_parts <- paste(below_minimum$short, "additional", below_minimum$player_pos)
    adjusted_counts <- adjusted_counts |>
      left_join(
        below_minimum |> transmute(player_pos, min_short = .data$short),
        by = "player_pos"
      ) |>
      mutate(
        min_short = coalesce(.data$min_short, 0L),
        starter_count = .data$starter_count + .data$min_short
      ) |>
      select(-min_short)
  }

  remaining_short <- short - sum(below_minimum$short)
  if (remaining_short > 0L) {
    group_rules <- adl_lineup_group_rules()
    group_status <- adjusted_counts |>
      filter(.data$lineup_group %in% group_rules$lineup_group) |>
      group_by(.data$lineup_group) |>
      summarise(group_starters = sum(.data$starter_count), .groups = "drop") |>
      right_join(group_rules, by = "lineup_group") |>
      mutate(
        group_starters = coalesce(.data$group_starters, 0L),
        short = .data$required_starters - .data$group_starters
      ) |>
      filter(.data$short > 0L)

    if (nrow(group_status)) {
      for (i in seq_len(nrow(group_status))) {
        if (remaining_short <= 0L) break
        group_name <- group_status$lineup_group[[i]]
        needed <- min(group_status$short[[i]], remaining_short)
        eligible_positions <- adjusted_counts |>
          filter(.data$lineup_group == .env$group_name, .data$starter_count < .data$max_starters) |>
          pull(.data$player_pos)
        requirement_parts <- c(requirement_parts, paste(needed, "additional", paste(eligible_positions, collapse = "/")))
        remaining_short <- remaining_short - needed
      }
    }
  }

  if (remaining_short > 0L) {
    eligible_positions <- adjusted_counts |>
      filter(.data$starter_count < .data$max_starters) |>
      pull(.data$player_pos)
    requirement_parts <- c(requirement_parts, paste(remaining_short, "additional", paste(eligible_positions, collapse = "/")))
  }

  requirement_parts
}

format_lineup_shortage <- function(short, position_status) {
  parts <- lineup_shortage_requirement_parts(short, position_status)
  if (!length(parts)) return("below required starter count")
  paste0("Must start ", format_and_list(parts))
}

format_group_observed_note <- function(group_name, position_status) {
  group_positions <- position_status |>
    filter(.data$lineup_group == .env$group_name)

  below_minimum <- group_positions |>
    filter(.data$starter_count < .data$min_starters)

  if (identical(as.character(group_name), "OFF")) {
    qb_count <- group_positions |>
      filter(.data$player_pos == "QB") |>
      pull(.data$starter_count)
    flex_count <- group_positions |>
      filter(.data$player_pos %in% c("RB", "WR", "TE")) |>
      summarise(total = sum(.data$starter_count), .groups = "drop") |>
      pull(.data$total)
    return(paste0(qb_count %||% 0L, " QB, ", flex_count %||% 0L, " RB/WR/TE"))
  }

  if (nrow(below_minimum)) {
    return(paste(paste0(below_minimum$starter_count, " ", below_minimum$player_pos), collapse = ", "))
  }

  paste(paste0(group_positions$starter_count, " ", group_positions$player_pos), collapse = ", ")
}

lineup_position_status <- function(franchise_id, lineups) {
  position_counts <- lineups |>
    filter(.data$franchise_id == .env$franchise_id) |>
    mutate(player_pos = toupper(trimws(as.character(.data$player_pos)))) |>
    count(.data$player_pos, name = "starter_count")

  adl_lineup_position_rules() |>
    left_join(position_counts, by = "player_pos") |>
    mutate(starter_count = coalesce(.data$starter_count, 0L))
}

lineup_starter_count_context <- function(franchise_id, starter_count, lineups, expected_starters = 21L) {
  position_status <- lineup_position_status(franchise_id, lineups)
  group_rules <- adl_lineup_group_rules()
  default_context <- list(
    rule = paste0("Exactly ", expected_starters, " starters submitted"),
    observed = paste0(starter_count, " starters"),
    details = "starter count is correct"
  )

  if (starter_count > expected_starters) {
    extra <- starter_count - expected_starters
    default_context$details <- paste0(extra, " above required starter count")
    return(default_context)
  }

  missing_starters <- expected_starters - starter_count
  if (missing_starters <= 0L) return(default_context)

  below_minimum <- position_status |>
    mutate(short = .data$min_starters - .data$starter_count) |>
    filter(.data$short > 0L)

  if (nrow(below_minimum)) {
    primary_shortage <- below_minimum |> slice_head(n = 1L)
    return(list(
      rule = paste0(
        "Starting lineups require ", expected_starters,
        " starters, including minimum ", primary_shortage$min_starters[[1]],
        " ", primary_shortage$player_pos[[1]]
      ),
      observed = paste0(
        starter_count, " starters (",
        primary_shortage$starter_count[[1]], " ",
        primary_shortage$player_pos[[1]], ")"
      ),
      details = paste(
        paste0("Must start ", below_minimum$short, " additional ", below_minimum$player_pos),
        collapse = "; "
      )
    ))
  }

  group_status <- position_status |>
    filter(.data$lineup_group %in% group_rules$lineup_group) |>
    group_by(.data$lineup_group) |>
    summarise(group_starters = sum(.data$starter_count), .groups = "drop") |>
    right_join(group_rules, by = "lineup_group") |>
    mutate(
      group_starters = coalesce(.data$group_starters, 0L),
      short = .data$required_starters - .data$group_starters
    ) |>
    filter(.data$short > 0L)

  if (nrow(group_status)) {
    group_details <- vapply(seq_len(nrow(group_status)), function(i) {
      group_name <- group_status$lineup_group[[i]]
      eligible_positions <- position_status |>
        filter(.data$lineup_group == .env$group_name, .data$starter_count < .data$max_starters) |>
        pull(.data$player_pos)
      format_additional_starters(group_status$short[[i]], eligible_positions)
    }, character(1))
    primary_group <- group_status |> slice_head(n = 1L)
    return(list(
      rule = paste0(
        "Starting lineups require ", expected_starters,
        " starters, including exactly ", primary_group$required_starters[[1]],
        " ", primary_group$group_label[[1]]
      ),
      observed = paste0(
        starter_count, " starters (",
        primary_group$group_starters[[1]], " ",
        primary_group$group_label[[1]], ")"
      ),
      details = paste(group_details, collapse = "; ")
    ))
  }

  eligible_positions <- position_status |>
    filter(.data$starter_count < .data$max_starters) |>
    pull(.data$player_pos)
  default_context$details <- format_additional_starters(missing_starters, eligible_positions)
  default_context
}

lineup_starter_count_rule <- function(franchise_id, starter_count, lineups, expected_starters = 21L) {
  lineup_starter_count_context(franchise_id, starter_count, lineups, expected_starters)$rule
}

lineup_starter_count_observed <- function(franchise_id, starter_count, lineups, expected_starters = 21L) {
  lineup_starter_count_context(franchise_id, starter_count, lineups, expected_starters)$observed
}

lineup_starter_count_details <- function(franchise_id, starter_count, lineups, expected_starters = 21L) {
  lineup_starter_count_context(franchise_id, starter_count, lineups, expected_starters)$details
}

lineup_starter_count_alert_rows <- function(franchise_id, starter_count, lineups, expected_starters = 21L) {
  position_status <- lineup_position_status(franchise_id, lineups)
  group_rules <- adl_lineup_group_rules()

  if (starter_count == 0L) {
    return(tibble(
      rule = paste0("Starting lineups require ", expected_starters, " total starters"),
      observed = "No starting lineup submitted",
      lineup_issue_keys = lineup_issue_keys(c("lineup:empty", "structure:total",
        paste0("position:", position_status$player_pos), paste0("group:", group_rules$lineup_group))),
      details = paste0(
        "Must submit a full starting lineup: 1 QB, 1-2 RB, 2-4 WR, 1-2 TE, ",
        "1 PK, 1 PN, 2-3 DT, 2-3 DE, 1-3 LB, 2-4 CB and 2-3 S"
      )
    ))
  }

  below_minimum <- position_status |>
    mutate(short = .data$min_starters - .data$starter_count) |>
    filter(.data$short > 0L)

  group_status <- position_status |>
    filter(.data$lineup_group %in% group_rules$lineup_group) |>
    group_by(.data$lineup_group) |>
    summarise(group_starters = sum(.data$starter_count), .groups = "drop") |>
    right_join(group_rules, by = "lineup_group") |>
    mutate(
      group_starters = coalesce(.data$group_starters, 0L),
      short = .data$required_starters - .data$group_starters
    ) |>
    filter(.data$short != 0L) |>
    mutate(lineup_group = factor(.data$lineup_group, levels = group_rules$lineup_group)) |>
    arrange(.data$lineup_group)

  special_minimum <- below_minimum |>
    filter(!.data$lineup_group %in% group_rules$lineup_group)

  special_alerts <- if (nrow(special_minimum)) {
    tibble(
      rule = paste0(
        "Starting lineups require minimum ",
        format_and_list(paste(special_minimum$min_starters, special_minimum$player_pos))
      ),
      lineup_issue_keys = lineup_issue_keys(paste0("position:", special_minimum$player_pos)),
      observed = paste0(
        paste(paste0(special_minimum$starter_count, " ", special_minimum$player_pos), collapse = ", ")
      ),
      details = paste0(
        "Must start ",
        format_and_list(paste(special_minimum$short, "additional", special_minimum$player_pos))
      )
    )
  } else {
    tibble(rule = character(), observed = character(), details = character())
  }

  specific_positive_short <- sum(special_minimum$short, na.rm = TRUE) +
    sum(group_status$short[group_status$short > 0L], na.rm = TRUE)

  total_alerts <- if (starter_count < expected_starters && specific_positive_short < (expected_starters - starter_count)) {
    missing_starters <- expected_starters - starter_count - specific_positive_short
    tibble(
      rule = paste0("Starting lineups require ", expected_starters, " total starters"),
      observed = paste0(starter_count, " total starters"),
      details = format_lineup_shortage(missing_starters, position_status)
    )
  } else if (starter_count < expected_starters) {
    tibble(rule = character(), observed = character(), details = character())
  } else if (starter_count > expected_starters) {
    extra_starters <- starter_count - expected_starters
    tibble(
      rule = paste0("Starting lineups require ", expected_starters, " total starters"),
      observed = paste0(starter_count, " total starters"),
      details = paste0("Must remove ", extra_starters, " starter", if_else(extra_starters == 1L, "", "s"))
    )
  } else {
    tibble(rule = character(), observed = character(), details = character())
  }

  group_alerts <- if (nrow(group_status)) {
    group_details <- vapply(seq_len(nrow(group_status)), function(i) {
      group_name <- as.character(group_status$lineup_group[[i]])
      short <- group_status$short[[i]]
      starter_label <- if (identical(group_name, "OFF")) {
        "offensive starter"
      } else if (identical(group_name, "DEF")) {
        "defensive starter"
      } else {
        "starter"
      }

      if (short < 0L) {
        return(paste0("Must remove ", abs(short), " ", starter_label, if_else(abs(short) == 1L, "", "s")))
      }

      format_group_starter_shortage(group_name, short, position_status)
    }, character(1))

    group_status |>
      mutate(
        details = group_details,
        observed_note = vapply(
          as.character(.data$lineup_group),
          format_group_observed_note,
          character(1),
          position_status = position_status
        ),
        starter_label = case_when(
          .data$lineup_group == "OFF" ~ "offensive starters",
          .data$lineup_group == "DEF" ~ "defensive starters",
          TRUE ~ paste0(.data$group_label, " starters")
        ),
        minimum_note = vapply(as.character(.data$lineup_group), function(group_name) {
          group_minimum <- below_minimum |>
            filter(.data$lineup_group == .env$group_name)
          if (!nrow(group_minimum)) return("")
          paste0(", including minimum ", format_and_list(paste(group_minimum$min_starters, group_minimum$player_pos)))
        }, character(1))
      ) |>
      filter(!.data$lineup_group %in% unique(special_minimum$lineup_group)) |>
      transmute(
        rule = paste0(
          "Starting lineups require ",
          .data$required_starters,
          " ",
          .data$starter_label,
          .data$minimum_note
        )
        ,
        observed = paste0(
          .data$group_starters, " ", .data$starter_label,
          if_else(nzchar(.data$observed_note), paste0(" (", .data$observed_note, ")"), "")
        ),
        details
      )
  } else {
    tibble(rule = character(), observed = character(), details = character())
  }

  if (nrow(group_alerts)) {
    group_alerts$lineup_issue_keys <- vapply(seq_len(nrow(group_alerts)), function(i) {
      group <- as.character(group_status$lineup_group[[i]])
      short <- group_status$short[[i]]
      missing <- below_minimum |> filter(.data$lineup_group == .env$group)
      keys <- if (nrow(missing)) paste0("position:", missing$player_pos) else character()
      if (short < 0) keys <- paste0("excess:", group)
      else if (short > sum(missing$short)) keys <- c(keys, paste0("group:", group))
      lineup_issue_keys(keys)
    }, character(1))
  }
  if (nrow(total_alerts)) total_alerts$lineup_issue_keys <- lineup_issue_keys("structure:total")
  bind_rows(special_alerts, group_alerts, total_alerts)
}

eligible_replacement_positions <- function(franchise_id, player_id, lineups) {
  position_rules <- adl_lineup_position_rules()
  group_rules <- adl_lineup_group_rules()

  removed_player <- lineups |>
    filter(.data$franchise_id == .env$franchise_id, .data$player_id == .env$player_id) |>
    mutate(player_pos = toupper(trimws(as.character(.data$player_pos)))) |>
    slice_head(n = 1L) |>
    left_join(position_rules, by = "player_pos")

  remaining_lineup <- lineups |>
    filter(.data$franchise_id == .env$franchise_id, .data$player_id != .env$player_id)

  position_counts <- remaining_lineup |>
    mutate(player_pos = toupper(trimws(as.character(.data$player_pos)))) |>
    count(.data$player_pos, name = "starter_count")

  position_status <- position_rules |>
    left_join(position_counts, by = "player_pos") |>
    mutate(starter_count = coalesce(.data$starter_count, 0L))

  if (nrow(removed_player)) {
    removed_group <- removed_player$lineup_group[[1]]
    removed_pos <- removed_player$player_pos[[1]]
    allowed_positions <- replacement_family(removed_pos)

    removed_position_status <- position_status |>
      filter(.data$player_pos == .env$removed_pos)

    if (nrow(removed_position_status) && removed_position_status$starter_count[[1]] < removed_position_status$min_starters[[1]]) {
      return(removed_pos)
    }

    removed_group_rule <- group_rules |>
      filter(.data$lineup_group == .env$removed_group)

    if (nrow(removed_group_rule)) {
      removed_group_count <- position_status |>
        filter(.data$lineup_group == .env$removed_group) |>
        summarise(group_starters = sum(.data$starter_count), .groups = "drop") |>
        pull(.data$group_starters)

      if (length(removed_group_count) && removed_group_count < removed_group_rule$required_starters[[1]]) {
        return(position_status |>
          filter(
            .data$lineup_group == .env$removed_group,
            .data$player_pos %in% .env$allowed_positions,
            .data$starter_count < .data$max_starters
          ) |>
          pull(.data$player_pos))
      }
    }
  } else {
    allowed_positions <- position_rules$player_pos
  }

  group_status <- position_status |>
    filter(.data$lineup_group %in% group_rules$lineup_group) |>
    group_by(.data$lineup_group) |>
    summarise(group_starters = sum(.data$starter_count), .groups = "drop") |>
    right_join(group_rules, by = "lineup_group") |>
    mutate(
      group_starters = coalesce(.data$group_starters, 0L),
      short = .data$required_starters - .data$group_starters
    ) |>
    filter(.data$short > 0L)

  if (nrow(group_status)) {
    return(position_status |>
      filter(
        .data$lineup_group %in% group_status$lineup_group,
        .data$player_pos %in% .env$allowed_positions,
        .data$starter_count < .data$max_starters
      ) |>
      pull(.data$player_pos))
  }

  position_status |>
    filter(.data$player_pos %in% .env$allowed_positions, .data$starter_count < .data$max_starters) |>
    pull(.data$player_pos)
}

bye_replacement_observed <- function(player_name, player_team, player_pos, franchise_id, player_id, week, lineups) {
  eligible_positions <- eligible_replacement_positions(franchise_id, player_id, lineups)
  replacement_text <- if (length(eligible_positions)) {
    paste0("Must replace with eligible ", paste(eligible_positions, collapse = "/"), ".")
  } else {
    "Must replace with eligible player."
  }
  paste0(player_name, " ", player_team, " ", player_pos, " on Bye in Week ", week, ".  ", replacement_text)
}

read_bye_weeks <- function(season = get_current_season()) {
  path <- Sys.getenv("ADL_BYE_WEEKS_CSV", unset = file.path("data", paste0("nfl_bye_weeks_", season, ".csv")))
  if (file.exists(path)) {
    byes <- read_csv(path, show_col_types = FALSE)
    return(setNames(as.integer(byes$week), mfl_player_team(byes$team, strict = TRUE)))
  }

  if (season == 2026L) {
    return(c(
      CAR = 5, KCC = 5,
      CIN = 6, DET = 6, MIA = 6, MIN = 6,
      BUF = 7, JAC = 7, LAC = 7, WAS = 7,
      HOU = 8, NOS = 8, NYG = 8, SFO = 8,
      PIT = 9, TEN = 9,
      CHI = 10, DEN = 10, PHI = 10, TBB = 10,
      ATL = 11, CLE = 11, GBP = 11, LAR = 11, NEP = 11, SEA = 11,
      BAL = 13, IND = 13, LVR = 13, NYJ = 13,
      ARI = 14, DAL = 14
    ))
  }

  integer()
}

evaluate_illegal_lineup_alerts <- function(
  lineups,
  rosters,
  season = get_current_season(),
  week,
  expected_starters = 21L,
  designation_snapshot = NULL,
  designation_history = NULL,
  current_designations = NULL,
  kickoffs = NULL,
  checked_at = Sys.time(),
  submissions = NULL
) {
  roster_tbl <- tibble::as_tibble(rosters)
  lineup_tbl <- tibble::as_tibble(lineups)
  roster_franchise_index <- tibble(
    conference = as.character(coalesce_col(roster_tbl, c("conference"), NA_character_)),
    franchise = as.character(coalesce_col(roster_tbl, c("franchise"), NA_character_)),
    franchise_name = as.character(coalesce_col(roster_tbl, c("franchise_name"), NA_character_)),
    franchise_id = as.character(coalesce_col(roster_tbl, c("franchise_id"), NA_character_))
  ) |>
    filter(!is.na(.data$franchise), nzchar(.data$franchise)) |>
    distinct(.data$franchise, .keep_all = TRUE)
  lineup_franchise_index <- tibble(
    conference = as.character(coalesce_col(lineup_tbl, c("conference"), NA_character_)),
    franchise = as.character(coalesce_col(lineup_tbl, c("franchise"), NA_character_)),
    franchise_name = as.character(coalesce_col(lineup_tbl, c("franchise_name"), NA_character_)),
    franchise_id = as.character(coalesce_col(lineup_tbl, c("franchise_id"), NA_character_))
  ) |>
    filter(!is.na(.data$franchise), nzchar(.data$franchise)) |>
    distinct(.data$franchise, .keep_all = TRUE)
  franchise_index <- full_join(
    lineup_franchise_index |> rename(lineup_franchise_id = .data$franchise_id),
    roster_franchise_index |> rename(roster_franchise_id = .data$franchise_id),
    by = "franchise",
    suffix = c("_lineup", "_roster")
  ) |>
    transmute(
      conference = coalesce(.data$conference_lineup, .data$conference_roster),
      franchise,
      franchise_name = coalesce(.data$franchise_name_lineup, .data$franchise_name_roster),
      franchise_id = coalesce(.data$lineup_franchise_id, .data$roster_franchise_id, .data$franchise)
    ) |>
    filter(!is.na(.data$franchise_id), nzchar(.data$franchise_id)) |>
    distinct(.data$franchise_id, .keep_all = TRUE)
  kickoffs <- kickoffs %||% read_nfl_team_kickoffs(season = season, week = week)
  lineup_lock_times <- franchise_lineup_lock_times(lineups, kickoffs)
  checked_date <- lineup_alert_date(checked_at)
  first_game_date <- lineup_week_first_game_date(kickoffs)
  is_first_game_warning_day <- !is.na(first_game_date) && checked_date == first_game_date
  first_game_at <- if (!is.null(kickoffs) && nrow(kickoffs) && "kickoff_at" %in% names(kickoffs)) {
    kickoff_values <- as.POSIXct(kickoffs$kickoff_at, tz = "UTC")
    kickoff_values <- kickoff_values[!is.na(kickoff_values)]
    if (length(kickoff_values)) min(kickoff_values) else as.POSIXct(NA)
  } else {
    as.POSIXct(NA)
  }

  lineup_counts <- franchise_index |>
    left_join(
      lineups |> count(.data$franchise_id, name = "starter_count"),
      by = "franchise_id"
    ) |>
    left_join(
      lineup_lock_times,
      by = "franchise_id"
    ) |>
    mutate(
      starter_count = coalesce(.data$starter_count, 0L),
      severity = if (isTRUE(.env$is_first_game_warning_day)) {
        rep("warning", dplyr::n())
      } else {
        # Empty later-game slots remain repairable after an earlier starter locks.
        rep(lineup_alert_severity(lineup_week_last_kickoff(kickoffs), checked_at = .env$checked_at), dplyr::n())
      },
      alert_type = lineup_alert_type(.data$severity)
    )

  count_alerts <- bind_rows(lapply(seq_len(nrow(lineup_counts)), function(i) {
    row <- lineup_counts[i, ]
    lineup_starter_count_alert_rows(
      franchise_id = row$franchise_id[[1]],
      starter_count = row$starter_count[[1]],
      lineups = lineups,
      expected_starters = expected_starters
    ) |>
      mutate(
        alert_type = row$alert_type[[1]],
        severity = row$severity[[1]],
        conference = row$conference[[1]],
        franchise = row$franchise[[1]],
        franchise_name = row$franchise_name[[1]],
        franchise_id_temp = row$franchise_id[[1]],
        .before = 1
      )
  }))

  if (!nrow(count_alerts)) {
    count_alerts <- tibble(
      alert_type = character(),
      severity = character(),
      conference = character(),
      franchise = character(),
      franchise_name = character(),
      franchise_id_temp = character(),
      rule = character(),
      observed = character(),
      details = character()
    )
  }

  status_source <- rosters |>
    transmute(
      conference,
      player_id,
      current_roster_status = normalize_alert_status(.data$roster_status),
      # Lineup warnings require live current designation evidence; roster/snapshot status can be stale.
      current_player_status = NA_character_
    )

  if (!is.null(current_designations)) {
    if (!"conference" %in% names(current_designations)) {
      designation_join_keys <- c("player_id", "player_team")
      if (!"player_team" %in% names(current_designations)) {
        current_designations$player_team <- NA_character_
        designation_join_keys <- "player_id"
      }

      current_designations <- current_designations |>
        mutate(
          player_id = as.character(.data$player_id),
          player_team = mfl_player_team(.data$player_team)
        )
      if (all(is.na(current_designations$player_team) | !nzchar(current_designations$player_team))) {
        designation_join_keys <- "player_id"
      }

      current_designations <- current_designations |>
        inner_join(
          rosters |>
            transmute(
              conference = as.character(.data$conference),
              player_id = as.character(.data$player_id),
              player_team = mfl_player_team(.data$player_team)
            ) |>
            distinct(),
          by = designation_join_keys
        )
    }

    current_designation_tbl <- current_designations |>
      transmute(
        conference = as.character(.data$conference),
        player_id,
        current_weekly_designation = as.character(coalesce_col(current_designations, c("player_status", "roster_status"), NA_character_))
      ) |>
      filter(!is.na(.data$current_weekly_designation), nzchar(.data$current_weekly_designation)) |>
      arrange(.data$conference, .data$player_id, desc(inactive_designation(.data$current_weekly_designation))) |>
      distinct(.data$conference, .data$player_id, .keep_all = TRUE)

    status_source <- status_source |>
      left_join(current_designation_tbl, by = c("conference", "player_id")) |>
      mutate(current_player_status = coalesce(na_if(.data$current_weekly_designation, ""), na_if(.data$current_player_status, ""))) |>
      select(-current_weekly_designation)
  }

  designation_history <- designation_history %||% designation_snapshot
  selected_designations <- select_72h_designations_for_lineup(lineups, designation_history, kickoffs)

  if (!is.null(selected_designations) && nrow(selected_designations)) {
    status_source <- selected_designations |>
      right_join(status_source, by = c("conference", "player_id"))
  } else {
    status_source <- status_source |>
      mutate(
        designation_72h = NA_character_,
        designation_snapshot_time = as.POSIXct(NA),
        kickoff_at = as.POSIXct(NA)
      )
  }

  player_checks <- lineups |>
    mutate(player_team_key = mfl_player_team(.data$player_team)) |>
    left_join(status_source, by = c("conference", "player_id")) |>
    left_join(
      kickoffs |> rename(player_kickoff_at = kickoff_at),
      by = c("player_team_key" = "player_team")
    ) |>
    left_join(lineup_lock_times, by = "franchise_id") |>
    mutate(
      kickoff_at = coalesce(.data$kickoff_at, .data$player_kickoff_at, .data$lineup_lock_at),
      missing_72h_snapshot = is.na(.data$designation_72h),
      missing_current_designation = is.na(.data$current_player_status),
      bye_week = unname(read_bye_weeks(season)[.data$player_team]),
      on_bye = !is.na(.data$bye_week) & .data$bye_week == .env$week,
      current_bad_designation = !.data$missing_current_designation & inactive_designation(.data$current_player_status),
      bad_72h_designation = !.data$missing_72h_snapshot & inactive_designation(.data$designation_72h),
      designation_game_date = lineup_alert_date(.data$kickoff_at),
      designation_warning_today = .data$current_bad_designation & !is.na(.data$designation_game_date) &
        (.data$designation_game_date == .env$checked_date | isTRUE(.env$is_first_game_warning_day)),
      bye_warning_today = .data$on_bye & !is.na(.env$first_game_date) & .env$first_game_date == .env$checked_date,
      player_warning_today = .data$designation_warning_today | .data$bye_warning_today,
      designation_violation = .data$current_bad_designation & .data$bad_72h_designation &
        !is.na(.data$kickoff_at) & as.POSIXct(.env$checked_at, tz = "UTC") >= .data$kickoff_at,
      bye_violation = .data$on_bye & !is.na(.env$first_game_at) &
        as.POSIXct(.env$checked_at, tz = "UTC") >= .env$first_game_at,
      player_lineup_severity = lineup_alert_severity(.data$kickoff_at, checked_at = .env$checked_at),
      bad_designation = .data$designation_violation
    )

  player_checks$submitted_after_inactive <- rep(FALSE, nrow(player_checks))
  if (nrow(player_checks) && !is.null(submissions) && nrow(submissions) &&
      !is.null(designation_history) && nrow(designation_history)) {
    notice_history <- designation_history |>
      filter(.data$snapshot_time <= .env$checked_at)
    for (i in which(player_checks$current_bad_designation & !is.na(player_checks$player_kickoff_at))) {
      starter <- player_checks[i, ]
      stamp <- submissions |>
        filter(.data$franchise == starter$franchise[[1]], .data$conference == starter$conference[[1]])
      if (nrow(stamp) != 1L) next
      submitted <- final_lineup_time(stamp$submitted_at[[1]])
      if (is.na(submitted) || submitted > checked_at) next
      history <- notice_history |>
        filter(.data$conference == starter$conference[[1]], .data$player_id == starter$player_id[[1]],
               mfl_player_team(.data$player_team) == starter$player_team_key[[1]])
      evidence <- review_inactive_starter(history, starter$player_kickoff_at[[1]], submitted,
                                          stamp$submission_status[[1]], lineup_designation_grace_hours())
      player_checks$submitted_after_inactive[i] <- isTRUE(evidence$post_notice)
    }
    player_checks$player_warning_today <- player_checks$player_warning_today | player_checks$submitted_after_inactive
  }

  if (!"franchise_id" %in% names(player_checks)) {
    player_checks <- tibble(
      conference = character(),
      franchise = character(),
      franchise_name = character(),
      franchise_id = character(),
      player_id = character(),
      player_name = character(),
      player_team = character(),
      player_pos = character(),
      current_player_status = character(),
      designation_72h = character(),
      kickoff_at = as.POSIXct(character()),
      player_warning_today = logical(),
      current_bad_designation = logical(),
      designation_violation = logical(),
      on_bye = logical(),
      bye_violation = logical(),
      player_lineup_severity = character()
    )
  } else {
    player_checks <- player_checks |>
      distinct(
        .data$franchise_id,
        .data$player_id,
        .data$current_player_status,
        .data$designation_72h,
        .data$on_bye,
        .keep_all = TRUE
      )
  }

  player_warning_franchise_ids <- if ("franchise_id" %in% names(player_checks) && nrow(player_checks)) {
    player_checks |>
      filter(.data$player_warning_today) |>
      distinct(.data$franchise_id) |>
      pull(franchise_id)
  } else {
    character()
  }

  structural_warning_franchise_ids <- if (
      nrow(count_alerts) &&
      "franchise_id_temp" %in% names(count_alerts)
  ) {
    count_alerts |>
      filter(.data$severity == "warning") |>
      distinct(.data$franchise_id_temp) |>
      pull(franchise_id_temp)
  } else {
    character()
  }

  warning_franchise_ids <- unique(c(player_warning_franchise_ids, structural_warning_franchise_ids))

  count_alerts <- count_alerts |>
    filter(.data$severity == "violation" | .data$franchise_id_temp %in% .env$warning_franchise_ids) |>
    select(-franchise_id_temp)

  designation_violation_alerts <- player_checks |>
    filter(.data$designation_violation) |>
    transmute(
      alert_type = "Illegal Lineup Warning",
      severity = "warning",
      conference,
      franchise,
      franchise_name,
      rule = "No inactive players allowed in starting lineup",
      lineup_issue_keys = vapply(ifelse(.data$player_pos %in% c("QB", "PK", "PN"),
        paste0("position:", .data$player_pos), paste0("player:", .data$player_id)), lineup_issue_keys, character(1)),
      observed = lineup_inactive_observed(.data$player_name, .data$player_team, .data$player_pos, .data$current_player_status),
      details = if_else(.data$submitted_after_inactive,
                        "MFL shows a GM submission after the inactive designation and before kickoff.", "")
    )

  designation_warning_alerts <- player_checks |>
    filter(
      .data$current_bad_designation,
      .data$franchise_id %in% .env$warning_franchise_ids,
      !.data$designation_violation
    ) |>
    transmute(
      alert_type = "Illegal Lineup Warning",
      severity = "warning",
      conference,
      franchise,
      franchise_name,
      rule = "No inactive players allowed in starting lineup",
      lineup_issue_keys = vapply(ifelse(.data$player_pos %in% c("QB", "PK", "PN"),
        paste0("position:", .data$player_pos), paste0("player:", .data$player_id)), lineup_issue_keys, character(1)),
      observed = lineup_inactive_observed(.data$player_name, .data$player_team, .data$player_pos, .data$current_player_status),
      details = if_else(.data$submitted_after_inactive,
                        "MFL shows a GM submission after the inactive designation and before kickoff.", "")
    )

  bye_players <- player_checks |>
    filter(.data$on_bye, .data$bye_violation | .data$franchise_id %in% .env$warning_franchise_ids)

  bye_alerts <- if (nrow(bye_players)) {
    bye_players |>
      transmute(
        alert_type = "Illegal Lineup Warning",
        severity = "warning",
        conference,
        franchise,
        franchise_name,
        rule = "No starters on bye",
        lineup_issue_keys = vapply(ifelse(.data$player_pos %in% c("QB", "PK", "PN"),
          paste0("position:", .data$player_pos), paste0("player:", .data$player_id)), lineup_issue_keys, character(1)),
        observed = mapply(
          bye_replacement_observed,
          .data$player_name,
          .data$player_team,
          .data$player_pos,
          .data$franchise_id,
          .data$player_id,
          MoreArgs = list(week = week, lineups = lineups),
          USE.NAMES = FALSE
        ),
        details = ""
      )
  } else {
    tibble(
      alert_type = character(), severity = character(), conference = character(),
      franchise = character(), franchise_name = character(), rule = character(),
      observed = character(), details = character()
    )
  }

  bind_rows(count_alerts, designation_violation_alerts, designation_warning_alerts, bye_alerts)
}

commissioner_alert_sort_order <- function(alert_type, rule) {
  case_when(
    alert_type == "In-Season Inactivity Violation" ~ 0L,
    alert_type == "MFL Salary Data Error" ~ 1L,
    alert_type == "Salary Adjustments" ~ 1L,
    alert_type %in% c("Illegal Lineup", "Illegal Lineup Warning") & startsWith(rule, "Starting lineups require 21 total starters") ~ 1L,
    alert_type %in% c("Illegal Lineup", "Illegal Lineup Warning") & startsWith(rule, "Starting lineups require 7 offensive starters") ~ 2L,
    alert_type %in% c("Illegal Lineup", "Illegal Lineup Warning") & startsWith(rule, "Starting lineups require 12 defensive starters") ~ 3L,
    alert_type %in% c("Illegal Lineup", "Illegal Lineup Warning") & rule == "No starters on bye" ~ 4L,
    alert_type %in% c("Illegal Lineup", "Illegal Lineup Warning") ~ 5L,
    TRUE ~ 99L
  )
}

commissioner_alert_franchise_order <- function(franchise) {
  order_tbl <- c(
    DAL = 1L, NYG = 2L, PHI = 3L, WAS = 4L,
    CHI = 5L, DET = 6L, GBP = 7L, MIN = 8L,
    ATL = 9L, CAR = 10L, NOS = 11L, TBB = 12L,
    ARI = 13L, LAR = 14L, SFO = 15L, SEA = 16L,
    BUF = 17L, MIA = 18L, NEP = 19L, NYJ = 20L,
    BAL = 21L, CIN = 22L, CLE = 23L, PIT = 24L,
    HOU = 25L, IND = 26L, JAC = 27L, TEN = 28L,
    DEN = 29L, KCC = 30L, LVR = 31L, LAC = 32L
  )
  unname(order_tbl[toupper(trimws(as.character(franchise)))]) %||% 999L
}

commissioner_alert_count_label <- function(n, noun = "alert") {
  paste0(n, " ", noun, if_else(as.integer(n) == 1L, "", "s"), " found.")
}

commissioner_alert_ordinal <- function(n) {
  n <- as.integer(n)
  suffix <- if (n %% 100L %in% 11:13) "th" else switch(as.character(n %% 10L), `1` = "st", `2` = "nd", `3` = "rd", "th")
  paste0(n, suffix)
}

commissioner_roster_snapshot_dir <- function() {
  Sys.getenv(
    "ADL_ROSTER_SNAPSHOT_DIR",
    unset = file.path("data", "roster_snapshots")
  )
}

roster_cap_snapshot_evidence <- function(alert, day, season, snapshot_dir = commissioner_roster_snapshot_dir()) {
  files <- list.files(snapshot_dir, pattern = "[.]csv$", full.names = TRUE)
  if (!length(files)) return(FALSE)

  raw_pattern <- paste0("^saladj_roster_snapshot_", season, "_([0-9]{8}_[0-9]{6})[.]csv$")
  public_pattern <- "^([0-9]{4}_[0-9]{2}_[0-9]{2}_[0-9]{6})_ADLDailyRosterSnapshot[.]csv$"
  snapshot_times <- lapply(basename(files), function(filename) {
    if (grepl(raw_pattern, filename)) {
      stamp <- sub(raw_pattern, "\\1", filename)
      return(lubridate::with_tz(as.POSIXct(stamp, format = "%Y%m%d_%H%M%S", tz = "UTC"), "America/New_York"))
    }
    if (grepl(public_pattern, filename)) {
      stamp <- sub(public_pattern, "\\1", filename)
      return(as.POSIXct(stamp, format = "%Y_%m_%d_%H%M%S", tz = "America/New_York"))
    }
    as.POSIXct(NA, tz = "America/New_York")
  })
  snapshot_times <- as.POSIXct(unlist(snapshot_times), origin = "1970-01-01", tz = "America/New_York")
  target_day <- as.Date(day)
  eligible <- !is.na(snapshot_times) & as.Date(snapshot_times, tz = "America/New_York") == target_day
  if (!any(eligible)) return(FALSE)
  files <- files[eligible]
  snapshot_times <- snapshot_times[eligible]
  scheduled_time <- as.POSIXct(paste(target_day, "05:17:00"), tz = "America/New_York")
  files <- files[order(abs(as.numeric(difftime(snapshot_times, scheduled_time, units = "secs"))), basename(files))]

  snapshot <- tryCatch(
    readr::read_csv(files[[1]], col_types = readr::cols(.default = readr::col_character()), show_col_types = FALSE),
    error = function(e) tibble::tibble()
  )
  names(snapshot) <- toupper(names(snapshot))
  franchise_col <- if ("FRANCHISE_NAME" %in% names(snapshot)) "FRANCHISE_NAME" else "FRANCHISE"
  required <- c(franchise_col, "ROSTER_STATUS")
  if (!all(required %in% names(snapshot))) return(FALSE)

  franchise_name <- as.character(alert$franchise_name[[1]] %||% "")
  team <- snapshot[toupper(trimws(snapshot[[franchise_col]])) == toupper(trimws(franchise_name)), , drop = FALSE]
  if (!nrow(team)) return(FALSE)

  roster <- tibble::tibble(
    conference = as.character(alert$conference[[1]] %||% ""),
    franchise = as.character(alert$franchise[[1]] %||% ""),
    franchise_name = franchise_name,
    roster_status = as.character(team$ROSTER_STATUS),
    player_status = if ("PLAYER_STATUS" %in% names(team)) as.character(team$PLAYER_STATUS) else if ("INJURY" %in% names(team)) as.character(team$INJURY) else NA_character_,
    player = if ("PLAYER_NAME" %in% names(team)) as.character(team$PLAYER_NAME) else if ("PLAYER" %in% names(team)) as.character(team$PLAYER) else as.character(seq_len(nrow(team)))
  )
  snapshot_time <- as.POSIXct(paste(as.Date(day), "05:17:00"), tz = "America/New_York")
  reconstructed <- evaluate_roster_cap_alerts(roster, season = season, checked_at = snapshot_time)
  any(
    reconstructed$alert_type == "Roster Cap Violation" &
      reconstructed$franchise == as.character(alert$franchise[[1]]) &
      reconstructed$rule == as.character(alert$rule[[1]]),
    na.rm = TRUE
  )
}

roster_cap_consecutive_days <- function(
  alerts,
  season,
  checked_at,
  report_dir = commissioner_alert_report_dir(),
  snapshot_dir = commissioner_roster_snapshot_dir()
) {
  counts <- rep(NA_integer_, nrow(alerts))
  roster_rows <- which(alerts$alert_type == "Roster Cap Violation")
  if (!length(roster_rows)) return(counts)
  checked_date <- as.Date(lubridate::with_tz(as.POSIXct(checked_at), "America/New_York"))
  final_cutdown_date <- as.Date(lubridate::with_tz(commissioner_alert_cutdown_datetime(season, "final_roster_cutdown"), "America/New_York"))
  history <- list()
  for (i in roster_rows) {
    counts[[i]] <- 1L
    day <- checked_date - 1L
    repeat {
      if (checked_date >= final_cutdown_date && day <= final_cutdown_date) break
      date_key <- as.character(day)
      if (is.null(history[[date_key]])) {
        files <- list.files(report_dir, pattern = paste0("^commissioner_alert_report_", date_key, "_", season, "(_week[0-9]+)?[.]csv$"), full.names = TRUE)
        history[[date_key]] <- if (length(files)) dplyr::bind_rows(lapply(files, function(path) {
          tryCatch(readr::read_csv(path, col_types = readr::cols(.default = readr::col_character()), show_col_types = FALSE), error = function(e) tibble::tibble())
        })) else tibble::tibble()
      }
      previous <- history[[date_key]]
      report_is_readable <- all(c("alert_type", "franchise", "rule") %in% names(previous))
      report_has_violation <- report_is_readable && any(
        previous$alert_type == "Roster Cap Violation" &
          previous$franchise == alerts$franchise[[i]] &
          previous$rule == alerts$rule[[i]],
        na.rm = TRUE
      )
      snapshot_has_violation <- FALSE
      if (!report_is_readable) {
        snapshot_has_violation <- roster_cap_snapshot_evidence(
          alerts[i, , drop = FALSE], day, season, snapshot_dir = snapshot_dir
        )
      }
      if (!report_has_violation && !snapshot_has_violation) break
      counts[[i]] <- counts[[i]] + 1L
      day <- day - 1L
    }
  }
  counts
}

roster_cap_email_type <- function(alert_type, consecutive_days, season, checked_date) {
  final_cutdown_date <- as.Date(lubridate::with_tz(commissioner_alert_cutdown_datetime(season, "final_roster_cutdown"), "America/New_York"))
  if (as.Date(checked_date) < final_cutdown_date) return(alert_type)
  ifelse(alert_type == "Roster Cap Violation",
    ifelse(!is.na(consecutive_days) & consecutive_days >= 2L,
      "Roster Cap Violation (Inactivity Violation)",
      "Roster Cap Exceeded (1st Consecutive)"), alert_type)
}

pluralize_alert_type <- function(alert_type, n) {
  if (as.integer(n) == 1L) return(alert_type)
  if (startsWith(alert_type, "Roster Cap Violation (") ||
      identical(alert_type, "Roster Cap Exceeded (1st Consecutive)")) return(alert_type)
  case_when(
    alert_type == "Illegal Lineup Warning" ~ "Illegal Lineup Warnings",
    alert_type == "Illegal Lineup" ~ "Illegal Lineups",
    endsWith(alert_type, "y") ~ paste0(sub("y$", "ies", alert_type)),
    TRUE ~ paste0(alert_type, "s")
  )
}

build_commissioner_alerts <- function(
  season = get_current_season(),
  week = NULL,
  include_offseason = TRUE,
  include_inseason = !is.null(week),
  force_live = FALSE,
  include_contract_years = TRUE,
  include_salary_cap = TRUE,
  roster_cap_rule = NULL,
  checked_at = Sys.time()
) {
  # Roster-cap, contract-year, and salary checks must use the live/current roster.
  # A week-specific MFL roster can reflect the scoring-period view and lag same-day
  # Active/IR moves, while lineup checks below still need the selected week.
  rosters <- load_current_rosters(force_live = force_live, source = if (force_live) "live" else "auto", season = season, week = NULL)
  if (isTRUE(force_live)) {
    rosters <- supplement_roster_player_statuses(rosters, season = season, week = week, checked_at = checked_at)
  }
  alerts <- list()

  emergency_contracts <- if (isTRUE(force_live) && isTRUE(include_inseason) &&
      exists("emergency_add_context", mode = "function")) {
    emergency_add_context(season, checked_at, rosters)$contracts
  } else tibble()
  alerts$adjustments <- bind_rows(
    evaluate_salary_adjustment_alerts(rosters, season = season, checked_at = checked_at,
                                     emergency_contracts = emergency_contracts),
    evaluate_bid_adjustment_alerts(rosters, season = season, checked_at = checked_at, force_live = force_live)
  )
  alerts$cash_trade_limit <- evaluate_cash_trade_limit_alerts(rosters, season = season)
  alerts$emergency_add_contract <- if (nrow(emergency_contracts)) {
    distinct(emergency_contracts, conference, franchise, player_id, .keep_all = TRUE)
  } else emergency_contracts

  if (include_offseason) {
    alerts$roster_cap <- evaluate_roster_cap_alerts(rosters, rule = roster_cap_rule, season = season, checked_at = checked_at)
    if (isTRUE(include_contract_years)) {
      alerts$contract_years <- evaluate_contract_years_alerts(rosters)
    }
    if (isTRUE(include_salary_cap)) {
      use_inseason_salary_accounting <- checked_at >= commissioner_alert_cutdown_datetime(season, "final_roster_cutdown")
      salary_cap_adjustments <- if (isTRUE(force_live)) {
        tryCatch(fetch_mfl_salary_cap_adjustments(season = season), error = function(e) {
          warning("MFL salary cap adjustments unavailable: ", conditionMessage(e), call. = FALSE)
          NULL
        })
      } else {
        NULL
      }
      alerts$salary_cap <- if (isTRUE(use_inseason_salary_accounting)) {
        if (isTRUE(force_live) && is.null(salary_cap_adjustments)) tibble() else evaluate_salary_cap_average_warnings(
          rosters,
          season = season,
          salary_cap_adjustments = salary_cap_adjustments,
          checked_at = checked_at
        )
      } else {
        evaluate_salary_cap_alerts(rosters, season = season, salary_cap_adjustments = salary_cap_adjustments)
      }
    }
  }

  if (include_inseason) {
    if (is.null(week) || is.na(week)) stop("week is required for in-season lineup alerts.", call. = FALSE)
    # Confirm submission before reading the starter list; a default copy is not a GM submission.
    submissions <- if (isTRUE(force_live)) tryCatch(
      lineup_submission_audit(season = season, week = week),
      error = function(e) {
        warning("Submission evidence unavailable; projected-starter warnings withheld.", call. = FALSE)
        tibble()
      }
    ) else tibble()
    submitted_franchises <- verified_role_submissions(submissions, checked_at)
    lineups <- cache_lineups_snapshot(season = season, week = week, force_live = force_live)
    kickoffs <- read_nfl_team_kickoffs(season = season, week = week)
    designation_snapshot <- if (isTRUE(force_live)) {
      cache_designation_snapshot(season = season, week = week, force_live = TRUE)
    } else {
      read_designation_snapshot(season, week)
    }
    designation_history <- read_designation_snapshot_history(season = season, week = week)
    current_designations <- if (isTRUE(force_live)) {
      tryCatch(
        fetch_mfl_weekly_designations(season = season, week = week),
        error = function(e) {
          warning("MFL current weekly designations unavailable; designation lineup alerts require current evidence: ", conditionMessage(e), call. = FALSE)
          NULL
        }
      )
    } else {
      NULL
    }
    alerts$illegal_lineup <- evaluate_illegal_lineup_alerts(
      lineups = lineups,
      rosters = rosters,
      season = season,
      week = week,
      designation_snapshot = designation_snapshot,
      designation_history = designation_history,
      current_designations = current_designations,
      kickoffs = kickoffs,
      checked_at = checked_at,
      submissions = submissions
    )
    if (isTRUE(force_live)) {
      roles <- if (length(submitted_franchises) && !is.null(current_designations)) {
        fetch_readiness_depth_charts(season, checked_at)
      } else tibble()
      source_health <- bind_rows(attr(roles, "source_health"), tibble(team = "lineup_submissions",
        status = if (length(submitted_franchises)) "verified" else "unverified",
        detail = paste(length(submitted_franchises), "timestamped submissions confirmed")))
      dir.create(commissioner_alert_report_dir(), recursive = TRUE, showWarnings = FALSE)
      write_csv(source_health, file.path(commissioner_alert_report_dir(),
        paste0("readiness_source_health_", season, "_week", week, ".csv")))
      alerts$roster_readiness <- evaluate_roster_readiness(rosters, lineups, roles, kickoffs,
        read_bye_weeks(season), week, checked_at, submitted_franchises = submitted_franchises,
        current_designations = current_designations)
      options(adl_lineup_notification_snapshot = list(season = season, week = week,
        checked_at = as.numeric(checked_at), resolved = bind_rows(attr(alerts$roster_readiness, "resolved"),
          verified_lineup_repairs(lineups, rosters, current_designations, kickoffs, read_bye_weeks(season), week)),
        held = attr(alerts$roster_readiness, "held")))
    }
  }

  result <- bind_rows(alerts) |>
    mutate(
      season = as.character(.env$season),
      week = as.character(.env$week %||% NA_character_),
      checked_at = format(as.POSIXct(.env$checked_at, tz = "UTC"), "%Y-%m-%d %H:%M:%S %Z"),
      alert_sort_order = commissioner_alert_sort_order(.data$alert_type, .data$rule),
      .before = 1
    ) |>
    arrange(.data$alert_type, .data$conference, .data$franchise, .data$alert_sort_order, .data$rule) |>
    select(-alert_sort_order)

  result$consecutive_days <- roster_cap_consecutive_days(result, season, checked_at)

  write_csv(result, commissioner_alert_path("alerts", season, week), na = "")
  write_commissioner_alert_report(result, season = season, week = week, checked_at = checked_at)
  result
}

build_roster_cutdown_alerts <- function(season = get_current_season(), cutdown_id, force_live = TRUE) {
  rosters <- load_current_rosters(force_live = force_live, source = if (force_live) "live" else "auto", season = season, week = NULL)
  rule <- roster_cutdown_rule(season = season, cutdown_id = cutdown_id)
  alerts <- evaluate_roster_cap_alerts(rosters, rule = rule, season = season, checked_at = commissioner_alert_cutdown_datetime(season, cutdown_id)) |>
    mutate(
      season = as.character(.env$season),
      week = NA_character_,
      checked_at = format(Sys.time(), "%Y-%m-%d %H:%M:%S %Z"),
      alert_sort_order = commissioner_alert_sort_order(.data$alert_type, .data$rule),
      .before = 1
    ) |>
    arrange(.data$alert_type, .data$conference, .data$franchise, .data$alert_sort_order, .data$rule) |>
    select(-alert_sort_order)

  write_csv(alerts, commissioner_alert_path(paste0("alerts_", cutdown_id), season), na = "")
  write_commissioner_alert_report(alerts, season = season, week = NULL, checked_at = Sys.time())

  list(
    alerts = alerts,
    rule = rule,
    compliance = commissioner_roster_compliance_summary(rosters, alerts)
  )
}

read_commissioner_alert_reports <- function(max_reports = 10L) {
  report_files <- list.files(
    commissioner_alert_report_dir(),
    pattern = "^commissioner_alert_report_.*[.]csv$",
    full.names = TRUE
  )

  legacy_files <- if (length(report_files)) {
    character()
  } else {
    list.files(
      commissioner_alert_dir(),
      pattern = "^alerts_.*[.]csv$",
      full.names = TRUE
    )
  }

  files <- unique(c(report_files, legacy_files))
  if (!length(files)) return(tibble())

  files <- files[order(file.info(files)$mtime, decreasing = TRUE)]
  files <- head(files, max_reports)

  bind_rows(lapply(files, function(path) {
    report <- tryCatch(read_csv(path, show_col_types = FALSE), error = function(e) tibble())
    if (!nrow(report)) return(tibble())
    report |>
      mutate(
        report_file = basename(path),
        report_mtime = format(file.info(path)$mtime, "%Y-%m-%d %H:%M:%S %Z"),
        .before = 1
      )
  }))
}

render_alert_detail_lines <- function(row, prefix = NULL) {
  if (identical(row$alert_type[[1]], "Salary Adjustments")) {
    lines <- c(row$observed[[1]] %||% row$rule[[1]])
    details <- row$details[[1]] %||% ""
    if (nzchar(trimws(details))) {
      lines <- c(lines, paste0("Details: ", details))
    }
    return(c(lines, ""))
  }

  franchise_label <- row$franchise_name[[1]] %||% paste(row$conference[[1]], row$franchise[[1]])
  streak <- if ("consecutive_days" %in% names(row)) suppressWarnings(as.integer(row$consecutive_days[[1]])) else NA_integer_
  roster_suffix <- if (identical(row$alert_type[[1]], "Roster Cap Violation") && !is.na(streak) && streak >= 2L) paste0(" (", commissioner_alert_ordinal(streak), " Consecutive)") else ""
  violation_category <- row$violation_category[[1]] %||% row$rule[[1]]
  header <- if (is.null(prefix)) {
    if (identical(row$alert_type[[1]], "In-Season Inactivity Violation")) {
      paste0(franchise_label, ": ", violation_category)
    } else
    if (row$alert_type[[1]] %in% c("Illegal Lineup", "Illegal Lineup Warning")) {
      paste0(franchise_label, " Rule Violation: ", row$rule)
    } else {
      paste0(franchise_label, ": ", row$rule, roster_suffix)
    }
  } else {
    if (identical(row$alert_type[[1]], "In-Season Inactivity Violation")) {
      paste0(prefix, ": ", violation_category)
    } else {
      paste0(prefix, ": ", row$rule, roster_suffix)
    }
  }

  if (identical(row$alert_type[[1]], "Salary Cap Violation")) {
    return(c(header, strsplit(row$details[[1]] %||% "", "\n", fixed = TRUE)[[1]], ""))
  }

  if (identical(row$alert_type[[1]], "Salary Cap Warning")) {
    lines <- if (is.null(prefix)) {
      c(header, paste0("Observed: ", row$observed))
    } else {
      c(prefix, paste0("Rule: ", row$rule), paste0("Observed: ", row$observed))
    }
    return(c(lines, row$details[[1]] %||% "", ""))
  }

  details <- row$details[[1]] %||% ""
  lines <- if (is.null(prefix)) {
    c(header, paste0("Observed: ", row$observed))
  } else {
    c(prefix, paste0("Rule: ", row$rule), paste0("Observed: ", row$observed))
  }

  if (nzchar(trimws(details))) {
    lines <- c(lines, paste0("Details: ", details))
  }

  c(lines, "")
}

render_gm_alert_rule_lines <- function(row) {
  if (identical(row$alert_type[[1]], "In-Season Inactivity Violation")) {
    details <- row$details[[1]] %||% ""
    violation_category <- row$violation_category[[1]] %||% row$rule[[1]]
    lines <- c(
      paste0("Your franchise: ", violation_category),
      paste0("Rule: ", row$rule[[1]]),
      paste0("Observed: ", row$observed)
    )
    if (nzchar(trimws(details))) {
      lines <- c(lines, paste0("Details: ", details))
    }
    return(c(lines, ""))
  }

  details <- row$details[[1]] %||% ""
  streak <- if ("consecutive_days" %in% names(row)) suppressWarnings(as.integer(row$consecutive_days[[1]])) else NA_integer_
  roster_suffix <- if (identical(row$alert_type[[1]], "Roster Cap Violation") && !is.na(streak) && streak >= 2L) paste0(" (", commissioner_alert_ordinal(streak), " Consecutive)") else ""
  lines <- c(paste0("Rule: ", row$rule, roster_suffix), paste0("Observed: ", row$observed))
  if (nzchar(trimws(details))) {
    lines <- c(lines, paste0("Details: ", details))
  }
  c(lines, "")
}

commissioner_alert_date_label <- function(checked_date = Sys.Date()) {
  format(as.Date(checked_date), "%Y-%m-%d")
}

commissioner_digest_date_label <- function(checked_date = Sys.Date(), week = NULL) {
  checked_date <- as.Date(checked_date)
  if (is.null(week) || is.na(week)) return(commissioner_alert_date_label(checked_date))
  paste0(
    format(checked_date, "%b "), as.integer(format(checked_date, "%d")),
    " (Week ", as.integer(week), " ", format(checked_date, "%A"), ")"
  )
}

commissioner_alert_short_date <- function(date) {
  date <- as.Date(date)
  paste0(format(date, "%b "), as.integer(format(date, "%d")))
}

commissioner_clean_run_history <- function(
  season = get_current_season(),
  checked_date = Sys.Date(),
  report_dir = commissioner_alert_report_dir(),
  max_days = 366L
) {
  checked_date <- as.Date(checked_date)
  clean_dates <- as.Date(character())
  stop_date <- checked_date - 1L
  stop_reason <- "missing"

  for (offset in seq_len(as.integer(max_days))) {
    report_date <- checked_date - offset
    if (as.integer(format(report_date, "%Y")) < as.integer(season)) break
    files <- list.files(
      report_dir,
      pattern = paste0(
        "^commissioner_alert_report_", report_date, "_", season,
        "(_week[0-9]+)?[.]csv$"
      ),
      full.names = TRUE
    )
    if (!length(files)) {
      stop_date <- report_date
      stop_reason <- "missing"
      break
    }

    newest <- files[[which.max(file.info(files)$mtime)]]
    report <- tryCatch(
      readr::read_csv(newest, show_col_types = FALSE),
      error = function(e) NULL
    )
    if (is.null(report)) {
      stop_date <- report_date
      stop_reason <- "unreadable"
      break
    }
    if (nrow(report) > 0L) {
      stop_date <- report_date
      stop_reason <- "alerts"
      break
    }
    clean_dates <- c(clean_dates, report_date)
    stop_date <- report_date - 1L
    stop_reason <- "limit"
  }

  list(
    clean_dates = rev(clean_dates),
    stop_date = as.Date(stop_date),
    stop_reason = stop_reason
  )
}

render_commissioner_clean_run_lines <- function(
  season = get_current_season(),
  checked_date = Sys.Date(),
  report_dir = commissioner_alert_report_dir()
) {
  history <- commissioner_clean_run_history(
    season = season,
    checked_date = checked_date,
    report_dir = report_dir
  )
  dates <- history$clean_dates
  count <- length(dates)
  if (!count) return(character())

  summary <- paste0(
    paste(vapply(dates, commissioner_alert_short_date, character(1)), collapse = ", "),
    " (", count, " consecutive clean day", if (count == 1L) "" else "s", ")"
  )
  c("Verified Clean Daily Runs", strrep("-", 25L), summary)
}

render_lineup_team_lines <- function(rows) {
  lines <- character()
  for (franchise in unique(rows$franchise)) {
    team <- rows[rows$franchise == franchise, , drop = FALSE]
    lines <- c(lines, team$franchise_name[[1]])
    for (rule in unique(team$rule)) {
      issues <- team[team$rule == rule, , drop = FALSE]
      lines <- c(lines, paste0("Rule: ", rule))
      observed <- unique(issues$observed[!is.na(issues$observed) & nzchar(trimws(issues$observed))])
      if (length(observed)) lines <- c(lines, paste0("- ", observed))
      details <- unique(issues$details[!is.na(issues$details) & nzchar(trimws(issues$details))])
      if (length(details)) lines <- c(lines, paste0("Details: ", details))
    }
    lines <- c(lines, "")
  }
  lines
}

commissioner_digest_alerts <- function(alerts) {
  # Final prior-week lineup violations arrive through the inactivity monitor.
  alerts[!(alerts$alert_type %in% c("Illegal Lineup", "Illegal Lineup Warning", roster_readiness_type)), , drop = FALSE]
}

render_commissioner_alert_email <- function(
  alerts,
  season = get_current_season(),
  week = NULL,
  checked_date = Sys.Date(),
  gm_emails_sent = FALSE,
  title = NULL,
  compliant_teams = NULL
) {
  alerts <- commissioner_digest_alerts(alerts)
  render_season <- as.integer(season[[1]])
  render_checked_date <- as.Date(checked_date[[1]])
  title <- title %||% paste0("ADL Commissioner Alerts - ", commissioner_digest_date_label(checked_date, week))
  clean_run_lines <- render_commissioner_clean_run_lines(
    season = render_season,
    checked_date = render_checked_date
  )
  clean_run_block <- if (length(clean_run_lines)) c(clean_run_lines, "") else character()
  compliance_line <- if (!is.null(compliant_teams) && !is.na(compliant_teams)) {
    paste0(compliant_teams, " teams roster compliant.")
  } else {
    NULL
  }

  if (!nrow(alerts)) {
    return(paste(c(title, "", clean_run_block, compliance_line, "No ADL roster violations were found."), collapse = "\n"))
  }

  alerts <- alerts |>
    mutate(
      alert_sort_order = coalesce(suppressWarnings(as.integer(coalesce_col(alerts, c("alert_sort_order"), NA_integer_))), commissioner_alert_sort_order(.data$alert_type, .data$rule)),
      franchise_sort_order = commissioner_alert_franchise_order(.data$franchise),
      email_type = roster_cap_email_type(.data$alert_type, suppressWarnings(as.integer(coalesce_col(alerts, c("consecutive_days"), NA_integer_))), .env$render_season, .env$render_checked_date)
    )

  alerts$email_type[alerts$alert_type %in% c("Illegal Lineup", "Illegal Lineup Warning")] <- "Illegal Lineup"
  groups <- split(alerts, alerts$email_type)
  group_order <- vapply(groups, function(rows) min(rows$alert_sort_order, na.rm = TRUE), numeric(1))
  groups <- groups[order(group_order, names(group_order))]

  ordinary_count <- sum(!alerts$alert_type %in% final_lineup_digest_types(), na.rm = TRUE)
  lines <- c(title, "", clean_run_block, compliance_line,
             if (ordinary_count) commissioner_alert_count_label(ordinary_count), "")
  if (isTRUE(gm_emails_sent)) {
    lines <- c(lines, "Individual emails have been sent to all franchises in violation.", "")
  }
  for (alert_type in names(groups)) {
    rows <- groups[[alert_type]] |>
      arrange(.data$franchise_sort_order, .data$alert_sort_order, .data$rule)
    lines <- c(lines, paste0("**", alert_type, "**"), strrep("-", nchar(alert_type)))
    if (alert_type %in% final_lineup_digest_types()) {
      lines <- c(lines, render_final_lineup_review_lines(rows))
      next
    }
    if (identical(alert_type, "Illegal Lineup")) {
      lines <- c(lines, render_lineup_team_lines(rows))
      next
    }
    for (i in seq_len(nrow(rows))) {
      row <- rows[i, ]
      lines <- c(lines, render_alert_detail_lines(row))
    }
  }

  paste(lines, collapse = "\n")
}

commissioner_submit_lineup_url <- function(recipients, season) {
  if (!"franchise_id" %in% names(recipients)) return(NULL)
  ids <- unique(as.character(recipients$franchise_id))
  league <- get_env_or_default("ADL_LEAGUE_ID", "60206")
  if (length(ids) != 1L || is.na(ids) || !grepl("^[0-9]{1,4}$", ids) ||
      !grepl("^[0-9]+$", league) || length(season) != 1L || is.na(season) ||
      !grepl("^[0-9]{4}$", as.character(season))) return(NULL)
  paste0("https://www.myfantasyleague.com/", season, "/lineup?L=", league,
         "&F=", sprintf("%04d", as.integer(ids)))
}

render_commissioner_gm_alert_email <- function(alerts, season = get_current_season(), week = NULL, checked_date = Sys.Date(), title_prefix = "ADL Roster Violation", lineup_url = NULL) {
  if (!nrow(alerts)) return("")
  render_season <- as.integer(season[[1]])
  render_checked_date <- as.Date(checked_date[[1]])

  franchise_label <- paste(unique(alerts$franchise_name), collapse = ", ")
  title <- paste0(title_prefix, " - ", franchise_label, " - ", commissioner_alert_date_label(checked_date), if (!is.null(week) && !is.na(week)) paste0(" Week ", week) else "")

  lines <- c(
    title,
    "",
    "This is a private commissioner alert for your franchise.",
    "",
    commissioner_alert_count_label(nrow(alerts), "violation"),
    ""
  )

  alerts <- alerts |>
    mutate(
      alert_sort_order = coalesce(suppressWarnings(as.integer(coalesce_col(alerts, c("alert_sort_order"), NA_integer_))), commissioner_alert_sort_order(.data$alert_type, .data$rule)),
      email_type = roster_cap_email_type(.data$alert_type, suppressWarnings(as.integer(coalesce_col(alerts, c("consecutive_days"), NA_integer_))), .env$render_season, .env$render_checked_date)
    ) |>
    arrange(.data$alert_sort_order, .data$rule)

  alerts$email_type[alerts$alert_type %in% c("Illegal Lineup", "Illegal Lineup Warning")] <- "Illegal Lineup"
  groups <- split(alerts, alerts$email_type)
  group_order <- vapply(groups, function(rows) min(rows$alert_sort_order, na.rm = TRUE), numeric(1))
  groups <- groups[order(group_order, names(group_order))]

  for (alert_type in names(groups)) {
    rows <- groups[[alert_type]]
    heading <- if (identical(alert_type, "Illegal Lineup")) "Illegal Lineup" else pluralize_alert_type(alert_type, nrow(rows))
    lines <- c(lines, paste0("**", heading, "**"))
    if (identical(alert_type, "Illegal Lineup")) {
      lines <- c(lines, render_lineup_team_lines(rows))
      if (!is.null(lineup_url)) lines <- c(lines, "", "Submit New Lineup:", lineup_url, "")
      next
    }
    for (i in seq_len(nrow(rows))) {
      row <- rows[i, ]
      lines <- c(lines, render_gm_alert_rule_lines(row))
    }
  }

  paste(lines, collapse = "\n")
}

safe_file_slug <- function(x) {
  x <- tolower(gsub("[^A-Za-z0-9]+", "_", x))
  gsub("^_+|_+$", "", x)
}

write_commissioner_alert_outbox <- function(body, season = get_current_season(), week = NULL, name = "email_outbox") {
  path <- commissioner_alert_path(name, season, week, ext = "txt")
  writeLines(body, path)
  path
}

write_commissioner_alert_recipients <- function(recipients, season = get_current_season(), week = NULL) {
  path <- commissioner_alert_path("email_recipients", season, week)
  write_csv(recipients, path, na = "")
  path
}

split_env_list <- function(value) {
  values <- trimws(strsplit(value %||% "", "[,;]")[[1]])
  unique(values[nzchar(values)])
}

commissioner_alert_default_digest_franchises <- function() {
  configured <- Sys.getenv("ADL_ALERT_DIGEST_FRANCHISES", unset = Sys.getenv("ADL_ALERT_RECIPIENT_FRANCHISES", unset = ""))
  if (nzchar(configured)) {
    return(split_env_list(configured))
  }
  c("CHI", "KCC", "IND", "SEA")
}

extract_email_addresses <- function(x) {
  x <- paste(as.character(x), collapse = " ")
  matches <- gregexpr("[A-Z0-9._%+-]+@[A-Z0-9.-]+\\.[A-Z]{2,}", x, ignore.case = TRUE, perl = TRUE)
  found <- regmatches(x, matches)[[1]]
  unique(tolower(found[found != "-1"]))
}

normalize_mfl_franchise_email_rows <- function(franchise_tbl, franchises = NULL) {
  franchise_tbl <- tibble::as_tibble(franchise_tbl)
  if (!nrow(franchise_tbl)) {
    return(tibble(franchise = character(), franchise_name = character(), email = character(), source = character()))
  }

  franchise_tbl <- franchise_tbl |>
    mutate(
      franchise_id = as.character(coalesce_col(franchise_tbl, c("franchise_id", "franchiseId", "id"))),
      franchise_name = as.character(coalesce_col(franchise_tbl, c("franchise_name", "name"))),
      franchise = coalesce(
        as.character(coalesce_col(franchise_tbl, c("franchise", "franchise_abbrev", "abbrev", "franchise_code", "code"), NA_character_)),
        franchise_code_from_name(.data$franchise_name)
      )
    )

  if (!is.null(franchises)) {
    franchise_tbl <- franchise_tbl |>
      filter(toupper(.data$franchise) %in% toupper(.env$franchises))
  }

  if (!nrow(franchise_tbl)) {
    return(tibble(franchise = character(), franchise_name = character(), email = character(), source = character()))
  }

  bind_rows(lapply(seq_len(nrow(franchise_tbl)), function(i) {
    row <- franchise_tbl[i, , drop = FALSE]
    emails <- extract_email_addresses(row)
    if (!length(emails)) {
      return(tibble(franchise = character(), franchise_name = character(), email = character(), source = character()))
    }
    tibble(
      franchise = row$franchise[[1]],
      franchise_id = row$franchise_id[[1]],
      franchise_name = row$franchise_name[[1]],
      email = emails,
      source = "ffscrapr::ff_franchises()"
    )
  })) |>
    distinct(.data$franchise, .data$email, .keep_all = TRUE)
}

fetch_mfl_franchise_recipients <- function(
  season = get_current_season(),
  franchises = NULL,
  max_attempts = 3L
) {
  if (!requireNamespace("ffscrapr", quietly = TRUE)) {
    stop("Package ffscrapr is required to fetch MFL alert recipients.", call. = FALSE)
  }

  conn <- connect_adl_mfl(season)
  max_attempts <- max(1L, as.integer(max_attempts))
  franchise_tbl <- NULL
  last_error <- NULL
  for (attempt in seq_len(max_attempts)) {
    franchise_tbl <- tryCatch(
      tibble::as_tibble(ffscrapr::ff_franchises(conn)),
      error = function(e) {
        last_error <<- e
        NULL
      }
    )
    if (!is.null(franchise_tbl)) break
    if (attempt < max_attempts) Sys.sleep(15 * attempt)
  }
  if (is.null(franchise_tbl)) stop(last_error)
  normalize_mfl_franchise_email_rows(franchise_tbl, franchises = franchises)
}

fetch_mfl_commissioner_alert_recipients <- function(
  season = get_current_season(),
  franchises = commissioner_alert_default_digest_franchises()
) {
  fetch_mfl_franchise_recipients(season = season, franchises = franchises)
}

configured_commissioner_alert_recipient_rows <- function(emails, source) {
  emails <- unique(tolower(trimws(as.character(emails))))
  emails <- emails[nzchar(emails)]
  if (!length(emails)) {
    return(tibble(franchise = character(), franchise_name = character(), email = character(), source = character()))
  }

  tibble(
    franchise = NA_character_,
    franchise_name = NA_character_,
    email = emails,
    source = source
  )
}

commissioner_alert_extra_digest_recipients <- function() {
  configured_commissioner_alert_recipient_rows(
    split_env_list(Sys.getenv("ADL_ALERT_DIGEST_EXTRA_EMAILS", unset = "")),
    "ADL_ALERT_DIGEST_EXTRA_EMAILS"
  )
}

resolve_commissioner_alert_recipients <- function(
  season = get_current_season(),
  mfl_recipients = NULL
) {
  extra_recipients <- commissioner_alert_extra_digest_recipients()
  if (is.null(mfl_recipients)) {
    mfl_recipients <- tryCatch(
      fetch_mfl_commissioner_alert_recipients(season = season),
      error = function(e) {
        attr(e, "recipient_lookup_failed") <- TRUE
        e
      }
    )
  }

  if (!inherits(mfl_recipients, "error") && nrow(mfl_recipients)) {
    digest_franchises <- commissioner_alert_default_digest_franchises()
    digest_recipients <- mfl_recipients |>
      filter(toupper(.data$franchise) %in% toupper(.env$digest_franchises))
    return(bind_rows(digest_recipients, extra_recipients) |>
      filter(nzchar(.data$email)) |>
      distinct(.data$email, .keep_all = TRUE))
  }

  fallback <- configured_commissioner_alert_recipient_rows(
    split_env_list(Sys.getenv("ADL_ALERT_EMAIL_TO", unset = "")),
    source = if (inherits(mfl_recipients, "error")) {
      paste0("ADL_ALERT_EMAIL_TO fallback after MFL lookup failed: ", conditionMessage(mfl_recipients))
    } else {
      "ADL_ALERT_EMAIL_TO fallback"
    }
  )
  resolved <- bind_rows(fallback, extra_recipients) |>
    filter(nzchar(.data$email)) |>
    distinct(.data$email, .keep_all = TRUE)

  if (!nrow(resolved)) {
    return(tibble(franchise = NA_character_, franchise_name = NA_character_, email = character(), source = "none"))
  }

  resolved
}

conference_cc_email <- function(conference) {
  conference <- toupper(trimws(as.character(conference %||% "")))
  if (identical(conference, "NFC")) {
    configured <- Sys.getenv("ADL_ALERT_NFC_CC", unset = "")
    return(if (nzchar(configured)) configured else "wittecarson@gmail.com")
  }
  if (identical(conference, "AFC")) {
    configured <- Sys.getenv("ADL_ALERT_AFC_CC", unset = "")
    return(if (nzchar(configured)) configured else "andrewrmast@gmail.com")
  }
  ""
}

send_alert_mail <- function(subject, body, to, cc = character(), html_body = NULL, delivery_key = NULL, lineup_payload = NULL) {
  to <- unique(trimws(to[nzchar(trimws(to))]))
  cc <- unique(trimws(cc[nzchar(trimws(cc))]))
  from <- Sys.getenv("ADL_ALERT_EMAIL_FROM", unset = "")
  smtp_server <- Sys.getenv("ADL_SMTP_SERVER", unset = "")

  if (!length(to) || !nzchar(from) || !nzchar(smtp_server)) {
    return(list(sent = FALSE, reason = "email_not_configured"))
  }
  source("R/alert_transport.R", local = TRUE)
  deliver_alert(subject, body, to, cc, html_body, delivery_key = delivery_key, lineup_payload = lineup_payload)

  list(sent = TRUE, reason = "sent")
}

filter_lineup_email_days <- function(alerts, run_time = Sys.time()) {
  eastern_day <- as.POSIXlt(run_time, tz = "America/New_York")$wday
  if (eastern_day %in% c(2L, 3L)) {
    alerts <- alerts[!(alerts$alert_type %in% c("Illegal Lineup", "Illegal Lineup Warning")), , drop = FALSE]
  }
  alerts
}

send_commissioner_alert_email <- function(
  alerts,
  season = get_current_season(),
  week = NULL,
  send_empty = FALSE,
  digest_subject = NULL,
  gm_subject = NULL,
  digest_title = NULL,
  gm_title_prefix = NULL,
  compliant_teams = NULL,
  run_time = Sys.time(),
  final_review_delivery = NULL
) {
  alerts <- filter_lineup_email_days(alerts, run_time)
  send_digest <- function(subject, body, to) {
    if (is.null(final_review_delivery) || !nrow(final_review_delivery$rows)) {
      return(send_alert_mail(subject, body, to))
    }
    status <- send_alert_mail(subject, body, to, delivery_key = final_review_delivery$key)
    if (isTRUE(status$sent)) final_review_delivery$save()
    status
  }
  lineup_types <- c(roster_readiness_type, "Illegal Lineup", "Illegal Lineup Warning")
  lineup_warnings <- alerts[alerts$alert_type %in% lineup_types, , drop = FALSE]
  recipient_directory <- NULL
  directory_loaded <- FALSE
  get_directory <- function() {
    if (!directory_loaded) {
      recipient_directory <<- tryCatch(fetch_mfl_franchise_recipients(season = season), error = identity)
      directory_loaded <<- TRUE
    }
    recipient_directory
  }
  snapshot <- getOption("adl_lineup_notification_snapshot")
  if (!is.null(snapshot) && (!identical(as.integer(snapshot$season), as.integer(season)) ||
      !identical(as.integer(snapshot$week), as.integer(week)) || snapshot$checked_at != as.numeric(run_time))) snapshot <- NULL
  if (nrow(lineup_warnings) || !is.null(snapshot)) {
    recipient_directory <- get_directory()
    lineup_status <- send_coordinated_lineup_email(lineup_warnings, season, week, run_time, snapshot, recipient_directory)
    if (!isTRUE(lineup_status$sent)) return(lineup_status)
    alerts <- alerts[!alerts$alert_type %in% lineup_types, , drop = FALSE]
    if (!nrow(alerts) && !send_empty) return(lineup_status)
  }
  digest_alerts <- commissioner_digest_alerts(alerts)
  checked_date <- as.Date(run_time, tz = "America/New_York")
  date_label <- commissioner_alert_date_label(checked_date)
  write_digest_outbox <- function(body, gm_emails_sent = FALSE) {
    if (any(alerts$alert_type %in% final_lineup_digest_types())) {
      # The workflow uploads normal outboxes as artifacts. Keep the review in
      # the email sent to commissioners and out of the uploaded outbox.
      body <- render_commissioner_alert_email(
        filter(alerts, !.data$alert_type %in% final_lineup_digest_types()), season = season,
        week = week, checked_date = checked_date, gm_emails_sent = gm_emails_sent,
        title = digest_title, compliant_teams = compliant_teams
      )
    }
    write_commissioner_alert_outbox(body, season = season, week = week, name = "email_outbox_digest")
  }

  if (!nrow(alerts) && !send_empty) {
    body <- render_commissioner_alert_email(alerts, season = season, week = week, checked_date = checked_date, title = digest_title, compliant_teams = compliant_teams)
    outbox_path <- write_commissioner_alert_outbox(body, season = season, week = week, name = "email_outbox_digest")
    return(tibble(sent = FALSE, reason = "no_alerts", outbox_path = outbox_path))
  }

  offender_alerts <- alerts |>
    filter(
      !is_commissioner_only_alert(dplyr::pick(dplyr::everything())),
      !is.na(.data$franchise),
      nzchar(.data$franchise)
    )
  offender_franchises <- unique(offender_alerts$franchise)
  if (nrow(alerts) && !nrow(digest_alerts) && !length(offender_franchises)) {
    return(tibble(sent = FALSE, reason = "offender_franchise_not_found", outbox_path = "", gm_emails_sent = 0L))
  }

  # Fetch the MFL franchise directory once for both digest and offender mail.
  # A second immediate ff_franchises() request can cross MFL's rate limit even
  # when the first request succeeds.
  recipient_directory <- get_directory()
  recipients <- resolve_commissioner_alert_recipients(
    season = season,
    mfl_recipients = recipient_directory
  )
  recipients_path <- write_commissioner_alert_recipients(recipients, season = season, week = week)
  subject <- digest_subject %||% paste0("ADL Commissioner Alerts - ", commissioner_digest_date_label(checked_date, week))

  if (!nrow(alerts)) {
    body <- render_commissioner_alert_email(alerts, season = season, week = week, checked_date = checked_date, title = digest_title, compliant_teams = compliant_teams)
    outbox_path <- write_commissioner_alert_outbox(body, season = season, week = week, name = "email_outbox_digest")
    digest_status <- send_digest(subject = subject, body = body, to = recipients$email)
    return(tibble(
      sent = isTRUE(digest_status$sent),
      reason = digest_status$reason,
      outbox_path = outbox_path,
      recipients_path = recipients_path,
      recipients = paste(recipients$email, collapse = ", ")
    ))
  }

  if (!length(offender_franchises)) {
    body <- render_commissioner_alert_email(alerts, season = season, week = week, checked_date = checked_date, title = digest_title, compliant_teams = compliant_teams)
    outbox_path <- write_digest_outbox(body)
    digest_status <- send_digest(subject = subject, body = body, to = recipients$email)
    return(tibble(
      sent = isTRUE(digest_status$sent),
      reason = digest_status$reason,
      outbox_path = outbox_path,
      recipients_path = recipients_path,
      recipients = paste(recipients$email, collapse = ", "),
      gm_emails_sent = 0L
    ))
  }

  offender_recipients <- recipient_directory
  if (inherits(offender_recipients, "error")) {
    body <- render_commissioner_alert_email(alerts, season = season, week = week, checked_date = checked_date, title = digest_title, compliant_teams = compliant_teams)
    outbox_path <- write_digest_outbox(body)
    return(tibble(sent = FALSE, reason = paste0("offender_recipient_lookup_failed: ", conditionMessage(offender_recipients)), outbox_path = outbox_path, recipients_path = recipients_path, recipients = paste(recipients$email, collapse = ", ")))
  }
  offender_recipients <- offender_recipients |>
    filter(toupper(.data$franchise) %in% toupper(.env$offender_franchises))

  offender_recipient_path <- commissioner_alert_path("email_recipients_offenders", season, week)
  write_csv(offender_recipients, offender_recipient_path, na = "")

  # Render every message before opening SMTP so a template error cannot produce
  # a partially delivered batch.
  invisible(lapply(offender_franchises, function(franchise) {
    franchise_alerts <- offender_alerts |> filter(.data$franchise == .env$franchise)
    franchise_title_prefix <- gm_title_prefix %||% if (all(franchise_alerts$severity == "warning", na.rm = TRUE)) {
      "ADL Roster Warning"
    } else {
      "ADL Roster Violation"
    }
    franchise_recipients <- offender_recipients |> filter(toupper(.data$franchise) == toupper(.env$franchise))
    render_commissioner_gm_alert_email(franchise_alerts, season = season, week = week, checked_date = checked_date, title_prefix = franchise_title_prefix,
      lineup_url = commissioner_submit_lineup_url(franchise_recipients, season))
  }))
  render_commissioner_alert_email(
    alerts, season = season, week = week, checked_date = checked_date,
    gm_emails_sent = TRUE, title = digest_title, compliant_teams = compliant_teams
  )

  gm_status <- bind_rows(lapply(offender_franchises, function(franchise) {
    franchise_alerts <- offender_alerts |> filter(.data$franchise == .env$franchise)
    franchise_recipients <- offender_recipients |> filter(toupper(.data$franchise) == toupper(.env$franchise))
    gm_to <- franchise_recipients$email
    # A mixed GM message must not leak lineup warnings through commissioner CC.
    # Other alert types remain visible in the filtered commissioner digest.
    gm_cc <- if (any(franchise_alerts$alert_type %in% c("Illegal Lineup", "Illegal Lineup Warning"))) "" else conference_cc_email(franchise_alerts$conference[[1]])
    franchise_title_prefix <- gm_title_prefix %||% if (all(franchise_alerts$severity == "warning", na.rm = TRUE)) {
      "ADL Roster Warning"
    } else {
      "ADL Roster Violation"
    }
    gm_body <- render_commissioner_gm_alert_email(franchise_alerts, season = season, week = week, checked_date = checked_date, title_prefix = franchise_title_prefix,
      lineup_url = commissioner_submit_lineup_url(franchise_recipients, season))
    gm_outbox <- write_commissioner_alert_outbox(
      gm_body,
      season = season,
      week = week,
      name = paste0("email_outbox_gm_", safe_file_slug(franchise))
    )

    if (!length(gm_to)) {
      return(tibble(franchise = franchise, sent = FALSE, reason = "offender_email_not_found", outbox_path = gm_outbox, recipients = "", cc = gm_cc))
    }

    franchise_label <- as.character(franchise_alerts$franchise_name[[1]] %||% "")
    if (is.na(franchise_label) || !nzchar(trimws(franchise_label))) franchise_label <- franchise
    gm_subject_line <- gm_subject %||% paste0(
      franchise_title_prefix, " - ", franchise_label, " - ", date_label,
      if (!is.null(week) && !is.na(week)) paste0(" Week ", week) else ""
    )
    status <- send_alert_mail(subject = gm_subject_line, body = gm_body, to = gm_to, cc = gm_cc)
    if (isTRUE(status$sent) && nzchar(Sys.getenv("INACTIVITY_OUTBOX"))) {
      tryCatch({
        source("R/inactivity_slack.R", local = TRUE)
        queue_adl_inactivity(franchise_alerts, gm_to, gm_body, season, checked_date)
      }, error = function(e) message("::warning::ADL Slack notice could not be staged. Check the owner notice separately."))
    }

    tibble(
      franchise = franchise,
      sent = isTRUE(status$sent),
      reason = status$reason,
      outbox_path = gm_outbox,
      recipients = paste(gm_to, collapse = ", "),
      cc = gm_cc
    )
  }))

  gm_status_path <- commissioner_alert_path("email_gm_status", season, week)
  write_csv(gm_status, gm_status_path, na = "")

  gm_emails_sent <- nrow(gm_status) > 0 && all(gm_status$sent)
  if (!nrow(digest_alerts)) {
    return(tibble(
      sent = gm_emails_sent,
      reason = if (gm_emails_sent) "sent_gm_only" else paste0("gm_email_failed: ", paste(unique(gm_status$reason[!gm_status$sent]), collapse = ", ")),
      outbox_path = "", recipients_path = recipients_path,
      offender_recipients_path = offender_recipient_path,
      gm_status_path = gm_status_path, recipients = "",
      gm_emails_sent = sum(gm_status$sent)
    ))
  }
  body <- render_commissioner_alert_email(
    alerts,
    season = season,
    week = week,
    checked_date = checked_date,
    gm_emails_sent = gm_emails_sent,
    title = digest_title,
    compliant_teams = compliant_teams
  )
  outbox_path <- write_digest_outbox(body, gm_emails_sent)
  digest_status <- send_digest(subject = subject, body = body, to = recipients$email)
  if (!isTRUE(digest_status$sent)) {
    return(tibble(
      sent = FALSE,
      reason = digest_status$reason,
      outbox_path = outbox_path,
      recipients_path = recipients_path,
      offender_recipients_path = offender_recipient_path,
      gm_status_path = gm_status_path,
      recipients = paste(recipients$email, collapse = ", ")
    ))
  }

  if (!isTRUE(gm_emails_sent)) {
    return(tibble(
      sent = FALSE,
      reason = paste0("gm_email_failed: ", paste(unique(gm_status$reason[!gm_status$sent]), collapse = ", ")),
      outbox_path = outbox_path,
      recipients_path = recipients_path,
      offender_recipients_path = offender_recipient_path,
      gm_status_path = gm_status_path,
      recipients = paste(recipients$email, collapse = ", ")
    ))
  }

  tibble(
    sent = TRUE,
    reason = "sent",
    outbox_path = outbox_path,
    recipients_path = recipients_path,
    offender_recipients_path = offender_recipient_path,
    gm_status_path = gm_status_path,
    recipients = paste(recipients$email, collapse = ", "),
    gm_emails_sent = nrow(gm_status)
  )
}
