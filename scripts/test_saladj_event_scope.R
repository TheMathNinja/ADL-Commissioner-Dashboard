source("R/saladj_contracts.R")
source("R/saladj_drop_stage.R")
labels <- c(rep("", 59), "PRESENT-SEASON TRANSACTIONS", "", "")
stopifnot(identical(saladj_present_rows(labels), 61:62))
for (bad in list("", rep(labels, 2))) stopifnot(inherits(try(saladj_present_rows(bad), silent=TRUE), "try-error"))
x <- list(type="LOAD_ROSTERS", franchise="0005", transaction="|16012,14978,", timestamp="1797206741")
y <- list(type="LOAD_ROSTERS", franchise="0003", transaction="|13879,", timestamp="1797207715")
events <- function(year) adl_admin_drops(list(x,y), year, 0, 2000000000)
stopifnot(is.null(events(2026)), nrow(events(2027)) == 3L,
          is.na(adl_drop_decision(2026, 5, 14978, 1797206742, "LOAD_ROSTERS")),
          adl_drop_decision(2026, 9, 14905, 1796740934, "FREE_AGENT") == "penalty",
          is.na(adl_drop_decision(2026, 17, 14905, 1796740934, "FREE_AGENT")))

x$transaction <- "|16012,14978,12345,"
stopifnot(identical(events(2026)$player_id, "12345"))
invisible(lapply(c("R/cap_accounting_engine.R", "R/saladj_engine.R"), function(f) parse(file=f)))
