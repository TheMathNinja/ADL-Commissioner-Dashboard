source("R/commissioner_mfl_retry.R", local = TRUE)
source("R/saladj_transaction_exceptions.R")
source("R/saladj_contracts.R")
source("R/saladj_acceleration.R")
source("R/saladj_suspensions.R")
source("R/saladj_league_office.R")
source("R/waiver_awards.R")
# saladj_engine.R
# ---------------
# Builds the copy-pasteable ADL salary adjustment transaction table.

library(dplyr)
library(tibble)
library(ffscrapr)
library(nflreadr)
library(lubridate)

source("R/config_helpers.R")
source("R/mfl_helpers.R")
source("R/saladj_waivers.R")

is_salary_adjustment_drop <- function(type, type_desc) {
  tolower(trimws(as.character(type_desc))) == "dropped" &
    toupper(trimws(as.character(type))) %in% c(
      "FREE_AGENT",
      "WAIVER",
      "BBID_WAIVER",
      "ROSTER",
      "LOAD_ROSTERS"
    )
}

parse_load_roster_transaction_fields <- function(transaction) {
  parts <- strsplit(as.character(transaction), "|", fixed = TRUE)
  tibble::tibble(
    added = vapply(parts, function(x) if (length(x) >= 1L) trimws(x[[1]]) else "", character(1)),
    dropped = vapply(parts, function(x) if (length(x) >= 2L) trimws(x[[2]]) else "", character(1))
  )
}

build_saladj_curator <- function(current_season = get_current_season(), output_dir = "data") {
  dir.create(output_dir, recursive = TRUE, showWarnings = FALSE)
# ----------------------------
# Config
# ----------------------------

# current_season is supplied by build_saladj_curator()

sd_min_by_season <- tibble::tribble(
  ~season, ~sd_min,
  2020, 1.32,
  2021, 1.22,
  2022, 1.39,
  2023, 1.50,
  2024, 1.70,
  2025, 1.86,
  2026, 2.01
)

sd_min <- sd_min_by_season %>%
  dplyr::filter(.data$season == current_season) %>%
  dplyr::pull(.data$sd_min)

if (length(sd_min) != 1 || is.na(sd_min)) {
  stop(paste0("No sd_min found for season ", current_season, ". Update sd_min_by_season."))
}

draft_rd1_by_season <- tibble::tribble(
  ~season, ~rd1_date,
  2020, as.Date("2020-04-23"),
  2021, as.Date("2021-04-29"),
  2022, as.Date("2022-04-28"),
  2023, as.Date("2023-04-27"),
  2024, as.Date("2024-04-25"),
  2025, as.Date("2025-04-24"),
  2026, as.Date("2026-04-23")
)

draft_rd1_date <- draft_rd1_by_season %>%
  dplyr::filter(.data$season == current_season) %>%
  dplyr::pull(.data$rd1_date)

if (length(draft_rd1_date) != 1 || is.na(draft_rd1_date)) {
  stop(paste0("No rd1_date found for season ", current_season, ". Update draft_rd1_by_season."))
}

cutoff_end_local <- as.POSIXct(
  paste0(format(draft_rd1_date, "%Y-%m-%d"), " 23:59:59"),
  tz = "America/Toronto"
)


missing_snapshot_review_days <- suppressWarnings(as.integer(
  get_env_or_default("SALADJ_MISSING_SNAPSHOT_REVIEW_DAYS", "3")
))
if (length(missing_snapshot_review_days) != 1 || is.na(missing_snapshot_review_days) || missing_snapshot_review_days < 1) {
  missing_snapshot_review_days <- 3L
}

waiver_short_window_start <- as.POSIXct(
  paste0(get_env_or_default("SALADJ_SHORT_WAIVER_START_DATE", "2026-08-26"), " 00:00:00"),
  tz = "America/Toronto"
)
# ----------------------------
# Directory Setup
# ----------------------------

script_dir <- output_dir
if (!dir.exists(script_dir)) dir.create(script_dir, recursive = TRUE)

franchises_rds <- file.path(script_dir, paste0("adl_franchises_", current_season, ".rds"))
qualified_rds  <- file.path(script_dir, paste0("saladj_qualified_", current_season, ".rds"))

out_csv <- file.path(script_dir, paste0("SalAdjCurator_", current_season, ".csv"))
out_rds <- file.path(script_dir, paste0("SalAdjCurator_", current_season, ".rds"))
snapshot_dir <- file.path(script_dir, "roster_snapshots")
prescrape_seed_csv <- file.path(script_dir, paste0("saladj_prescrape_seed_", current_season, ".csv"))

# ----------------------------
# MFL Conn
# ----------------------------

adl_conn <- connect_adl_mfl(current_season)

# ----------------------------
# Helpers
# ----------------------------

# League rule: 0001-0016 NFC, 0017-0032 AFC
franchise_to_conf <- function(franchise_id_num) {
  dplyr::case_when(
    is.na(franchise_id_num) ~ NA_character_,
    franchise_id_num >= 1  & franchise_id_num <= 16 ~ "NFC",
    franchise_id_num >= 17 & franchise_id_num <= 32 ~ "AFC",
    TRUE ~ NA_character_
  )
}

add_conf_fields <- function(df, franchise_id_col = "franchise_id") {
  if (!franchise_id_col %in% names(df)) {
    df[[franchise_id_col]] <- NA_character_
  }
  
  df %>%
    dplyr::mutate(
      franchise_id_num = suppressWarnings(as.integer(as.character(.data[[franchise_id_col]]))),
      CONF = franchise_to_conf(.data$franchise_id_num)
    )
}

make_row_key <- function(df) {
  txn_id_col <- intersect(names(df), c("transaction_id", "trans_id", "id", "transactionId"))
  txn_id_val <- if (length(txn_id_col) == 1) as.character(df[[txn_id_col]]) else ""
  
  franchise_val <- if ("franchise_id" %in% names(df)) as.character(df[["franchise_id"]]) else ""
  player_val    <- if ("player_id" %in% names(df)) as.character(df[["player_id"]]) else ""
  ts_val        <- if ("timestamp" %in% names(df)) as.character(df[["timestamp"]]) else ""
  type_val      <- if ("type" %in% names(df)) as.character(df[["type"]]) else ""
  desc_val      <- if ("type_desc" %in% names(df)) as.character(df[["type_desc"]]) else ""
  comm_val      <- if ("comments" %in% names(df)) as.character(df[["comments"]]) else ""
  
  paste0(
    "txn=", txn_id_val,
    "|fr=", franchise_val,
    "|pl=", player_val,
    "|ts=", ts_val,
    "|ty=", type_val,
    "|td=", desc_val,
    "|cm=", comm_val
  )
}

split_mfl_player_list <- function(x) {
  x <- trimws(as.character(x %||% ""))
  if (!nzchar(x)) return(character())
  ids <- trimws(unlist(strsplit(x, ",", fixed = TRUE)))
  ids[nzchar(ids)]
}

expand_mfl_player_list_transactions <- function(tx) {
  if (!nrow(tx)) return(tx)
  if (!"added" %in% names(tx)) tx$added <- NA_character_
  if (!"dropped" %in% names(tx)) tx$dropped <- NA_character_
  if (!"type_desc" %in% names(tx)) tx$type_desc <- NA_character_
  if (!"player_id" %in% names(tx)) tx$player_id <- NA_character_
  if (!"player_name" %in% names(tx)) tx$player_name <- NA_character_

  expanded <- dplyr::bind_rows(lapply(seq_len(nrow(tx)), function(i) {
    row <- tx[i, , drop = FALSE]
    dplyr::bind_rows(
      lapply(split_mfl_player_list(row$added[[1]]), function(player_id) {
        out <- row
        out$player_id <- player_id
        out$player_name <- NA_character_
        out$type_desc <- "added"
        out
      }),
      lapply(split_mfl_player_list(row$dropped[[1]]), function(player_id) {
        out <- row
        out$player_id <- player_id
        out$player_name <- NA_character_
        out$type_desc <- "dropped"
        out
      })
    )
  }))

  if (!nrow(expanded)) return(tx)
  dplyr::bind_rows(tx, expanded)
}

normalize_raw_mfl_transactions <- function(raw_transactions) {
  if (is.null(raw_transactions) || length(raw_transactions) == 0) {
    return(tibble::tibble())
  }

  raw_tbl <- if (is.data.frame(raw_transactions)) {
    tibble::as_tibble(raw_transactions)
  } else if (is.list(raw_transactions) && is.null(names(raw_transactions))) {
    dplyr::bind_rows(lapply(raw_transactions, function(row) tibble::as_tibble(as.list(row))))
  } else if (is.list(raw_transactions)) {
    tibble::as_tibble(as.list(raw_transactions))
  } else {
    tibble::tibble()
  }

  if (!nrow(raw_tbl)) return(raw_tbl)
  if (!"franchise_id" %in% names(raw_tbl) && "franchise" %in% names(raw_tbl)) {
    raw_tbl <- raw_tbl %>% dplyr::rename(franchise_id = .data$franchise)
  }
  if (!"comments" %in% names(raw_tbl)) raw_tbl$comments <- NA_character_
  if (!"player_name" %in% names(raw_tbl)) raw_tbl$player_name <- NA_character_
  if (!"player_id" %in% names(raw_tbl)) raw_tbl$player_id <- NA_character_
  if (!"trade_partner" %in% names(raw_tbl)) raw_tbl$trade_partner <- NA_character_
  if (!"added" %in% names(raw_tbl)) raw_tbl$added <- NA_character_
  if (!"dropped" %in% names(raw_tbl)) raw_tbl$dropped <- NA_character_
  if (!"transaction" %in% names(raw_tbl)) raw_tbl$transaction <- NA_character_
  if (!"type_desc" %in% names(raw_tbl)) raw_tbl$type_desc <- NA_character_

  load_roster <- toupper(trimws(as.character(raw_tbl$type))) == "LOAD_ROSTERS"
  load_fields <- parse_load_roster_transaction_fields(raw_tbl$transaction)
  loaded_players <- load_fields$added
  unloaded_players <- load_fields$dropped
  added_empty <- is.na(raw_tbl$added) | !nzchar(trimws(as.character(raw_tbl$added)))
  dropped_empty <- is.na(raw_tbl$dropped) | !nzchar(trimws(as.character(raw_tbl$dropped)))
  raw_tbl$added[load_roster & added_empty] <- loaded_players[load_roster & added_empty]
  raw_tbl$dropped[load_roster & dropped_empty] <- unloaded_players[load_roster & dropped_empty]

  raw_tbl
}

fetch_raw_mfl_transactions <- function(conn) {
  raw <- tryCatch(
    ffscrapr::mfl_getendpoint(conn, endpoint = "transactions")[["content"]][["transactions"]][["transaction"]],
    error = function(e) NULL
  )
  normalize_raw_mfl_transactions(raw)
}

normalize_transaction_bind_types <- function(tx) {
  if (is.null(tx)) return(tibble::tibble())
  if (!nrow(tx)) return(tibble::as_tibble(tx))
  tx <- tibble::as_tibble(tx)

  char_cols <- intersect(
    names(tx),
    c(
      "timestamp", "type", "type_desc", "franchise_id", "franchise",
      "player_id", "player_name", "comments", "trade_partner", "added", "dropped",
      "transaction", "transaction_id", "trans_id", "id", "transactionId"
    )
  )
  tx %>%
    dplyr::mutate(dplyr::across(dplyr::all_of(char_cols), as.character))
}

is_fg <- function(contractInfo) {
  x <- dplyr::coalesce(contractInfo, "")
  stringr::str_detect(x, "\\b1\\.[0-9]{2}\\b|\\b(FT|TT|5YO)\\b")
}

is_second_round_cap_penalty_contract <- function(contractInfo) {
  x <- dplyr::coalesce(contractInfo, "")
  stringr::str_detect(x, "\\b2\\.[0-9]{2}\\b")
}

is_extension_cap_penalty_contract <- function(contractInfo) {
  x <- dplyr::coalesce(contractInfo, "")
  stringr::str_detect(x, stringr::regex("EXT", ignore_case = TRUE))
}

has_plus <- function(contractInfo) {
  x <- dplyr::coalesce(contractInfo, "")
  stringr::str_detect(x, "\\+")
}

is_xx_caret_3plus <- function(contractInfo) {
  is_ng_rookie_contract(contractInfo) & grepl("^", contractInfo, fixed = TRUE)
}

format_mdy_hms <- function(x) {
  lt <- as.POSIXlt(x)
  paste0(
    lt$mon + 1, "/",
    lt$mday, "/",
    lt$year + 1900, " ",
    sprintf("%02d:%02d:%02d", lt$hour, lt$min, lt$sec)
  )
}

format_pending_until <- function(x) {
  ifelse(
    is.na(x),
    "",
    format(lubridate::with_tz(x, "America/Toronto"), "%m/%d/%Y %I:%M %p %Z")
  )
}

format_roster_status <- function(x) {
  dplyr::case_when(
    is.na(x) | !nzchar(as.character(x)) ~ "Active",
    as.character(x) == "ROSTER" ~ "Active",
    as.character(x) == "TAXI_SQUAD" ~ "Taxi",
    as.character(x) %in% c("INJURED_RESERVE", "IR") ~ "Injured reserve",
    TRUE ~ stringr::str_to_title(stringr::str_replace_all(as.character(x), "_", " "))
  )
}

next_waiver_run_at <- function(x) {
  x_local <- lubridate::with_tz(x, "America/Toronto")
  run_at <- as.POSIXct(
    paste0(format(as.Date(x_local), "%Y-%m-%d"), " 05:00:00"),
    tz = "America/Toronto"
  )
  run_at <- dplyr::if_else(x_local <= run_at, run_at, run_at + lubridate::days(1))
  lubridate::with_tz(run_at, "UTC")
}

waiver_maturity_time <- function(drop_time, short_window_start) {
  drop_local <- lubridate::with_tz(drop_time, "America/Toronto")
  base_hours <- dplyr::if_else(drop_local >= short_window_start, 24, 48)
  next_waiver_run_at(drop_time + lubridate::hours(base_hours))
}

load_roster_snapshot_history <- function(snapshot_dir, season) {
  if (!dir.exists(snapshot_dir)) return(tibble::tibble())
  
  snapshot_files <- list.files(
    snapshot_dir,
    pattern = paste0("^saladj_roster_snapshot_", season, "_[0-9]{8}_[0-9]{6}\\.csv$"),
    full.names = TRUE
  )
  
  if (length(snapshot_files) == 0) return(tibble::tibble())
  
  dplyr::bind_rows(lapply(snapshot_files, function(snapshot_file) {
    readr::read_csv(
      snapshot_file,
      col_types = readr::cols(
        season = readr::col_integer(),
        snapshot_time = readr::col_datetime(),
        franchise_id = readr::col_character(),
        CONF = readr::col_character(),
        player_id = readr::col_character(),
        roster_salary = readr::col_double(),
        roster_years = readr::col_double(),
        roster_contractInfo = readr::col_character(),
        .default = readr::col_character()
      ),
      show_col_types = FALSE
    )
  }))
}

roster_snapshot_values <- function(df) {
  if (is.null(df) || nrow(df) == 0) return(tibble::tibble())
  df %>%
    dplyr::select(-dplyr::any_of("snapshot_time")) %>%
    dplyr::mutate(dplyr::across(dplyr::everything(), as.character)) %>%
    dplyr::arrange(.data$franchise_id, .data$player_id)
}

record_roster_snapshot_check <- function(snapshot_dir, season, snapshot_time, snapshot_changed, snapshot_file) {
  check_file <- file.path(snapshot_dir, paste0("saladj_roster_snapshot_checks_", season, ".csv"))
  check_time_et <- lubridate::with_tz(snapshot_time, "America/Toronto")
  check_row <- tibble::tibble(
    season = as.character(season),
    check_date_et = as.character(as.Date(check_time_et, tz = "America/Toronto")),
    last_checked_at_et = format(check_time_et, "%m/%d/%Y %I:%M %p %Z"),
    snapshot_changed = snapshot_changed,
    snapshot_file = basename(snapshot_file),
    run_type = Sys.getenv("ADL_DASHBOARD_RUN_TYPE", unset = "unknown")
  )

  checks <- if (file.exists(check_file)) {
    readr::read_csv(
      check_file,
      col_types = readr::cols(.default = readr::col_character()),
      show_col_types = FALSE
    ) %>%
      dplyr::mutate(
        season = as.character(.data$season),
        snapshot_changed = as.logical(.data$snapshot_changed)
      )
  } else {
    tibble::tibble()
  }

  checks <- dplyr::bind_rows(checks, check_row) %>%
    dplyr::arrange(.data$check_date_et, .data$last_checked_at_et) %>%
    dplyr::group_by(.data$check_date_et) %>%
    dplyr::slice_tail(n = 1) %>%
    dplyr::ungroup()

  readr::write_csv(checks, check_file, na = "")
}

write_roster_snapshot <- function(roster_snapshot, snapshot_dir, season, snapshot_time) {
  dir.create(snapshot_dir, recursive = TRUE, showWarnings = FALSE)
  snapshot_stamp <- format(lubridate::with_tz(snapshot_time, "UTC"), "%Y%m%d_%H%M%S")
  snapshot_file <- file.path(
    snapshot_dir,
    paste0("saladj_roster_snapshot_", season, "_", snapshot_stamp, ".csv")
  )
  latest_file <- file.path(snapshot_dir, paste0("saladj_roster_snapshot_", season, "_latest.csv"))
  
  if (file.exists(latest_file)) {
    latest_snapshot <- readr::read_csv(latest_file, show_col_types = FALSE)
    if (identical(roster_snapshot_values(roster_snapshot), roster_snapshot_values(latest_snapshot))) {
      record_roster_snapshot_check(snapshot_dir, season, snapshot_time, FALSE, latest_file)
      return(latest_file)
    }
  }
  
  readr::write_csv(roster_snapshot, snapshot_file, na = "")
  readr::write_csv(roster_snapshot, latest_file, na = "")
  record_roster_snapshot_check(snapshot_dir, season, snapshot_time, TRUE, snapshot_file)
  
  snapshot_file
}


build_manual_drop_salary_overrides <- function(current_season) {
  overrides <- tibble::tribble(
    ~season, ~franchise_id, ~player_id, ~drop_timestamp_local, ~salary_snap, ~years_snap, ~info_snap, ~override_note,
    2026L, "0029", "15351", "2026-05-13 07:24:11", 5.43, 1, "2025 B/R", "MANUAL PRE-DROP SALARY OVERRIDE"
  )

  overrides %>%
    dplyr::filter(.data$season == current_season) %>%
    dplyr::mutate(
      franchise_id = as.character(.data$franchise_id),
      player_id = as.character(.data$player_id),
      drop_timestamp = as.POSIXct(.data$drop_timestamp_local, tz = "America/Toronto") %>%
        lubridate::with_tz("UTC")
    ) %>%
    dplyr::select(
      "franchise_id",
      "player_id",
      "drop_timestamp",
      override_salary_snap = "salary_snap",
      override_years_snap = "years_snap",
      override_info_snap = "info_snap",
      "override_note"
    )
}

normalize_mfl_injuries <- function(injuries) {
  if (is.null(injuries) || length(injuries) == 0) {
    return(tibble::tibble(player_id = character(), player_status = character()))
  }

  injuries_tbl <- if (is.data.frame(injuries)) {
    tibble::as_tibble(injuries)
  } else if (is.list(injuries) && !is.null(names(injuries)) && all(c("id", "status") %in% names(injuries))) {
    tibble::as_tibble(injuries)
  } else if (is.list(injuries)) {
    dplyr::bind_rows(lapply(injuries, tibble::as_tibble))
  } else {
    tibble::tibble()
  }

  if (!all(c("id", "status") %in% names(injuries_tbl))) {
    return(tibble::tibble(player_id = character(), player_status = character()))
  }

  injuries_tbl %>%
    dplyr::transmute(
      player_id = as.character(.data$id),
      player_status = as.character(.data$status)
    ) %>%
    dplyr::filter(
      !is.na(.data$player_id),
      nzchar(.data$player_id),
      !is.na(.data$player_status),
      nzchar(.data$player_status)
    ) %>%
    dplyr::distinct(.data$player_id, .keep_all = TRUE)
}

current_mfl_injury_weeks <- function(season = get_current_season(), today = Sys.Date()) {
  configured <- suppressWarnings(as.integer(Sys.getenv("ADL_INJURY_WEEK", unset = Sys.getenv("SNAPSHOT_WEEK", unset = NA_character_))))
  if (!is.na(configured) && configured >= 0L) return(unique(c(0L, configured)))

  week_one_start <- as.Date(Sys.getenv("ADL_WEEK_ONE_START", unset = paste0(season, "-09-10")))
  if (is.na(week_one_start)) return(0L)

  if (today < week_one_start) return(c(0L, 1L))

  inferred <- floor(as.numeric(today - week_one_start) / 7) + 1L
  inferred <- min(max(inferred, 1L), 18L)
  unique(c(0L, inferred))
}

get_current_mfl_injuries <- function(conn) {
  raw_payloads <- c(
    list(tryCatch(
      ffscrapr::mfl_getendpoint(conn, endpoint = "injuries")[["content"]][["injuries"]][["injury"]],
      error = function(e) NULL
    )),
    lapply(current_mfl_injury_weeks(conn$season), function(week) {
      tryCatch(
        ffscrapr::mfl_getendpoint(conn, endpoint = "injuries", W = week)[["content"]][["injuries"]][["injury"]],
        error = function(e) NULL
      )
    })
  )

  dplyr::bind_rows(lapply(raw_payloads, normalize_mfl_injuries)) %>%
    dplyr::distinct(.data$player_id, .keep_all = TRUE)
}
normalize_and_dedupe_cache <- function(df) {
  if (nrow(df) == 0) return(df)
  
  df <- df %>%
    dplyr::mutate(
      YEARS = dplyr::if_else(.data$PLAYER == "Cash Trade", "", dplyr::coalesce(.data$YEARS, "")),
      CONTRACT = dplyr::if_else(.data$PLAYER == "Cash Trade", "", dplyr::coalesce(.data$CONTRACT, ""))
    )
  
  df <- df %>%
    dplyr::mutate(
      dedupe_key = dplyr::case_when(
        .data$PLAYER == "Cash Trade" ~ paste0(
          "CASH|", .data$CONF, "|", as.character(.data$DATE_sort), "|", .data$FRAN, "|", .data$SALARY
        ),
        TRUE ~ paste0(
          "DROP|", .data$CONF, "|", as.character(.data$DATE_sort), "|", .data$FRAN, "|",
          .data$PLAYER, "|", .data$SALARY, "|", .data$YEARS
        )
      )
    ) %>%
    dplyr::group_by(.data$dedupe_key) %>%
    dplyr::slice(1) %>%
    dplyr::ungroup() %>%
    dplyr::select(-"dedupe_key")
  
  df
}

load_prescrape_seed_rows <- function(seed_path, current_season, pen_col_1, pen_col_2) {
  base_cols <- c(
    "CONF", "DATE", "FRAN", "PLAYER", "PLAYER_TEAM", "PLAYER_POS", "SALARY", "YEARS", "CONTRACT", pen_col_1, pen_col_2,
    "B/R", "TR/IB", "FG", "(S)", "JT", "1.XX+", "NOTES", "ENTD?", "RVSD?"
  )
  
  if (!file.exists(seed_path)) {
    empty <- tibble::tibble(row_key = character(), pair_key = character(), pair_ord = integer(), DATE_sort = as.POSIXct(character(), tz = "America/Toronto"))
    for (col in base_cols) empty[[col]] <- character()
    return(empty)
  }
  
  seed <- readr::read_csv(seed_path, col_types = readr::cols(.default = readr::col_character()), show_col_types = FALSE)
  for (col in base_cols) {
    if (!col %in% names(seed)) seed[[col]] <- ""
  }
  
  seed %>%
    dplyr::transmute(
      CONF = dplyr::coalesce(.data$CONF, ""),
      DATE = dplyr::coalesce(.data$DATE, ""),
      FRAN = dplyr::coalesce(.data$FRAN, ""),
      PLAYER = dplyr::coalesce(.data$PLAYER, ""),
      SALARY = dplyr::coalesce(.data$SALARY, ""),
      YEARS = dplyr::if_else(.data$PLAYER == "Cash Trade", "", dplyr::coalesce(.data$YEARS, "")),
      CONTRACT = dplyr::if_else(.data$PLAYER == "Cash Trade", "", dplyr::coalesce(.data$CONTRACT, "")),
      !!pen_col_1 := "",
      !!pen_col_2 := "",
      `B/R` = dplyr::coalesce(.data$`B/R`, ""),
      `TR/IB` = dplyr::coalesce(.data$`TR/IB`, ""),
      FG = dplyr::coalesce(.data$FG, ""),
      `(S)` = dplyr::coalesce(.data$`(S)`, ""),
      JT = dplyr::coalesce(.data$JT, ""),
      `1.XX+` = dplyr::coalesce(.data$`1.XX+`, ""),
      NOTES = dplyr::coalesce(.data$NOTES, ""),
      `ENTD?` = "",
      `RVSD?` = ""
    ) %>%
    dplyr::filter(.data$DATE != "", .data$FRAN != "", .data$PLAYER != "") %>%
    dplyr::mutate(
      DATE_sort = lubridate::parse_date_time(
        .data$DATE,
        orders = c("mdY HMS", "mdY HM", "mdY", "Ymd HMS", "Ymd HM", "Ymd"),
        tz = "America/Toronto"
      ),
      row_key = paste0(
        "prescrape_seed|", current_season, "|", .data$CONF, "|", .data$DATE, "|",
        .data$FRAN, "|", .data$PLAYER, "|", .data$SALARY
      ),
      pair_key = dplyr::if_else(
        .data$PLAYER == "Cash Trade",
        paste0("prescrape_cash|", current_season, "|", .data$CONF, "|", .data$DATE),
        paste0("prescrape_seed|", .data$row_key)
      ),
      pair_ord = dplyr::if_else(
        .data$PLAYER == "Cash Trade" & suppressWarnings(as.numeric(.data$SALARY)) < 0,
        2L,
        1L
      )
    ) %>%
    dplyr::filter(!is.na(.data$DATE_sort))
}

# ----------------------------
# Cash trade helpers
# ----------------------------

norm_text <- function(x) {
  x %>%
    dplyr::coalesce("") %>%
    stringr::str_to_lower() %>%
    stringr::str_replace_all("[^a-z0-9\\.\\s\\-\\>]", " ") %>%
    stringr::str_replace_all("\\s+", " ") %>%
    stringr::str_trim()
}

# Only allow weak 2-letter aliases if comment clearly looks like money movement
is_cash_direction_comment <- function(comm) {
  comm_raw <- dplyr::coalesce(comm, "")
  comm_norm <- norm_text(comm)
  
  has_direction <- stringr::str_detect(
    comm_norm,
    stringr::regex("\\b(send|sends|sent|give|gives|gave|pay|pays|paid)\\b|\\-\\>")
  )
  
  has_money <- stringr::str_detect(comm_raw, stringr::regex("\\$")) |
    stringr::str_detect(comm_norm, stringr::regex("\\d+(?:\\.\\d+)?")) |
    stringr::str_detect(comm_norm, stringr::regex("\\d+(?:\\.\\d+)?\\s*(mm|m|mil|mill|million)\\b"))
  
  has_direction && has_money
}

extract_cash_millions <- function(comments) {
  comm <- norm_text(comments)
  
  # Prefer explicit suffix versions first: 9.31m / 2mm / 7.5 mil / 3 million
  m_tagged <- stringr::str_match(comm, "(\\d+(?:\\.\\d+)?)\\s*(mm|m|mil|mill|million)\\b")
  out <- suppressWarnings(as.numeric(m_tagged[, 2]))
  
  # Fallback: plain number like $5 or 9.3 $
  need_fallback <- is.na(out)
  if (any(need_fallback)) {
    m_num <- stringr::str_match(comm[need_fallback], "(\\d+(?:\\.\\d+)?)")
    out[need_fallback] <- suppressWarnings(as.numeric(m_num[, 2]))
  }
  
  out
}

# Returns strong + weak tokens separately
build_team_tokens <- function(abbrev, franchise_name) {
  ab <- norm_text(abbrev)
  nm <- norm_text(franchise_name)
  
  words <- nm %>%
    stringr::str_split("\\s+") %>%
    purrr::pluck(1)
  
  words <- unique(words[nzchar(words)])
  
  initials_2 <- if (length(words) >= 2) paste0(substr(words[1:2], 1, 1), collapse = "") else ""
  ab2 <- if (nchar(ab) >= 2) substr(ab, 1, 2) else ""
  
  prefixes <- purrr::map(words, function(w) {
    L <- nchar(w)
    if (L < 4) return(character(0))
    lens <- 4:min(8, L)
    unique(substr(w, 1, lens))
  }) %>% unlist(use.names = FALSE)
  
  strong_tokens <- unique(c(
    ab,
    words,
    prefixes
  ))
  
  weak_tokens <- unique(c(
    ab2,
    initials_2
  ))
  
  list(
    strong = strong_tokens[nzchar(strong_tokens)],
    weak = weak_tokens[nzchar(weak_tokens)]
  )
}

team_positions <- function(comm, token_list, allow_weak = FALSE) {
  comm <- norm_text(comm)
  positions <- c()
  
  toks <- token_list$strong
  if (allow_weak) {
    toks <- unique(c(toks, token_list$weak))
  }
  
  for (tok in toks) {
    if (!nzchar(tok)) next
    
    # Short tokens must be exact whole words only.
    # Longer tokens can match start-of-word to support fragments like "balt".
    pat <- if (nchar(tok) <= 3) {
      paste0("\\b", stringr::str_replace_all(tok, "([\\W])", "\\\\\\1"), "\\b")
    } else {
      paste0("\\b", stringr::str_replace_all(tok, "([\\W])", "\\\\\\1"))
    }
    
    locs <- stringr::str_locate_all(comm, stringr::regex(pat))[[1]]
    if (nrow(locs) > 0) {
      positions <- c(positions, locs[, 1])
    }
  }
  
  sort(unique(positions))
}

# IMPORTANT:
# This function identifies ONLY the sender, restricted to the two actual teams in the timestamp pair.
# Receiver is always the OTHER team in the pair.
infer_sender_from_comment <- function(comm_blob, pair_franchise_ids, franchises_df) {
  comm <- norm_text(comm_blob)
  pair_ids <- as.character(pair_franchise_ids)
  
  pair <- tibble::tibble(franchise_id = pair_ids) %>%
    dplyr::left_join(
      franchises_df %>%
        dplyr::transmute(
          franchise_id = as.character(.data$franchise_id),
          abbrev = .data$abbrev,
          franchise_name = .data$franchise_name
        ),
      by = "franchise_id"
    )
  
  tok1 <- build_team_tokens(pair$abbrev[1], pair$franchise_name[1])
  tok2 <- build_team_tokens(pair$abbrev[2], pair$franchise_name[2])
  
  allow_weak <- is_cash_direction_comment(comm)
  
  pos1 <- team_positions(comm, tok1, allow_weak = allow_weak)
  pos2 <- team_positions(comm, tok2, allow_weak = allow_weak)
  
  cue_loc <- stringr::str_locate(
    comm,
    stringr::regex("\\b(send|sends|sent|give|gives|gave|pay|pays|paid)\\b|\\-\\>")
  )
  cue_start <- if (!is.na(cue_loc[1, 1])) cue_loc[1, 1] else NA_integer_
  
  # Pattern 1: sender is nearest valid pair-team mention before the directional cue
  if (!is.na(cue_start)) {
    before1 <- pos1[pos1 < cue_start]
    before2 <- pos2[pos2 < cue_start]
    
    if (length(before1) > 0 || length(before2) > 0) {
      cand_pos <- c(
        if (length(before1) > 0) max(before1) else NA,
        if (length(before2) > 0) max(before2) else NA
      )
      return(pair_ids[which.max(replace(cand_pos, is.na(cand_pos), -Inf))])
    }
  }
  
  # Pattern 2: "from X" -> sender is first valid pair-team mention after FROM
  from_loc <- stringr::str_locate(comm, stringr::regex("\\bfrom\\b"))
  if (!is.na(from_loc[1, 1])) {
    after_from1 <- pos1[pos1 > from_loc[1, 2]]
    after_from2 <- pos2[pos2 > from_loc[1, 2]]
    
    if (length(after_from1) > 0 || length(after_from2) > 0) {
      cand_pos <- c(
        if (length(after_from1) > 0) min(after_from1) else NA,
        if (length(after_from2) > 0) min(after_from2) else NA
      )
      return(pair_ids[which.min(replace(cand_pos, is.na(cand_pos), Inf))])
    }
  }
  
  NA_character_
}

franchise_id_to_abbrev <- function(franchise_id_chr, franchises_df) {
  franchises_df$abbrev[match(as.character(franchise_id_chr), as.character(franchises_df$franchise_id))]
}

# ----------------------------
# Load / cache franchises
# ----------------------------

if (file.exists(franchises_rds)) {
  franchises <- readRDS(franchises_rds)
} else {
  franchises <- ffscrapr::ff_franchises(adl_conn) %>%
    dplyr::select(franchise_id, abbrev, franchise_name)
  saveRDS(franchises, franchises_rds)
}

if (!"franchise_name" %in% names(franchises)) franchises$franchise_name <- NA_character_
if (all(is.na(franchises$franchise_name))) {
  stop("franchises_rds does not contain usable franchise_name values. Delete franchises_rds and rerun.")
}

franchises <- add_conf_fields(franchises, "franchise_id")

# ----------------------------
# Load existing cache
# ----------------------------
# DEBUG MODE: always rebuild cache from scratch while debugging

qualified_existing <- tibble::tibble()
existing_keys <- character(0)

# ----------------------------
# Pull transactions (all post-cutoff, since cache is rebuilt every run)
# ----------------------------

tx <- dplyr::bind_rows(
  normalize_transaction_bind_types(ffscrapr::ff_transactions(adl_conn)),
  normalize_transaction_bind_types(fetch_raw_mfl_transactions(adl_conn))
)

if (!"comments" %in% names(tx)) tx$comments <- NA_character_
if (!"player_name" %in% names(tx)) tx$player_name <- NA_character_
if (!"player_id" %in% names(tx)) tx$player_id <- NA_character_
if (!"trade_partner" %in% names(tx)) tx$trade_partner <- NA_character_
if (!"added" %in% names(tx)) tx$added <- NA_character_
if (!"dropped" %in% names(tx)) tx$dropped <- NA_character_
if (!"type_desc" %in% names(tx)) tx$type_desc <- NA_character_

tx <- expand_mfl_player_list_transactions(tx)

tx <- tx %>%
  dplyr::mutate(
    player_id = as.character(.data$player_id),
    row_key = make_row_key(dplyr::pick(dplyr::everything()))
  )

# ----------------------------
# Pull rosters once per run
# ----------------------------

injuries_now <- get_current_mfl_injuries(adl_conn)
rosters_now <- retry_commissioner_mfl_read(function() ffscrapr::ff_rosters(adl_conn))

salary_col <- intersect(names(rosters_now), c("salary", "player_salary", "contract_salary"))
years_col  <- intersect(names(rosters_now), c("contract_years", "years", "contractYears"))
info_col   <- intersect(names(rosters_now), c("contractInfo", "contract_info", "contractinfo"))
status_col <- intersect(names(rosters_now), c("roster_status", "status", "player_status"))

if (length(salary_col) == 0) rosters_now$salary <- NA_real_ else rosters_now <- rosters_now %>% dplyr::rename(salary = dplyr::all_of(salary_col[1]))
if (length(years_col) == 0)  rosters_now$contract_years <- NA_real_ else rosters_now <- rosters_now %>% dplyr::rename(contract_years = dplyr::all_of(years_col[1]))
if (length(info_col) == 0)   rosters_now$contractInfo <- NA_character_ else rosters_now <- rosters_now %>% dplyr::rename(contractInfo = dplyr::all_of(info_col[1]))
if (length(status_col) == 0) rosters_now$roster_status <- NA_character_ else rosters_now <- rosters_now %>% dplyr::rename(roster_status = dplyr::all_of(status_col[1]))

if (!"franchise_id" %in% names(rosters_now)) rosters_now$franchise_id <- NA_character_
if (!"franchise_name" %in% names(rosters_now)) rosters_now$franchise_name <- NA_character_
if (!"player_id" %in% names(rosters_now)) rosters_now$player_id <- NA_character_
if (!"team" %in% names(rosters_now)) rosters_now$team <- NA_character_
if (!"pos" %in% names(rosters_now)) rosters_now$pos <- NA_character_

rosters_now <- rosters_now %>%
  dplyr::mutate(player_id = as.character(.data$player_id)) %>%
  dplyr::left_join(injuries_now, by = "player_id") %>%
  add_conf_fields("franchise_id") %>%
  dplyr::left_join(
    franchises %>%
      dplyr::transmute(
        franchise_id = as.character(.data$franchise_id),
        franchise_name_lookup = .data$franchise_name
      ),
    by = "franchise_id"
  ) %>%
  dplyr::mutate(
    franchise_name = dplyr::coalesce(.data$franchise_name, .data$franchise_name_lookup)
  )

snapshot_time <- lubridate::with_tz(Sys.time(), "UTC")
missing_snapshot_review_start <- snapshot_time - lubridate::days(missing_snapshot_review_days)
snapshot_history <- load_roster_snapshot_history(snapshot_dir, current_season)

current_roster_snapshot <- rosters_now %>%
  dplyr::transmute(
    season = current_season,
    snapshot_time = snapshot_time,
    franchise_id = as.character(.data$franchise_id),
    franchise_name = as.character(.data$franchise_name),
    CONF = .data$CONF,
    player_id = as.character(.data$player_id),
    player_name = as.character(.data$player_name),
    player_team = as.character(.data$team),
    player_pos = as.character(.data$pos),
    player_status = as.character(.data$player_status),
    roster_status = format_roster_status(.data$roster_status),
    roster_salary = .data$salary,
    roster_years = .data$contract_years,
    roster_contractInfo = as.character(.data$contractInfo)
  )

snapshot_file <- write_roster_snapshot(
  current_roster_snapshot,
  snapshot_dir,
  current_season,
  snapshot_time
)
message("Wrote roster snapshot: ", snapshot_file)

roster_snapshot_history <- dplyr::bind_rows(snapshot_history, current_roster_snapshot) %>%
  dplyr::filter(!is.na(.data$snapshot_time)) %>%
  dplyr::distinct(
    .data$season,
    .data$snapshot_time,
    .data$franchise_id,
    .data$player_id,
    .keep_all = TRUE
  )

# ----------------------------
# Enrich tx
# ----------------------------

tx_enriched <- tx %>%
  dplyr::mutate(player_id = as.character(.data$player_id)) %>%
  add_conf_fields("franchise_id") %>%
  dplyr::left_join(franchises %>% dplyr::select(franchise_id, abbrev), by = "franchise_id") %>%
  dplyr::mutate(
    PLAYER = nflreadr::clean_player_names(dplyr::coalesce(.data$player_name, "")),
    DATE_raw = lubridate::ymd_hms(.data$timestamp, quiet = TRUE, tz = "UTC"),
    DATE_raw_fallback = suppressWarnings(as.POSIXct(as.numeric(.data$timestamp), origin = "1970-01-01", tz = "UTC")),
    DATE_raw = dplyr::coalesce(.data$DATE_raw, .data$DATE_raw_fallback)
  )

if (all(is.na(tx_enriched$DATE_raw))) {
  warning("Could not parse timestamp via ymd_hms(); using as.POSIXct fallback.")
  tx_enriched <- tx_enriched %>%
    dplyr::mutate(DATE_raw = as.POSIXct(.data$timestamp, tz = "UTC"))
}

tx_enriched <- tx_enriched %>%
  dplyr::select(-dplyr::any_of("DATE_raw_fallback")) %>%
  dplyr::filter(!adl_void_swap_leg(.env$current_season, .data$franchise_id, .data$player_id, .data$DATE_raw, .data$type)) %>%
  dplyr::filter(!(.data$type_desc %in% "dropped" &
    adl_drop_decision(current_season, .data$franchise_id, .data$player_id, .data$DATE_raw, .data$type) %in% "test")) %>%
  dplyr::mutate(DATE_local = lubridate::with_tz(.data$DATE_raw, tzone = "America/Toronto")) %>%
  dplyr::filter(.data$DATE_local > cutoff_end_local) %>%
  dplyr::select(-"DATE_local") %>%
  dplyr::distinct(.data$row_key, .keep_all = TRUE)

historical_roster_matches <- tx_enriched %>%
  dplyr::select(dplyr::all_of(c("row_key", "player_id", "franchise_id", "DATE_raw"))) %>%
  dplyr::left_join(
    roster_snapshot_history,
    by = c("player_id", "franchise_id"),
    relationship = "many-to-many"
  ) %>%
  dplyr::filter(!is.na(.data$snapshot_time), .data$snapshot_time <= .data$DATE_raw) %>%
  dplyr::group_by(.data$row_key) %>%
  dplyr::arrange(dplyr::desc(.data$snapshot_time), .by_group = TRUE) %>%
  dplyr::slice(1) %>%
  dplyr::ungroup() %>%
  dplyr::transmute(
    row_key = .data$row_key,
    player_name_snap = .data$player_name,
    player_team_snap = .data$player_team,
    player_pos_snap = .data$player_pos,
    salary_snap = .data$roster_salary,
    years_snap = .data$roster_years,
    info_snap = .data$roster_contractInfo,
    salary_snapshot_time = .data$snapshot_time,
    salary_snapshot_match_type = "same_franchise",
    salary_snapshot_franchise_id = .data$franchise_id
  )

drop_events <- tx_enriched %>%
  dplyr::filter(is_salary_adjustment_drop(.data$type, .data$type_desc)) %>%
  dplyr::select(
    drop_row_key = .data$row_key,
    player_id = .data$player_id,
    drop_franchise_id = .data$franchise_id,
    CONF = .data$CONF,
    drop_time = .data$DATE_raw
  )

arrival_events <- tx_enriched %>%
  dplyr::filter(
    .data$type_desc %in% c("traded_for", "added"),
    !is.na(.data$DATE_raw),
    !is.na(.data$player_id),
    !is.na(.data$franchise_id)
  ) %>%
  dplyr::mutate(
    contract_preserving_arrival = .data$type == "TRADE" & .data$type_desc == "traded_for",
    source_franchise_id = dplyr::if_else(
      .data$contract_preserving_arrival,
      as.character(.data$trade_partner),
      NA_character_
    )
  ) %>%
  dplyr::select(
    player_id = .data$player_id,
    arrival_franchise_id = .data$franchise_id,
    CONF = .data$CONF,
    arrival_time = .data$DATE_raw,
    arrival_type = .data$type,
    arrival_type_desc = .data$type_desc,
    contract_preserving_arrival = .data$contract_preserving_arrival,
    source_franchise_id = .data$source_franchise_id
  )

latest_arrival_before_drop <- drop_events %>%
  dplyr::left_join(
    arrival_events,
    by = c(
      "player_id" = "player_id",
      "drop_franchise_id" = "arrival_franchise_id",
      "CONF" = "CONF"
    ),
    relationship = "many-to-many"
  ) %>%
  dplyr::filter(!is.na(.data$arrival_time), .data$arrival_time <= .data$drop_time) %>%
  dplyr::group_by(.data$drop_row_key) %>%
  dplyr::arrange(dplyr::desc(.data$arrival_time), .by_group = TRUE) %>%
  dplyr::slice(1) %>%
  dplyr::ungroup()

contract_preserving_roster_matches <- latest_arrival_before_drop %>%
  dplyr::filter(
    .data$contract_preserving_arrival,
    !is.na(.data$source_franchise_id),
    .data$source_franchise_id != .data$drop_franchise_id
  ) %>%
  dplyr::select(
    drop_row_key,
    player_id,
    CONF,
    source_franchise_id,
    drop_franchise_id,
    arrival_time
  ) %>%
  dplyr::left_join(
    roster_snapshot_history,
    by = c(
      "player_id" = "player_id",
      "source_franchise_id" = "franchise_id",
      "CONF" = "CONF"
    ),
    relationship = "many-to-many"
  ) %>%
  dplyr::filter(!is.na(.data$snapshot_time), .data$snapshot_time <= .data$arrival_time) %>%
  dplyr::group_by(.data$drop_row_key) %>%
  dplyr::arrange(dplyr::desc(.data$snapshot_time), .by_group = TRUE) %>%
  dplyr::slice(1) %>%
  dplyr::ungroup() %>%
  dplyr::transmute(
    row_key = .data$drop_row_key,
    fallback_player_name_snap = .data$player_name,
    fallback_player_team_snap = .data$player_team,
    fallback_player_pos_snap = .data$player_pos,
    fallback_salary_snap = .data$roster_salary,
    fallback_years_snap = .data$roster_years,
    fallback_info_snap = .data$roster_contractInfo,
    fallback_salary_snapshot_time = .data$snapshot_time,
    fallback_salary_snapshot_match_type = "trade_source",
    fallback_salary_snapshot_franchise_id = .data$source_franchise_id
  )

current_same_conf_player <- current_roster_snapshot %>%
  dplyr::left_join(
    franchises %>%
      dplyr::transmute(
        current_player_franchise_id = as.character(.data$franchise_id),
        current_player_abbrev = .data$abbrev
      ),
    by = c("franchise_id" = "current_player_franchise_id")
  ) %>%
  dplyr::group_by(.data$player_id, .data$CONF) %>%
  dplyr::arrange(
    dplyr::desc(.data$roster_salary),
    dplyr::desc(.data$roster_years),
    .by_group = TRUE
  ) %>%
  dplyr::slice(1) %>%
  dplyr::ungroup() %>%
  dplyr::transmute(
    player_id = .data$player_id,
    CONF = .data$CONF,
    current_player_name = .data$player_name,
    current_player_team = .data$player_team,
    current_player_pos = .data$player_pos,
    current_player_salary = .data$roster_salary,
    current_player_years = .data$roster_years,
    current_player_contractInfo = .data$roster_contractInfo,
    current_player_franchise_id = .data$franchise_id,
    current_player_abbrev = .data$current_player_abbrev
  )

current_same_conf_claim_matches <- drop_events %>%
  dplyr::left_join(historical_roster_matches, by = c("drop_row_key" = "row_key")) %>%
  dplyr::filter(!is.na(.data$salary_snap), !is.na(.data$info_snap)) %>%
  dplyr::left_join(
    current_roster_snapshot %>%
      dplyr::left_join(
        franchises %>%
          dplyr::transmute(
            current_claim_franchise_id = as.character(.data$franchise_id),
            current_claim_abbrev = .data$abbrev
          ),
        by = c("franchise_id" = "current_claim_franchise_id")
      ) %>%
      dplyr::transmute(
        player_id = .data$player_id,
        CONF = .data$CONF,
        current_claim_franchise_id = .data$franchise_id,
        current_claim_abbrev = .data$current_claim_abbrev,
        current_claim_salary = .data$roster_salary,
        current_claim_years = .data$roster_years,
        current_claim_contractInfo = .data$roster_contractInfo
      ),
    by = c("player_id", "CONF"),
    relationship = "many-to-many"
  ) %>%
  dplyr::filter(
    !is.na(.data$current_claim_franchise_id),
    .data$current_claim_franchise_id != .data$drop_franchise_id,
    !is.na(.data$current_claim_salary),
    abs(.data$current_claim_salary - .data$salary_snap) < 0.001,
    dplyr::coalesce(.data$current_claim_contractInfo, "") == dplyr::coalesce(.data$info_snap, "")
  ) %>%
  dplyr::group_by(.data$drop_row_key) %>%
  dplyr::arrange(.data$current_claim_franchise_id, .by_group = TRUE) %>%
  dplyr::slice(1) %>%
  dplyr::ungroup() %>%
  dplyr::transmute(
    row_key = .data$drop_row_key,
    current_claim_franchise_id = .data$current_claim_franchise_id,
    current_claim_abbrev = .data$current_claim_abbrev
  )

waiver_claim_arrivals <- match_waiver_awards(drop_events, arrival_events)

manual_drop_salary_overrides <- build_manual_drop_salary_overrides(current_season)

tx_enriched <- tx_enriched %>%
  dplyr::left_join(historical_roster_matches, by = "row_key") %>%
  dplyr::left_join(contract_preserving_roster_matches, by = "row_key") %>%
  dplyr::left_join(current_same_conf_player, by = c("player_id", "CONF")) %>%
  dplyr::left_join(current_same_conf_claim_matches, by = "row_key") %>%
  dplyr::left_join(waiver_claim_arrivals, by = "row_key") %>%
  dplyr::left_join(
    manual_drop_salary_overrides,
    by = c("franchise_id", "player_id", "DATE_raw" = "drop_timestamp")
  ) %>%
  dplyr::mutate(
    salary_snap = dplyr::coalesce(.data$salary_snap, .data$override_salary_snap, .data$fallback_salary_snap),
    years_snap = dplyr::coalesce(.data$years_snap, .data$override_years_snap, .data$fallback_years_snap),
    info_snap = dplyr::coalesce(.data$info_snap, .data$override_info_snap, .data$fallback_info_snap),
    salary_snapshot_time = dplyr::coalesce(.data$salary_snapshot_time, .data$fallback_salary_snapshot_time),
    salary_snapshot_match_type = dplyr::coalesce(.data$salary_snapshot_match_type, .data$fallback_salary_snapshot_match_type),
    salary_snapshot_franchise_id = dplyr::coalesce(.data$salary_snapshot_franchise_id, .data$fallback_salary_snapshot_franchise_id),
    salary_snapshot_source_abbrev = franchise_id_to_abbrev(.data$salary_snapshot_franchise_id, franchises),
    waiver_claimed_by_abbrev = franchise_id_to_abbrev(.data$waiver_claimed_by_franchise_id, franchises),
    PLAYER = dplyr::coalesce(
      dplyr::na_if(.data$PLAYER, ""),
      dplyr::na_if(nflreadr::clean_player_names(dplyr::coalesce(.data$player_name_snap, "")), ""),
      dplyr::na_if(nflreadr::clean_player_names(dplyr::coalesce(.data$fallback_player_name_snap, "")), ""),
      dplyr::na_if(nflreadr::clean_player_names(dplyr::coalesce(.data$current_player_name, "")), ""),
      .data$player_id
    ),
    PLAYER_TEAM = dplyr::coalesce(
      dplyr::na_if(.data$player_team_snap, ""),
      dplyr::na_if(.data$fallback_player_team_snap, ""),
      dplyr::na_if(.data$current_player_team, ""),
      ""
    ),
    PLAYER_POS = dplyr::coalesce(
      dplyr::na_if(.data$player_pos_snap, ""),
      dplyr::na_if(.data$fallback_player_pos_snap, ""),
      dplyr::na_if(.data$current_player_pos, ""),
      ""
    )
  )

claim_events <- tx_enriched %>%
  dplyr::filter(!is.na(.data$waiver_claimed_at), !is.na(.data$DATE_raw),
                !(adl_drop_decision(.env$current_season, .data$franchise_id, .data$player_id,
                                    .data$DATE_raw, .data$type) %in% "penalty")) %>%
  dplyr::transmute(
    drop_row_key = .data$row_key,
    player_id = as.character(.data$player_id),
    player = .data$PLAYER,
    conference = .data$CONF,
    drop_franchise_id = as.character(.data$franchise_id),
    dropped_at_utc = format(.data$DATE_raw, "%Y-%m-%d %H:%M:%S", tz = "UTC"),
    claimed_at_utc = format(.data$waiver_claimed_at, "%Y-%m-%d %H:%M:%S", tz = "UTC"),
    claiming_franchise_id = as.character(.data$waiver_claimed_by_franchise_id),
    salary = .data$salary_snap,
    contract = .data$info_snap,
    years = .data$years_snap,
    verified_source = .data$salary_snapshot_match_type == "same_franchise" &
      .data$salary_snapshot_franchise_id == .data$franchise_id &
      .data$salary_snapshot_time <= .data$DATE_raw &
      .data$salary_snapshot_time >= .data$DATE_raw - 7 * 86400
  ) %>%
  dplyr::distinct(.data$drop_row_key, .keep_all = TRUE)
readr::write_csv(claim_events, file.path(output_dir, paste0("saladj_waiver_claims_", current_season, ".csv")), na = "")

# ----------------------------
# Output columns for penalties
# ----------------------------

pen_col_1 <- paste0(current_season, " PEN")
pen_col_2 <- paste0(current_season + 1, " PEN")

# ----------------------------
# 1) Cash trade rows
# ----------------------------

trade_groups <- tx_enriched %>%
  dplyr::filter(.data$type == "TRADE") %>%
  dplyr::mutate(comm = dplyr::coalesce(.data$comments, "")) %>%
  dplyr::group_by(.data$timestamp) %>%
  dplyr::summarise(
    DATE_sort = dplyr::first(.data$DATE_raw),
    comm_blob = paste(unique(.data$comm[nzchar(.data$comm)]), collapse = " | "),
    franchise_ids = list(unique(as.character(.data$franchise_id))),
    .groups = "drop"
  ) %>%
  dplyr::mutate(
    comm_blob_lc = norm_text(.data$comm_blob),
    n_fr = purrr::map_int(.data$franchise_ids, length),
    skip_comment = stringr::str_detect(.data$comm_blob_lc, "\\b(retain|buyout|restructure)\\b")
  ) %>%
  dplyr::filter(.data$n_fr >= 2, !.data$skip_comment) %>%
  dplyr::mutate(
    franchise_ids = purrr::map(.data$franchise_ids, ~ .x[1:2]),
    cash_amt_m = extract_cash_millions(.data$comm_blob),
    sender_franchise_id = purrr::map2_chr(.data$comm_blob, .data$franchise_ids, ~ infer_sender_from_comment(.x, .y, franchises)),
    receiver_franchise_id = purrr::map2_chr(.data$franchise_ids, .data$sender_franchise_id, ~ {
      if (is.na(.y)) return(NA_character_)
      setdiff(as.character(.x), as.character(.y))[1]
    }),
    notes_flag = dplyr::if_else(is.na(.data$sender_franchise_id), "CHECK DIR", ""),
    sender_abbrev = franchise_id_to_abbrev(.data$sender_franchise_id, franchises),
    receiver_abbrev = franchise_id_to_abbrev(.data$receiver_franchise_id, franchises),
    sender_conf = franchise_to_conf(suppressWarnings(as.integer(.data$sender_franchise_id))),
    receiver_conf = franchise_to_conf(suppressWarnings(as.integer(.data$receiver_franchise_id)))
  ) %>%
  dplyr::filter(
    !is.na(.data$cash_amt_m),
    !is.na(.data$sender_franchise_id),
    !is.na(.data$receiver_franchise_id),
    .data$sender_franchise_id != .data$receiver_franchise_id
  )

cash_trade_rows <- tibble::tibble()

if (nrow(trade_groups) > 0) {
  # Positive first (sender)
  sender_rows <- trade_groups %>%
    dplyr::transmute(
      row_key = paste0("cash|ts=", .data$timestamp, "|fr=", .data$sender_abbrev, "|amt=", abs(.data$cash_amt_m)),
      pair_key = paste0("cashpair|", .data$timestamp, "|", .data$sender_abbrev, "|", .data$receiver_abbrev, "|", .data$cash_amt_m),
      pair_ord = 1L,
      CONF = .data$sender_conf,
      DATE_sort = .data$DATE_sort,
      FRAN = .data$sender_abbrev,
      PLAYER = "Cash Trade",
      SALARY = as.character(abs(.data$cash_amt_m)),
      YEARS = "",
      CONTRACT = "",
      !!pen_col_1 := "",
      !!pen_col_2 := "",
      `B/R` = "",
      `TR/IB` = "x",
      FG = "",
      `(S)` = "",
      JT = "",
      `1.XX+` = "",
      NOTES = .data$notes_flag,
      `ENTD?` = "",
      `RVSD?` = ""
    )
  
  # Negative second (receiver)
  receiver_rows <- trade_groups %>%
    dplyr::transmute(
      row_key = paste0("cash|ts=", .data$timestamp, "|fr=", .data$receiver_abbrev, "|amt=", -abs(.data$cash_amt_m)),
      pair_key = paste0("cashpair|", .data$timestamp, "|", .data$sender_abbrev, "|", .data$receiver_abbrev, "|", .data$cash_amt_m),
      pair_ord = 2L,
      CONF = .data$receiver_conf,
      DATE_sort = .data$DATE_sort,
      FRAN = .data$receiver_abbrev,
      PLAYER = "Cash Trade",
      SALARY = as.character(-abs(.data$cash_amt_m)),
      YEARS = "",
      CONTRACT = "",
      !!pen_col_1 := "",
      !!pen_col_2 := "",
      `B/R` = "",
      `TR/IB` = "x",
      FG = "",
      `(S)` = "",
      JT = "",
      `1.XX+` = "",
      NOTES = .data$notes_flag,
      `ENTD?` = "",
      `RVSD?` = ""
    )
  
  cash_trade_rows <- dplyr::bind_rows(sender_rows, receiver_rows) %>%
    dplyr::group_by(.data$pair_key, .data$pair_ord) %>%
    dplyr::slice(1) %>%
    dplyr::ungroup()
}

# ----------------------------
# 2) Salary-adjustment rows
# ----------------------------

waiver_snapshot <- saladj_collect_current_waivers(
  adl_conn, current_season, file.path(output_dir, "waiver_snapshots")
)
waiver_check_time <- Sys.time()

sd_rows <- tx_enriched %>%
  dplyr::filter(is_salary_adjustment_drop(.data$type, .data$type_desc)) %>%
  dplyr::mutate(
    missing_salary_snapshot = is.na(.data$salary_snap) & is.na(.data$info_snap),
    waiver_matures_at = waiver_maturity_time(.data$DATE_raw, waiver_short_window_start),
    waiver_pending = waiver_check_time < .data$waiver_matures_at,
    collapsed_current_same_conf_elsewhere = !is.na(.data$current_player_franchise_id) &
      .data$current_player_franchise_id != .data$franchise_id,
    current_same_conf_elsewhere = !is.na(.data$current_claim_franchise_id) |
      .data$collapsed_current_same_conf_elsewhere,
    waiver_claim_evidence = !.data$missing_salary_snapshot &
      !(adl_drop_decision(current_season, .data$franchise_id, .data$player_id, .data$DATE_raw, .data$type) %in% "penalty") &
      (
        !is.na(.data$current_claim_franchise_id) |
          (
            .data$collapsed_current_same_conf_elsewhere &
              !is.na(.data$current_player_salary) &
              !is.na(.data$salary_snap) &
              abs(.data$current_player_salary - .data$salary_snap) < 0.001 &
              dplyr::coalesce(.data$current_player_contractInfo, "") == dplyr::coalesce(.data$info_snap, "")
          ) |
          !is.na(.data$waiver_claimed_by_franchise_id)
      )
  ) %>%
  saladj_apply_current_waivers(waiver_snapshot, waiver_check_time, current_season) %>%
  dplyr::mutate(
    waiver_claimed = .data$waiver_pending %in% FALSE & .data$waiver_claim_evidence,
    recent_missing_snapshot_review = .data$missing_salary_snapshot &
      .data$DATE_raw >= missing_snapshot_review_start,
    RVSD_flag = is_xx_caret_3plus(.data$info_snap),
    salary_or_contract_qualifies = (dplyr::coalesce(.data$salary_snap, -Inf) >= sd_min) |
      is_fg(.data$info_snap) |
      is_second_round_cap_penalty_contract(.data$info_snap) |
      is_extension_cap_penalty_contract(.data$info_snap),
    qualifies = .data$salary_or_contract_qualifies |
      .data$recent_missing_snapshot_review
  ) %>%
  dplyr::filter(.data$qualifies, !is_ng_rookie_contract(.data$info_snap)) %>%
  dplyr::mutate(
    SALARY = dplyr::if_else(.data$missing_salary_snapshot, "CHECK", as.character(.data$salary_snap)),
    YEARS  = dplyr::if_else(.data$missing_salary_snapshot, "CHECK", as.character(.data$years_snap)),
    CONTRACT = dplyr::if_else(
      .data$missing_salary_snapshot,
      "",
      dplyr::coalesce(as.character(.data$info_snap), "")
    ),
    FG = dplyr::if_else(!.data$missing_salary_snapshot & is_fg(.data$info_snap), "x", ""),
    `1.XX+` = dplyr::if_else(!.data$missing_salary_snapshot & has_plus(.data$info_snap), "fill", ""),
    NOTES = dplyr::case_when(
      !is.na(.data$override_note) & .data$waiver_pending ~ paste0(
        .data$override_note,
        "; PENDING WAIVER UNTIL ",
        format_pending_until(.data$waiver_matures_at)
      ),
      !is.na(.data$override_note) ~ .data$override_note,
      .data$waiver_claimed ~ paste0(
        "WAIVER CLAIM - REVERSE PENALTY; CLAIMED BY ",
        dplyr::coalesce(
          .data$current_claim_abbrev,
          .data$waiver_claimed_by_abbrev,
          .data$current_player_abbrev,
          .data$current_player_franchise_id,
          "AFC/NFC TEAM"
        )
      ),
      .data$waiver_pending & .data$salary_snapshot_match_type == "trade_source" ~ paste0(
        "PENDING WAIVER UNTIL ",
        format_pending_until(.data$waiver_matures_at),
        "; SALARY FROM TRADE SOURCE SNAPSHOT: ",
        dplyr::coalesce(.data$salary_snapshot_source_abbrev, .data$salary_snapshot_franchise_id, "SOURCE"),
        " -> ",
        dplyr::coalesce(.data$abbrev, .data$franchise_id, "DROP TEAM")
      ),
      .data$waiver_pending & .data$missing_salary_snapshot ~ paste0(
        "PENDING WAIVER UNTIL ",
        format_pending_until(.data$waiver_matures_at),
        "; CHECK SALARY - NO PRIOR ",
        .data$CONF,
        " FRANCHISE SNAPSHOT"
      ),
      .data$waiver_pending ~ paste0(
        "PENDING WAIVER UNTIL ",
        format_pending_until(.data$waiver_matures_at)
      ),
      .data$recent_missing_snapshot_review ~ paste0(
        "CHECK SALARY - NO PRIOR ",
        .data$CONF,
        " FRANCHISE SNAPSHOT"
      ),
      .data$salary_snapshot_match_type == "trade_source" ~ paste0(
        "SALARY FROM TRADE SOURCE SNAPSHOT: ",
        dplyr::coalesce(.data$salary_snapshot_source_abbrev, .data$salary_snapshot_franchise_id, "SOURCE"),
        " -> ",
        dplyr::coalesce(.data$abbrev, .data$franchise_id, "DROP TEAM")
      ),
      .data$RVSD_flag ~ "NG PPE",
      .data$FG == "x" ~ dplyr::coalesce(.data$info_snap, ""),
      TRUE ~ ""
    ),
    `RVSD?` = dplyr::if_else(.data$RVSD_flag | .data$waiver_claimed, "x", ""),
    NOTES = saladj_waiver_note(.data$NOTES, .data$waiver_check_status, .data$waiver_matures_at, waiver_check_time)
  )

drop_checks <- sd_rows[, c("row_key", "player_id", "PLAYER", "CONF", "franchise_id", "DATE_raw",
                          "waiver_matures_at", "waiver_pending", "waiver_check_status")]
sd_rows <- sd_rows %>%
  dplyr::transmute(
    row_key = .data$row_key,
    pair_key = paste0("drop|", .data$row_key),
    pair_ord = 1L,
    CONF = .data$CONF,
    DATE_sort = .data$DATE_raw,
    FRAN = .data$abbrev,
    PLAYER = .data$PLAYER,
    PLAYER_TEAM = .data$PLAYER_TEAM,
    PLAYER_POS = .data$PLAYER_POS,
    SALARY = .data$SALARY,
    YEARS = .data$YEARS,
    CONTRACT = .data$CONTRACT,
    !!pen_col_1 := "",
    !!pen_col_2 := "",
    `B/R` = "",
    `TR/IB` = "",
    FG = .data$FG,
    `(S)` = "",
    JT = "",
    `1.XX+` = .data$`1.XX+`,
    NOTES = .data$NOTES,
    `ENTD?` = "",
    `RVSD?` = .data$`RVSD?`
  )

# ----------------------------
# Combine, cache, output
# ----------------------------

prescrape_seed_rows <- load_prescrape_seed_rows(prescrape_seed_csv, current_season, pen_col_1, pen_col_2)

new_qualified <- dplyr::bind_rows(prescrape_seed_rows, sd_rows, cash_trade_rows)

if (nrow(new_qualified) == 0) {
  final_out_csv <- tibble::tibble()
  readr::write_csv(final_out_csv, out_csv, na = "")
  saveRDS(final_out_csv, out_rds)
  saveRDS(final_out_csv, qualified_rds)
  message("No qualifying rows after filtering. Outputs refreshed.")
  attr(final_out_csv, "saladj_claim_events") <- claim_events
  return(final_out_csv)
}

qualified_all <- dplyr::bind_rows(qualified_existing, new_qualified) %>%
  dplyr::distinct(.data$row_key, .keep_all = TRUE) %>%
  dplyr::mutate(DATE_sort_local = lubridate::with_tz(.data$DATE_sort, tzone = "America/Toronto")) %>%
  dplyr::filter(.data$DATE_sort_local > cutoff_end_local | startsWith(.data$row_key, "prescrape_seed|")) %>%
  dplyr::select(-"DATE_sort_local")

qualified_all <- normalize_and_dedupe_cache(qualified_all)
qualified_all <- exclude_ng_rookie_drops(qualified_all)

qualified_all <- saladj_apply_suspensions(qualified_all, current_season, output_dir)
saveRDS(qualified_all, qualified_rds)

final_out_csv <- qualified_all %>%
  dplyr::mutate(
    DATE_local = lubridate::with_tz(.data$DATE_sort, tzone = "America/Toronto"),
    DATE = format_mdy_hms(.data$DATE_local),
    pair_key = dplyr::coalesce(.data$pair_key, paste0("noncash|", .data$row_key)),
    pair_ord = dplyr::coalesce(.data$pair_ord, 1L)
  ) %>%
  dplyr::arrange(.data$CONF, .data$DATE_sort, .data$pair_key, .data$pair_ord) %>%
  dplyr::select(
    dplyr::all_of(c(
      "CONF",
      "DATE",
      "FRAN",
      "PLAYER",
      "PLAYER_TEAM",
      "PLAYER_POS",
      "SALARY",
      "YEARS",
      "CONTRACT",
      pen_col_1,
      pen_col_2,
      "B/R",
      "TR/IB",
      "FG",
      "(S)",
      "JT",
      "1.XX+",
      "NOTES",
      "ENTD?",
      "RVSD?"
    ))
  )

# Some commissioner-authorized adjustments do not have an MFL transaction
# record (for example, a cash-only correction). Keep those rows in a small,
# audited source file so every rebuild preserves them.
manual_adjustments_csv <- file.path(
  output_dir,
  paste0("manual_saladj_adjustments_", current_season, ".csv")
)
if (file.exists(manual_adjustments_csv)) {
  manual_adjustments <- readr::read_csv(
    manual_adjustments_csv,
    col_types = readr::cols(.default = readr::col_character()),
    show_col_types = FALSE
  )
  missing_manual_cols <- setdiff(names(final_out_csv), names(manual_adjustments))
  if (length(missing_manual_cols)) {
    stop(
      "Manual SalAdj source is missing columns: ",
      paste(missing_manual_cols, collapse = ", "),
      call. = FALSE
    )
  }
  manual_adjustments <- manual_adjustments %>%
    dplyr::select(dplyr::all_of(names(final_out_csv)))
  final_out_csv <- dplyr::bind_rows(final_out_csv, manual_adjustments) %>%
    dplyr::distinct(
      .data$CONF, .data$DATE, .data$FRAN, .data$PLAYER, .data$SALARY,
      .keep_all = TRUE
    ) %>%
    dplyr::mutate(
      .manual_date_sort = suppressWarnings(lubridate::mdy_hms(.data$DATE, tz = "America/Toronto"))
    ) %>%
    dplyr::arrange(.data$CONF, .data$.manual_date_sort, .data$FRAN) %>%
    dplyr::select(-.data$.manual_date_sort)
}

final_out_csv <- apply_saladj_transaction_exceptions(final_out_csv,current_season,
  file.path(output_dir,paste0("saladj_transaction_exceptions_",current_season,".csv")))
final_out_csv <- exclude_ng_rookie_drops(final_out_csv)
final_out_csv <- apply_league_office_acc(final_out_csv, read_league_office_acc(current_season), current_season)
final_out_csv <- apply_saladj_acc_rates(final_out_csv, current_season)

readr::write_csv(final_out_csv, out_csv, na = "")
saveRDS(final_out_csv, out_rds)

message("Wrote: ", out_csv)
message("Wrote: ", out_rds)
message("Cached qualified rows: ", qualified_rds)
  attr(final_out_csv, "saladj_drop_checks") <- drop_checks
  attr(final_out_csv, "saladj_claim_events") <- claim_events
  final_out_csv
}
