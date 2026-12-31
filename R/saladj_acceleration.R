# Rate in millions displayed in Contract Admin and posted to MFL. Only the
# deferred component must recover a full season across the remaining snapshots.
source("R/cap_money.R")
saladj_acc_start <- as.Date("2026-12-24")
saladj_valid_week <- function(week) length(week) == 1L && is.numeric(week) && week %in% 1:17

saladj_acc_rate <- function(salary, years, fg, suspended, plus, week) {
  if (!saladj_valid_week(week) || !is.finite(salary) || salary <= 0 ||
      !years %in% 1:6 || !is.finite(plus)) return(NA_real_)
  scale <- if (suspended) 0.5 else 1
  if (fg) {
    # The sheet gives the odd $10k to Year 1 after rounding the guarantee.
    total <- round_cap_money(scale * (salary * sum(1.1 ^ (0:(years - 1L))) + plus))
    current <- ceiling(round(100 * total) / 2) / 100
    future <- total - current
  } else {
    current <- round_cap_money(scale * 0.6 * salary)
    future <- round_cap_money(scale * 0.3 * salary * (years - 1L))
    total <- round_cap_money(scale * (0.6 * salary + 0.3 * salary * (years - 1L)))
  }
  if (week == 1) return(total) # preserve existing combined rounding
  round_cap_money(current + 17 * future / (18 - week))
}

# Compare the original ET release instant with actual UTC captures, independent
# of the refresh date. Never silently assign Week 1 to an incomplete archive.
saladj_acc_cutoffs <- function(season, root = "data/cap_accounting") {
  files <- file.path(root, season, "adjustment_snapshots", paste0(season, "w", 1:17, "_ADLsalaryadjustments.csv"))
  weeks <- which(file.exists(files))
  if (!identical(weeks, seq_along(weeks))) return(NA_real_)
  times <- vapply(weeks, function(w) {
    x <- read.csv(files[w], nrows = 1L)
    if (!nrow(x) || !isTRUE(x$season == season && x$week == w)) return(NA_real_)
    # A reconstructed roster credits the historical instant, not its later run.
    meta <- file.path(root, season, paste0(season, "w", w, "_ADLsalarycapmetadata.csv"))
    if (file.exists(meta)) {
      m <- read.csv(meta, colClasses = "character")
      if (nrow(m) != 1L || !isTRUE(m$season == season && m$week == w)) return(NA_real_)
      stamp <- m$reconstructed_as_of_utc
      if (length(stamp) && !is.na(stamp) && nzchar(stamp))
        return(as.numeric(as.POSIXct(stamp, tz = "UTC", format = "%Y-%m-%dT%H:%M:%SZ")))
    }
    as.numeric(as.POSIXct(x$captured_at_utc, tz = "UTC", format = "%Y-%m-%d %H:%M:%S"))
  }, numeric(1))
  if (anyNA(times) || any(diff(times) <= 0)) return(NA_real_)
  times
}

saladj_acc_week <- function(release, season, cutoffs) {
  if (anyNA(cutoffs) || is.na(release)) return(NA_integer_)
  week <- 1L + sum(cutoffs < as.numeric(release))
  if (week > 17L) return(NA_integer_)
  if (week > length(cutoffs)) {
    # Hold overdue captures for review, including a missing first file.
    deadline <- if (week == 1L) as.numeric(as.POSIXct(paste0(season, "-09-22"), tz = "America/New_York")) else
      tail(cutoffs, 1) + 8 * 86400
    if (as.numeric(release) >= deadline) return(NA_integer_)
  }
  week
}

apply_saladj_acc_rates <- function(rows, season, cutoffs = saladj_acc_cutoffs(season)) {
  rows[["ACC WK"]] <- rep(NA_integer_, nrow(rows))
  if (!nrow(rows)) return(rows)
  tz <- "America/New_York"
  releases <- as.POSIXct(strptime(rows$DATE, "%m/%d/%Y %H:%M:%S", tz = tz))
  days <- as.Date(releases, tz = tz)
  marked <- function(x) grepl("^(x|true|1|yes)$", trimws(x), ignore.case = TRUE)
  years <- suppressWarnings(as.numeric(rows$YEARS))
  plus <- suppressWarnings(as.numeric(rows[["1.XX+"]]))
  plus[is.na(rows[["1.XX+"]]) | !nzchar(trimws(rows[["1.XX+"]]))] <- 0
  eligible <- days >= saladj_acc_start & (days >= as.Date(paste0(season, "-07-01")) | marked(rows$JT)) &
    !marked(rows[["RVSD?"]]) & !marked(rows[["B/R"]]) & !marked(rows[["TR/IB"]]) &
    (years > 1 | plus > 0)
  for (i in which(eligible)) {
    # Include a suggested week for later declarations. Only confirmed ACCs
    # populate the two PEN fields. Never multiply the previous export's rate.
    week <- saladj_acc_week(releases[i], season, cutoffs)
    rows[["ACC WK"]][i] <- week
    if (!marked(rows$ACC[i])) next
    rate <- saladj_acc_rate(as.numeric(rows$SALARY[i]), years[i], marked(rows$FG[i]),
                            marked(rows[["(S)"]][i]), plus[i], week)
    if (is.na(rate)) {
      warning("ACC needs snapshot/terms review for ", rows$FRAN[i], " / ", rows$PLAYER[i])
      rows[[paste(season, "PEN")]][i] <- NA_character_
      rows[[paste(season + 1L, "PEN")]][i] <- NA_character_
      next
    }
    rows[[paste(season, "PEN")]][i] <- sprintf("%.2f", rate)
    rows[[paste(season + 1L, "PEN")]][i] <- "0.00"
  }
  rows
}
