source("R/probation_warnings.R")
scores <- expand.grid(franchise_id = sprintf("%04d", seq_len(32L)), week = seq_len(5L))
scores$season <- 2026L
scores$franchise_score <- rep(seq_len(32L), 5L)
results <- probation_all_play(scores, 2026L, 3L)
stopifnot(identical(results$franchise_id[results$win_pct < 0.20], sprintf("%04d", 1:7)))
scores$franchise_score[scores$franchise_id == "0002"] <- 1
results <- probation_all_play(scores, 2026L, 3L)
stopifnot(isTRUE(all.equal(results$win_pct[1:2], rep(0.5 / 31, 2L))))
incomplete <- tryCatch(probation_all_play(scores[-1L, ], 2026L, 3L), error = identity)
stopifnot(inherits(incomplete, "error"))
send_weekly_probation_warnings(2026L, 3L)
send_weekly_probation_warnings(2026L, 18L)

# An empty eligibility list must not manufacture an NA recipient.
local({
  base <- tempfile()
  dir.create(base)
  stopifnot(identical(pending_probation_recipients(character(), base), character()))
  file.create(file.path(base, "0001.txt"))
  stopifnot(identical(pending_probation_recipients(c("0001", "0002"), base), "0002"))
  stopifnot(identical(pending_probation_recipients("0001", base), character()))
})
