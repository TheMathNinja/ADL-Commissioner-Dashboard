source("R/saladj_acceleration.R")
source("R/saladj_league_office.R")
local({
  # A new year, with no dependency on the runner's clock or current NFL week.
  times <- as.numeric(as.POSIXct("2027-09-14 04:00:00", tz = "UTC")) + (0:16) * 7 * 86400
  releases <- as.POSIXct(times - 3600, origin = "1970-01-01", tz = "America/New_York")
  x <- data.frame(CONF = "AFC", DATE = format(releases, "%m/%d/%Y %H:%M:%S"),
    FRAN = "CLE", PLAYER = "Example, Test", SALARY = "10.00", YEARS = "3",
    CONTRACT = "2027 UFA", "2027 PEN" = "", "2028 PEN" = "", "B/R" = "",
    "TR/IB" = "", FG = "", "(S)" = "", JT = "", ACC = "x", "1.XX+" = "",
    "RVSD?" = "", check.names = FALSE)
  y <- apply_saladj_acc_rates(x, 2027, times)
  rate <- as.numeric(y[["2027 PEN"]])
  stopifnot(identical(y[["ACC WK"]], 1:17), all(y[["2028 PEN"]] == "0.00"),
    identical(y, apply_saladj_acc_rates(y, 2027, times)),
    rate[1] == 12, rate[16] == 57, rate[17] == 108,
    all(round_cap_money((rate - 6) * (17:1) / 17) == 6),
    is.na(saladj_acc_week(times[17] + 1, 2027, times)),
    is.na(saladj_acc_week(times[10], 2027, times[1:4])),
    is.na(saladj_acc_week(times[10], 2027, NA_real_)),
    saladj_acc_week(times[1], 2027, times) == 1L,
    saladj_acc_week(times[1] + 1, 2027, times) == 2L)
  # Odd guarantee, suspension, fifth-year premium, standard combined rounding.
  stopifnot(saladj_acc_rate(1.45, 2, TRUE, FALSE, 1.10, 2) == 4.28,
    saladj_acc_rate(1.45, 2, TRUE, FALSE, 1.10, 17) == 37.27,
    saladj_acc_rate(10, 3, FALSE, TRUE, 0, 16) == 28.5,
    saladj_acc_rate(10.71, 4, FALSE, FALSE, 0, 1) == 16.07,
    saladj_acc_rate(24.96, 3, FALSE, FALSE, 0, 7) == 38.13,
    all(vapply(list(0, 18, NA_integer_, 2.5, "3", NULL), function(w)
      is.na(saladj_acc_rate(10, 2, FALSE, FALSE, 0, w)), TRUE)))
  x$ACC <- ""
  x[["B/R"]][2] <- x[["TR/IB"]][3] <- x[["RVSD?"]][4] <- "x"
  x$DATE[5] <- "04/17/2027 12:30:00"
  x$YEARS[6] <- "1"
  receipt <- data.frame(kind = "accelerate", id = "2027:example", conference = "AFC",
    abbreviation = "CLE", player = "Example, Test", release = as.numeric(releases[16]) * 1000,
    status = "Declared", simulated = FALSE)
  z <- apply_saladj_acc_rates(apply_league_office_acc(x, receipt, 2027), 2027, times)
  stopifnot(identical(which(nzchar(z[["2027 PEN"]])), 16L), all(is.na(z[["ACC WK"]][2:6])),
    z[["2027 PEN"]][16] == "57.00", z[["ACC WK"]][16] == 16L)
  check <- list(flags = list(ACC = "x"), current = 57, future = 0, acc_week = 16)
  verify <- function(v) saladj_verify_drop_amount(z[16, ], as.Date("2027-12-27"), v)
  stopifnot(verify(check), !verify(modifyList(check, list(acc_week = 15))),
    !verify(modifyList(check, list(current = 12))), !verify(modifyList(check, list(future = 6))))
  old <- x[1, ]
  old$DATE <- "12/23/2026 23:59:59"
  old$ACC <- "x"
  old[["2026 PEN"]] <- "12.00"
  previous <- apply_saladj_acc_rates(old, 2026, numeric())
  stopifnot(identical(previous[names(old)], old), is.na(previous[["ACC WK"]]))
})
message("Prospective SalAdj acceleration, verified receipt, week boundaries and rate tests passed.")

local({
  source("R/saladj_sheet_write.R")
  template <- saladj_year_one_template(61)
  h <- template$legacy
  empty <- TRUE
  writes <- 0L
  grid <- function() list(tab = "AFC Sal Adj", rows = 61:190, week_header = TRUE,
    empty = function(row) empty, has_formulas = function(row) TRUE, year_one = function(row) h)
  write <- function(tab, cell, formula) {
    stopifnot(tab == "AFC Sal Adj", cell == "I61", grepl("17*", formula, fixed = TRUE),
              grepl("18-C61", formula, fixed = TRUE))
    writes <<- writes + 1L
    h <<- formula
  }
  stage <- function() saladj_prepare_empty_row("test", "AFC", 61, grid, write)
  stage()
  stage()
  stopifnot(h == template$current, writes == 1)
  h <- "=123"
  stopifnot(inherits(try(stage(), silent = TRUE), "try-error"))
  h <- template$legacy
  empty <- FALSE
  stopifnot(inherits(try(stage(), silent = TRUE), "try-error"), writes == 1L)
})
message("Rollover upgrades only a verified empty legacy template and is idempotent.")

local({
  # Week 13 was reconstructed Tuesday at noon for midnight. Week 16 ran late.
  normal <- saladj_week_formula(61)
  stopifnot(startsWith(normal, "=IF(ISNUMBER(B61)"),
    identical(saladj_week_formula(61, "12/08/2026 09:42:14", 2026), normal),
    startsWith(saladj_week_formula(61, "12/29/2026 00:15:00", 2026), "=IF(B61=DATE(2026,12,29),16,"),
    identical(saladj_week_formula(61, "12/29/2026 14:00:00", 2026), normal),
    startsWith(saladj_week_formula(61, "12/14/2026 23:59:00", 2026), "=IF(B61=DATE(2026,12,14),15,"))
})
