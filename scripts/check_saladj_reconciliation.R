source("R/saladj_transaction_exceptions.R")
# check_saladj_reconciliation.R
# -----------------------------
# Compares MFL salary cap adjustments with the latest SalAdj Curator ledger.

library(dplyr)
library(readr)
library(tibble)

source("R/config_helpers.R")
source("R/commissioner_alerts.R")
source("R/saladj_contract_admin.R")
source("R/saladj_notification_policy.R")
source("R/saladj_action_report.R")
source("R/saladj_acceleration.R")
source("R/saladj_suspensions.R")


arg_value <- function(name, default = NULL) {
  args <- commandArgs(trailingOnly = TRUE)
  prefix <- paste0("--", name, "=")
  matched <- args[startsWith(args, prefix)]
  if (!length(matched)) return(default)
  sub(prefix, "", matched[[1]], fixed = TRUE)
}

arg_flag <- function(name) {
  paste0("--", name) %in% commandArgs(trailingOnly = TRUE)
}


round_saladj_cents <- round_cap_money


derive_saladj_penalty_amount <- function(salary, years, is_pre_july_1, is_trade_or_ib, is_fg,
                                         is_suspended, is_jt, is_accelerated, plus_amount) {
  fg_rate <- c(
    "1" = 1,
    "2" = 2.1,
    "3" = 3.31,
    "4" = 4.641,
    "5" = 6.1051,
    "6" = 7.71561
  )

  if (is.na(salary) || is.na(years)) return(NA_real_)
  years_key <- as.character(as.integer(years))
  if (abs(years - as.integer(years)) > 0.001) return(NA_real_)

  if (is_suspended && is_fg && years > 1 && !is_trade_or_ib && !is_accelerated && (!is_pre_july_1 || is_jt))
    return(saladj_suspended_fg(salary, years, plus_amount)[1])

  accelerated_future_penalty <- function() {
    if (is_fg) {
      if (!years_key %in% names(fg_rate) || is.na(plus_amount)) return(NA_real_)
      salary * fg_rate[[years_key]] - salary + plus_amount
    } else if (is_trade_or_ib) {
      0
    } else {
      0.3 * salary * (years - 1)
    }
  }

  base_current_year <- if (is_pre_july_1 && is_fg && !is_jt) {
    if (!years_key %in% names(fg_rate) || is.na(plus_amount)) return(NA_real_)
    salary * fg_rate[[years_key]] + plus_amount
  } else if (is_fg || is_trade_or_ib) {
    salary
  } else if (is_pre_july_1 && !is_jt) {
    0.6 * salary + 0.3 * salary * (years - 1)
  } else {
    0.6 * salary
  }

  base <- base_current_year + if (is_accelerated && !(is_pre_july_1 && !is_jt)) {
    accelerated_future_penalty()
  } else {
    0
  }

  round_saladj_cents(if (is_suspended) 0.5 * base else base)
}

normalize_label <- function(x) {
  x |>
    as.character() |>
    toupper() |>
    gsub("[^A-Z0-9]+", " ", x = _) |>
    trimws()
}

derive_future_saladj_penalty <- function(salary, years, is_pre_july_1, is_trade_or_ib,
                                        is_fg, is_suspended, is_jt, is_accelerated, plus_amount) {
  if (is.na(salary) || is.na(years) || years < 1 || years != as.integer(years)) return(NA_real_)
  if (is_accelerated || (is_pre_july_1 && !is_jt) || is_trade_or_ib) return(0)
  if (is_suspended && is_fg && years > 1) return(saladj_suspended_fg(salary, years, plus_amount)[2])
  future <- if (is_fg) {
    salary * sum(1.1 ^ seq_len(as.integer(years) - 1L)) + plus_amount
  } else 0.3 * salary * (years - 1)
  round_saladj_cents(future * if (is_suspended) 0.5 else 1)
}


franchise_reference <- function(conn) {
  franchise_tbl <- tibble::as_tibble(ffscrapr::ff_franchises(conn))
  franchise_tbl |>
    transmute(
      franchise_id = stringr::str_pad(
        as.character(coalesce_col(franchise_tbl, c("franchise_id", "id"), NA_character_)),
        width = 4, side = "left", pad = "0"
      ),
      franchise = toupper(trimws(as.character(coalesce_col(franchise_tbl, c("franchise", "franchise_abbrev", "abbrev"), NA_character_)))),
      franchise_name = as.character(coalesce_col(franchise_tbl, c("franchise_name", "name"), NA_character_)),
      label_abbrev = normalize_label(.data$franchise),
      label_name = normalize_label(.data$franchise_name)
    ) |>
    filter(nzchar(.data$franchise)) |>
    distinct(.data$franchise, .keep_all = TRUE)
}

franchise_from_visible_label <- function(x, franchises) {
  label <- normalize_label(x)
  if (!nzchar(label)) return(NA_character_)

  abbrev_match <- franchises$franchise[match(label, franchises$label_abbrev)]
  if (!is.na(abbrev_match)) return(abbrev_match)

  name_match <- franchises$franchise[match(label, franchises$label_name)]
  if (!is.na(name_match)) return(name_match)

  contains_name <- which(vapply(franchises$label_name, function(name) {
    nzchar(name) && grepl(name, label, fixed = TRUE)
  }, logical(1)))
  if (length(contains_name) == 1L) return(franchises$franchise[[contains_name]])

  contains_abbrev <- which(vapply(franchises$label_abbrev, function(abbrev) {
    nzchar(abbrev) && grepl(paste0("\\b", abbrev, "\\b"), label)
  }, logical(1)))
  if (length(contains_abbrev) == 1L) return(franchises$franchise[[contains_abbrev]])

  NA_character_
}

salary_year_pattern <- function(years, salary) {
  if (is.na(years) || is.na(salary)) return(NA_character_)
  salary_value <- gsub("[^0-9]+", " ", sprintf("%.2f", salary))
  paste0("\\b", as.integer(years), "\\s*(YR|YRS|YEAR|YEARS|/|-)[A-Z ]*\\b", salary_value, "\\b")
}

player_first_name <- function(player) {
  parts <- strsplit(as.character(player), ",", fixed = TRUE)[[1]]
  given <- if (length(parts) > 1L) parts[[2]] else parts[[1]]
  strsplit(trimws(given), "\\s+")[[1]][[1]]
}

acceleration_matches_player <- function(player, salary, years, body, surname_unique = FALSE, first_name_unique = FALSE) {
  body_norm <- normalize_player_token(body)
  if (!nzchar(body_norm)) return(FALSE)

  last <- normalize_player_token(player_last_name(player))
  first <- normalize_player_token(player_first_name(player))
  first_initial <- normalize_player_token(player_first_initial(player))
  has_last <- nzchar(last) && grepl(paste0("\\b", last, "\\b"), body_norm)
  has_first <- nzchar(first) && grepl(paste0("\\b", first, "\\b"), body_norm)
  if (has_first && isTRUE(first_name_unique)) return(TRUE)
  if (!has_last) return(FALSE)

  contract_pattern <- salary_year_pattern(years, salary)
  has_contract <- !is.na(contract_pattern) &&
    grepl(contract_pattern, body_norm, ignore.case = TRUE, perl = TRUE)
  has_first_initial <- nzchar(first_initial) &&
    grepl(paste0("\\b", first_initial, "\\s+", last, "\\b|\\b", last, "\\s+", first_initial, "\\b"), body_norm, perl = TRUE)

  has_contract || has_first_initial || has_first || isTRUE(surname_unique)
}

fetch_saladj_accelerations <- function(season = get_current_season(), franchises = NULL) {
  if (!requireNamespace("httr", quietly = TRUE) ||
      !requireNamespace("rvest", quietly = TRUE) ||
      !requireNamespace("xml2", quietly = TRUE)) {
    stop("Cannot verify accelerations: packages httr, rvest, and xml2 are required.", call. = FALSE)
  }

  league_id <- get_env_or_default("ADL_LEAGUE_ID", "60206")
  url <- Sys.getenv("ADL_SALADJ_ACCELERATION_THREAD_URL", unset = "")
  if (!nzchar(url) && season == 2026L) {
    url <- "https://www46.myfantasyleague.com/2026/mb/topic_show.pl?bid=202660206&tid=6728505"
  }
  if (!nzchar(url)) {
    return(tibble(franchise = character(), declared_at = character(), body = character()))
  }

  conn <- connect_adl_mfl(season)
  if (is.null(franchises)) franchises <- franchise_reference(conn)

  response <- httr::GET(
    url,
    httr::user_agent(get_env_or_default("MFL_USER_AGENT", "ADLCommissionerDashboard")),
    conn$auth_cookie,
    httr::timeout(as.numeric(get_env_or_default("ADL_MFL_SALADJ_ACCELERATION_TIMEOUT_SECONDS", "30")))
  )
  if (httr::http_error(response)) {
    stop("Cannot verify accelerations: MFL thread returned HTTP ", httr::status_code(response), ".", call. = FALSE)
  }

  doc <- xml2::read_html(httr::content(response, as = "text", encoding = "UTF-8"))
  parse_acceleration_posts(doc, franchises)
}

parse_acceleration_posts <- function(doc, franchises) {
  post_nodes <- rvest::html_elements(doc, ".frm.pst")
  if (!length(post_nodes)) {
    stop("Cannot verify accelerations: no message-board posts were parsed.", call. = FALSE)
  }

  posts <- lapply(post_nodes, function(node) {
    poster <- rvest::html_text2(rvest::html_element(node, ".poster a"))
    message_cells <- rvest::html_elements(node, "td.message")
    declared_at <- if (length(message_cells) >= 1) rvest::html_text2(message_cells[[1]]) else ""
    body <- if (length(message_cells) >= 2) rvest::html_text2(message_cells[[length(message_cells)]]) else ""
    tibble(
      franchise = franchise_from_visible_label(poster, franchises),
      declared_at = declared_at,
      body = body
    )
  })

  dplyr::bind_rows(posts) |>
    filter(!is.na(.data$franchise), nzchar(.data$franchise), nzchar(trimws(.data$body))) |>
    distinct()
}

row_has_acceleration_declaration <- function(franchise, player, salary, years, accelerations, surname_unique = FALSE, first_name_unique = FALSE) {
  if (is.null(accelerations) || !nrow(accelerations)) return(FALSE)
  candidates <- accelerations |> filter(.data$franchise == .env$franchise)
  if (!nrow(candidates)) return(FALSE)
  any(vapply(
    candidates$body,
    acceleration_matches_player,
    logical(1),
    player = player,
    salary = salary,
    years = years,
    surname_unique = surname_unique,
    first_name_unique = first_name_unique
  ))
}

saladj_expected_by_franchise <- function(path, season = get_current_season(), accelerations = NULL,
                                         return_entries = FALSE) {
  if (!file.exists(path)) {
    stop("SalAdj Curator CSV not found: ", path, call. = FALSE)
  }

  current_pen_col <- paste0(season, " PEN")
  saladj <- readr::read_csv(path, col_types = readr::cols(.default = readr::col_character()), show_col_types = FALSE)
  saladj <- apply_saladj_transaction_exceptions(saladj,season)
  if (identical(path, file.path("data", "SalAdjCurator_latest.csv"))) {
    qualified <- file.path("data", paste0("saladj_qualified_", season, ".rds"))
    if (!file.exists(qualified)) stop("Missing release keys for suspension reconciliation")
    saladj <- saladj_recheck_suspensions(saladj, readRDS(qualified), season)
  }

  if (!"FRAN" %in% names(saladj)) {
    stop("SalAdj Curator CSV is missing FRAN column: ", path, call. = FALSE)
  }
  if (!"SALARY" %in% names(saladj)) {
    stop("SalAdj Curator CSV is missing SALARY column: ", path, call. = FALSE)
  }

  get_col <- function(name, default = "") {
    if (name %in% names(saladj)) saladj[[name]] else rep(default, nrow(saladj))
  }

  player_col <- get_col("PLAYER")
  date_col <- get_col("DATE")
  br_col <- get_col("B/R")
  tr_ib_col <- get_col("TR/IB")
  fg_col <- get_col("FG")
  suspended_col <- get_col("(S)")
  jt_col <- get_col("JT")
  plus_col <- get_col("1.XX+")
  rvsd_col <- get_col("RVSD?")
  acc_col <- get_col("ACC")
  acc_week <- suppressWarnings(as.numeric(get_col("ACC WK")))
  last_names <- vapply(player_col, function(player) normalize_player_token(player_last_name(player)), character(1))
  first_names <- vapply(player_col, function(player) normalize_player_token(player_first_name(player)), character(1))
  first_name_unique <- vapply(seq_along(player_col), function(i) {
    same_franchise <- toupper(trimws(saladj$FRAN)) == toupper(trimws(saladj$FRAN[[i]]))
    identities <- unique(normalize_player_token(player_col[same_franchise & first_names == first_names[[i]]]))
    nzchar(first_names[[i]]) && length(identities) == 1L
  }, logical(1))
  surname_unique <- vapply(seq_along(player_col), function(i) {
    same_franchise <- toupper(trimws(saladj$FRAN)) == toupper(trimws(saladj$FRAN[[i]]))
    identities <- unique(normalize_player_token(player_col[same_franchise & last_names == last_names[[i]]]))
    nzchar(last_names[[i]]) && length(identities) == 1L
  }, logical(1))

  if (is.null(accelerations)) {
    accelerations <- fetch_saladj_accelerations(season)
  }

  prepared <- saladj |>
    mutate(
      franchise = toupper(trimws(.data$FRAN)),
      player = as.character(.env$player_col),
      player_team = as.character(.env$get_col("PLAYER_TEAM")),
      player_pos = as.character(.env$get_col("PLAYER_POS")),
      contract_type = as.character(.env$get_col("CONTRACT")),
      salary_amount = parse_amount(.data$SALARY),
      years_amount = parse_amount(.data$YEARS),
      row_date = parse_saladj_date(.env$date_col, .env$season),
      is_pre_july_1 = !is.na(.data$row_date) &
        as.Date(.data$row_date, tz = "America/Toronto") < as.Date(paste0(.env$season, "-07-01")),
      is_br = is_marked(.env$br_col),
      is_trade_or_ib = is_marked(.env$tr_ib_col),
      is_fg = is_marked(.env$fg_col),
      is_suspended = is_marked(.env$suspended_col),
      is_jt = is_marked(.env$jt_col),
      is_accelerated_csv = is_marked(.env$acc_col),
      is_accelerated_declared = mapply(
        row_has_acceleration_declaration,
        franchise = .data$franchise,
        player = .data$player,
        salary = .data$salary_amount,
        years = .data$years_amount,
        surname_unique = .env$surname_unique,
        first_name_unique = .env$first_name_unique,
        MoreArgs = list(accelerations = .env$accelerations)
      ),
      is_accelerated = .data$is_accelerated_csv | .data$is_accelerated_declared,
      expected_acc_week = if_else(.data$is_accelerated, .env$acc_week, NA_real_),
      plus_raw = trimws(as.character(.env$plus_col)),
      plus_amount = case_when(
        is.na(.data$plus_raw) | !nzchar(.data$plus_raw) ~ 0,
        TRUE ~ parse_amount(.data$plus_raw)
      ),
      is_reversed = is_marked(.env$rvsd_col),
      current_penalty_amount = if (current_pen_col %in% names(saladj)) parse_amount(.data[[current_pen_col]]) else NA_real_,
      is_cash_trade = toupper(trimws(.data$player)) == "CASH TRADE",
      expected_amount_known = case_when(
        .data$is_accelerated & !.data$is_trade_or_ib & !.data$is_br &
          (!.data$is_pre_july_1 | .data$is_jt) & (.data$years_amount > 1 | .data$plus_amount > 0) &
          as.Date(.data$row_date, tz = "America/New_York") >= saladj_acc_start ~
          mapply(saladj_acc_rate, .data$salary_amount, .data$years_amount, .data$is_fg,
                 .data$is_suspended, .data$plus_amount, .env$acc_week),
        !is.na(.data$current_penalty_amount) & !.data$is_accelerated_declared & !.data$is_suspended ~ .data$current_penalty_amount,
        .data$is_cash_trade ~ .data$salary_amount,
        TRUE ~ mapply(
          derive_saladj_penalty_amount,
          salary = .data$salary_amount,
          years = .data$years_amount,
          is_pre_july_1 = .data$is_pre_july_1,
          is_trade_or_ib = .data$is_trade_or_ib,
          is_fg = .data$is_fg,
          is_suspended = .data$is_suspended,
          is_jt = .data$is_jt,
          is_accelerated = .data$is_accelerated,
          plus_amount = .data$plus_amount
        )
      )
    ) |>
    filter(nzchar(.data$franchise), !.data$is_reversed)

  if (isTRUE(return_entries)) {
    return(prepared |>
      transmute(
        expected_id = row_number(),
        franchise,
        player,
        player_team,
        player_pos,
        contract_type,
        amount = round_saladj_cents(.data$expected_amount_known),
        salary_amount,
        years_amount,
        penalty_season = season,
        expected_future_amount = mapply(
          derive_future_saladj_penalty,
          salary = .data$salary_amount, years = .data$years_amount,
          is_pre_july_1 = .data$is_pre_july_1, is_trade_or_ib = .data$is_trade_or_ib,
          is_fg = .data$is_fg, is_suspended = .data$is_suspended, is_jt = .data$is_jt,
          is_accelerated = .data$is_accelerated, plus_amount = .data$plus_amount
        ),
        row_date,
        is_cash_trade,
        is_br,
        is_trade_or_ib,
        is_fg,
        is_suspended,
        is_jt,
        is_accelerated,
        is_accelerated_declared,
        is_accelerated_csv,
        expected_acc_week,
        plus_raw,
        plus_amount
      ))
  }

  prepared |>
    group_by(.data$franchise) |>
    summarize(
      saladj_expected_known = round(sum(.data$expected_amount_known, na.rm = TRUE), 2),
      saladj_row_count = n(),
      known_penalty_rows = sum(!is.na(.data$expected_amount_known)),
      missing_penalty_rows = sum(is.na(.data$expected_amount_known)),
      missing_penalty_players = paste(
        head(.data$player[is.na(.data$expected_amount_known)], 12),
        collapse = "; "
      ),
      accelerated_rows = sum(.data$is_accelerated, na.rm = TRUE),
      acceleration_declaration_players = paste(
        head(.data$player[.data$is_accelerated_declared], 12),
        collapse = "; "
      ),
      .groups = "drop"
    )
}

mfl_salary_adjustments_from_visible_page <- function(season = get_current_season(), return_entries = FALSE) {
  if (!requireNamespace("httr", quietly = TRUE)) {
    stop("Package httr is required to fetch the MFL salary adjustments page.", call. = FALSE)
  }
  if (!requireNamespace("rvest", quietly = TRUE) || !requireNamespace("xml2", quietly = TRUE)) {
    stop("Packages rvest and xml2 are required to parse the MFL salary adjustments page.", call. = FALSE)
  }

  conn <- connect_adl_mfl(season)
  league_id <- get_env_or_default("ADL_LEAGUE_ID", "60206")
  franchises <- franchise_reference(conn)
  url <- paste0(
    "https://www46.myfantasyleague.com/", season,
    "/options?L=", league_id,
    "&O=142&SORT=FID&FRANCHISE_ID=0000&DAYS=999"
  )

  response <- httr::GET(
    url,
    httr::user_agent(get_env_or_default("MFL_USER_AGENT", "ADLCommissionerDashboard")),
    conn$auth_cookie,
    httr::timeout(as.numeric(get_env_or_default("ADL_MFL_SALADJ_TIMEOUT_SECONDS", "30")))
  )
  if (httr::http_error(response)) {
    stop("MFL salary adjustments page request failed with HTTP ", httr::status_code(response), ".", call. = FALSE)
  }

  html <- httr::content(response, as = "text", encoding = "UTF-8")
  doc <- xml2::read_html(html)
  tables <- rvest::html_table(doc, fill = TRUE)
  if (!length(tables)) {
    stop("MFL salary adjustments page did not contain parseable tables.", call. = FALSE)
  }

  rows <- dplyr::bind_rows(lapply(seq_along(tables), function(i) {
    tbl <- tibble::as_tibble(tables[[i]], .name_repair = "unique")
    if (!nrow(tbl)) return(tibble())
    names(tbl) <- make.names(names(tbl), unique = TRUE)
    tbl$.table_id <- i
    tbl
  }))

  if (!nrow(rows)) {
    stop("MFL salary adjustments page tables were empty.", call. = FALSE)
  }

  names_lower <- tolower(names(rows))
  franchise_col <- names(rows)[match(TRUE, grepl("franchise|team|owner", names_lower))]
  amount_col <- names(rows)[match(TRUE, grepl("amount|adjust", names_lower))]
  if (is.na(franchise_col) || is.na(amount_col)) {
    stop(
      "Could not identify franchise/amount columns on MFL salary adjustments page. Columns: ",
      paste(names(rows), collapse = ", "),
      call. = FALSE
    )
  }

  remaining_cols <- setdiff(names(rows), c(franchise_col, amount_col, ".table_id"))
  description_col <- remaining_cols[match(TRUE, grepl("description|explanation|comment|reason|details", tolower(remaining_cols)))]
  if (is.na(description_col) && length(remaining_cols)) description_col <- remaining_cols[[1]]
  date_candidates <- setdiff(remaining_cols, description_col)
  entered_col <- date_candidates[match(TRUE, grepl("date|time|entered|added", tolower(date_candidates)))]
  if (is.na(entered_col) && length(date_candidates)) entered_col <- date_candidates[[1]]
  description_values <- if (!is.na(description_col)) as.character(rows[[description_col]]) else rep("", nrow(rows))
  entered_values <- if (!is.na(entered_col)) as.character(rows[[entered_col]]) else rep("", nrow(rows))

  entries <- rows |>
    transmute(
      franchise_raw = as.character(.data[[franchise_col]]),
      amount = parse_amount(.data[[amount_col]]),
      description = .env$description_values,
      entered_at = .env$entered_values
    ) |>
    mutate(
      franchise = vapply(.data$franchise_raw, franchise_from_visible_label, character(1), franchises = franchises)
    ) |>
    filter(nzchar(.data$franchise), !is.na(.data$amount)) |>
    mutate(actual_id = row_number())

  if (isTRUE(return_entries)) return(entries)

  entries |>
    group_by(.data$franchise) |>
    summarize(
      mfl_saladj = round(sum(.data$amount, na.rm = TRUE), 2),
      adjustment_count = n(),
      .groups = "drop"
    )
}


format_audit_datetime <- function(x) {
  if (!length(x) || is.na(x) || !nzchar(trimws(as.character(x)))) return("")
  render <- function(value) {
    paste0(
      format(value, "%b", tz = "America/Toronto"), " ",
      as.integer(format(value, "%d", tz = "America/Toronto")), ", ",
      format(value, "%Y", tz = "America/Toronto"), " at ",
      as.integer(format(value, "%I", tz = "America/Toronto")),
      format(value, ":%M:%S %p ET", tz = "America/Toronto")
    )
  }
  if (inherits(x, "POSIXt")) {
    return(render(x))
  }
  raw <- trimws(as.character(x))
  normalized <- gsub("a\\.m\\.", "AM", raw, ignore.case = TRUE)
  normalized <- gsub("p\\.m\\.", "PM", normalized, ignore.case = TRUE)
  parsed <- suppressWarnings(as.POSIXct(normalized, format = "%a %b %d %I:%M:%S %p ET %Y", tz = "America/Toronto"))
  if (is.na(parsed)) raw else render(parsed)
}

missing_entry_affected_official_snapshot <- function(drop_time, latest_snapshot_time) {
  drop_time <- suppressWarnings(as.POSIXct(drop_time, tz = "UTC"))
  latest_snapshot_time <- suppressWarnings(as.POSIXct(latest_snapshot_time, tz = "UTC"))
  !is.na(drop_time) && !is.na(latest_snapshot_time) && latest_snapshot_time >= drop_time
}

latest_official_cap_snapshot_time <- function(season, base_dir = file.path("data", "cap_accounting")) {
  season_dir <- file.path(base_dir, as.character(season))
  metadata_files <- list.files(
    season_dir,
    pattern = paste0("^", season, "w[0-9]+_ADLsalarycapmetadata[.]csv$"),
    full.names = TRUE
  )
  metadata_times <- unlist(lapply(metadata_files, function(path) {
    rows <- suppressWarnings(readr::read_csv(path, show_col_types = FALSE))
    if (!"snapshot_taken_at_utc" %in% names(rows)) return(as.POSIXct(character()))
    suppressWarnings(as.POSIXct(rows$snapshot_taken_at_utc, tz = "UTC"))
  }))
  metadata_times <- as.POSIXct(metadata_times, origin = "1970-01-01", tz = "UTC")
  metadata_times <- metadata_times[!is.na(metadata_times)]
  if (length(metadata_times)) return(max(metadata_times))

  adjustment_files <- list.files(
    file.path(season_dir, "adjustment_snapshots"),
    pattern = paste0("^", season, "w[0-9]+_ADLsalaryadjustments[.]csv$"),
    full.names = TRUE
  )
  adjustment_times <- unlist(lapply(adjustment_files, function(path) {
    rows <- suppressWarnings(readr::read_csv(path, show_col_types = FALSE))
    if (!"captured_at_utc" %in% names(rows)) return(as.POSIXct(character()))
    suppressWarnings(as.POSIXct(rows$captured_at_utc, tz = "UTC"))
  }))
  adjustment_times <- as.POSIXct(adjustment_times, origin = "1970-01-01", tz = "UTC")
  adjustment_times <- adjustment_times[!is.na(adjustment_times)]
  if (length(adjustment_times)) max(adjustment_times) else as.POSIXct(NA, tz = "UTC")
}

build_commissioner_error_report <- function(
  expected_entries,
  actual_entries,
  tolerance = 0.01,
  latest_snapshot_time = as.POSIXct(NA, tz = "UTC"),
  cash_correction_dates = read_cash_correction_dates()
) {
  used_actual <- integer()
  findings <- vector("list", nrow(expected_entries))

  for (i in seq_len(nrow(expected_entries))) {
    expected <- expected_entries[i, ]
    if (is.na(expected$amount)) {
      findings[[i]] <- tibble(
        issue = "INCOMPLETE_FORMULA", expected_franchise = expected$franchise,
        actual_franchise = NA_character_, player = expected$player,
        expected_amount = NA_real_, actual_amount = NA_real_, mfl_description = "",
        transaction_date = format_audit_datetime(expected$row_date), mfl_entered_at = "",
        action = "Complete the penalty formula before reconciling this entry."
      )
      next
    }

    description_match <- vapply(
      actual_entries$description, description_matches_expected, logical(1),
      player = expected$player, is_cash_trade = expected$is_cash_trade
    )
    event_ok <- rep(TRUE, nrow(actual_entries))
    if ("transaction_day" %in% names(actual_entries)) {
      event_ok <- actual_entries$transaction_day == transaction_day(expected$row_date)
      if (isTRUE(expected$is_cash_trade)) {
        # Only explicitly audited corrections may use a different entry date.
        # A matching amount alone must never borrow an unrelated player penalty.
        description_match <- grepl("\\bcash\\b", actual_entries$description, ignore.case = TRUE)
        entered_date <- cash_correction_entered_date(cash_correction_dates,
          expected$franchise, expected$amount, transaction_day(expected$row_date))
        if (!is.na(entered_date)) {
          event_ok <- actual_entries$transaction_day == entered_date
        }
        if ("is_br" %in% names(actual_entries)) event_ok <- event_ok & !actual_entries$is_br
      }
    }
    description_match <- description_match & event_ok
    identity_candidates <- which(description_match & !(actual_entries$actual_id %in% used_actual))
    candidate_amounts <- actual_entries$amount[identity_candidates]
    amount_candidates <- identity_candidates[
      !is.na(candidate_amounts) &
        abs(candidate_amounts - expected$amount) <= tolerance
    ]
    identity_same_franchise <- identity_candidates[
      actual_entries$franchise[identity_candidates] == expected$franchise
    ]
    same_franchise <- amount_candidates[
      actual_entries$franchise[amount_candidates] == expected$franchise
    ]

    if (length(same_franchise) && (!isTRUE(expected$is_cash_trade) ||
        !"transaction_day" %in% names(actual_entries) || length(same_franchise) == 1L)) {
      chosen <- same_franchise[[1]]
      used_actual <- c(used_actual, actual_entries$actual_id[[chosen]])
      next
    }

    if (isTRUE(expected$is_cash_trade)) {
      if (!missing_entry_affected_official_snapshot(expected$row_date, latest_snapshot_time)) next
      ambiguous <- length(same_franchise) > 1L
      findings[[i]] <- tibble(
        issue = if (ambiguous) "AMBIGUOUS_CASH_MATCH" else "MISSING_ENTRY", expected_franchise = expected$franchise,
        actual_franchise = NA_character_, player = expected$player,
        expected_amount = expected$amount, actual_amount = NA_real_, mfl_description = "",
        transaction_date = format_audit_datetime(expected$row_date), mfl_entered_at = "",
        action = if (ambiguous) paste0("Review the ", length(same_franchise),
          " matching cash-trade entries for ", expected$franchise,
          "; the checker cannot uniquely identify this transaction. Do not add another adjustment based on this alert.") else
          paste0("Add or verify the missing $", sprintf("%.2f", expected$amount),
                 " cash-trade adjustment for ", expected$franchise, ".")
      )
      next
    }

    if ("transaction_day" %in% names(actual_entries)) {
      # Never borrow a different franchise's row from another legitimate drop.
      other <- expected_entries[which(transaction_day(expected_entries$row_date) == transaction_day(expected$row_date) &
        expected_entries$player == expected$player & expected_entries$franchise != expected$franchise), ]
      amount_candidates <- amount_candidates[!actual_entries$franchise[amount_candidates] %in% other$franchise]
      if ("is_br" %in% names(actual_entries) && "is_br" %in% names(expected))
        amount_candidates <- amount_candidates[which(actual_entries$is_br[amount_candidates] == expected$is_br)]
      if (length(amount_candidates) != 1L) amount_candidates <- integer()
      if (length(identity_same_franchise)) amount_candidates <- integer()
    }
    if (length(amount_candidates)) {
      chosen <- amount_candidates[[1]]
      used_actual <- c(used_actual, actual_entries$actual_id[[chosen]])
      findings[[i]] <- tibble(
        issue = "WRONG_FRANCHISE", expected_franchise = expected$franchise,
        actual_franchise = actual_entries$franchise[[chosen]], player = expected$player,
        expected_amount = expected$amount, actual_amount = actual_entries$amount[[chosen]],
        mfl_description = actual_entries$description[[chosen]],
        transaction_date = format_audit_datetime(expected$row_date),
        mfl_entered_at = format_audit_datetime(actual_entries$entered_at[[chosen]]),
        action = paste0("Move this MFL adjustment from ", actual_entries$franchise[[chosen]],
                        " to ", expected$franchise, ".")
      )
      next
    }

    if (length(identity_same_franchise)) {
      numeric_identity_candidates <- identity_same_franchise[!is.na(actual_entries$amount[identity_same_franchise])]
      chosen <- if (length(numeric_identity_candidates)) {
        numeric_identity_candidates[[which.min(abs(actual_entries$amount[numeric_identity_candidates] - expected$amount))]]
      } else {
        identity_same_franchise[[1]]
      }
      used_actual <- c(used_actual, actual_entries$actual_id[[chosen]])
      findings[[i]] <- tibble(
        issue = "WRONG_AMOUNT", expected_franchise = expected$franchise,
        actual_franchise = actual_entries$franchise[[chosen]], player = expected$player,
        expected_amount = expected$amount, actual_amount = actual_entries$amount[[chosen]],
        mfl_description = actual_entries$description[[chosen]],
        transaction_date = format_audit_datetime(expected$row_date),
        mfl_entered_at = format_audit_datetime(actual_entries$entered_at[[chosen]]),
        action = paste0("Change the MFL adjustment to $", sprintf("%.2f", expected$amount), ".")
      )
      next
    }


    suspected_match <- vapply(
      actual_entries$description, description_suspected_name_match, logical(1),
      player = expected$player, is_cash_trade = expected$is_cash_trade
    )
    suspected_candidates <- which(
      suspected_match & event_ok & !(actual_entries$actual_id %in% used_actual) &
        actual_entries$franchise == expected$franchise &
        !is.na(actual_entries$amount) &
        abs(actual_entries$amount - expected$amount) <= tolerance
    )
    if (length(suspected_candidates)) {
      chosen <- suspected_candidates[[1]]
      used_actual <- c(used_actual, actual_entries$actual_id[[chosen]])
      findings[[i]] <- tibble(
        issue = "SUSPECTED_NAME_MATCH", expected_franchise = expected$franchise,
        actual_franchise = actual_entries$franchise[[chosen]], player = expected$player,
        expected_amount = expected$amount, actual_amount = actual_entries$amount[[chosen]],
        mfl_description = actual_entries$description[[chosen]],
        transaction_date = format_audit_datetime(expected$row_date),
        mfl_entered_at = format_audit_datetime(actual_entries$entered_at[[chosen]]),
        action = paste0(
          "Verify whether Contract Admin '", expected$player, "' and MFL '",
          actual_entries$description[[chosen]],
          "' refer to the same player; correct the Contract Admin spelling if so."
        )
      )
      next
    }

    if (!missing_entry_affected_official_snapshot(expected$row_date, latest_snapshot_time)) next
    findings[[i]] <- tibble(
      issue = "MISSING_ENTRY", expected_franchise = expected$franchise,
      actual_franchise = NA_character_, player = expected$player,
      expected_amount = expected$amount, actual_amount = NA_real_, mfl_description = "",
      transaction_date = format_audit_datetime(expected$row_date), mfl_entered_at = "",
      action = paste0("Add the missing $", sprintf("%.2f", expected$amount),
                      " MFL adjustment to ", expected$franchise, ".")
    )
  }

  result <- bind_rows(findings)
  if (!nrow(result)) {
    return(tibble(
      issue = character(), expected_franchise = character(), actual_franchise = character(),
      player = character(), expected_amount = double(), actual_amount = double(),
      mfl_description = character(), transaction_date = character(),
      mfl_entered_at = character(), action = character()
    ))
  }

  result |>
    arrange(factor(.data$issue, c("WRONG_FRANCHISE", "WRONG_AMOUNT", "SUSPECTED_NAME_MATCH", "MISSING_ENTRY",
                                  "INCOMPLETE_FORMULA")),
            .data$expected_franchise, .data$actual_franchise, .data$player)
}


contract_admin_saladj_totals <- function(season) {
  if (!requireNamespace("googlesheets4", quietly = TRUE)) {
    stop("Package googlesheets4 is required for the Contract Admin totals audit.", call. = FALSE)
  }
  credentials <- get_google_service_account_path()
  if (!nzchar(credentials)) {
    stop("GOOGLE_SERVICE_ACCOUNT_JSON or GOOGLE_APPLICATION_CREDENTIALS is required for the Contract Admin totals audit.", call. = FALSE)
  }

  googlesheets4::gs4_auth(path = credentials)
  sheet_id <- Sys.getenv(
    "CONTRACT_ADMIN_SHEET_ID",
    unset = "1Pyw8qVfiBlXNuX0lW0LdjRnBiijfbo2BXHfZMWwLLaw"
  )
  expected_header <- paste0(season, " ADJ")

  totals <- bind_rows(lapply(c("NFC Sal Adj", "AFC Sal Adj"), function(tab) {
    rows <- googlesheets4::read_sheet(
      ss = sheet_id,
      sheet = tab,
      range = "U1:V17",
      col_names = FALSE,
      col_types = "c",
      .name_repair = "minimal"
    )
    rows <- as.data.frame(rows, stringsAsFactors = FALSE)
    headers <- trimws(as.character(unlist(rows[1, ], use.names = FALSE)))
    if (ncol(rows) != 2L || !identical(headers, c("FRAN", expected_header))) {
      stop(tab, " U:V headers must be FRAN and ", expected_header, ".", call. = FALSE)
    }
    values <- rows[-1, , drop = FALSE]
    result <- tibble(
      franchise = toupper(trimws(as.character(values[[1]]))),
      sheet_saladj_total = parse_amount(values[[2]]),
      sheet_tab = tab,
      sheet_total_cell = paste0("V", seq_len(nrow(values)) + 1L)
    ) |>
      filter(nzchar(.data$franchise))
    if (nrow(result) != 16L) {
      stop(tab, " must contain exactly 16 franchise totals in U2:V17.", call. = FALSE)
    }
    result
  }))

  if (nrow(totals) != 32L || n_distinct(totals$franchise) != 32L || anyNA(totals$sheet_saladj_total)) {
    stop("Contract Admin Sal Adj tabs did not yield 32 unique numeric franchise totals.", call. = FALSE)
  }
  totals
}

mfl_roster_salary_adjustment_totals <- function(season = get_current_season()) {
  if (!requireNamespace("httr", quietly = TRUE) ||
      !requireNamespace("rvest", quietly = TRUE) ||
      !requireNamespace("xml2", quietly = TRUE)) {
    stop("Packages httr, rvest, and xml2 are required for the MFL roster totals audit.", call. = FALSE)
  }

  conn <- connect_adl_mfl(season)
  league_id <- get_env_or_default("ADL_LEAGUE_ID", "60206")
  franchises <- franchise_reference(conn) |>
    filter(nzchar(.data$franchise_id), nzchar(.data$franchise))
  if (nrow(franchises) != 32L || n_distinct(franchises$franchise_id) != 32L) {
    stop("MFL franchise reference did not yield exactly 32 unique franchises.", call. = FALSE)
  }

  parsed <- bind_rows(lapply(c("00", "01"), function(conference_id) {
    url <- paste0(
      "https://www46.myfantasyleague.com/", season,
      "/options?L=", league_id, "&O=07&DISPLAY=CONFERENCE", conference_id
    )
    response <- httr::GET(
      url,
      httr::user_agent(get_env_or_default("MFL_USER_AGENT", "ADLCommissionerDashboard")),
      conn$auth_cookie,
      httr::timeout(as.numeric(get_env_or_default("ADL_MFL_ROSTER_TIMEOUT_SECONDS", "45")))
    )
    if (httr::http_error(response)) {
      stop("MFL roster page request failed with HTTP ", httr::status_code(response), ".", call. = FALSE)
    }
    doc <- xml2::read_html(httr::content(response, as = "text", encoding = "UTF-8"))
    all_hrefs <- rvest::html_attr(rvest::html_elements(doc, "a[href]"), "href")
    visible_ids <- unique(stringr::str_match(all_hrefs, "[?&]F=(\\d{4})(?:&|$)")[, 2])
    visible_ids <- visible_ids[!is.na(visible_ids)]
    expected_ids <- sprintf("%04d", if (conference_id == "00") 1:16 else 17:32)
    if (!all(expected_ids %in% visible_ids)) {
      stop("MFL roster page did not expose all 16 expected conference franchises for CONFERENCE", conference_id, ".", call. = FALSE)
    }

    links <- rvest::html_elements(doc, "a")
    links <- links[trimws(rvest::html_text2(links)) == "Salary Adjustments:"]
    if (!length(links)) return(tibble(franchise_id = character(), mfl_roster_saladj_total = double()))
    bind_rows(lapply(links, function(link) {
      href <- rvest::html_attr(link, "href")
      franchise_id <- stringr::str_match(href, "[?&]F=(\\d{4})(?:&|$)")[, 2]
      row <- rvest::html_element(link, xpath = "ancestor::tr[1]")
      amount <- parse_amount(rvest::html_text2(rvest::html_element(row, "td.salary")))
      tibble(franchise_id = franchise_id, mfl_roster_saladj_total = amount)
    }))
  }))

  franchises |>
    select(.data$franchise_id, .data$franchise) |>
    left_join(parsed, by = "franchise_id") |>
    mutate(mfl_roster_saladj_total = coalesce(.data$mfl_roster_saladj_total, 0))
}

# Contract Admin records a calendar day. For snapshot timing only, use
# Curator's exact drop timestamp when identity is unambiguous on both sides.
snapshot_entry_times <- function(sheet, curator, season, tolerance) {
  times <- parse_saladj_date(sheet$entered_at, season)
  if (!nrow(sheet) || is.null(curator) || !nrow(curator)) return(times)
  days <- transaction_day(sheet$entered_at)
  drop_days <- transaction_day(curator$row_date)
  matched <- rep(NA_integer_, nrow(sheet))
  for (i in seq_len(nrow(sheet))) {
    if (is.na(days[i]) || is.na(sheet$player[i])) next
    candidates <- which(!curator$is_cash_trade & curator$franchise == sheet$franchise[i] &
      drop_days == days[i] & abs(curator$salary_amount - sheet$input_salary[i]) <= tolerance)
    hits <- candidates[vapply(candidates, function(j)
      isTRUE(description_matches_expected(sheet$player[i], curator$player[j], FALSE)), logical(1))]
    if (length(hits) == 1L) matched[i] <- hits
  }
  use <- !is.na(matched) & !duplicated(matched) & !duplicated(matched, fromLast = TRUE) &
    !grepl(":", sheet$entered_at, fixed = TRUE)
  times[use] <- curator$row_date[matched[use]]
  times
}

audit_saladj_total_parity <- function(
  sheet_totals,
  mfl_totals,
  season,
  sheet_entries = NULL,
  mfl_entries = NULL,
  tolerance = 0.01,
  latest_snapshot_time = as.POSIXct(NA, tz = "UTC"),
  accepted_splits = tibble(franchise = character(), sheet_id = integer(), delta = double()),
  entry_findings = tibble(),
  curator_entries = NULL
) {
  if (nrow(accepted_splits)) {
    if (is.null(sheet_entries) || !"actual_id" %in% names(sheet_entries) ||
        anyDuplicated(accepted_splits$sheet_id) || !all(accepted_splits$sheet_id %in% sheet_entries$actual_id)) {
      stop("Historical split evidence does not identify unique Contract Admin rows.", call. = FALSE)
    }
    accepted_totals <- accepted_splits |>
      group_by(.data$franchise) |>
      summarize(accepted_split_delta = round_saladj_cents(sum(.data$delta)), .groups = "drop")
    sheet_totals <- left_join(sheet_totals, accepted_totals, by = "franchise")
    sheet_entries$penalty_amount <- round_saladj_cents(sheet_entries$penalty_amount -
      coalesce(accepted_splits$delta[match(sheet_entries$actual_id, accepted_splits$sheet_id)], 0))
  } else {
    sheet_totals$accepted_split_delta <- rep(0, nrow(sheet_totals))
  }
  sheet_totals <- sheet_totals |>
    mutate(raw_sheet_total = .data$sheet_saladj_total,
           accepted_split_delta = coalesce(.data$accepted_split_delta, 0),
           sheet_saladj_total = round_saladj_cents(.data$sheet_saladj_total - .data$accepted_split_delta))
  sheet_entry_totals <- if (is.null(sheet_entries)) {
    tibble(
      franchise = character(), sheet_entry_total = double(), sheet_entered_total = double(),
      sheet_pending_total = double(), pending_entry_details = character(), pending_snapshot_missed = logical()
    )
  } else {
    # ENTD? distinguishes pending work from claimed entries. Only an actual
    # completed official snapshot can turn an unchecked row into overdue work.
    sheet_entries$pending_snapshot_missed <- if ("entered_at" %in% names(sheet_entries)) {
      drop_times <- snapshot_entry_times(sheet_entries, curator_entries, season, tolerance)
      vapply(seq_len(nrow(sheet_entries)), function(i) {
        !isTRUE(sheet_entries$is_entered[[i]]) && !is.na(sheet_entries$penalty_amount[[i]]) &&
          abs(sheet_entries$penalty_amount[[i]]) > tolerance && missing_entry_affected_official_snapshot(
          drop_times[i], latest_snapshot_time)
      }, logical(1))
    } else rep(FALSE, nrow(sheet_entries))
    sheet_entries |>
      filter(!is.na(.data$penalty_amount)) |>
      group_by(.data$franchise) |>
      summarize(
        sheet_entry_total = round(sum(.data$penalty_amount, na.rm = TRUE), 2),
        sheet_entered_total = round(sum(.data$penalty_amount[.data$is_entered], na.rm = TRUE), 2),
        sheet_pending_total = round(sum(.data$penalty_amount[!.data$is_entered], na.rm = TRUE), 2),
        pending_snapshot_missed = any(.data$pending_snapshot_missed),
        pending_entry_details = paste(
          paste0(
            .data$player[!.data$is_entered], " ($",
            sprintf("%.2f", .data$penalty_amount[!.data$is_entered]),
            "; ", .data$sheet_tab[!.data$is_entered], " row ", .data$sheet_row[!.data$is_entered], ")"
          ),
          collapse = "; "
        ),
        .groups = "drop"
      )
  }
  mfl_entry_totals <- if (is.null(mfl_entries)) {
    tibble(franchise = character(), mfl_entry_total = double())
  } else {
    mfl_entries |>
      group_by(.data$franchise) |>
      summarize(mfl_entry_total = round(sum(.data$amount, na.rm = TRUE), 2), .groups = "drop")
  }
  comparison <- full_join(sheet_totals, mfl_totals, by = "franchise") |>
    left_join(sheet_entry_totals, by = "franchise") |>
    left_join(mfl_entry_totals, by = "franchise")
  # A successfully read, empty MFL entry list has a zero total, not an unknown
  # total. Keep NULL (unavailable entry evidence) distinct from that valid zero.
  if (!is.null(mfl_entries)) comparison$mfl_entry_total <- coalesce(comparison$mfl_entry_total, 0)
  mismatches <- comparison |>
    filter(
      is.na(.data$sheet_saladj_total) |
        is.na(.data$mfl_roster_saladj_total) |
        round(.data$sheet_saladj_total, 2) != round(.data$mfl_roster_saladj_total, 2)
    )
  if (!nrow(mismatches)) return(tibble())

  identifying_players <- function(franchise) {
    if (!nrow(entry_findings)) return("")
    rows <- which(entry_findings$expected_franchise == franchise | entry_findings$actual_franchise == franchise)
    names <- entry_findings$player[rows]
    paste(unique(names[!is.na(names) & nzchar(names)]), collapse = "; ")
  }
  mismatches |>
    mutate(
      entry_totals_match = !is.na(.data$sheet_entry_total) & !is.na(.data$mfl_entry_total) &
        abs(.data$sheet_entry_total - .data$mfl_entry_total) <= .env$tolerance,
      sheet_rows_match_mfl_total = !is.na(.data$sheet_entry_total) & !is.na(.data$mfl_roster_saladj_total) &
        abs(.data$sheet_entry_total - .data$mfl_roster_saladj_total) <= .env$tolerance,
      mfl_entries_match_roster_total = !is.na(.data$mfl_entry_total) & !is.na(.data$mfl_roster_saladj_total) &
        abs(.data$mfl_entry_total - .data$mfl_roster_saladj_total) <= .env$tolerance,
      pending_entries_explain_difference = !is.na(.data$sheet_pending_total) & abs(.data$sheet_pending_total) > .env$tolerance &
        !is.na(.data$sheet_entry_total) &
        abs(.data$sheet_saladj_total - .data$sheet_entry_total) <= .env$tolerance &
        !is.na(.data$sheet_entered_total) & !is.na(.data$mfl_entry_total) &
        abs(.data$sheet_entered_total - .data$mfl_entry_total) <= .env$tolerance &
        .data$mfl_entries_match_roster_total,
      discrepancy_nature = case_when(
        .data$pending_entries_explain_difference & .data$pending_snapshot_missed ~ "OVERDUE_MFL_ENTRY",
        .data$pending_entries_explain_difference ~ "PENDING_MFL_ENTRY",
        .data$entry_totals_match & .data$sheet_rows_match_mfl_total & .data$mfl_entries_match_roster_total ~
          "CONTRACT_ADMIN_TOTAL_FORMULA",
        .data$entry_totals_match & !.data$mfl_entries_match_roster_total ~ "MFL_ROSTER_TOTAL",
        TRUE ~ "ENTRY_LEVEL_DIFFERENCE"
      )
    ) |>
    transmute(
      issue = if_else(.data$discrepancy_nature %in% c("PENDING_MFL_ENTRY", "OVERDUE_MFL_ENTRY"),
                      .data$discrepancy_nature, "SALADJ_TOTAL_MISMATCH"),
      expected_franchise = .data$franchise,
      actual_franchise = .data$franchise,
      player = paste0(season, " ADJ total"),
      expected_amount = .data$mfl_roster_saladj_total,
      actual_amount = .data$raw_sheet_total,
      mfl_description = "MFL roster-page Salary Adjustments total",
      transaction_date = "",
      mfl_entered_at = "",
      action = case_when(
        .data$discrepancy_nature == "OVERDUE_MFL_ENTRY" ~ paste0(
          "An official cap snapshot was taken after one or more unentered adjustments became due: ",
          .data$pending_entry_details,
          ". Enter or verify the missing MFL entries, mark ENTD? only after verification, and review the affected snapshot. Do not change the summary total to force agreement."
        ),
        .data$discrepancy_nature == "PENDING_MFL_ENTRY" ~ paste0(
          "Enter the pending ", .data$franchise, " adjustment(s) in MFL before the next official cap snapshot: ",
          .data$pending_entry_details,
          ". After confirming the MFL entries, mark those Contract Admin rows ENTD?."
        ),
        .data$discrepancy_nature == "CONTRACT_ADMIN_TOTAL_FORMULA" ~ paste0(
          "Correct ", .data$sheet_tab, "!", .data$sheet_total_cell,
          " so the displayed ", season, " ADJ total returns $",
          sprintf("%.2f", .data$mfl_roster_saladj_total + .data$accepted_split_delta),
          ". Do not change MFL or any individual Sal Adj entry."
        ),
        .data$discrepancy_nature == "MFL_ROSTER_TOTAL" ~ paste0(
          "Investigate the MFL roster-page total because the individual Contract Admin and MFL entries agree at $",
          sprintf("%.2f", .data$mfl_entry_total), "."
        ),
        TRUE ~ "Verify the contributing entries before changing the summary total."
      ),
      stage = paste0("Contract Admin ", season, " ADJ totals -> MFL roster page"),
      actual_system = "Contract Admin Sal Adj totals",
      discrepancy_nature,
      sheet_tab,
      sheet_total_cell,
      sheet_entry_total,
      sheet_entered_total,
      sheet_pending_total,
      pending_entry_details,
      pending_snapshot_missed,
      mfl_entry_total,
      accepted_split_delta,
      related_entry_players = vapply(.data$franchise, identifying_players, character(1)),
      total_difference = round(.data$sheet_saladj_total - .data$mfl_roster_saladj_total, 2)
    )
}

historical_fg_split_matches <- function(expected, actual) {
  # Use the ADL equal-split rollout (b2ffcfd) as the transaction-time cutoff.
  cutoff <- as.POSIXct("2026-11-26 11:30:33", tz = "America/New_York")
  if (!isTRUE(expected$is_fg) || !identical(expected$is_accelerated[[1]], FALSE) ||
      !identical(expected$is_trade_or_ib[[1]], FALSE) ||
      !isTRUE(expected$row_date < cutoff) || !isTRUE(expected$expected_future_amount > 0)) {
    return(FALSE)
  }
  want <- c(expected$amount, expected$expected_future_amount)
  have <- c(actual$penalty_amount, actual$future_penalty_amount)
  if (length(want) != 2L || length(have) != 2L || !all(is.finite(c(want, have)))) return(FALSE)
  units <- round_saladj_cents(sum(want) * 100, digits = 0L)
  equal_split <- c(ceiling(units / 2), floor(units / 2)) / 100
  all(abs(have - equal_split) < 1e-8)
}

accepted_historical_fg_deltas <- function(curator, sheet, mfl) {
  result <- tibble(franchise = character(), sheet_id = integer(), mfl_id = integer(), delta = double())
  if (!nrow(curator) || !nrow(sheet) || !nrow(mfl)) return(result)
  day <- stringr::str_match(mfl$description, stringr::regex("\\bdropped\\s+(\\d{1,2}/\\d{1,2}/\\d{2,4})\\b", ignore_case = TRUE))[, 2]
  for (i in which(curator$is_fg)) {
    item <- curator[i, ]
    matches <- function(description) vapply(description, description_matches_expected, logical(1),
      player = item$player, is_cash_trade = FALSE)
    date <- transaction_day(item$row_date)
    s <- which(sheet$franchise == item$franchise & transaction_day(sheet$entered_at) == date & matches(sheet$description))
    m <- which(mfl$franchise == item$franchise & transaction_day(day) == date & matches(mfl$description))
    if (length(s) != 1L || length(m) != 1L || !isTRUE(sheet$is_entered[s])) next
    row <- sheet[s, ]
    if (!isTRUE(round_saladj_cents(row$input_salary) == round_saladj_cents(item$salary_amount)) ||
        !isTRUE(row$input_years == item$years_amount) ||
        !isTRUE(trimws(row$contract_type) == trimws(item$contract_type)) ||
        !isTRUE(round_saladj_cents(mfl$amount[m]) == round_saladj_cents(item$amount)) ||
        !isTRUE(row$is_fg) || !identical(row$is_accelerated[[1]], FALSE) ||
        !historical_fg_split_matches(item, row)) next
    delta <- round_saladj_cents(row$penalty_amount - mfl$amount[m])
    if (delta != 0) result <- add_row(result, franchise = item$franchise, sheet_id = row$actual_id,
                                     mfl_id = mfl$actual_id[m], delta = delta)
  }
  result |>
    add_count(.data$sheet_id, name = "sheet_matches") |>
    add_count(.data$mfl_id, name = "mfl_matches") |>
    filter(.data$sheet_matches == 1L, .data$mfl_matches == 1L) |>
    select("franchise", "sheet_id", "delta")
}

audit_contract_admin_control_fields <- function(expected_entries, sheet_entries, tolerance = 0.01) {
  controls <- tibble::tribble(
    ~field, ~label,
    "is_br", "B/R",
    "is_trade_or_ib", "TR/IB",
    "is_fg", "FG",
    "is_suspended", "(S)",
    "is_jt", "JT",
    "is_accelerated", "ACC"
  )
  findings <- list()
  finding_index <- 0L
  used_rows <- integer()
  ambiguous_events <- character()

  if ("contract_type" %in% names(sheet_entries)) {
    invalid <- which(is_ng_rookie_contract(sheet_entries$contract_type) &
      !sheet_entries$is_br & !sheet_entries$is_trade_or_ib)
    for (i in invalid) {
      actual <- sheet_entries[i, ]
      finding_index <- finding_index + 1L
      findings[[finding_index]] <- tibble(
        issue = "WRONG_CONTROL_FLAG", control_label = "RVSD?",
        actual_control = "unchecked", expected_control = "checked (NG rookie drop)",
        expected_franchise = actual$franchise, actual_franchise = actual$franchise,
        player = paste0(actual$player, " (NG rookie drop)"),
        expected_amount = 0, actual_amount = actual$penalty_amount,
        expected_future_amount = 0, actual_future_amount = actual$future_penalty_amount,
        transaction_date = format_audit_datetime(actual$entered_at),
        action = "Mark this non-guaranteed rookie drop RVSD? and retain a note explaining the reversal; it must not contribute a cap penalty. PPE does not change guarantee level.",
        stage = "Contract Admin NG eligibility", actual_system = "Contract Admin"
      )
    }
  }

  for (i in seq_len(nrow(expected_entries))) {
    expected <- expected_entries[i, ]
    if (isTRUE(expected$is_cash_trade)) next # Cash has no player contract; amount reconciliation owns it.
    candidates <- which(
      sheet_entries$franchise == expected$franchise &
        !(seq_len(nrow(sheet_entries)) %in% used_rows) &
        transaction_day(sheet_entries$entered_at) == transaction_day(expected$row_date) &
        vapply(
          sheet_entries$description,
          description_matches_expected,
          logical(1),
          player = expected$player,
          is_cash_trade = expected$is_cash_trade
        ) & sheet_entries$is_br == expected$is_br
    )
    if (length(candidates) > 1L) {
      exact_salary <- candidates[!is.na(sheet_entries$input_salary[candidates]) &
        abs(sheet_entries$input_salary[candidates] - expected$salary_amount) <= tolerance + 1e-8]
      if (length(exact_salary) == 1L) candidates <- exact_salary
    }
    event_key <- paste(expected$franchise, expected$player, transaction_day(expected$row_date), expected$is_br)
    if (length(candidates) > 1L && !event_key %in% ambiguous_events) {
      ambiguous_events <- c(ambiguous_events, event_key)
      finding_index <- finding_index + 1L
      findings[[finding_index]] <- tibble(
        issue = "WRONG_CONTROL_VALUE", control_label = "Row matching",
        actual_control = paste(length(candidates), "matching rows"), expected_control = "one identifiable transaction row",
        expected_franchise = expected$franchise, actual_franchise = expected$franchise,
        player = paste0(expected$player, " (row matching)"), expected_amount = expected$amount,
        actual_amount = NA_real_, transaction_date = format_audit_datetime(expected$row_date),
        action = "Review same-day entries for this player and franchise; ambiguous rows were not assigned corrections automatically.",
        stage = "SalAdj Curator controls -> Contract Admin formula", actual_system = "Contract Admin"
      )
    }
    if (length(candidates) != 1L) next
    used_rows <- c(used_rows, candidates[[1]])
    actual <- sheet_entries[candidates[[1]], ]

    # Compare source inputs independently of the calculated penalty: distinct
    # contracts/years can produce the same current-year dollar amount.
    fields <- list(
      CONTRACT = c("contract_type", "contract_type"),
      YEARS = c("years_amount", "input_years"),
      SALARY = c("salary_amount", "input_salary"),
      `ACC WK` = c("expected_acc_week", "acc_week"),
      `Next-year penalty` = c("expected_future_amount", "future_penalty_amount")
    )
    for (label in names(fields)) {
      pair <- fields[[label]]
      if (!all(pair[[1]] %in% names(expected), pair[[2]] %in% names(actual))) next
      if (label == "Next-year penalty" && historical_fg_split_matches(expected, actual)) next
      want <- expected[[pair[[1]]]][[1]]; have <- actual[[pair[[2]]]][[1]]
      if (label == "CONTRACT") {
        same <- identical(normalize_adl_contract(want), normalize_adl_contract(have))
      } else {
        if (is.na(want)) next # Unknown source values cannot establish an error.
        same <- !is.na(have) && abs(want - have) <= if (label %in% c("YEARS", "ACC WK")) 0 else tolerance + 1e-8
      }
      if (same) next
      display <- function(x) if (is.na(x) || !nzchar(trimws(as.character(x)))) "blank" else as.character(x)
      finding_index <- finding_index + 1L
      findings[[finding_index]] <- tibble(
        issue = "WRONG_CONTROL_VALUE", control_label = label,
        actual_control = display(have), expected_control = display(want),
        expected_franchise = expected$franchise, actual_franchise = actual$franchise,
        player = paste0(expected$player, " (", label, ")"),
        expected_amount = expected$amount, actual_amount = actual$penalty_amount,
        penalty_season = expected$penalty_season,
        expected_future_amount = expected$expected_future_amount,
        actual_future_amount = actual$future_penalty_amount,
        transaction_date = format_audit_datetime(expected$row_date),
        action = if (label == "Next-year penalty") "Review the next-year penalty formula and its input controls against the Curator calculation."
          else paste0("Set Contract Admin ", label, " to '", display(want), "'.", if (label == "CONTRACT") " Contract text alone does not change the sheet's penalty formula." else ""),
        stage = "SalAdj Curator controls -> Contract Admin formula", actual_system = "Contract Admin"
      )
    }

    for (j in seq_len(nrow(controls))) {
      field <- controls$field[[j]]
      if (identical(isTRUE(expected[[field]]), isTRUE(actual[[field]]))) next
      label <- controls$label[[j]]
      board_only <- label == "ACC" && isTRUE(expected$is_accelerated_declared) &&
        identical(expected$is_accelerated_csv, FALSE)
      direction <- if (isTRUE(expected[[field]])) "missing" else "unexpected"
      finding_index <- finding_index + 1L
      findings[[finding_index]] <- tibble(
        issue = "WRONG_CONTROL_FLAG",
        expected_franchise = expected$franchise,
        actual_franchise = actual$franchise,
        player = paste0(expected$player, " (", label, ")"),
        expected_amount = expected$amount,
        actual_amount = actual$penalty_amount,
        penalty_season = expected$penalty_season,
        expected_future_amount = expected$expected_future_amount,
        actual_future_amount = actual$future_penalty_amount,
        control_label = label,
        expected_control = if (isTRUE(expected[[field]])) "checked" else "unchecked",
        actual_control = if (isTRUE(actual[[field]])) "checked" else "unchecked",
        mfl_description = paste0(
          "Contract Admin ", label, " flag is ", direction,
          "; verify this control independently of the calculated penalty."
        ),
        transaction_date = format_audit_datetime(expected$row_date),
        mfl_entered_at = format_audit_datetime(actual$entered_at),
        board_only_acc = board_only,
        action = if (label == "(S)" && isTRUE(expected$is_suspended)) {
          "MFL marked the player suspended at release. Apply XII-D to both components, reconcile MFL, and check all affected cap snapshots."
        } else if (label == "(S)") {
          "Check the release-time MFL designation and any commissioner-approved misconduct relief before changing (S)."
        } else if (board_only) {
          board_acc_guidance(expected$franchise)
        } else if (isTRUE(expected[[field]])) {
          paste0("Mark ", label, " with x in Contract Admin and let its penalty formula recalculate.")
        } else {
          paste0("Remove the unexpected ", label, " mark in Contract Admin and let its penalty formula recalculate.")
        },
        stage = "SalAdj Curator controls -> Contract Admin formula",
        actual_system = "Contract Admin"
      )
    }

    expected_plus <- dplyr::coalesce(expected$plus_amount, 0)
    actual_plus <- dplyr::coalesce(actual$plus_amount, 0)
    if (abs(expected_plus - actual_plus) > tolerance) {
      finding_index <- finding_index + 1L
      findings[[finding_index]] <- tibble(
        issue = "WRONG_CONTROL_VALUE",
        control_label = "1.XX+",
        actual_control = if (is.na(actual$plus_raw) || !nzchar(actual$plus_raw)) "blank" else actual$plus_raw,
        expected_control = if (is.na(expected$plus_raw) || !nzchar(expected$plus_raw)) "blank" else expected$plus_raw,
        penalty_season = expected$penalty_season,
        actual_future_amount = actual$future_penalty_amount,
        expected_future_amount = expected$expected_future_amount,
        expected_franchise = expected$franchise,
        actual_franchise = actual$franchise,
        player = paste0(expected$player, " (1.XX+)"),
        expected_amount = expected$amount,
        actual_amount = actual$penalty_amount,
        mfl_description = paste0(
          "Contract Admin 1.XX+ is '", actual$plus_raw, "' but Curator has '",
          expected$plus_raw, "'."
        ),
        transaction_date = format_audit_datetime(expected$row_date),
        mfl_entered_at = format_audit_datetime(actual$entered_at),
        action = if (is.na(expected$plus_raw) || !nzchar(expected$plus_raw)) {
          "Clear the 1.XX+ cell in Contract Admin and let its penalty formulas recalculate."
        } else paste0("Set the 1.XX+ cell in Contract Admin to '", expected$plus_raw, "' and let its penalty formulas recalculate."),
        stage = "SalAdj Curator controls -> Contract Admin formula",
        actual_system = "Contract Admin"
      )
    }
  }

  bind_rows(findings)
}

build_historical_mfl_expectations <- function(sheet_entries, curator_entries, season, tolerance = 0.01) {
  if ("contract_type" %in% names(sheet_entries)) {
    sheet_entries <- sheet_entries[!(is_ng_rookie_contract(sheet_entries$contract_type) &
      !sheet_entries$is_br & !sheet_entries$is_trade_or_ib), ]
  }
  expected <- sheet_entries |>
    filter(!is.na(.data$penalty_amount)) |>
    transmute(
      expected_id = row_number(),
      source_sheet_id = .data$actual_id,
      franchise,
      player,
      player_team = "",
      amount = .data$penalty_amount,
      input_salary,
      row_date = parse_saladj_date(.data$entered_at, season),
      is_cash_trade = toupper(trimws(.data$player)) == "CASH TRADE"
    )
  used_sheet_ids <- integer()

  for (i in seq_len(nrow(curator_entries))) {
    curator <- curator_entries[i, ]
    candidates <- which(
      expected$franchise == curator$franchise &
        transaction_day(sheet_entries$entered_at[match(expected$source_sheet_id, sheet_entries$actual_id)]) == transaction_day(curator$row_date) &
        !(expected$source_sheet_id %in% used_sheet_ids) &
        vapply(
          expected$player,
          description_matches_expected,
          logical(1),
          player = curator$player,
          is_cash_trade = curator$is_cash_trade
        ) &
        !is.na(expected$input_salary) &
        abs(expected$input_salary - curator$salary_amount) <= tolerance
    )
    if (!length(candidates)) next
    chosen <- candidates[[1]]
    expected$amount[[chosen]] <- curator$amount
    expected$player[[chosen]] <- curator$player
    expected$player_team[[chosen]] <- curator$player_team
    expected$row_date[[chosen]] <- curator$row_date
    expected$is_cash_trade[[chosen]] <- curator$is_cash_trade
    used_sheet_ids <- c(used_sheet_ids, expected$source_sheet_id[[chosen]])
  }

  expected |>
    select(-.data$source_sheet_id, -.data$input_salary)
}

label_stage_findings <- function(findings, stage, actual_system) {
  if (!nrow(findings)) return(findings)
  findings |>
    mutate(
      stage = stage,
      actual_system = actual_system,
      issue = if_else(actual_system == "Contract Admin" & .data$issue == "WRONG_AMOUNT" &
                        is.na(.data$actual_amount), "INCOMPLETE_CONTRACT_SALARY", .data$issue),
      action = gsub("MFL adjustment", paste0(actual_system, " entry"), .data$action, fixed = TRUE)
    )
}

checker_list_label <- function(row) {
  if (identical(as.character(row$actual_system), "MFL")) return("MFL salary adjustments")
  if (grepl("Cap Rollover", as.character(row$stage), fixed = TRUE)) {
    return("Contract Admin Cap Rollover")
  }
  if (as.character(row$actual_system) %in% c("Contract Admin", "Contract Admin Sal Adj totals")) {
    nfc <- c("DAL", "NYG", "PHI", "WAS", "CHI", "DET", "GBP", "MIN",
             "ATL", "CAR", "NOS", "TBB", "ARI", "LAR", "SFO", "SEA")
    conference <- if (as.character(row$expected_franchise) %in% nfc) "NFC" else "AFC"
    return(paste(conference, "Sal Adj tab (Contract Admin Sheet)"))
  }
  as.character(row$actual_system)
}

checker_error_label <- function(issue, list_label) {
  label <- switch(
    as.character(issue),
    MISSING_ENTRY = "Missing entry in",
    AMBIGUOUS_CASH_MATCH = "Ambiguous cash-trade match in",
    SUSPECTED_NAME_MATCH = "Suspected typo match in",
    WRONG_FRANCHISE = "Incorrect franchise in",
    WRONG_AMOUNT = "Incorrect amount in",
    INCOMPLETE_FORMULA = "Incomplete formula in",
    WRONG_CONTROL_FLAG = "Incorrect control flag in",
    WRONG_CONTROL_VALUE = "Incorrect control value in",
    CAP_ROLLOVER_MISMATCH = "Incorrect value in",
    SALADJ_TOTAL_MISMATCH = "Incorrect current-season ADJ total in",
    PENDING_MFL_ENTRY = "Pending MFL entry from",
    "Discrepancy in"
  )
  paste(label, list_label)
}

checker_expected_label <- function(list_label) {
  if (identical(list_label, "MFL salary adjustments")) return("Expected MFL salary-adjustment entry")
  if (grepl(" Sal Adj tab ", list_label, fixed = TRUE)) return("Expected Sal Adj tab entry")
  paste0("Expected ", list_label, " entry")
}

checker_row_value <- function(row, name, default = "") {
  if (!name %in% names(row) || !length(row[[name]]) || is.na(row[[name]][[1]])) return(default)
  as.character(row[[name]][[1]])
}

board_acc_guidance <- function(team) {
  paste0("Check League Office for a newer receipt. If none exists and the window is open, ask ",
         team, " to submit Accelerate Cap Hit in League Office. A message-board post alone does not file it. ",
         "If the window has closed, refer it for review. Leave Contract Admin and MFL unchanged.")
}

format_checker_finding <- function(row) {
  if (identical(as.character(row$issue), "SALADJ_POSTING_REVIEW")) {
    return(paste0(row$expected_franchise, " | ", row$player, " | Drop ", row$transaction_date,
                  "\nRequired: ", row$action, "\n"))
  }
  list_label <- checker_list_label(row)
  if (as.character(row$actual_system) == "Contract Admin" &&
      as.character(row$issue) %in% c("INCOMPLETE_CONTRACT_SALARY", "WRONG_AMOUNT") &&
      is.na(row$actual_amount)) {
    contract <- paste(c(
      paste0("$", sprintf("%.2f", row$expected_amount)),
      if (nzchar(checker_row_value(row, "expected_years"))) paste0(row$expected_years, " yr"),
      checker_row_value(row, "expected_contract")
    )[nzchar(c(
      paste0("$", sprintf("%.2f", row$expected_amount)),
      if (nzchar(checker_row_value(row, "expected_years"))) paste0(row$expected_years, " yr"),
      checker_row_value(row, "expected_contract")
    ))], collapse = " / ")
    return(c(
      paste0("Error Type: Missing or unreadable contract salary in ", list_label), "",
      paste0("Entry: ", row$expected_franchise, " | ", checker_row_value(row, "mfl_description", row$player)),
      paste0("Contract salary: blank or unreadable; expected $", sprintf("%.2f", row$expected_amount)),
      paste0("Expected contract: ", contract), "",
      if (nzchar(checker_row_value(row, "transaction_date"))) paste0("Original transaction/drop: ", row$transaction_date), "",
      paste0("Required: Check the existing ", row$player, " row and enter or correct its contract salary."), ""
    ))
  }
  penalty_season <- checker_row_value(row, "penalty_season", as.character(get_current_season()))
  if (as.character(row$issue) %in% c("WRONG_CONTROL_FLAG", "WRONG_CONTROL_VALUE") &&
      nzchar(checker_row_value(row, "control_label"))) {
    next_season <- as.integer(penalty_season) + 1L
    show_amount <- function(value) {
      value <- suppressWarnings(as.numeric(value))
      if (!length(value) || is.na(value)) "not available" else paste0("$", sprintf("%.2f", value))
    }
    year_line <- function(year, actual, expected) {
      actual <- suppressWarnings(as.numeric(actual))
      expected <- suppressWarnings(as.numeric(expected))
      if (!is.na(actual) && !is.na(expected) && sprintf("%.2f", actual) == sprintf("%.2f", expected)) {
        paste0(year, " Sheet penalty: ", show_amount(actual), " (unchanged; matches expected).")
      } else paste0(year, " Sheet penalty: ", show_amount(actual), "; expected ", show_amount(expected))
    }
    if (missed_acc_control(row) && isTRUE(row$board_only_acc)) {
      return(c(
        paste0(row$expected_franchise, " | ", sub(" \\([^()]+\\)$", "", row$player),
               " — Message-board acceleration without a matching ACC flag in the latest export"),
        paste0("Dropped: ", row$transaction_date),
        paste0("If accepted, the penalties would change from ", show_amount(row$actual_amount),
               " to ", show_amount(row$expected_amount), " in ", penalty_season, " and from ",
               show_amount(row$actual_future_amount), " to ", show_amount(row$expected_future_amount),
               " in ", next_season, "."),
        board_acc_guidance(row$expected_franchise), ""
      ))
    }
    if (missed_acc_control(row)) {
      return(c(
        paste0(row$expected_franchise, " | ", sub(" \\([^()]+\\)$", "", row$player),
               " — ACC unchecked in ", list_label),
        paste0("Sheet penalties: ", penalty_season, " ", show_amount(row$actual_amount), " → ",
               show_amount(row$expected_amount), "; ", next_season, " ",
               show_amount(checker_row_value(row, "actual_future_amount")), " → ",
               show_amount(checker_row_value(row, "expected_future_amount")), "."),
        if (nzchar(checker_row_value(row, "related_mfl_description"))) paste0(
          "MFL: ", row$related_mfl_description, " | ", show_amount(row$actual_amount), " → ",
          show_amount(row$expected_amount), "."),
        if (nzchar(checker_row_value(row, "transaction_date"))) paste0(
          "Dropped: ", row$transaction_date,
          if (nzchar(checker_row_value(row, "related_mfl_entered_at")))
            paste0(" | MFL entered: ", row$related_mfl_entered_at)),
        paste0("Fix: Check ACC in Contract Admin.",
          if (nzchar(checker_row_value(row, "related_mfl_action"))) " Then update the MFL entry separately."),
        ""
      ))
    }
    return(c(
      paste0("Error Type: Incorrect ", row$control_label, " setting in ", list_label),
      paste0("Entry: ", row$expected_franchise, " | ", sub(" \\([^()]+\\)$", "", row$player)),
      paste0(row$control_label, " setting: ", row$actual_control, "; expected ", row$expected_control),
      "",
      year_line(penalty_season, row$actual_amount, row$expected_amount),
      year_line(next_season, checker_row_value(row, "actual_future_amount", NA_character_),
                checker_row_value(row, "expected_future_amount", NA_character_)),
      "",
      if (nzchar(checker_row_value(row, "related_mfl_description"))) paste0(
        "Affected ", penalty_season, " MFL entry: ", row$actual_franchise, " | ", row$related_mfl_description),
      if (nzchar(checker_row_value(row, "related_mfl_description"))) paste0(
        "MFL penalty: ", show_amount(row$actual_amount), "; expected ", show_amount(row$expected_amount)),
      "",
      if (nzchar(checker_row_value(row, "transaction_date"))) paste0("Original transaction/drop: ", row$transaction_date),
      if (nzchar(checker_row_value(row, "related_mfl_entered_at"))) paste0("MFL salary-adjustment entry date: ", row$related_mfl_entered_at),
      "",
      paste0("Required: ", if (row$issue == "WRONG_CONTROL_VALUE") {
        row$action
      } else if (row$expected_control == "unchecked") {
        paste0("Remove the ", row$control_label, " mark in Contract Admin and let both penalty cells recalculate.")
      } else paste0("Mark ", row$control_label, " in Contract Admin and let both penalty cells recalculate."),
        if (nzchar(checker_row_value(row, "related_mfl_action"))) {
          " Separately correct the MFL adjustment; Sheet changes do not automatically update MFL."
        } else ""),
      ""
    ))
  }
  is_total_issue <- as.character(row$issue) %in% c("SALADJ_TOTAL_MISMATCH", "PENDING_MFL_ENTRY", "OVERDUE_MFL_ENTRY")
  is_control_issue <- as.character(row$issue) %in% c("WRONG_CONTROL_FLAG", "WRONG_CONTROL_VALUE")
  amount_prefix <- if (is_control_issue) {
    paste0(penalty_season, " calculated penalty")
  } else if (is_total_issue) {
    "Total"
  } else if (grepl(" Sal Adj tab ", list_label, fixed = TRUE)) {
    "Contract"
  } else if (identical(list_label, "MFL salary adjustments")) {
    "Penalty/adjustment"
  } else {
    "Value"
  }
  expected_amount <- if (is.na(row$expected_amount)) {
    "Amount/formula pending"
  } else {
    paste0(amount_prefix, ": $", sprintf("%.2f", row$expected_amount))
  }
  player_team <- checker_row_value(row, "expected_player_team")
  player_pos <- checker_row_value(row, "expected_player_pos")
  player_identity <- if (is_total_issue) {
    ""
  } else if (grepl(" Sal Adj tab ", list_label, fixed = TRUE)) {
    as.character(row$player)
  } else {
    paste(c(row$player, player_team, player_pos)[nzchar(c(row$player, player_team, player_pos))], collapse = " ")
  }
  years <- suppressWarnings(as.numeric(checker_row_value(row, "expected_years", NA_character_)))
  contract <- checker_row_value(row, "expected_contract")
  contract_details <- if (!is_total_issue && grepl(" Sal Adj tab ", list_label, fixed = TRUE)) {
    c(if (!is.na(years)) paste0(format(years, trim = TRUE, scientific = FALSE), " yr"), contract)
  } else character()
  expected_financial <- paste(c(expected_amount, contract_details)[nzchar(c(expected_amount, contract_details))], collapse = " / ")
  expected_parts <- c(row$expected_franchise, player_identity, expected_financial)
  expected_parts <- expected_parts[!is.na(expected_parts) & nzchar(expected_parts)]
  actual_franchise <- checker_row_value(row, "actual_franchise")
  actual_amount <- suppressWarnings(as.numeric(checker_row_value(row, "actual_amount", NA_character_)))
  actual_description <- checker_row_value(row, "mfl_description")
  actual_identity <- if (identical(list_label, "MFL salary adjustments") && nzchar(actual_description)) {
    actual_description
  } else {
    player_identity
  }
  actual_financial <- paste(c(
    if (!is.na(actual_amount)) paste0(amount_prefix, ": $", sprintf("%.2f", actual_amount)),
    contract_details
  )[nzchar(c(
    if (!is.na(actual_amount)) paste0(amount_prefix, ": $", sprintf("%.2f", actual_amount)),
    contract_details
  ))], collapse = " / ")
  actual_parts <- c(
    actual_franchise,
    actual_identity,
    actual_financial
  )
  actual_parts <- actual_parts[!is.na(actual_parts) & nzchar(actual_parts)]
  actual_label <- if (is_total_issue) {
    "Contract Admin ADJ total"
  } else if (as.character(row$issue) == "SUSPECTED_NAME_MATCH") {
    paste0("Possible matching ", list_label, " entry")
  } else if (grepl(" Sal Adj tab ", list_label, fixed = TRUE)) {
    "Erroneous Sal Adj tab entry"
  } else {
    paste0("Erroneous ", list_label, " entry")
  }
  required_action <- if (as.character(row$issue) == "MISSING_ENTRY" &&
                         grepl(" Sal Adj tab ", list_label, fixed = TRUE)) {
    conference <- sub(" Sal Adj tab.*$", "", list_label)
    missing_contract <- paste(c(
      if (!is.na(row$expected_amount)) paste0("$", sprintf("%.2f", row$expected_amount)),
      contract_details
    )[nzchar(c(
      if (!is.na(row$expected_amount)) paste0("$", sprintf("%.2f", row$expected_amount)),
      contract_details
    ))], collapse = " / ")
    paste0(
      "Add ", row$expected_franchise, "'s ", row$player, " drop (", missing_contract,
      ") to the ", conference, " Sal Adj tab."
    )
  } else {
    as.character(row$action)
  }
  if (is_total_issue) {
    discrepancy_nature <- checker_row_value(row, "discrepancy_nature")
    sheet_tab <- checker_row_value(row, "sheet_tab")
    sheet_total_cell <- checker_row_value(row, "sheet_total_cell")
    sheet_entry_total <- suppressWarnings(as.numeric(checker_row_value(row, "sheet_entry_total", NA_character_)))
    mfl_entry_total <- suppressWarnings(as.numeric(checker_row_value(row, "mfl_entry_total", NA_character_)))
    total_difference <- suppressWarnings(as.numeric(checker_row_value(row, "total_difference", NA_character_)))
    accepted_split_delta <- suppressWarnings(as.numeric(checker_row_value(row, "accepted_split_delta", "0")))
    related_players <- checker_row_value(row, "related_entry_players")
    pending_entry_details <- checker_row_value(row, "pending_entry_details")
    direction <- if (!is.na(total_difference)) {
      paste0("$", sprintf("%.2f", abs(total_difference)), if (total_difference > 0) " too high" else " too low")
    } else {
      "difference unavailable"
    }
    source_detail <- if (discrepancy_nature %in% c("PENDING_MFL_ENTRY", "OVERDUE_MFL_ENTRY")) {
      c(
        paste0("Pending Contract Admin rows: ", pending_entry_details),
        paste0(
          "Explanation: The $", sprintf("%.2f", abs(total_difference)),
          " difference is fully explained by rows whose ENTD? field is not marked."
        )
      )
    } else if (identical(discrepancy_nature, "CONTRACT_ADMIN_TOTAL_FORMULA")) {
      c(
        paste0("Discrepancy isolated to: ", sheet_tab, "!", sheet_total_cell, " summary formula."),
        paste0(
          "Individual-entry comparison: Contract Admin ", season_from_total_player(row$player),
          " PEN rows total $", sprintf("%.2f", sheet_entry_total),
          "; MFL listed adjustments total $", sprintf("%.2f", mfl_entry_total),
          ". The individual entries match."
        ),
        paste0("Displayed-total difference: ", direction, ".")
      )
    } else if (identical(discrepancy_nature, "MFL_ROSTER_TOTAL")) {
      c(
        "Discrepancy isolated to: MFL roster-page summary total.",
        paste0(
          "Individual-entry comparison: Contract Admin rows and MFL listed adjustments both total $",
          sprintf("%.2f", mfl_entry_total), "."
        ),
        paste0("Displayed-total difference: ", direction, ".")
      )
    } else {
      c(
        if (nzchar(related_players)) paste0("Related entry findings: ", related_players, ".")
        else "The totals differ, but the checker could not isolate a player entry.",
        if (!is.na(sheet_entry_total) && !is.na(mfl_entry_total)) paste0(
          "Individual-entry totals: Contract Admin $", sprintf("%.2f", sheet_entry_total),
          "; MFL $", sprintf("%.2f", mfl_entry_total), "."
        ) else NULL
      )
    }
    return(c(
      if (identical(discrepancy_nature, "PENDING_MFL_ENTRY")) {
        paste0("Warning: Pending MFL entries from ", list_label)
      } else if (identical(discrepancy_nature, "OVERDUE_MFL_ENTRY")) {
        paste0("Error Type: MFL entries missing by official cap snapshot from ", list_label)
      } else {
        paste0("Error Type: ", checker_error_label(row$issue, list_label))
      },
      paste0("Contract Admin displayed total: ", row$expected_franchise, " | $", sprintf("%.2f", row$actual_amount)),
      paste0("MFL roster-page total: ", row$expected_franchise, " | $", sprintf("%.2f", row$expected_amount)),
      if (is.finite(accepted_split_delta) && accepted_split_delta != 0) paste0(
        "The comparison below excludes ", sprintf("$%+.2f", accepted_split_delta),
        " of accepted historical split differences."),
      source_detail,
      paste0("Required: ", required_action),
      ""
    ))
  }
  identical_display <- identical(paste(actual_parts, collapse = " | "), paste(expected_parts, collapse = " | "))
  c(
    paste0("Error Type: ", checker_error_label(row$issue, list_label)),
    if (identical_display) c(
      paste0("Entry: ", paste(actual_parts, collapse = " | ")),
      "The displayed amounts match; this finding concerns another entry detail.",
      if (nzchar(actual_description)) paste0("Details: ", actual_description) else "Details unavailable; review the source finding before changing this entry."
    ),
    if (!identical_display && nzchar(actual_franchise) && !is.na(actual_amount)) {
      paste0(actual_label, ": ", paste(actual_parts, collapse = " | "))
    } else NULL,
    if (identical_display) NULL else if (is_total_issue) {
      paste0("MFL roster-page Salary Adjustments total: ", paste(expected_parts, collapse = " | "))
    } else {
      paste0(checker_expected_label(list_label), ": ", paste(expected_parts, collapse = " | "))
    },
    if (!is.na(row$transaction_date) && nzchar(row$transaction_date)) paste0("Original transaction/drop: ", row$transaction_date) else NULL,
    if (identical(list_label, "MFL salary adjustments") &&
        !is.na(row$mfl_entered_at) && nzchar(row$mfl_entered_at)) {
      paste0("MFL salary-adjustment entry date: ", row$mfl_entered_at)
    } else NULL,
    if (nzchar(checker_row_value(row, "related_mfl_description"))) {
      paste0("Affected MFL entry: ", row$actual_franchise, " | ", row$related_mfl_description,
             " | Penalty/adjustment: $", sprintf("%.2f", row$actual_amount))
    } else NULL,
    if (nzchar(checker_row_value(row, "related_mfl_entered_at"))) {
      paste0("MFL salary-adjustment entry date: ", row$related_mfl_entered_at)
    } else NULL,
    paste0("Required: ", required_action,
           if (nzchar(checker_row_value(row, "related_mfl_action"))) {
             paste0(" Also correct the existing MFL entry: ", row$related_mfl_action,
                    " Removing the Sheet flag does not automatically update MFL.")
           } else ""),
    ""
  )
}

season_from_total_player <- function(player) {
  season <- stringr::str_extract(as.character(player), "[0-9]{4}")
  ifelse(is.na(season), "current-season", season)
}

# Group only presentation. The checker retains every finding and delivery key.
board_acc_summary <- function(report) {
  plain <- list(lines = character(), rest = report)
  if (!"board_only_acc" %in% names(report)) return(plain)
  ids <- which(report$board_only_acc %in% TRUE)
  ids <- Filter(function(i) missed_acc_control(report[i, ]), ids)
  if (!length(ids)) return(plain)
  player <- sub(" \\([^()]+\\)$", "", report$player)
  keys <- c("expected_franchise","actual_franchise","stage","transaction_date","penalty_season",
            "actual_amount","expected_amount","actual_future_amount","expected_future_amount")
  used <- ids
  items <- weeks <- character()
  money <- function(x) {
    n <- suppressWarnings(as.numeric(x))
    if (length(n) && is.finite(n)) sprintf("$%.2f", n) else "unknown"
  }
  for (i in ids) {
    row <- report[i, ]
    matches <- integer()
    if (all(keys %in% names(report)) && nzchar(checker_row_value(row,"transaction_date"))) {
      same <- player == player[i] & report$actual_system == "Contract Admin"
      for (key in keys) same <- same & report[[key]] == report[[key]][i]
      if (sum(same[ids], na.rm = TRUE) == 1L)
        matches <- which(same & report$issue == "WRONG_CONTROL_VALUE")
    }
    wk <- matches[report$control_label[matches] %in% "ACC WK"]
    future <- matches[report$control_label[matches] %in% "Next-year penalty"]
    week <- ""
    if (length(wk) == 1L) {
      week <- paste0(" · ACC WK ", report$actual_control[wk], " → ", report$expected_control[wk])
      used <- c(used, wk)
    }
    if (length(future) == 1L &&
        isTRUE(as.numeric(report$expected_control[future]) == as.numeric(row$expected_future_amount)) &&
        isTRUE(as.numeric(report$actual_control[future]) == as.numeric(row$actual_future_amount)))
      used <- c(used, future)
    year <- as.integer(checker_row_value(row,"penalty_season",as.character(get_current_season())))
    weeks <- c(weeks, week)
    items <- c(items, paste0(row$expected_franchise, " · ", player[i]),
      paste0("Dropped ", row$transaction_date),
      paste0(year, " ", money(row$actual_amount), " → ", money(row$expected_amount),
             "   |   ", year+1L, " ", money(row$actual_future_amount), " → ", money(row$expected_future_amount)), "")
  }
  team <- if (length(unique(report$expected_franchise[ids])) == 1L) report$expected_franchise[ids[1]] else "each affected GM"
  shared <- length(unique(weeks)) == 1L
  if (!shared) {
    titles <- seq(1L, length(items), by = 4L)
    items[titles] <- paste0(items[titles], weeks)
  }
  list(lines = c("Check League Office for a newer receipt. The latest export has no matching ACC flag.",
    "A message-board post alone does not file an acceleration. Leave Contract Admin and MFL unchanged pending verification.",
    "", paste0("Current → if accepted", if (shared) weeks[1] else ""), "", items,
    paste0("If there is no receipt and the window is open, ask ", team, " to submit Accelerate Cap Hit in League Office."),
    "If the window has closed without a receipt, refer the request for review.", ""),
    rest = report[setdiff(seq_len(nrow(report)), used), , drop = FALSE])
}

build_checker_email_body <- function(error_report) {
  board <- board_acc_summary(error_report)
  error_report <- board$rest
  if (!nrow(error_report) && length(board$lines))
    return(paste(c(board$lines, "No entries were changed."), collapse = "\n"))
  error_report <- group_control_flag_consequences(error_report)
  lines <- unlist(lapply(seq_len(nrow(error_report)), function(i) {
    format_checker_finding(error_report[i, ])
  }))
  only_pending <- nrow(error_report) > 0L && all(error_report$issue == "PENDING_MFL_ENTRY")
  has_pending <- any(error_report$issue == "PENDING_MFL_ENTRY")
  intro <- if (length(board$lines)) {
    c(board$lines, "Other findings")
  } else if (only_pending) {
    paste0(
      "The Commissioner Error Checker found salary adjustments awaiting MFL entry ",
      "before the next official cap snapshot."
    )
  } else if (nrow(error_report) > 0L && all(error_report$issue == "INCOMPLETE_CONTRACT_SALARY")) {
    "The Commissioner Error Checker found an incomplete salary-adjustment entry."
  } else if (has_pending) {
    "The Commissioner Error Checker found salary-adjustment items requiring review."
  } else {
    "The Commissioner Error Checker found salary-adjustment discrepancies."
  }
  paste(c(
    intro,
    "",
    lines,
    "This checker is read-only. No Contract Admin or MFL entries were changed automatically."
  ), collapse = "\n")
}

missed_acc_control <- function(row) {
  checker_row_value(row, "issue") == "WRONG_CONTROL_FLAG" &&
    checker_row_value(row, "actual_system") == "Contract Admin" &&
    checker_row_value(row, "control_label") == "ACC" &&
    checker_row_value(row, "actual_control") == "unchecked" &&
    checker_row_value(row, "expected_control") == "checked"
}

acc_next_year_consequences <- function(report, tolerance) {
  keys <- c("expected_franchise", "actual_franchise", "transaction_date", "penalty_season", "stage")
  player <- sub(" \\([^()]+\\)$", "", report$player)
  amount <- function(row, column) suppressWarnings(as.numeric(checker_row_value(row, column, NA_character_)))
  close <- function(a, b) isTRUE(abs(a - b) <= tolerance)
  candidate_ids <- which(report$issue == "WRONG_CONTROL_VALUE" & report$actual_system == "Contract Admin" &
    report$control_label == "Next-year penalty")
  consumed <- integer()
  for (i in seq_len(nrow(report))) {
    acc <- report[i, , drop = FALSE]
    if (!missed_acc_control(acc) || !nzchar(checker_row_value(acc, "transaction_date"))) next
    actual <- amount(acc, "actual_amount")
    future <- amount(acc, "actual_future_amount")
    expected <- amount(acc, "expected_amount")
    if (!isTRUE(future > tolerance) || !close(actual + future, expected) ||
        !close(amount(acc, "expected_future_amount"), 0)) next
    matches <- Filter(function(j) {
      other <- report[j, , drop = FALSE]
      isTRUE(player[[i]] == player[[j]]) &&
        all(vapply(keys, function(key) checker_row_value(acc, key) == checker_row_value(other, key), logical(1))) &&
        close(amount(other, "actual_amount"), actual) && close(amount(other, "expected_amount"), expected) &&
        close(amount(other, "actual_future_amount"), future) && close(amount(other, "expected_future_amount"), 0) &&
        close(amount(other, "actual_control"), future) && close(amount(other, "expected_control"), 0)
    }, setdiff(candidate_ids, consumed))
    if (length(matches) == 1L) consumed <- c(consumed, matches)
  }
  consumed
}

group_control_flag_consequences <- function(report, tolerance = 0.01) {
  if (!nrow(report)) return(report)
  if ("control_label" %in% names(report)) {
    duplicate <- acc_next_year_consequences(report, tolerance)
    report <- report[setdiff(seq_len(nrow(report)), duplicate), , drop = FALSE]
  }
  for (column in c("related_mfl_description", "related_mfl_entered_at", "related_mfl_action")) {
    if (!column %in% names(report)) report[[column]] <- ""
  }
  consumed <- integer()
  for (i in which(report$issue %in% c("WRONG_CONTROL_FLAG", "WRONG_CONTROL_VALUE"))) {
    player <- sub(" \\([^()]+\\)$", "", report$player[[i]])
    candidates <- which(
      report$issue == "WRONG_AMOUNT" & report$actual_system == "MFL" &
        report$expected_franchise == report$expected_franchise[[i]] &
        report$actual_franchise == report$actual_franchise[[i]] &
        report$player == player &
        nzchar(report$transaction_date[[i]]) &
        report$transaction_date == report$transaction_date[[i]] &
        abs(report$expected_amount - report$expected_amount[[i]]) <= tolerance &
        abs(report$actual_amount - report$actual_amount[[i]]) <= tolerance
    )
    candidates <- setdiff(candidates, consumed)
    if (length(candidates) != 1L) next
    j <- candidates[[1]]
    report$related_mfl_description[[i]] <- report$mfl_description[[j]]
    report$related_mfl_entered_at[[i]] <- report$mfl_entered_at[[j]]
    report$related_mfl_action[[i]] <- report$action[[j]]
    consumed <- c(consumed, j)
  }
  report[setdiff(seq_len(nrow(report)), consumed), , drop = FALSE]
}

audit_cap_rollover_sheet <- function(season, tolerance = 0.01) {
  credentials <- get_google_service_account_path()
  if (!nzchar(credentials) || !requireNamespace("googlesheets4", quietly = TRUE)) {
    return(tibble())
  }

  sheet_id <- Sys.getenv(
    "CONTRACT_ADMIN_SHEET_ID",
    unset = "1Pyw8qVfiBlXNuX0lW0LdjRnBiijfbo2BXHfZMWwLLaw"
  )
  summary_dir <- file.path("data", "cap_accounting", as.character(season), "summaries")
  files <- list.files(summary_dir, pattern = paste0("^", season, "w[0-9]+_ADLsalarycapsummary\\.csv$"), full.names = TRUE)
  if (!length(files)) return(tibble())

  googlesheets4::gs4_auth(path = credentials)
  sheet <- googlesheets4::read_sheet(
    ss = sheet_id, sheet = "Cap Rollover", range = "A1:HC34",
    col_names = FALSE, col_types = "c", .name_repair = "minimal"
  )
  sheet <- as.data.frame(sheet, stringsAsFactors = FALSE)
  teams <- trimws(as.character(sheet[3:34, 1]))
  findings <- list()

  for (file in files) {
    week <- suppressWarnings(as.integer(sub(paste0("^.*", season, "w([0-9]+)_.*$"), "\\1", file)))
    if (is.na(week)) next
    summary <- readr::read_csv(file, show_col_types = FALSE)
    prefix <- paste0("W", week, "_")
    cols <- paste0(prefix, c("A", "IR", "S", "TE", "Yrs", "Ill?", "Paid", "Vac$", "RostSal", "Adj"))
    if (!all(c("FRANCHISE", cols) %in% names(summary))) next
    start_col <- 2L + (week - 1L) * 12L
    end_col <- start_col + 9L
    if (end_col > ncol(sheet)) next

    for (i in seq_len(nrow(summary))) {
      sheet_row <- match(trimws(summary$FRANCHISE[[i]]), teams) + 2L
      if (is.na(sheet_row)) next
      expected_values <- as.character(unlist(summary[i, cols], use.names = FALSE))
      actual_values <- as.character(unlist(sheet[sheet_row, start_col:end_col], use.names = FALSE))
      numeric_positions <- setdiff(seq_along(cols), 6L)
      numeric_bad <- vapply(numeric_positions, function(j) {
        expected <- parse_amount(expected_values[[j]])
        actual <- parse_amount(actual_values[[j]])
        (is.na(expected) != is.na(actual)) || (!is.na(expected) && abs(expected - actual) > tolerance)
      }, logical(1))
      text_bad <- !identical(trimws(expected_values[[6]]), trimws(actual_values[[6]]))
      bad <- c(numeric_positions[numeric_bad], if (text_bad) 6L else integer())
      for (j in bad) {
        findings[[length(findings) + 1L]] <- tibble(
          issue = "CAP_ROLLOVER_MISMATCH",
          expected_franchise = trimws(summary$FRANCHISE[[i]]),
          actual_franchise = trimws(summary$FRANCHISE[[i]]),
          player = paste0("Week ", week, " ", sub(prefix, "", cols[[j]], fixed = TRUE)),
          expected_amount = parse_amount(expected_values[[j]]),
          actual_amount = parse_amount(actual_values[[j]]),
          mfl_description = paste0("Sheet value: ", actual_values[[j]]),
          transaction_date = "",
          mfl_entered_at = "",
          action = paste0("Restore Cap Rollover from ", basename(file), "."),
          stage = "Official snapshot CSV -> Contract Admin Cap Rollover",
          actual_system = "Contract Admin"
        )
      }
    }
  }
  bind_rows(findings)
}

season <- suppressWarnings(as.integer(arg_value("season", Sys.getenv("CURRENT_SEASON", unset = get_current_season()))))
saladj_csv <- arg_value("saladj-csv", file.path("data", "SalAdjCurator_latest.csv"))
output_csv <- arg_value("output", file.path("data", "saladj_reconciliation.csv"))
error_output_csv <- arg_value("error-output", file.path("data", "commissioner_error_checker.csv"))
tolerance <- suppressWarnings(as.numeric(arg_value("tolerance", "0.01")))
fail_on_mismatch <- arg_flag("fail-on-mismatch") ||
  tolower(Sys.getenv("ADL_SALADJ_RECONCILE_FAIL_ON_MISMATCH", unset = "false")) %in% c("1", "true", "yes")
send_email <- arg_flag("send-email")
email_to <- trimws(arg_value("to", ""))
issued_csv <- arg_value("issued-ledger", file.path("data", "commissioner_error_checker_issued.csv"))
render_error_csv <- arg_value("render-error-csv", "")
render_output <- arg_value(
  "render-output",
  file.path("data", "commissioner_alerts", "email_outbox_commissioner_error_checker.txt")
)

if (arg_flag("self-test-name-matching")) {
  stopifnot(
    identical(round_saladj_cents(c(16.06499999, 16.065, 16.06500001, -16.065, 0, NA_real_)),
              c(16.06, 16.07, 16.07, -16.07, 0, NA_real_)),
    derive_saladj_penalty_amount(10.71, 4, FALSE, FALSE, FALSE, FALSE, FALSE, TRUE, NA_real_) == 16.07,
    derive_saladj_penalty_amount(-16.065, 1, FALSE, TRUE, FALSE, FALSE, FALSE, FALSE, NA_real_) == -16.07,
    derive_future_saladj_penalty(10.75, 2, FALSE, FALSE, FALSE, TRUE, FALSE, FALSE, NA_real_) == 1.61,
    derive_future_saladj_penalty(10.71, 4, FALSE, FALSE, FALSE, FALSE, FALSE, TRUE, NA_real_) == 0
  )
  atl_expected <- tibble(franchise = c("ATL", "WAS"), player = "Cash Trade",
    amount = c(3.65, -3.65), is_cash_trade = TRUE,
    row_date = parse_saladj_date(rep("5/3/2026 08:32:29", 2), 2026))
  atl_actual <- tibble(actual_id = 1:3, franchise = c("ATL", "WAS", "ATL"),
    amount = c(3.65, -3.65, 3.64),
    description = c(rep("ATL sends WAS $3.65 cash trade 5/3/26", 2),
                    "D. Greenlaw - 1 yr at $6.06 mil dropped 9/30/26"),
    entered_at = c("5/4/2026", "5/4/2026", "10/8/2026"))
  atl_check <- function(actual = atl_actual) build_commissioner_error_report(
    atl_expected, actual, latest_snapshot_time = as.POSIXct("2026-11-10", tz = "UTC"))
  stopifnot(nrow(atl_check()) == 0L)
  # Preserve the legacy MFL amount/franchise matching without wording gates.
  exact_penalty <- atl_actual; exact_penalty$amount[3] <- 3.65
  stopifnot(nrow(atl_check(exact_penalty)) == 0L)
  missing_cash <- atl_check(atl_actual[2, ])
  stopifnot(identical(missing_cash$issue, "MISSING_ENTRY"),
            identical(missing_cash$expected_franchise, "ATL"))
  duplicate_cash <- atl_actual[1, ]; duplicate_cash$actual_id <- 4L
  stopifnot(nrow(atl_check(bind_rows(atl_actual, duplicate_cash))) == 0L)
  historical_expected <- tibble(
    franchise = c("BAL", "LVR", "BAL", "DEN", "DEN", "KCC", "KCC", "NOS", "WAS", "NOS", "NYG"),
    player = "Cash Trade", amount = c(1, -1, -6, 6, 6.2, -6.2, 7.2, 8.6, -8.6, 3.6, -3.6),
    is_cash_trade = TRUE, row_date = as.POSIXct("2026-09-01", tz = "UTC"))
  historical_actual <- tibble(actual_id = 1:11, franchise = historical_expected$franchise,
    amount = historical_expected$amount, entered_at = "9/2/2026",
    description = c(rep("BAL sends LVR $1 mil - 4/21/26", 2),
      rep("DEN gives BAL $6 in trade 8/1", 2), rep("DEN sends KCC $6.2 in trade 8/1/26", 2),
      "KCC sends $7.2 to IND in a trade 8/13", rep("NOS sends WAS $8.6 mil - trade 8/26/26", 2),
      rep("NOS sends NYG $3.6 mil - trade 9/1/26", 2)))
  stopifnot(nrow(build_commissioner_error_report(historical_expected, historical_actual,
    latest_snapshot_time = as.POSIXct("2026-11-10", tz = "UTC"))) == 0L)
  correction_expected <- tibble(franchise = c("WAS", "NOS"), player = "Cash Trade",
    amount = c(0.05, -0.05), is_cash_trade = TRUE, is_br = FALSE,
    row_date = parse_saladj_date(rep("8/26/2026 08:41:41", 2), 2026))
  correction_actual <- tibble(actual_id = 1:2, franchise = c("WAS", "NOS"),
    amount = c(0.05, -0.05), description = "Cash Trade", entered_at = "10/14/2026",
    transaction_day = as.Date("2026-10-14"), is_br = FALSE)
  correction_check <- function(actual = correction_actual, expected = correction_expected) {
    build_commissioner_error_report(expected, actual,
      latest_snapshot_time = as.POSIXct("2026-11-09", tz = "UTC"))
  }
  stopifnot(nrow(correction_check()) == 0L)
  bad <- correction_actual; bad$description[1] <- "C. Kmet"
  stopifnot(nrow(correction_check(bad)) == 1L)
  bad <- correction_actual; bad$is_br[1] <- TRUE
  stopifnot(nrow(correction_check(bad)) == 1L)
  bad <- correction_actual; bad$amount[1] <- -0.05
  stopifnot(nrow(correction_check(bad)) == 1L)
  bad <- correction_actual; bad$franchise[1] <- "PHI"
  stopifnot(nrow(correction_check(bad)) == 1L)
  bad <- correction_actual; bad$transaction_day[1] <- as.Date("2026-10-15")
  stopifnot(nrow(correction_check(bad)) == 1L)
  bad <- correction_actual; bad$transaction_day[1] <- as.Date("2026-08-26")
  stopifnot(nrow(correction_check(bad)) == 1L)
  duplicate <- correction_actual[1, ]; duplicate$actual_id <- 3L
  stopifnot(nrow(correction_check(bind_rows(correction_actual, duplicate))) == 1L)
  unapproved <- correction_expected; unapproved$row_date <- unapproved$row_date + 86400
  stopifnot(nrow(correction_check(expected = unapproved)) == 2L)
  other_season <- correction_expected; other_season$row_date <- parse_saladj_date(rep("8/26/2025", 2), 2025)
  stopifnot(nrow(correction_check(expected = other_season)) == 2L)
  stopifnot(nrow(correction_check(expected = bind_rows(correction_expected, correction_expected[1, ]))) == 1L)
  regular <- correction_expected; regular$amount <- c(-8.6, 8.6)
  regular_actual <- correction_actual; regular_actual$amount <- regular$amount
  regular_actual$transaction_day <- as.Date("2026-08-26")
  stopifnot(nrow(correction_check(regular_actual, regular)) == 0L)
  incomplete_salary_test <- tibble(
    issue = "WRONG_AMOUNT", expected_franchise = "CHI", actual_franchise = "CHI",
    player = "Terry McLaurin", expected_amount = 22.8, actual_amount = NA_real_,
    mfl_description = "T. McLaurin", transaction_date = "Oct 24, 2026 at 11:30:11 PM ET",
    action = "Change the MFL adjustment to $22.80.", expected_years = 2, expected_contract = "2026 B/R"
  ) |> label_stage_findings("SalAdj Curator -> Contract Admin Sal Adj", "Contract Admin")
  incomplete_body <- build_checker_email_body(incomplete_salary_test)
  stopifnot(
    incomplete_salary_test$issue == "INCOMPLETE_CONTRACT_SALARY",
    grepl("Contract salary: blank or unreadable; expected $22.80", incomplete_body, fixed = TRUE),
    grepl("Expected contract: $22.80 / 2 yr / 2026 B/R", incomplete_body, fixed = TRUE),
    grepl("Required: Check the existing Terry McLaurin row and enter or correct its contract salary.", incomplete_body, fixed = TRUE),
    !grepl("Verify the years|duplicate|does not establish|not the cap penalty", incomplete_body)
  )
  declaration_test <- tibble(franchise = "NYG", declared_at = "Oct 21, 2026", body = "if still possible, please apply to sutton")
  stopifnot(
    acceleration_matches_player("Bo Nix", 3, 2, "Accelerate Bo", first_name_unique = TRUE),
    acceleration_matches_player("Nix, Bo", 3, 2, "Accelerate Nix", surname_unique = TRUE),
    !acceleration_matches_player("Bo Nix", 3, 2, "Accelerate Bo"),
    !acceleration_matches_player("Bo Nix", 3, 2, "please apply to Nix"),
    acceleration_matches_player("Bo Nix", 3, 2, "B. Nix please"),
    !acceleration_matches_player("Bo Nix", 3, 2, "Accelerate Nixon", surname_unique = TRUE)
  )
  stopifnot(
    row_has_acceleration_declaration("NYG", "Courtland Sutton", 24.97, 3, declaration_test, surname_unique = TRUE),
    !row_has_acceleration_declaration("NYG", "Courtland Sutton", 24.97, 3, declaration_test, surname_unique = FALSE),
    !row_has_acceleration_declaration("CLE", "Courtland Sutton", 24.97, 3, declaration_test, surname_unique = TRUE),
    !acceleration_matches_player("Courtland Sutton", 24.97, 3, "apply to another player", surname_unique = TRUE)
  )
  if (arg_flag("self-test-live-accelerations")) {
    response <- httr::GET("https://www46.myfantasyleague.com/2026/mb/topic_show.pl?bid=202660206&tid=6728505", httr::timeout(30))
    httr::stop_for_status(response)
    franchise_test <- tibble(franchise = "NYG", label_abbrev = "NYG", label_name = "NEW YORK GIANTS")
    declaration_test <- parse_acceleration_posts(xml2::read_html(httr::content(response, as = "text", encoding = "UTF-8")), franchise_test)
    stopifnot(any(grepl("apply to sutton", declaration_test$body, fixed = TRUE)))
    print(declaration_test)
  }
  expected_acc_test <- saladj_expected_by_franchise("data/SalAdjCurator_latest.csv", season = 2026L,
                                                 accelerations = declaration_test, return_entries = TRUE)
  drops <- tibble(franchise = c("PHI", "PHI", "NYG"), player = "Malcolm Koonce",
                  amount = 2.2, is_br = FALSE, is_cash_trade = FALSE,
                  row_date = parse_saladj_date(c("11/3/2026", "11/12/2026", "11/20/2026"), 2026))
  rows <- tibble(actual_id = 1:4, franchise = c("CAR", "NYG", "PHI", "PHI"), amount = 2.2,
                 description = "M. Koonce", is_br = c(TRUE, FALSE, FALSE, FALSE),
                 entered_at = c("11/16/2025", "11/20/26", "11/12/2026", "11/03/2026"),
                 transaction_day = transaction_day(entered_at))
  stopifnot(nrow(build_commissioner_error_report(drops, rows)) == 0L)
  cutoff <- parse_saladj_date("11/30/2026", 2026)
  missing <- build_commissioner_error_report(drops, rows[-4, ], latest_snapshot_time = cutoff)
  stopifnot(identical(missing$issue, "MISSING_ENTRY"), missing$expected_franchise == "PHI")
  rows$franchise[4] <- "DAL"
  wrong <- build_commissioner_error_report(drops, rows, latest_snapshot_time = cutoff)
  stopifnot(identical(wrong$issue, "WRONG_FRANCHISE"), wrong$actual_franchise == "DAL")
  rows$is_br[4] <- TRUE
  stopifnot(identical(build_commissioner_error_report(drops, rows, latest_snapshot_time = cutoff)$issue, "MISSING_ENTRY"))
  sutton_test <- expected_acc_test |> filter(.data$franchise == "NYG", .data$player == "Courtland Sutton")
  stopifnot(nrow(sutton_test) == 1L, sutton_test$is_accelerated_declared, sutton_test$is_accelerated,
            sutton_test$amount == 29.96, sutton_test$expected_future_amount == 0)
  sutton_sheet_test <- sutton_test |>
    mutate(description = "C. Sutton", input_salary = 24.97, penalty_amount = 29.96,
           future_penalty_amount = 0, entered_at = "10/20/2026")
  stopifnot(nrow(audit_contract_admin_control_fields(sutton_test, sutton_sheet_test)) == 0L)
  contract_test <- sutton_test
  contract_test$contract_type <- "2023 3.18^"
  sheet_contract_test <- sutton_sheet_test
  sheet_contract_test$contract_type <- "2023 3.18"
  sheet_contract_test$input_years <- contract_test$years_amount
  differences <- audit_contract_admin_control_fields(contract_test, sheet_contract_test)
  stopifnot("RVSD?" %in% differences$control_label)
  differences <- differences |> filter(control_label == "CONTRACT")
  stopifnot(nrow(differences) == 1L, differences$control_label == "CONTRACT",
    differences$actual_control == "2023 3.18", differences$expected_control == "2023 3.18^")
  stopifnot(any(grepl("2023 3.18\\^", format_checker_finding(differences))))
  sheet_contract_test$contract_type <- " 2023   3.18^ "
  stopifnot(identical(audit_contract_admin_control_fields(contract_test, sheet_contract_test)$control_label, "RVSD?"))
  contract_test$contract_type <- "2023 2.18^"
  sheet_contract_test$contract_type <- "2023 2.18^"
  sheet_contract_test$input_years <- 4
  sheet_contract_test$future_penalty_amount <- 10
  differences <- audit_contract_admin_control_fields(contract_test, sheet_contract_test)
  stopifnot(setequal(differences$control_label, c("YEARS", "Next-year penalty")))
  sheet_contract_test$input_salary <- 30
  stopifnot("SALARY" %in% audit_contract_admin_control_fields(contract_test, sheet_contract_test)$control_label)
  stopifnot(identical(audit_contract_admin_control_fields(contract_test, bind_rows(sheet_contract_test, sheet_contract_test))$control_label, "Row matching"))
  sheet_contract_test$input_salary <- contract_test$salary_amount
  sheet_contract_test$input_years <- contract_test$years_amount
  contract_test$expected_future_amount <- 0.61
  sheet_contract_test$future_penalty_amount <- 0.62
  stopifnot(nrow(audit_contract_admin_control_fields(contract_test, sheet_contract_test)) == 0L)
  extra_row <- sheet_contract_test
  extra_row$input_salary <- 50
  stopifnot(nrow(audit_contract_admin_control_fields(contract_test, bind_rows(sheet_contract_test, extra_row))) == 0L)
  cash_test <- contract_test
  cash_test$is_cash_trade <- TRUE
  cash_test$player <- "Cash Trade"
  cash_test$salary_amount <- 0.05
  stopifnot(nrow(audit_contract_admin_control_fields(cash_test, sheet_contract_test)) == 0L)
  legette <- contract_test |>
    mutate(franchise = "HOU", player = "Xavier Legette", contract_type = "2024 1.XX",
           row_date = as.POSIXct("2026-09-07 11:13:49", tz = "America/New_York"),
           salary_amount = 2.57, years_amount = 2, amount = 2.57, expected_future_amount = 2.83,
           is_fg = TRUE, is_accelerated = FALSE)
  legette_sheet <- sheet_contract_test |>
    mutate(franchise = "HOU", description = "Xavier Legette", contract_type = "2024 1.XX",
           entered_at = "9/7/2026", input_salary = 2.57, input_years = 2,
           penalty_amount = 2.70, future_penalty_amount = 2.70, is_fg = TRUE, is_accelerated = FALSE)
  split_findings <- function(entry = legette, sheet = legette_sheet) {
    audit_contract_admin_control_fields(entry, sheet)[["control_label"]]
  }
  stopifnot(!"Next-year penalty" %in% split_findings())
  hous_totals <- tibble(franchise = "HOU", sheet_saladj_total = 2.70,
                       sheet_tab = "AFC Sal Adj", sheet_total_cell = "V4")
  hous_roster <- tibble(franchise = "HOU", mfl_roster_saladj_total = 2.57)
  legette_sheet$actual_id <- 1L
  legette_sheet$is_entered <- TRUE
  legette_sheet$sheet_tab <- "AFC Sal Adj"
  legette_sheet$sheet_row <- 9L
  legette_mfl <- tibble(actual_id = 1L, franchise = "HOU", amount = 2.57,
                        description = "X. Legette - 2 yrs at $2.57 mil dropped 9/7/26 - 2024 1.15")
  accepted <- accepted_historical_fg_deltas(legette, legette_sheet, legette_mfl)
  stopifnot(nrow(accepted) == 1L, accepted$delta == 0.13,
    nrow(audit_saladj_total_parity(hous_totals, hous_roster, 2026, legette_sheet, legette_mfl,
                                  accepted_splits = accepted)) == 0L,
    nrow(accepted_historical_fg_deltas(legette, legette_sheet, mutate(legette_mfl, amount = 2.58))) == 0L,
    nrow(accepted_historical_fg_deltas(legette, mutate(legette_sheet, is_entered = FALSE), legette_mfl)) == 0L,
    nrow(accepted_historical_fg_deltas(legette, legette_sheet, bind_rows(legette_mfl, legette_mfl))) == 0L,
    nrow(accepted_historical_fg_deltas(legette, legette_sheet,
      mutate(legette_mfl, description = sub("9/7/26", "9/8/26", description, fixed = TRUE)))) == 0L)
  other_hou <- mutate(legette_sheet, actual_id = actual_id + 1L, player = "Other Houston Player", penalty_amount = 1)
  remaining_hou <- audit_saladj_total_parity(
    mutate(hous_totals, sheet_saladj_total = 3.70), hous_roster, 2026,
    bind_rows(legette_sheet, other_hou), legette_mfl, accepted_splits = accepted,
    entry_findings = tibble(expected_franchise = "HOU", actual_franchise = "HOU", player = "Other Houston Player")
  )
  stopifnot(remaining_hou$issue == "SALADJ_TOTAL_MISMATCH", remaining_hou$total_difference == 1,
            remaining_hou$actual_amount == 3.70, remaining_hou$expected_amount == 2.57,
            any(grepl("Related entry findings: Other Houston Player", format_checker_finding(remaining_hou), fixed = TRUE)))
  stopifnot("Next-year penalty" %in% split_findings(sheet = mutate(legette_sheet, penalty_amount = 2.69)))
  stopifnot("Next-year penalty" %in% split_findings(entry = mutate(legette, is_accelerated = TRUE)))
  stopifnot("YEARS" %in% split_findings(sheet = mutate(legette_sheet, input_years = 3)))
  cutoff <- as.POSIXct("2026-11-26 11:30:33", tz = "America/New_York")
  stopifnot("Next-year penalty" %in% split_findings(mutate(legette, row_date = cutoff),
                                                    mutate(legette_sheet, entered_at = "11/26/2026")))
  sutton_mfl_test <- tibble(actual_id = 1L, franchise = "NYG", amount = 29.96,
                           description = "C. Sutton - 3 yrs at $24.97 mil dropped 10/20/26 - accelerated",
                           entered_at = "Oct 23, 2026 at 11:59:06 AM ET")
  stopifnot(nrow(build_commissioner_error_report(sutton_test, sutton_mfl_test)) == 0L)
  message("Sutton declaration regression passed: expected 2026 PEN $29.96; 2027 PEN $0.00; ACC checked.")
  control_pair <- tibble(
    issue = c("WRONG_CONTROL_FLAG", "WRONG_AMOUNT"),
    expected_franchise = "NYG", actual_franchise = "NYG",
    player = c("Courtland Sutton (ACC)", "Courtland Sutton"),
    expected_amount = 14.98, actual_amount = 29.96,
    transaction_date = "Oct 20, 2026 at 10:46:12 AM ET",
    mfl_entered_at = c("", "Oct 23, 2026 at 11:59:06 AM ET"),
    mfl_description = c("ACC flag is unexpected", "C. Sutton - accelerated"),
    actual_system = c("Contract Admin", "MFL"),
    stage = c("Curator controls -> Contract Admin", "Contract Admin -> MFL"),
    action = c("Remove the unexpected ACC mark.", "Change the MFL entry to $14.98.")
  )
  grouped_pair <- group_control_flag_consequences(control_pair)
  grouped_body <- build_checker_email_body(control_pair)
  stopifnot(
    nrow(grouped_pair) == 1L,
    grepl("MFL salary-adjustment entry date: Oct 23, 2026 at 11:59:06 AM ET", grouped_body, fixed = TRUE),
    grepl("Change the MFL entry to $14.98.", grouped_body, fixed = TRUE),
    !grepl("Error Type: Incorrect amount in MFL", grouped_body, fixed = TRUE)
  )
  missed_acc_report <- tibble(
    issue = c("WRONG_CONTROL_VALUE", "WRONG_CONTROL_FLAG", "WRONG_AMOUNT"),
    actual_system = c("Contract Admin", "Contract Admin", "MFL"),
    stage = c(rep("SalAdj Curator controls -> Contract Admin formula", 2), "Contract Admin -> MFL"),
    expected_franchise = "PHI", actual_franchise = "PHI",
    player = c("Jake Ferguson (Next-year penalty)", "Jake Ferguson (ACC)", "Jake Ferguson"),
    control_label = c("Next-year penalty", "ACC", NA_character_),
    actual_control = c("1.56", "unchecked", NA_character_), expected_control = c("0", "checked", NA_character_),
    penalty_season = 2026L, actual_amount = 3.12, expected_amount = 4.68,
    actual_future_amount = c(1.56, 1.56, NA_real_), expected_future_amount = c(0, 0, NA_real_),
    transaction_date = "Dec 7, 2026 at 12:14:45 PM ET",
    mfl_entered_at = c("", "", "Dec 7, 2026 at 4:37:59 PM ET"),
    mfl_description = c("", "", "PHI release in MFL"), action = c("", "", "Correct MFL amount.")
  )
  missed_acc <- group_control_flag_consequences(missed_acc_report)
  stopifnot(nrow(missed_acc) == 1L, missed_acc$control_label == "ACC")
  stopifnot(identical(group_control_flag_consequences(missed_acc), missed_acc))
  compact <- paste(format_checker_finding(missed_acc), collapse = "\n")
  stopifnot(
    grepl("Jake Ferguson — ACC unchecked", compact, fixed = TRUE),
    grepl("2026 $3.12 → $4.68; 2027 $1.56 → $0.00", compact, fixed = TRUE),
    grepl("MFL: PHI release in MFL | $3.12 → $4.68", compact, fixed = TRUE),
    grepl("Dropped: Dec 7, 2026 at 12:14:45 PM ET | MFL entered: Dec 7, 2026 at 4:37:59 PM ET", compact, fixed = TRUE),
    grepl("Then update the MFL entry separately", compact, fixed = TRUE),
    nrow(group_control_flag_consequences(mutate(missed_acc_report,
      actual_future_amount = c(1.65, 1.56, NA_real_)))) == 2L,
    nrow(group_control_flag_consequences(mutate(missed_acc_report,
      transaction_date = c("Dec 8", transaction_date[-1])))) == 2L
  )
  board_case <- mutate(missed_acc, board_only_acc = TRUE, expected_franchise = "KCC",
                       player = "Jaquan Brisker (ACC)")
  board_body <- build_checker_email_body(board_case)
  stopifnot(
    grepl("ask KCC to submit Accelerate Cap Hit in League Office", board_body, fixed = TRUE),
    grepl("message-board post alone", board_body, fixed = TRUE),
    !grepl("Check ACC|update the MFL entry", board_body),
    !grepl("ask PHI", compact, fixed = TRUE)
  )
  separate_drop <- control_pair
  separate_drop$transaction_date[[2]] <- "Oct 21, 2026 at 10:46:12 AM ET"
  stopifnot(nrow(group_control_flag_consequences(separate_drop)) == 2L)
  separate_amount <- control_pair
  separate_amount$actual_amount[[2]] <- 30
  stopifnot(nrow(group_control_flag_consequences(separate_amount)) == 2L)
  control_pair$penalty_season <- 2026L
  control_pair$control_label <- c("ACC", NA_character_)
  control_pair$actual_control <- c("checked", NA_character_)
  control_pair$expected_control <- c("unchecked", NA_character_)
  control_pair$actual_future_amount <- c(0, NA_real_)
  control_pair$expected_future_amount <- c(14.98, NA_real_)
  year_body <- build_checker_email_body(control_pair)
  stopifnot(
    derive_future_saladj_penalty(24.97, 3, FALSE, FALSE, FALSE, FALSE, FALSE, FALSE, 0) == 14.98,
    derive_future_saladj_penalty(24.97, 3, FALSE, FALSE, FALSE, FALSE, FALSE, TRUE, 0) == 0,
    grepl("2026 Sheet penalty: $29.96; expected $14.98", year_body, fixed = TRUE),
    grepl("2027 Sheet penalty: $0.00; expected $14.98", year_body, fixed = TRUE),
    grepl("ACC setting: checked; expected unchecked", year_body, fixed = TRUE)
  )
  stopifnot(
    description_matches_expected("J. Owusu-Koramoah - B/R - 4/24/25", "J. Owusu-Koramoah", FALSE),
    description_suspected_name_match("J. Owusu-Koramoah - B/R - 4/24/25", "J. Owusu-Koromoah", FALSE),
    !description_suspected_name_match("J. Owusu-Koramoah - B/R - 4/24/25", "J. Other-Player", FALSE),
    !missing_entry_affected_official_snapshot(
      as.POSIXct("2026-10-07 23:30:35", tz = "UTC"),
      as.POSIXct("2026-10-06 04:18:48", tz = "UTC")
    ),
    missing_entry_affected_official_snapshot(
      as.POSIXct("2026-10-07 23:30:35", tz = "UTC"),
      as.POSIXct("2026-10-13 03:15:00", tz = "UTC")
    )
  )
  expected_test <- tibble(
    franchise = "MIN", player = "J. Owusu-Koromoah", amount = 0.63,
    row_date = as.POSIXct(NA), is_cash_trade = FALSE
  )
  actual_test <- tibble(
    actual_id = 1L, franchise = "MIN", amount = 0.63,
    description = "J. Owusu-Koramoah - B/R - 4/24/25", entered_at = ""
  )
  finding_test <- build_commissioner_error_report(expected_test, actual_test)
  stopifnot(nrow(finding_test) == 1L, finding_test$issue[[1]] == "SUSPECTED_NAME_MATCH")
  rendered_test <- format_checker_finding(
    label_stage_findings(finding_test, "Contract Admin history / Curator-validated penalty logic -> MFL", "MFL")[1, ]
  )
  stopifnot(
    rendered_test[[1]] == "Error Type: Suspected typo match in MFL salary adjustments",
    rendered_test[[2]] == paste0(
      "Possible matching MFL salary adjustments entry: MIN | ",
      "J. Owusu-Koramoah - B/R - 4/24/25 | Penalty/adjustment: $0.63"
    ),
    rendered_test[[3]] == "Expected MFL salary-adjustment entry: MIN | J. Owusu-Koromoah | Penalty/adjustment: $0.63",
    !any(grepl("^Stage:|^MFL:", rendered_test))
  )
  afc_test <- finding_test[1, ] |>
    mutate(issue = "MISSING_ENTRY", expected_franchise = "DEN", player = "Tyrel Dodson",
           expected_amount = 2.3, stage = "SalAdj Curator -> Contract Admin Sal Adj",
           actual_system = "Contract Admin", action = "Add the missing entry.",
           actual_franchise = NA_character_, actual_amount = NA_real_,
           expected_player_team = "CAR", expected_player_pos = "LB",
           expected_years = 1, expected_contract = "2026 UFA")
  nfc_test <- afc_test |>
    mutate(issue = "WRONG_FRANCHISE", expected_franchise = "ATL", actual_franchise = "SFO",
           player = "Dre Greenlaw", expected_amount = 6.06, actual_amount = 6.06,
           expected_player_team = "SFO", expected_contract = "2025 UFA",
           mfl_entered_at = "9/30/2026")
  stopifnot(
    format_checker_finding(afc_test)[[1]] == "Error Type: Missing entry in AFC Sal Adj tab (Contract Admin Sheet)",
    format_checker_finding(afc_test)[[2]] ==
      "Expected Sal Adj tab entry: DEN | Tyrel Dodson | Contract: $2.30 / 1 yr / 2026 UFA",
    format_checker_finding(afc_test)[[3]] ==
      "Required: Add DEN's Tyrel Dodson drop ($2.30 / 1 yr / 2026 UFA) to the AFC Sal Adj tab.",
    format_checker_finding(nfc_test)[[1]] == "Error Type: Incorrect franchise in NFC Sal Adj tab (Contract Admin Sheet)",
    format_checker_finding(nfc_test)[[2]] == paste0(
      "Erroneous Sal Adj tab entry: SFO | Dre Greenlaw | ",
      "Contract: $6.06 / 1 yr / 2025 UFA"
    ),
    format_checker_finding(nfc_test)[[3]] == paste0(
      "Expected Sal Adj tab entry: ATL | Dre Greenlaw | ",
      "Contract: $6.06 / 1 yr / 2025 UFA"
    ),
    !any(grepl("entry date", format_checker_finding(nfc_test), ignore.case = TRUE))
  )
  total_sheet_test <- tibble(
    franchise = c("DAL", "ATL"),
    sheet_saladj_total = c(17.128, 74.25),
    sheet_tab = c("NFC Sal Adj", "NFC Sal Adj"),
    sheet_total_cell = c("V2", "V10")
  )
  total_mfl_test <- tibble(
    franchise = c("DAL", "ATL"),
    franchise_id = c("0001", "0009"),
    mfl_roster_saladj_total = c(17.13, 73.62)
  )
  total_sheet_entries_test <- tibble(
    franchise = "ATL",
    player = "Test Player",
    penalty_amount = 73.62,
    is_entered = TRUE,
    sheet_tab = "NFC Sal Adj",
    sheet_row = 10L
  )
  total_mfl_entries_test <- tibble(
    franchise = "ATL",
    amount = 73.62
  )
  total_finding_test <- audit_saladj_total_parity(
    total_sheet_test,
    total_mfl_test,
    season = 2026,
    sheet_entries = total_sheet_entries_test,
    mfl_entries = total_mfl_entries_test
  )
  total_rendered_test <- format_checker_finding(total_finding_test[1, ])
  stopifnot(
    nrow(total_finding_test) == 1L,
    total_finding_test$expected_franchise[[1]] == "ATL",
    total_rendered_test[[1]] ==
      "Error Type: Incorrect current-season ADJ total in NFC Sal Adj tab (Contract Admin Sheet)",
    total_rendered_test[[2]] == "Contract Admin displayed total: ATL | $74.25",
    total_rendered_test[[3]] == "MFL roster-page total: ATL | $73.62",
    total_rendered_test[[4]] == "Discrepancy isolated to: NFC Sal Adj!V10 summary formula.",
    total_rendered_test[[5]] == paste0(
      "Individual-entry comparison: Contract Admin 2026 PEN rows total $73.62; ",
      "MFL listed adjustments total $73.62. The individual entries match."
    ),
    total_rendered_test[[6]] == "Displayed-total difference: $0.63 too high.",
    total_rendered_test[[7]] == paste0(
      "Required: Correct NFC Sal Adj!V10 so the displayed 2026 ADJ total returns $73.62. ",
      "Do not change MFL or any individual Sal Adj entry."
    )
  )
  pending_sheet_test <- tibble(
    franchise = "PHI",
    sheet_saladj_total = 6.76,
    sheet_tab = "NFC Sal Adj",
    sheet_total_cell = "V4"
  )
  pending_mfl_test <- tibble(
    franchise = "PHI",
    franchise_id = "0003",
    mfl_roster_saladj_total = 3.38
  )
  pending_sheet_entries_test <- tibble(
    franchise = c("PHI", "PHI"),
    player = c("Entered Player", "Pending Player"),
    penalty_amount = c(3.38, 3.38),
    is_entered = c(TRUE, FALSE),
    sheet_tab = c("NFC Sal Adj", "NFC Sal Adj"),
    sheet_row = c(5L, 6L)
  )
  pending_mfl_entries_test <- tibble(franchise = "PHI", amount = 3.38)
  pending_finding_test <- audit_saladj_total_parity(
    pending_sheet_test,
    pending_mfl_test,
    season = 2026,
    sheet_entries = pending_sheet_entries_test,
    mfl_entries = pending_mfl_entries_test
  )
  pending_rendered_test <- format_checker_finding(pending_finding_test[1, ])
  stopifnot(
    nrow(pending_finding_test) == 1L,
    pending_finding_test$issue[[1]] == "PENDING_MFL_ENTRY",
    pending_rendered_test[[1]] ==
      "Warning: Pending MFL entries from NFC Sal Adj tab (Contract Admin Sheet)",
    pending_rendered_test[[4]] ==
      "Pending Contract Admin rows: Pending Player ($3.38; NFC Sal Adj row 6)",
    grepl("before the next official cap snapshot", pending_rendered_test[[6]], fixed = TRUE),
    startsWith(
      build_checker_email_body(pending_finding_test),
      "The Commissioner Error Checker found salary adjustments awaiting MFL entry"
    )
  )
  # TEN regression: no MFL entry rows is a verified zero, not missing evidence.
  ten_sheet <- tibble(franchise = "TEN", sheet_saladj_total = 2.46,
                      sheet_tab = "AFC Sal Adj", sheet_total_cell = "V4")
  ten_roster <- tibble(franchise = "TEN", mfl_roster_saladj_total = 0)
  ten_entries <- tibble(franchise = "TEN", player = "Pending TEN Player", penalty_amount = 2.46,
                       is_entered = FALSE, entered_at = "11/15/2026", sheet_tab = "AFC Sal Adj", sheet_row = 9L)
  empty_mfl <- tibble(franchise = character(), amount = double())
  ten_check <- function(entries = ten_entries, mfl = empty_mfl, roster = ten_roster,
                        snapshot = as.POSIXct("2026-11-10 05:00:00", tz = "UTC")) {
    audit_saladj_total_parity(ten_sheet, roster, 2026, entries, mfl, latest_snapshot_time = snapshot)
  }
  ten_pending <- ten_check()
  stopifnot(identical(ten_pending$issue, "PENDING_MFL_ENTRY"), ten_pending$mfl_entry_total == 0,
            startsWith(format_checker_finding(ten_pending)[[1]], "Warning:"),
            !grepl("Error Type:", build_checker_email_body(ten_pending), fixed = TRUE))
  # Missing snapshot evidence does not invent a missed deadline.
  stopifnot(ten_check(snapshot = as.POSIXct(NA, tz = "UTC"))$issue == "PENDING_MFL_ENTRY")
  zero_old <- ten_entries; zero_old$penalty_amount <- 0; zero_old$entered_at <- "10/1/2026"
  stopifnot(ten_check(entries = bind_rows(ten_entries, zero_old))$issue == "PENDING_MFL_ENTRY")
  ten_overdue <- ten_check(snapshot = as.POSIXct("2026-11-17 05:00:00", tz = "UTC"))
  stopifnot(ten_overdue$issue == "OVERDUE_MFL_ENTRY",
            startsWith(format_checker_finding(ten_overdue)[[1]], "Error Type:"))
  monday <- as.POSIXct("2026-11-16 11:00:00", tz = "UTC")
  tuesday <- as.POSIXct("2026-11-17 11:00:00", tz = "UTC")
  stopifnot(nrow(saladj_checker_email_findings(ten_pending, monday)) == 1L,
            nrow(saladj_checker_email_findings(ten_pending, tuesday)) == 0L,
            nrow(saladj_checker_email_findings(ten_overdue, tuesday)) == 1L)
  # An X claiming entry, unknown evidence, or a wrong entered amount stays an error.
  ten_entered <- ten_entries; ten_entered$is_entered <- TRUE
  stopifnot(ten_check(entries = ten_entered)$issue == "SALADJ_TOTAL_MISMATCH",
            ten_check(mfl = NULL)$issue == "SALADJ_TOTAL_MISMATCH")
  wrong_ten <- tibble(franchise = "TEN", amount = 1)
  wrong_roster <- tibble(franchise = "TEN", mfl_roster_saladj_total = 1)
  stopifnot(ten_check(mfl = wrong_ten, roster = wrong_roster)$issue == "SALADJ_TOTAL_MISMATCH")
  # Pending signed credits are warnings too; they are not positive penalties.
  credit_sheet <- ten_sheet; credit_sheet$sheet_saladj_total <- -2.46
  credit_entries <- ten_entries; credit_entries$penalty_amount <- -2.46
  stopifnot(audit_saladj_total_parity(credit_sheet, ten_roster, 2026, credit_entries, empty_mfl)$issue == "PENDING_MFL_ENTRY")
  message("TEN pending-zero, ENTD?, signed credits, snapshot escalation and warning/error delivery regressions passed.")

  value_case <- tibble(issue = "WRONG_CONTROL_VALUE", actual_system = "Contract Admin",
    stage = "SalAdj Curator controls -> Contract Admin formula",
    expected_franchise = "NYG", actual_franchise = "NYG", player = "Tyree Wilson (1.XX+)",
    control_label = "1.XX+", actual_control = "2023 2.06", expected_control = "blank",
    penalty_season = 2026L, expected_amount = 1.26, actual_amount = 1.26,
    expected_future_amount = 0, actual_future_amount = 0,
    transaction_date = "Nov 4, 2026", action = "Clear the 1.XX+ cell.")
  text <- paste(format_checker_finding(value_case), collapse = "\n")
  stopifnot(grepl("2023 2.06; expected blank", text, fixed = TRUE),
    grepl("2026 Sheet penalty: $1.26 (unchanged; matches expected)", text, fixed = TRUE),
    grepl("2027 Sheet penalty: $0.00 (unchanged; matches expected)", text, fixed = TRUE),
    !grepl("Erroneous Sal Adj tab entry", text, fixed = TRUE))
  value_case$actual_future_amount <- 3
  value_case$expected_control <- "2.10"
  text <- paste(format_checker_finding(value_case), collapse = "\n")
  stopifnot(grepl("2027 Sheet penalty: $3.00; expected $0.00", text, fixed = TRUE),
    grepl("expected 2.10", text, fixed = TRUE))
  value_case$actual_amount <- NA_real_
  stopifnot(any(grepl("2026 Sheet penalty: not available", format_checker_finding(value_case), fixed = TRUE)))
  message("Commissioner Error Checker comparison and name-matching tests passed.")
  quit(save = "no", status = 0L)
}

if (nzchar(render_error_csv)) {
  frozen_report <- readr::read_csv(
    render_error_csv,
    col_types = readr::cols(.default = readr::col_character()),
    show_col_types = FALSE
  ) |>
    mutate(
      expected_amount = suppressWarnings(as.numeric(.data$expected_amount)),
      actual_amount = suppressWarnings(as.numeric(.data$actual_amount))
    )
  dir.create(dirname(render_output), recursive = TRUE, showWarnings = FALSE)
  writeLines(build_checker_email_body(frozen_report), render_output)
  message("Rendered frozen Commissioner Error Checker report: ", render_output)
  quit(save = "no", status = 0L)
}

if (is.na(season)) stop("Provide a valid --season or CURRENT_SEASON.", call. = FALSE)
if (is.na(tolerance) || tolerance < 0) tolerance <- 0.01

expected <- saladj_expected_by_franchise(saladj_csv, season = season)
mfl <- mfl_salary_adjustments_from_visible_page(season = season)
expected_entries <- saladj_expected_by_franchise(saladj_csv, season = season, return_entries = TRUE)
mfl_entries <- mfl_salary_adjustments_from_visible_page(season = season, return_entries = TRUE)
sheet_entries <- contract_admin_saladj_entries(season)
sheet_saladj_totals <- contract_admin_saladj_totals(season)
mfl_roster_saladj_totals <- mfl_roster_salary_adjustment_totals(season)
sheet_expected_entries <- expected_entries |>
  mutate(amount = .data$salary_amount)
sheet_actual_entries <- sheet_entries |>
  transmute(
    actual_id = row_number(), franchise, amount = .data$input_salary,
    description, entered_at, transaction_day = transaction_day(entered_at), is_br
  )
sheet_entry_details <- expected_entries |>
  transmute(
    transaction_date = vapply(seq_along(row_date), function(i) format_audit_datetime(row_date[i]), character(1)),
    expected_franchise = .data$franchise,
    player,
    expected_amount = .data$salary_amount,
    expected_player_team = .data$player_team,
    expected_player_pos = .data$player_pos,
    expected_years = .data$years_amount,
    expected_contract = .data$contract_type
  ) |>
  distinct()
latest_snapshot_time <- latest_official_cap_snapshot_time(season)
message(
  "Latest completed official cap snapshot used for missing-entry gating: ",
  if (is.na(latest_snapshot_time)) "none" else format(latest_snapshot_time, "%Y-%m-%d %H:%M:%S UTC", tz = "UTC")
)
sheet_error_report <- build_commissioner_error_report(
  sheet_expected_entries,
  sheet_actual_entries,
  tolerance = tolerance,
  latest_snapshot_time = latest_snapshot_time
) |>
  label_stage_findings("SalAdj Curator -> Contract Admin Sal Adj", "Contract Admin") |>
  left_join(sheet_entry_details, by = c("expected_franchise", "player", "expected_amount", "transaction_date"))
control_field_error_report <- audit_contract_admin_control_fields(
  expected_entries, sheet_entries, tolerance = tolerance
)
historical_mfl_expected_entries <- build_historical_mfl_expectations(
  sheet_entries, expected_entries, season = season, tolerance = tolerance
)
mfl_error_report <- build_commissioner_error_report(
  historical_mfl_expected_entries,
  mfl_entries,
  tolerance = tolerance,
  latest_snapshot_time = latest_snapshot_time
) |>
  label_stage_findings("Contract Admin history / Curator-validated penalty logic -> MFL", "MFL")
cap_rollover_error_report <- audit_cap_rollover_sheet(season, tolerance = tolerance)
saladj_total_error_report <- audit_saladj_total_parity(
  sheet_saladj_totals,
  mfl_roster_saladj_totals,
  season = season,
  sheet_entries = sheet_entries,
  mfl_entries = mfl_entries,
  tolerance = tolerance,
  latest_snapshot_time = latest_snapshot_time,
  accepted_splits = accepted_historical_fg_deltas(expected_entries, sheet_entries, mfl_entries),
  curator_entries = expected_entries,
  entry_findings = bind_rows(sheet_error_report, control_field_error_report, mfl_error_report)
)
message(
  "Contract Admin vs MFL roster-page salary-adjustment totals: ",
  32L - nrow(saladj_total_error_report), "/32 matched."
)
error_report <- bind_rows(
  tibble(
    issue = character(), expected_franchise = character(), actual_franchise = character(),
    player = character(), expected_amount = double(), actual_amount = double(),
    mfl_description = character(), transaction_date = character(),
    mfl_entered_at = character(), action = character(), stage = character(),
    actual_system = character(), expected_player_team = character(),
    expected_player_pos = character(), expected_years = double(),
    expected_contract = character()
  ),
  sheet_error_report,
  control_field_error_report,
  mfl_error_report,
  cap_rollover_error_report,
  saladj_total_error_report
)
posting_review_file <- Sys.getenv("ADL_SALADJ_POSTING_REVIEW_FILE")
if (nzchar(posting_review_file) && file.exists(posting_review_file)) {
  posting <- readr::read_csv(posting_review_file, col_types = readr::cols(.default = readr::col_character()))
  error_report <- bind_rows(error_report, saladj_posting_alerts(posting) |>
    transmute(issue = "SALADJ_POSTING_REVIEW", expected_franchise = .data$franchise, player = .data$player,
      transaction_date = .data$dropped_at_utc, stage = "SalAdj posting", actual_system = "SalAdj automation",
      action = as.character(.data$action)))
}
error_report <- error_report |>
  mutate(
    legacy_issue_key = paste(.data$issue, .data$expected_franchise, .data$actual_franchise,
                             .data$player, sprintf("%.2f", .data$expected_amount),
                             sprintf("%.2f", .data$actual_amount), sep = "|"),
    issue_key = if_else(
      .data$actual_system == "MFL",
      .data$legacy_issue_key,
      if_else(.data$issue == "SALADJ_POSTING_REVIEW",
              paste(.data$stage, .data$legacy_issue_key, .data$transaction_date, .data$action, sep = "|"),
              paste(.data$stage, .data$legacy_issue_key, sep = "|"))
    )
  ) |>
  select(-.data$legacy_issue_key)

report <- mfl |>
  full_join(expected, by = "franchise") |>
  mutate(
    mfl_saladj = coalesce(.data$mfl_saladj, 0),
    adjustment_count = coalesce(.data$adjustment_count, 0L),
    saladj_expected_known = coalesce(.data$saladj_expected_known, 0),
    saladj_row_count = coalesce(.data$saladj_row_count, 0L),
    known_penalty_rows = coalesce(.data$known_penalty_rows, 0L),
    missing_penalty_rows = coalesce(.data$missing_penalty_rows, 0L),
    missing_penalty_players = coalesce(.data$missing_penalty_players, ""),
    accelerated_rows = coalesce(.data$accelerated_rows, 0L),
    acceleration_declaration_players = coalesce(.data$acceleration_declaration_players, ""),
    saladj_expected = if_else(.data$missing_penalty_rows > 0L, NA_real_, .data$saladj_expected_known),
    difference = if_else(
      .data$missing_penalty_rows > 0L,
      NA_real_,
      round(.data$mfl_saladj - .data$saladj_expected, 2)
    ),
    status = case_when(
      .data$missing_penalty_rows > 0L ~ "INCOMPLETE_FORMULA",
      abs(.data$difference) <= .env$tolerance ~ "MATCH",
      TRUE ~ "MISMATCH"
    )
  ) |>
  arrange(match(.data$status, c("MISMATCH", "INCOMPLETE_FORMULA", "MATCH")), .data$franchise) |>
  select(
    "franchise",
    "mfl_saladj",
    "saladj_expected",
    "saladj_expected_known",
    "difference",
    "status",
    "adjustment_count",
    "saladj_row_count",
    "known_penalty_rows",
    "missing_penalty_rows",
    "missing_penalty_players",
    "accelerated_rows",
    "acceleration_declaration_players"
  )

dir.create(dirname(output_csv), recursive = TRUE, showWarnings = FALSE)
write_csv(report, output_csv, na = "")
write_csv(error_report, error_output_csv, na = "")

mismatches <- report |> filter(.data$status == "MISMATCH")
incomplete <- report |> filter(.data$status == "INCOMPLETE_FORMULA")
message("Wrote SalAdj reconciliation report: ", output_csv)
message("Wrote commissioner error report: ", error_output_csv)
message(nrow(error_report), " item-level commissioner review item(s).")

if (nzchar(posting_review_file) && file.exists(paste0(posting_review_file, ".holds"))) {
  holds <- readr::read_csv(paste0(posting_review_file, ".holds"),
    col_types = readr::cols(.default = readr::col_character()))
  error_report <- saladj_defer_waiver_totals(error_report, sheet_entries, holds, season)
}
exceptions_only <- Sys.getenv("ADL_SALADJ_EXCEPTIONS_ONLY") == "true"
email_report <- saladj_checker_email_findings(error_report, exceptions_only = exceptions_only)
if (Sys.getenv("ADL_SALADJ_POSTING_REVIEW_ONLY") == "true") {
  email_report <- email_report |> filter(.data$issue == "SALADJ_POSTING_REVIEW")
}
combined_action_email <- Sys.getenv("ADL_SALADJ_COMBINED_ACTION_EMAIL") == "true"
if (send_email && !combined_action_email && nrow(error_report) && !nrow(email_report)) {
  message("Checker email suppressed: missing Contract Admin rows belong to the digest; pending MFL reminders are Monday morning only.")
}
if (send_email && (combined_action_email || nrow(email_report))) {
  issued <- if (file.exists(issued_csv)) {
    readr::read_csv(issued_csv, col_types = readr::cols(.default = readr::col_character()), show_col_types = FALSE)
  } else {
    tibble(issue_key = character(), issued_at = character())
  }
  new_errors <- email_report |> filter(!.data$issue_key %in% issued$issue_key)
  if (combined_action_email) {
    action_rows <- readr::read_csv(saladj_csv,
      col_types = readr::cols(.default = readr::col_character()), show_col_types = FALSE)
    last_emailed_csv <- file.path("data", "SalAdjCurator_last_emailed.csv")
    prior_emailed <- if (file.exists(last_emailed_csv)) readr::read_csv(last_emailed_csv,
      col_types = readr::cols(.default = readr::col_character()), show_col_types = FALSE) else action_rows[FALSE, ]
    action_plan <- prepare_saladj_action_report(action_rows, sheet_entries, error_report,
      issued, prior_emailed, season)
    new_errors <- tibble(issue_key = action_plan$new_keys)
  }

  if (nrow(new_errors)) {
    if (combined_action_email) {
      meta <- readr::read_csv(file.path("data", "run_metadata.csv"), show_col_types = FALSE)
      body <- render_saladj_action_report(action_plan, action_rows, season,
        archive_filename = as.character(meta$latest_archive_filename[[1]]))
    } else {
      body <- build_checker_email_body(new_errors)
    }
    subject <- if (combined_action_email) {
      "[ADL Commissioner Alerts] Salary-adjustment action report"
    } else if (any(new_errors$board_only_acc %in% TRUE)) {
      "[ADL Commissioner Alerts] League Office acceleration follow-up"
    } else if (all(new_errors$issue == "PENDING_MFL_ENTRY")) {
      "[ADL Commissioner Alerts] Warning: salary adjustments pending MFL entry"
    } else if (any(new_errors$issue == "PENDING_MFL_ENTRY")) {
      "[ADL Commissioner Alerts] Commissioner cap-entry review"
    } else {
      "[ADL Commissioner Alerts] Commissioner cap-entry errors found"
    }
    dir.create(file.path("data", "commissioner_alerts"), recursive = TRUE, showWarnings = FALSE)
    writeLines(body, file.path("data", "commissioner_alerts", "email_outbox_commissioner_error_checker.txt"))
    recipients <- if (nzchar(email_to)) {
      tibble(email = email_to)
    } else {
      tibble(email = "fili.mikey@gmail.com")
    }
    status <- tryCatch(
      send_alert_mail(
        subject = subject,
        body = body,
        to = recipients$email
      ),
      error = function(e) list(sent = FALSE, reason = conditionMessage(e))
    )
    if (isTRUE(status$sent)) {
      issued <- bind_rows(
        issued,
        new_errors |> transmute(issue_key, issued_at = format(Sys.time(), tz = "America/Toronto", usetz = TRUE))
      ) |> distinct(.data$issue_key, .keep_all = TRUE)
      dir.create(dirname(issued_csv), recursive = TRUE, showWarnings = FALSE)
      write_csv(issued, issued_csv)
      if (combined_action_email) write_csv(action_rows, last_emailed_csv, na = "")
      message("Sent commissioner error email for ", nrow(new_errors), " new issue(s).")
    } else {
      warning("Commissioner error email was not sent: ", status$reason, call. = FALSE)
      if (combined_action_email || exceptions_only) {
        output <- Sys.getenv("GITHUB_OUTPUT")
        if (Sys.getenv("DEFER_SALADJ_MAIL_FAILURE") != "true" || !nzchar(output))
          stop("Combined salary-adjustment email delivery was not confirmed.", call. = FALSE)
        cat("mail_unconfirmed=true\n", file = output, append = TRUE)
      }
    }
  } else {
    message("No new commissioner errors to email; all current issues were previously reported.")
  }
}
message(nrow(mismatches), " franchise mismatch(es).")
message(nrow(incomplete), " franchise(s) need Contract Admin penalty formula values.")
if (nrow(mismatches)) print(mismatches)
if (nrow(incomplete)) print(incomplete)

if (fail_on_mismatch && (nrow(mismatches) || nrow(incomplete))) {
  stop("MFL salary adjustments cannot be fully reconciled to SalAdj Curator expected totals.", call. = FALSE)
}
