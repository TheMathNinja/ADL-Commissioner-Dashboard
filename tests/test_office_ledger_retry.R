source("R/saladj_league_office.R")
local({
  exercise <- function(codes, retry = NULL, body = '{"season":2026,"receipts":[]}') {
    calls <- 0L
    waits <- numeric()
    fetch <- function() {
      calls <<- calls + 1L
      code <- codes[calls]
      if (!code) stop("secret fixture")
      structure(list(status_code=code, headers=list("retry-after"=retry), content=charToRaw(body)), class="response")
    }
    result <- tryCatch(office_ledger_read(2026, fetch, function(n) waits <<- c(waits,n)), error=conditionMessage)
    list(result=result, calls=calls, waits=waits)
  }
  x <- exercise(c(503,503,200))
  stopifnot(is.data.frame(x$result), x$calls==3, identical(x$waits,c(15,45)))
  stopifnot(is.data.frame(exercise(c(0,200))$result),exercise(c(429,200),"40")$waits==40)
  for (code in c(301,400,401,403,404)) stopifnot(exercise(code)$calls==1)
  stopifnot(exercise(429,"300")$calls==1,exercise(503,"invalid")$calls==1)
  stopifnot(grepl("503",exercise(rep(503,3))$result),!grepl("secret",exercise(rep(0,3))$result))
  for (bad in c('{"season":2026}', '{"season":2026,"receipts":null}', '{"season":2026,"receipts":{}}',
                '{"season":2025,"receipts":[]}', 'invalid')) stopifnot(is.character(exercise(200,body=bad)$result))
  stopifnot(nrow(exercise(200,body='{"season":2026,"receipts":[{"kind":"accelerate"}]}')$result)==1)
})
message("PASS bounded ledger retry and receipt safeguards")
