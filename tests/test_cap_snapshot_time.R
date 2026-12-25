source("R/saladj_contract_admin.R")
for (expr in parse("scripts/check_saladj_reconciliation.R")) {
  if (is.call(expr) && identical(expr[[1]], as.name("<-")) &&
      as.character(expr[[2]])[1] %in% c("missing_entry_affected_official_snapshot","snapshot_entry_times")) eval(expr)
}
sheet <- data.frame(franchise=c("DEN","WAS"),player=c("C. Rodriguez","J. Eboigbe"),
                    entered_at="12/22/2026",input_salary=c(5,3.04))
curator <- data.frame(franchise=sheet$franchise,player=c("Chris Rodriguez","Justin Eboigbe"),
                      salary_amount=sheet$input_salary,is_cash_trade=FALSE,
                      row_date=parse_saladj_date(c("12/22/2026 17:38:28","12/22/2026 17:54:21"),2026))
cutoff <- as.POSIXct("2026-12-22 05:07:44",tz="UTC")
resolve <- function(d) {
 if (!exists("snapshot_entry_times")) return(parse_saladj_date(sheet$entered_at,2026))
 snapshot_entry_times(sheet,d,2026,0.01)
}
times <- resolve(curator)
stopifnot(all(times == curator$row_date),!missing_entry_affected_official_snapshot(times[1],cutoff),
          missing_entry_affected_official_snapshot(times[2],cutoff+86400))
before <- curator
before$row_date[1] <- cutoff - 1
stopifnot(missing_entry_affected_official_snapshot(resolve(before)[1],cutoff))
stopifnot(resolve(rbind(curator,before))[1] == parse_saladj_date(sheet$entered_at[1],2026))
cat("PASS December drops, cutoff and ambiguous identity\n")
