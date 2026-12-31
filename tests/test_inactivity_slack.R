source('R/inactivity_slack.R')
d <- tempfile()
Sys.setenv(INACTIVITY_OUTBOX=d)
check <- function(type,severity="violation") {
  rows <- data.frame(alert_type=type,severity=severity,franchise="DEN")
  queue_adl_inactivity(rows,"owner@example.org","private body",2026)
}
check("Offseason Inactivity Review Gap")
check("Illegal Lineup Warning","warning")
check("In-Season Inactivity Violation","info")
stopifnot(length(list.files(d))==0)
for (name in c("In-Season","Offseason"))check(paste(name,"Inactivity Violation"))
messages <- lapply(list.files(d,full.names=TRUE),jsonlite::read_json)
stopifnot(length(messages)==2, all(vapply(messages,function(x)x$league=="ADL" && x$body=="private body" && length(x$recipients)==1,logical(1))),
          setequal(sapply(messages,function(x)x$kind),c("in-season","offseason")))
coalesce_col <- function(rows, names, default) rows$consecutive_days
roster_cap_email_type <- function(type, days, season, checked_date) {
  ifelse(days == 2, "Roster Cap Violation (Inactivity Violation)", "Roster Cap Exceeded (1st Consecutive)")
}
cap <- data.frame(alert_type="Roster Cap Violation", severity="violation", franchise="DEN", consecutive_days=1L)
queue_adl_inactivity(cap,"owner@example.org","cap",2026,as.Date("2026-10-07"))
stopifnot(length(list.files(d))==2)
cap$consecutive_days <- 2L
queue_adl_inactivity(cap,"owner@example.org","cap",2026,as.Date("2026-10-08"))
stopifnot(length(list.files(d))==3)
