source("R/saladj_contract_admin.R")
source("R/saladj_sheet_write.R")
source("R/saladj_drop_automation.R")
source("R/saladj_suspensions.R")
local({
  root <- tempfile()
  dir.create(file.path(root,"roster_snapshots"), recursive=TRUE)
  stamp <- as.POSIXct("2026-12-30 00:03:56", tz="UTC")
  snapshot <- data.frame(season=2026, snapshot_time="2026-12-29T19:12:25Z",
    player_id=c("100", "101", "102", "103", "104", "105", "106"),
    player_status=c("Suspended", "(S)", "Holdout", "IR", "S", "S", "Out"))
  snapshot$snapshot_time[5] <- "2026-12-30T01:00:00Z"
  snapshot$snapshot_time[6] <- "2026-12-26T01:00:00Z"
  write.csv(snapshot,file.path(root,"roster_snapshots","saladj_roster_snapshot_2026_20261229_191225.csv"),row.names=FALSE)
  q <- data.frame(row_key=paste0("txn=|fr=0013|pl=",100:106,"|ts=test"), pair_key="drop|txn=",
                  DATE_sort=stamp, SALARY="5", YEARS="3", FRAN="ARI", CONF="NFC", NOTES="",
                  PLAYER=paste("Test",100:106), check.names=FALSE, "(S)"="")
  stopifnot(identical(saladj_suspension_status(q,2026,root),
    c("suspended","suspended","ordinary","ordinary","review","review","ordinary")))
  q2 <- saladj_apply_suspensions(q,2026,root)
  stopifnot(identical(which(q2[["(S)"]]=="x"),1:2))
  csv <- transform(q,DATE="12/29/2026 19:03:56")
  stopifnot(identical(saladj_recheck_suspensions(csv,q,2026,root)[["(S)"]], q2[["(S)"]]))
  drop <- list(SALARY="5",YEARS="3",ACC="x",JT="",FG="",`(S)`="x",`ACC WK`=17L,`1.XX+`="")
  flags <- list(`(S)`="x",ACC="x",`ENTD?`="",`RVSD?`="")
  check <- function(current, future, wk=17L) saladj_verify_drop_amount(drop,as.Date("2026-12-29"),
     list(flags=flags, current=current, future=future, acc_week=wk))
  stopifnot(check(27,0),!check(54,0),!check(27,0,16L))
  flags[["(S)"]] <- ""
  stopifnot(!check(27,0))
  slot <- function(...) list(verified_schema=TRUE,inputs=list(),flags=flags,penalty_formulas=TRUE,suspension_input="")
  writes <- 0L
  write <- function(ss,data,sheet,range,...) {
    stopifnot(sheet=="NFC Sal Adj", range=="N184", data$value=="x")
    writes <<- writes+1L
    flags[["(S)"]] <<- "x"
  }
  mark <- function() saladj_write_sheet_flag("test","NFC",184,"(S)",list(),slot,write)
  stopifnot(mark(),mark(),writes==1L)
  drop$ACC <- flags$ACC <- ""
  stopifnot(check(1.5,1.5))
  drop$FG <- "x"
  stopifnot(check(4.14,4.14))
  flags[["(S)"]] <- ""
  flags[["ENTD?"]] <- "x"
  stopifnot(inherits(try(mark(),silent=TRUE),"try-error"),writes==1L)
})
message("Release status, sheet safety, half penalties, and independent reconciliation passed.")
