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
