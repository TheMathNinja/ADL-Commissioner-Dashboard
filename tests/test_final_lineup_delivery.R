source("R/final_lineup_delivery.R")

review <- data.frame(conference = "AFC", franchise = "CIN", review_outcome = "Needs review",
  observed = "Example, Player CIN CB started while inactive.", details = "Evidence at 12:30.")
delivered <- lineup_delivery_findings(review)
stopifnot(identical(lineup_delivery_changes(delivered)$changed, 1L))

review$observed <- "Example, Player CIN CB was marked inactive in an archived snapshot."
review$details <- "Evidence at 12:31."
stopifnot(length(lineup_delivery_changes(lineup_delivery_findings(review), delivered)$changed) == 0L)

review$review_outcome <- "Excused"
stopifnot(identical(lineup_delivery_changes(lineup_delivery_findings(review), delivered)$changed, 1L))
stopifnot(identical(lineup_delivery_changes(lineup_delivery_findings(review[FALSE, ]), delivered)$removed, 1L))

current <- data.frame(
  key = c("afc|cin|a", "afc|cin|b", "nfc|cin|c", "afc|cin|d"),
  ruling = c("Excused", "Low snap share|Alternative", "Excused", "Needs review")
)
rows <- data.frame(conference = c("AFC", "AFC", "AFC"), franchise = "CIN",
  review_outcome = c("Excused", "Low snap share", "Needs review"))
history <- function(season, week) list(findings = if (week == 11L) current else NULL)
totals <- add_lineup_running_totals(rows, current, 2026L, 13L, history)
stopifnot(identical(totals$running_total, c(2L, 2L, NA_integer_)),
          all(totals$running_total_weeks == "11, 13"))
