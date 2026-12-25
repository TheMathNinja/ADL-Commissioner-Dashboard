library(dplyr)

source("R/commissioner_alerts.R")
if (file.exists("R/inseason_inactivity_monitor.R")) {
  source("R/inseason_inactivity_monitor.R")
}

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

season <- suppressWarnings(as.integer(arg_value("season", Sys.getenv("CURRENT_SEASON", unset = get_current_season()))))
week <- suppressWarnings(as.integer(arg_value("week", Sys.getenv("ADL_ALERT_WEEK", unset = NA_character_))))
mode <- arg_value("mode", Sys.getenv("ADL_ALERT_MODE", unset = "check"))
cutdown_id <- arg_value("cutdown", Sys.getenv("ADL_ALERT_CUTDOWN_ID", unset = ""))
force_live <- arg_flag("force-live") || tolower(Sys.getenv("ADL_ALERT_FORCE_LIVE", unset = "false")) %in% c("1", "true", "yes")
send_email <- arg_flag("send-email") || tolower(Sys.getenv("ADL_ALERT_SEND_EMAIL", unset = "false")) %in% c("1", "true", "yes")
send_empty <- arg_flag("send-empty") || tolower(Sys.getenv("ADL_ALERT_SEND_EMPTY", unset = "false")) %in% c("1", "true", "yes")
auto_week <- !arg_flag("no-auto-week") && tolower(Sys.getenv("ADL_ALERT_AUTO_WEEK", unset = "true")) %in% c("1", "true", "yes")
skip_completed_cutdown <- arg_flag("skip-completed-cutdown") || tolower(Sys.getenv("ADL_ALERT_SKIP_COMPLETED_CUTDOWN", unset = "false")) %in% c("1", "true", "yes")
checked_at_raw <- arg_value("checked-at", Sys.getenv("ADL_ALERT_CHECKED_AT", unset = ""))
checked_at <- if (nzchar(checked_at_raw)) {
  parsed <- suppressWarnings(lubridate::ymd_hms(checked_at_raw, tz = "America/New_York", quiet = TRUE))
  if (is.na(parsed)) parsed <- suppressWarnings(as.POSIXct(checked_at_raw, tz = "America/New_York"))
  if (is.na(parsed)) stop("ADL_ALERT_CHECKED_AT/--checked-at could not be parsed.", call. = FALSE)
  parsed
} else {
  Sys.time()
}

if (is.na(season)) stop("Provide a valid --season or CURRENT_SEASON.", call. = FALSE)

current_commissioner_alert_week <- function(checked_at = Sys.time(), season = get_current_season()) {
  commissioner_alert_current_week(season = season, checked_at = checked_at)
}

if (is.na(week) && mode %in% c("snapshot", "check", "inseason") && auto_week) {
  week <- current_commissioner_alert_week(checked_at = checked_at, season = season)
  if (!is.na(week)) message("Auto-selected Week ", week, " for in-season alerts.")
}

if (identical(mode, "snapshot")) {
  if (is.na(week)) {
    message("No current in-season week found; skipping designation snapshot.")
    quit(save = "no")
  }
  if (exists(".mfl_actions", envir = .GlobalEnv, inherits = FALSE)) {
    source("R/snapshot_permit.R")
    .mfl_actions$grant <- snapshot_permit(.mfl_actions$grant)
  }
  snapshot <- cache_designation_snapshot(season = season, week = week, force_live = TRUE)
  message("Wrote lineup designation snapshot with ", nrow(snapshot), " rows.")
  message(commissioner_alert_path("designation_snapshot", season, week))
  quit(save = "no")
}

if (identical(mode, "final-lineup-recovery")) {
  source("R/final_lineup_delivery.R")
  if (is.na(week) || !(week %in% 1:18) ||
      !identical(week, latest_locked_lineup_week(season, checked_at)) || !send_email) {
    stop("Recovery requires the latest locked week and Commissioner delivery.", call. = FALSE)
  }
  submissions <- read_locked_lineup_submissions(season, week, TRUE, persist = FALSE)
  review <- evaluate_final_lineup_review(season, week, checked_at, submissions)
  status <- final_lineup_review_status(review, week)
  if (!(status %in% c("clean", "findings"))) {
    stop("Final lineup review is incomplete: ", status, call. = FALSE)
  }
  delivery <- "not_needed"
  if (status == "findings") {
    prepared <- prepare_lineup_delivery(final_lineup_review_digest(review), season)
    delivery <- "previously_delivered"
    if (nrow(prepared$rows)) {
      result <- send_commissioner_alert_email(prepared$rows, season = season, week = week,
        run_time = checked_at, final_review_delivery = prepared,
        digest_subject = paste0("ADL Final Lineup Review - Week ", week))
      if (!isTRUE(result$sent[[1]])) stop("Final lineup digest delivery was not verified.", call. = FALSE)
      delivery <- "accepted"
    }
  }
  record_final_lineup_outcome(season, week, status, delivery)
  quit(save = "no")
}

if (!mode %in% c("check", "offseason", "inseason", "cutdown")) {
  stop("--mode must be one of: snapshot, check, offseason, inseason, cutdown.", call. = FALSE)
}

if (identical(mode, "cutdown")) {
  if (!nzchar(cutdown_id)) stop("--cutdown is required when --mode=cutdown.", call. = FALSE)
  marker_path <- file.path(
    commissioner_alert_report_dir(),
    paste0("commissioner_alert_", cutdown_id, "_completed_", Sys.Date(), "_", season, ".txt")
  )
  if (isTRUE(skip_completed_cutdown) && file.exists(marker_path)) {
    message("Skipping completed roster cutdown run because marker exists: ", marker_path)
    quit(save = "no")
  }

  cutdown <- build_roster_cutdown_alerts(
    season = season,
    cutdown_id = cutdown_id,
    force_live = force_live
  )
  alerts <- cutdown$alerts
  compliance <- cutdown$compliance
  alerts_path <- commissioner_alert_path(paste0("alerts_", cutdown_id), season)

  message("Wrote ", nrow(alerts), " commissioner roster cutdown alert row(s).")
  message(alerts_path)
  message(compliance$compliant_teams[[1]], " teams roster compliant.")

  if (send_email) {
    email_status <- send_commissioner_alert_email(
      alerts,
      season = season,
      week = NULL,
      send_empty = TRUE,
      digest_subject = cutdown$rule$report_subject,
      gm_subject = cutdown$rule$violation_subject,
      digest_title = cutdown$rule$report_subject,
      gm_title_prefix = cutdown$rule$violation_subject,
      compliant_teams = compliance$compliant_teams[[1]]
    )
    message("Email status: ", email_status$reason[[1]])
    message("Outbox: ", email_status$outbox_path[[1]])
    if (!isTRUE(email_status$sent[[1]])) {
      stop("Roster cutdown email was requested but not sent: ", email_status$reason[[1]], call. = FALSE)
    }
    dir.create(dirname(marker_path), recursive = TRUE, showWarnings = FALSE)
    writeLines(
      c(
        paste0("cutdown_id=", cutdown_id),
        paste0("season=", season),
        paste0("sent_at=", format(Sys.time(), "%Y-%m-%d %H:%M:%S %Z"))
      ),
      marker_path
    )
  }

  quit(save = "no")
}

include_offseason <- mode %in% c("check", "offseason")
include_inseason <- mode %in% c("check", "inseason") && !is.na(week)
options(adl_alert_run_rosters = new.env(parent = emptyenv()))

message("Checking current roster, cap, lineup and readiness evidence.")
alerts <- build_commissioner_alerts(
  season = season,
  week = if (is.na(week)) NULL else week,
  include_offseason = include_offseason,
  include_inseason = include_inseason,
  force_live = force_live,
  checked_at = checked_at
)

if (include_inseason && exists("evaluate_lineup_submission_warnings", mode = "function")) {
  message("Checking current lineup submission warnings.")
  submission_warnings <- evaluate_lineup_submission_warnings(
    season = season,
    week = week,
    force_live = force_live,
    run_time = checked_at
  )
  if (nrow(submission_warnings)) {
    submission_warnings <- submission_warnings |>
      mutate(
        season = as.character(.env$season),
        week = as.character(.env$week),
        checked_at = format(as.POSIXct(.env$checked_at, tz = "UTC"), "%Y-%m-%d %H:%M:%S %Z")
      ) |>
      select(any_of(names(alerts)), everything())
    alerts <- bind_rows(alerts, submission_warnings) |>
      select(any_of(names(alerts)))
    write_csv(alerts, commissioner_alert_path("alerts", season, if (is.na(week)) NULL else week), na = "")
    write_commissioner_alert_report(alerts, season = season, week = if (is.na(week)) NULL else week, checked_at = checked_at)
  }
}
lineup_review_digest <- tibble::tibble()
lineup_delivery <- NULL
review_status <- "not_due"
if (mode %in% c("check", "inseason") && exists("build_inseason_inactivity_alerts", mode = "function")) {
  message("Checking confirmed inactivity and completed lineup submission evidence.")
  inactivity_alerts <- build_inseason_inactivity_alerts(season = season, force_live = force_live, run_time = checked_at)
  final_lineup_review <- attr(inactivity_alerts, "final_lineup_review") %||% tibble::tibble()
  expected_review_week <- attr(inactivity_alerts, "final_lineup_expected_week") %||% NA_integer_
  review_status <- final_lineup_review_status(final_lineup_review, expected_review_week)
  message("Final lineup review status: season=", season, "; week=", expected_review_week,
          "; status=", review_status)
  lineup_review_digest <- final_lineup_review_digest(final_lineup_review)
  if (nrow(final_lineup_review)) {
    write_csv(final_lineup_review, commissioner_alert_path("final_lineup_review", season,
      as.integer(final_lineup_review$week[[1]])), na = "")
  }
  inactivity_alerts <- omit_inactivity_rows_covered_by_roster_cap(inactivity_alerts, alerts)
  if (nrow(inactivity_alerts)) {
    inactivity_alerts <- inactivity_alerts |>
      mutate(
        season = as.character(.data$season),
        week = as.character(if ("week" %in% names(inactivity_alerts)) .data$week else (if (is.na(.env$week)) NA_character_ else as.character(.env$week))),
        checked_at = format(as.POSIXct(.env$checked_at, tz = "UTC"), "%Y-%m-%d %H:%M:%S %Z")
      ) |>
      select(any_of(names(alerts)), everything())
    alerts <- alerts |>
      mutate(
        season = as.character(.data$season),
        week = as.character(.data$week)
      )
    alerts <- bind_rows(alerts, inactivity_alerts) |>
      select(any_of(names(alerts)))
    write_csv(alerts, commissioner_alert_path("alerts", season, if (is.na(week)) NULL else week), na = "")
    write_commissioner_alert_report(alerts, season = season, week = if (is.na(week)) NULL else week, checked_at = checked_at)
  }
}

alerts_path <- commissioner_alert_path("alerts", season, if (is.na(week)) NULL else week)
message("Wrote ", nrow(alerts), " commissioner alert row(s).")
message(alerts_path)

if (send_email) {
  lineup_delivery_error <- NULL
  review_delivery <- "not_needed"
  if (nrow(lineup_review_digest)) {
    source("R/final_lineup_delivery.R")
    lineup_delivery <- tryCatch(prepare_lineup_delivery(lineup_review_digest, season), error = identity)
    if (inherits(lineup_delivery, "error")) {
      lineup_delivery_error <- lineup_delivery
      lineup_delivery <- NULL
      lineup_review_digest <- lineup_review_digest[0, ]
    } else {
      lineup_review_digest <- lineup_delivery$rows
      review_delivery <- "previously_delivered"
      if (nrow(lineup_review_digest)) {
        original_save <- lineup_delivery$save
        lineup_delivery$save <- function() {
          original_save()
          review_delivery <<- "accepted"
        }
        review_delivery <- "unverified"
      }
    }
  }
  email_alerts <- if (nrow(lineup_review_digest)) {
    bind_rows(mutate(alerts, week = as.character(.data$week)), lineup_review_digest)
  } else alerts
  email_status <- send_commissioner_alert_email(
    email_alerts,
    season = season,
    week = if (is.na(week)) NULL else week,
    send_empty = send_empty,
    run_time = checked_at,
    final_review_delivery = lineup_delivery
  )
  message("Email status: ", email_status$reason[[1]])
  message("Outbox: ", email_status$outbox_path[[1]])
  if (!isTRUE(email_status$sent[[1]]) && !identical(email_status$reason[[1]], "no_alerts")) {
    stop("Commissioner alert email was requested but not sent: ", email_status$reason[[1]], call. = FALSE)
  }
  if (!is.null(lineup_delivery_error)) stop(lineup_delivery_error)
  if (review_status == "clean" ||
      (review_status == "findings" && review_delivery %in% c("accepted", "previously_delivered"))) {
    source("R/final_lineup_delivery.R")
    tryCatch(
      record_final_lineup_outcome(season, expected_review_week, review_status, review_delivery),
      error = function(e) warning("Final lineup outcome receipt unavailable; watchdog will verify recovery.",
                                 call. = FALSE)
    )
  }
}

if (send_email && mode %in% c("check", "inseason")) {
  source("R/probation_warnings.R")
  send_weekly_probation_warnings(season, week)
}
