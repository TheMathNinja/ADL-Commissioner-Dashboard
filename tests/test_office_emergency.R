source("R/emergency_adds.R")
t <- as.POSIXct("2026-12-15 01:00:00", tz = "UTC")
a <- data.frame(franchise=c("BUF","LAR","BUF","BUF"), player_id=c("16216","16216","99","16216"),
                occurred_at=t+c(1,1,1,3600))
r <- data.frame(id="2026:test",kind="emergency-add",abbreviation="BUF",playerId="16216",
                status="Completed",simulated=FALSE,submittedAt="2026-12-15T01:00:00.000Z",statusAt="2026-12-15T01:00:05Z")
keys <- office_emergency_keys(a,r,2026)
stopifnot(identical(keys, emergency_add_key("BUF","16216",t+1)))
for (bad in list(transform(r, simulated=TRUE),transform(r, status="Failed"),transform(r,kind="accelerate"),
                 transform(r,id="2025:test"),transform(r,status="Nullified")))
  stopifnot(!length(office_emergency_keys(a,bad,2026)))
issued <- data.frame(violation_key=c("illegal_waiver_claim|2026|BUF|16216|2026-12-15","illegal_lineup|2026|LVR|14"))
out <- reconcile_emergency_add_violations(issued,keys,2026,t+60)
stopifnot(!is.na(out$rescinded_at[1]),is.na(out$rescinded_at[2]))
for (scale in c(1,1000)) {
  numeric_receipt <- transform(r,submittedAt=as.numeric(t)*scale,statusAt=as.numeric(t+5)*scale)
  stopifnot(identical(keys,office_emergency_keys(a,numeric_receipt,2026)))
}
