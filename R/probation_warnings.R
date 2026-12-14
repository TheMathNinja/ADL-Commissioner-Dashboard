probation_all_play <- function(scores, season, through_week) {
  ids <- sprintf("%04d", seq_len(32L))
  points <- matrix(NA_real_, nrow = 32L, ncol = through_week)
  scores <- scores[scores$season == season & scores$week %in% seq_len(through_week), ]
  for (week in seq_len(through_week)) {
    rows <- scores[scores$week == week, ]
    if (nrow(rows) != 32L || !setequal(rows$franchise_id, ids) ||
        any(!is.finite(rows$franchise_score))) {
      stop("Probation warning: incomplete ADL scores for Week ", week, call. = FALSE)
    }
    points[, week] <- round(rows$franchise_score[match(ids, rows$franchise_id)], 8L)
  }
  wins <- rowSums(vapply(seq_len(through_week), function(week) {
    rank(points[, week], ties.method = "average") - 1
  }, numeric(32L)))
  data.frame(franchise_id = ids, win_pct = wins / (31L * through_week))
}

pending_probation_recipients <- function(below, base) {
  if (!length(below)) return(character())
  below[!file.exists(file.path(base, paste0(below, ".txt")))]
}

send_weekly_probation_warnings <- function(season, week) {
  if (is.na(week) || week < 4L || week > 17L) return(invisible(NULL))
  through_week <- week - 1L
  scores <- readr::read_csv(
    "https://raw.githubusercontent.com/TheMathNinja/ADL-GM-Dashboard/main/data/weekly_team_metrics.csv",
    col_types = readr::cols(.default = readr::col_skip(), season = readr::col_integer(),
      week = readr::col_integer(), franchise_id = readr::col_character(),
      franchise_score = readr::col_double()), show_col_types = FALSE)
  standings <- probation_all_play(scores, season, through_week)
  below <- standings$franchise_id[standings$win_pct < 0.20]
  base <- file.path("data", "commissioner_alert_reports", "probation_delivery",
    as.character(season), sprintf("week-%02d", week))
  pending <- pending_probation_recipients(below, base)
  if (!length(pending)) {
    message("Probation warnings: no eligible franchises without a delivery receipt for Week ", week, ".")
    return(invisible(NULL))
  }

  directory <- fetch_mfl_franchise_recipients(season = season)
  dir.create(base, recursive = TRUE, showWarnings = FALSE)
  failures <- character()
  for (id in pending) {
    gm <- if ("franchise_id" %in% names(directory)) {
      directory[directory$franchise_id %in% id, , drop = FALSE]
    } else directory[FALSE, , drop = FALSE]
    pct <- standings$win_pct[match(id, standings$franchise_id)]
    body <- paste0(
      "Your ADL All-Play winning percentage through Week ", through_week,
      " is ", sprintf("%.2f%%", 100 * pct), ". The probation cutoff is 20.0%.\n\n",
      "Under ADL bylaws § XV-C, an owner who finishes the full season through Week 17 ",
      "below 20.0% is placed on competitive probation and may return next season. ",
      "A second consecutive finish below 20.0% results in removal from ADL unless ",
      "an official appeal to the commissioners is granted. Straight-up adoptions ",
      "after the payment deadline are exempt.\n\n",
      "ADL bylaws: https://docs.google.com/document/d/12l8eriNPrC1aY9LRgPlXQHJtNxSfOzmnfv0zJBUY1jU/edit")
    key <- paste("adl-probation", season, week, id, sep = "-")
    sent <- nrow(gm) > 0L && isTRUE(tryCatch(
      send_alert_mail(paste0("[ADL] Week ", week, " competitive probation warning"),
        body, to = gm$email, delivery_key = key)$sent,
      error = function(e) FALSE))
    if (sent) {
      writeLines(format(Sys.time(), tz = "UTC", usetz = TRUE),
        file.path(base, paste0(id, ".txt")))
    } else {
      failures <- c(failures, id)
    }
  }
  if (length(failures)) {
    stop("Probation warnings could not be delivered for ADL franchise IDs: ",
      paste(failures, collapse = ", "), call. = FALSE)
  }
  invisible(NULL)
}
