# run_saladjcurator.R
# -------------------
# Runs the SalAdjCurator automation and writes dashboard outputs.
# Publish changed output and a dated archive for each scheduled daily digest run.

library(readr)
library(tibble)

source("R/config_helpers.R")
source("R/saladj_engine.R")
source("R/saladj_league_office.R")
source("R/commissioner_alerts.R")
source("R/saladj_email.R")
source("R/saladj_contract_admin.R")
source("R/saladj_notification_policy.R")

current_season <- get_current_season()

format_run_time <- function(x) {
  if (!inherits(x, "POSIXt")) {
    x_chr <- as.character(x)
    x <- suppressWarnings(as.POSIXct(x_chr, tz = "America/Toronto"))
    if (is.na(x) && !is.na(suppressWarnings(as.numeric(x_chr)))) {
      x <- as.POSIXct(as.numeric(x_chr), origin = "1970-01-01", tz = "UTC")
    }
  }
  out <- format(lubridate::with_tz(x, "America/Toronto"), format = "%m/%d/%Y %I:%M %p %Z")
  out <- gsub("^0", "", out)
  out <- gsub("/0", "/", out)
  out <- gsub(" 0", " ", out)
  out <- gsub(" AM ", " a.m. ", out)
  out <- gsub(" PM ", " p.m. ", out)
  out
}

saladj_archive_metadata_file <- function(archive_file) {
  file.path(
    dirname(archive_file),
    sub("_ADLSalAdjCurator\\.csv$", "_ADLSalAdjCurator_metadata.csv", basename(archive_file))
  )
}

write_saladj_archive_metadata <- function(archive_file, generated_at, rows) {
  readr::write_csv(
    tibble::tibble(
      archive_filename = basename(archive_file),
      generated_at = format(generated_at, "%Y-%m-%d %H:%M:%S %Z"),
      generated_at_display = format_run_time(generated_at),
      rows = rows
    ),
    saladj_archive_metadata_file(archive_file),
    na = ""
  )
}
normalize_for_compare <- function(df) {
  if (is.null(df)) return(NULL)
  df <- as.data.frame(df, stringsAsFactors = FALSE)
  df[] <- lapply(df, function(x) {
    x <- as.character(x)
    x[is.na(x)] <- ""
    x
  })
  df
}

same_csv_output <- function(new_df, old_csv) {
  if (!file.exists(old_csv)) return(FALSE)
  old_df <- readr::read_csv(old_csv, col_types = readr::cols(.default = readr::col_character()), show_col_types = FALSE)
  identical(normalize_for_compare(new_df), normalize_for_compare(old_df))
}

same_df_output <- function(new_df, old_df) {
  if (is.null(old_df)) return(FALSE)
  identical(normalize_for_compare(new_df), normalize_for_compare(old_df))
}

new_saladj_rows <- function(new_df, old_df) {
  if (is.null(old_df) || !nrow(old_df)) {
    return(new_df)
  }

  new_norm <- tibble::as_tibble(normalize_for_compare(new_df))
  old_norm <- tibble::as_tibble(normalize_for_compare(old_df))
  # A waiver-status update changes the archive, but is not a new adjustment.
  identity_cols <- c("CONF", "DATE", "FRAN", "PLAYER", "SALARY", "YEARS", "CONTRACT")
  common_cols <- if (all(identity_cols %in% names(new_norm)) && all(identity_cols %in% names(old_norm))) {
    identity_cols
  } else {
    intersect(names(new_norm), names(old_norm))
  }
  if (!length(common_cols)) {
    return(new_df)
  }

  new_norm$row_position <- seq_len(nrow(new_norm))
  old_norm <- old_norm[, common_cols, drop = FALSE]

  new_norm |>
    dplyr::anti_join(old_norm, by = common_cols) |>
    dplyr::arrange(.data$row_position) |>
    dplyr::pull(.data$row_position) |>
    {\(idx) new_df[idx, , drop = FALSE]}()
}

saladj_email_subject <- function() {
  "[ADL Commissioner Alerts] New salary adjustments to enter"
}

send_saladj_email <- function(new_rows, archive_filename, run_time_display, run_audit = list(), season = get_current_season(), all_rows = new_rows) {
  candidate_count <- nrow(new_rows)
  if (nrow(new_rows)) {
    sheet_entries <- contract_admin_saladj_entries(season)
    status <- saladj_contract_admin_status(new_rows, sheet_entries, season)
    message(sum(status != "missing"), " new Curator row(s) already recorded in Contract Admin; omitted from entry digest.")
    new_rows <- new_rows[status == "missing", , drop = FALSE]
  }
  touched_cash_franchises <- new_rows |>
    dplyr::filter(toupper(trimws(as.character(.data$PLAYER))) == "CASH TRADE") |>
    dplyr::pull(.data$FRAN) |>
    toupper() |>
    unique()
  cash_limit_violations <- evaluate_cash_trade_limit(all_rows, season = season) |>
    dplyr::filter(.data$franchise %in% .env$touched_cash_franchises)
  body <- render_saladj_email(
    new_rows,
    archive_filename,
    run_time_display,
    run_audit,
    cash_limit_violations = cash_limit_violations
  )
  outbox_path <- write_commissioner_alert_outbox(body, season = season, name = "email_outbox_saladj_digest")

  if (!nrow(new_rows)) {
    return(tibble::tibble(sent = FALSE, reason = if (candidate_count) "already_recorded_in_contract_admin" else "no_new_rows", outbox_path = outbox_path, recipients = ""))
  }

  # Only the Contract Admin entry team needs this work list.
  recipients <- c("fili.mikey@gmail.com", "wittecarson@gmail.com", "andrewrmast@gmail.com")

  status <- tryCatch(send_alert_mail(
    subject = saladj_email_subject(),
    body = body,
    to = recipients,
    html_body = render_saladj_email_html(body, archive_filename)
  ), error = function(e) list(sent = FALSE, reason = "delivery_unconfirmed"))

  tibble::tibble(
    sent = isTRUE(status$sent),
    reason = status$reason,
    outbox_path = outbox_path,
    recipients = paste(recipients, collapse = ", ")
  )
}

find_latest_matching_archive <- function(new_df, archive_dir, current_season) {
  archive_files <- list.files(
    archive_dir,
    pattern = paste0("^", current_season, "_\\d{2}_\\d{2}_ADLSalAdjCurator\\.csv$"),
    full.names = TRUE
  )
  archive_files <- sort(archive_files, decreasing = TRUE)
  for (archive_path in archive_files) {
    if (same_csv_output(new_df, archive_path)) {
      return(archive_path)
    }
  }
  NA_character_
}

run_time_toronto <- as.POSIXct(
  format(Sys.time(), tz = "America/Toronto", usetz = TRUE),
  tz = "America/Toronto"
)

run_date_file <- format(run_time_toronto, "%Y_%m_%d")
run_time_display <- format_run_time(run_time_toronto)
parse_optional_time <- function(value, tz) {
  parse_saladj_workflow_time(value, tz)
}
workflow_started_at <- parse_optional_time(Sys.getenv("ADL_WORKFLOW_STARTED_AT", unset = ""), "UTC")
workflow_scheduled_at <- parse_optional_time(Sys.getenv("ADL_WORKFLOW_SCHEDULED_AT", unset = ""), "America/Toronto")
workflow_trigger <- Sys.getenv("ADL_WORKFLOW_TRIGGER", unset = "unknown")
run_duration_seconds <- if (!is.na(workflow_started_at)) {
  max(0, as.numeric(difftime(Sys.time(), workflow_started_at, units = "secs")))
} else {
  NA_real_
}
run_audit <- list(
  scheduled_display = if (!is.na(workflow_scheduled_at)) {
    format_run_time(workflow_scheduled_at)
  } else {
    ""
  },
  started_display = if (!is.na(workflow_started_at)) format_run_time(workflow_started_at) else "",
  completed_display = run_time_display,
  duration_display = if (!is.na(run_duration_seconds)) {
    paste0(floor(run_duration_seconds / 60), "m ", round(run_duration_seconds %% 60), "s")
  } else "",
  trigger = workflow_trigger
)
archive_filename <- paste0(run_date_file, "_ADLSalAdjCurator.csv")

dir.create("data", recursive = TRUE, showWarnings = FALSE)
dir.create(file.path("data", "archive"), recursive = TRUE, showWarnings = FALSE)

latest_csv <- file.path("data", "SalAdjCurator_latest.csv")
last_emailed_csv <- file.path("data", "SalAdjCurator_last_emailed.csv")
archive_file <- file.path("data", "archive", archive_filename)
metadata_file <- file.path("data", "run_metadata.csv")

prior_latest_df <- if (file.exists(latest_csv)) {
  readr::read_csv(latest_csv, col_types = readr::cols(.default = readr::col_character()), show_col_types = FALSE)
} else {
  NULL
}

prior_emailed_df <- if (file.exists(last_emailed_csv)) {
  readr::read_csv(last_emailed_csv, col_types = readr::cols(.default = readr::col_character()), show_col_types = FALSE)
} else {
  prior_latest_df
}

prior_meta <- if (file.exists(metadata_file)) {
  readr::read_csv(metadata_file, show_col_types = FALSE)
} else {
  tibble::tibble()
}

prior_archive_filename <- if ("latest_archive_filename" %in% names(prior_meta) && nrow(prior_meta) > 0) {
  as.character(prior_meta$latest_archive_filename[1])
} else {
  NA_character_
}

prior_archive_file <- if (!is.na(prior_archive_filename) && nzchar(prior_archive_filename)) {
  file.path("data", "archive", prior_archive_filename)
} else {
  NA_character_
}

message("Running SalAdjCurator for season: ", current_season)

saladj_rows <- build_saladj_curator(
  current_season = current_season,
  output_dir = "data"
)

drop_checks <- attr(saladj_rows, "saladj_drop_checks")
claim_events <- attr(saladj_rows, "saladj_claim_events")
attr(saladj_rows, "saladj_drop_checks") <- NULL
attr(saladj_rows, "saladj_claim_events") <- NULL
saladj_rows <- apply_league_office_acc(saladj_rows, read_league_office_acc(current_season), current_season)

posting_mode <- Sys.getenv("ADL_SALADJ_POSTING_MODE", "off")
posting_review_path <- Sys.getenv("ADL_SALADJ_POSTING_REVIEW_FILE")
if (nzchar(posting_review_path)) {
  holds_path <- paste0(posting_review_path, ".holds")
  unlink(c(posting_review_path, holds_path))
}
if (posting_mode %in% c("preview", "sheet", "apply") && (!is.null(drop_checks) || NROW(claim_events) > 0L)) {
  source("R/saladj_contract_admin.R")
  source("R/saladj_post_one.R")
  source("R/saladj_sheet_write.R")
  source("R/saladj_mfl_write.R")
  source("R/saladj_drop_stage.R")
  source("R/saladj_drop_automation.R")
  # Run independently of the penalty threshold. Low-salary claims also reset.
  award_failures <- character()
  if (posting_mode == "apply" && !nzchar(Sys.getenv("ADL_SALADJ_DROP_SCOPE")) && NROW(claim_events) > 0L) {
    award_failures <- tryCatch(repair_award_contracts(connect_adl_mfl(current_season),
      current_season, claim_events), error = function(e) conditionMessage(e))
  }
  posting_results <- if (!is.null(drop_checks)) run_saladj_drop_automation(saladj_rows, drop_checks, claim_events, current_season, mode = posting_mode)
  if (length(award_failures)) stop("Waiver contracts require review: ", paste(award_failures, collapse = "; "))
  if (nzchar(posting_review_path) && !is.null(posting_results)) {
    holds <- posting_results[posting_results$waiver_window == "waiting", , drop = FALSE]
    if (nrow(holds)) readr::write_csv(holds, holds_path, na = "")
    review <- posting_results[!posting_results$result %in% c("pending", "verified", "reversed", "awaiting_mfl", "settled", "dry_run"), , drop = FALSE]
    if (nrow(review)) readr::write_csv(review, posting_review_path, na = "")
  }
}

output_changed <- !same_df_output(saladj_rows, prior_latest_df)
email_rows <- new_saladj_rows(saladj_rows, prior_emailed_df)
archive_missing <- is.na(prior_archive_file) || !file.exists(prior_archive_file)
send_email <- tolower(Sys.getenv("ADL_SALADJ_SEND_EMAIL", unset = "false")) %in% c("1", "true", "yes")
should_publish_archive <- output_changed || !file.exists(latest_csv) || archive_missing ||
  (send_email && !file.exists(archive_file))

if (should_publish_archive) {
  readr::write_csv(saladj_rows, latest_csv, na = "")
  readr::write_csv(saladj_rows, archive_file, na = "")
  write_saladj_archive_metadata(archive_file, run_time_toronto, nrow(saladj_rows))
  latest_archive_data_path <- archive_file
  latest_archive_filename <- archive_filename
  last_changed_display <- run_time_display
  message("Published new SalAdjCurator archive: ", archive_file)
} else {
  matching_archive_file <- find_latest_matching_archive(saladj_rows, file.path("data", "archive"), current_season)
  latest_archive_data_path <- if (!is.na(matching_archive_file)) matching_archive_file else prior_archive_file
  latest_archive_filename <- basename(latest_archive_data_path)
  last_changed_display <- if (!is.na(matching_archive_file) && !identical(latest_archive_filename, prior_archive_filename)) {
    format_run_time(as.POSIXct(file.info(matching_archive_file)$mtime, tz = "America/Toronto"))
  } else if ("last_changed_display" %in% names(prior_meta) && nrow(prior_meta) > 0) {
    as.character(prior_meta$last_changed_display[1])
  } else if ("run_time_display" %in% names(prior_meta) && nrow(prior_meta) > 0) {
    as.character(prior_meta$run_time_display[1])
  } else {
    NA_character_
  }
  message("No SalAdjCurator output change; archive not updated.")
}

run_meta <- tibble::tibble(
  season = current_season,
  run_time_display = run_time_display,
  last_checked_display = run_time_display,
  last_changed_display = last_changed_display,
  latest_csv_changed = should_publish_archive,
  latest_csv_data_path = latest_csv,
  latest_archive_data_path = latest_archive_data_path,
  latest_archive_filename = latest_archive_filename,
  qualifying_rows = nrow(saladj_rows)
)

readr::write_csv(run_meta, metadata_file)

if (send_email && Sys.getenv("ADL_SALADJ_COMBINED_ACTION_EMAIL") != "true") {
  email_prepared_at <- Sys.time()
  run_audit$completed_display <- format_run_time(email_prepared_at)
  if (!is.na(workflow_started_at)) {
    elapsed <- max(0, as.numeric(difftime(email_prepared_at, workflow_started_at, units = "secs")))
    run_audit$duration_display <- paste0(floor(elapsed / 60), "m ", round(elapsed %% 60), "s")
  }
  email_status <- send_saladj_email(
    email_rows,
    archive_filename = latest_archive_filename,
    run_time_display = run_time_display,
    run_audit = run_audit,
    season = current_season,
    all_rows = saladj_rows
  )
  readr::write_csv(email_status, file.path("data", "saladj_email_status.csv"), na = "")
  message("SalAdj email status: ", email_status$reason[[1]])
  message("SalAdj email outbox: ", email_status$outbox_path[[1]])
  quiet_success <- email_status$reason[[1]] %in% c("no_new_rows", "already_recorded_in_contract_admin")
  if (!isTRUE(email_status$sent[[1]]) && !quiet_success) {
    output <- Sys.getenv("GITHUB_OUTPUT")
    if (Sys.getenv("DEFER_SALADJ_MAIL_FAILURE") != "true" || !nzchar(output))
      stop("SalAdj email was requested but not sent: ", email_status$reason[[1]], call. = FALSE)
    cat("mail_unconfirmed=true\n", file = output, append = TRUE)
  }
  if (isTRUE(email_status$sent[[1]]) || quiet_success) {
    readr::write_csv(saladj_rows, last_emailed_csv, na = "")
  }
}

message("SalAdjCurator script ran successfully with ", nrow(saladj_rows), " qualifying rows")

