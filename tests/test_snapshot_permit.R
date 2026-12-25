# Six scheduled attempts, each with three nested client retries.
t <- 0
calls <- 0L
denied <- function(url) {
  calls <<- calls + 1L
  stop("MFL permit unavailable; request withheld", call. = FALSE)
}
probe <- function(grant) {
  for (i in 1:3) {
    x <- tryCatch(grant("https://api.myfantasyleague.com/2026/export"), error = identity)
    if (!inherits(x, "error")) return(x)
    t <<- t + 1
  }
  NULL
}
factory <- function(fn) {
  if (!file.exists("R/snapshot_permit.R")) return(fn)
  source("R/snapshot_permit.R")
  snapshot_permit(fn, function() t, function(delay) t <<- t + delay)
}
for (attempt in 1:6) stopifnot(is.null(probe(factory(denied))))
stopifnot(calls == 12L)
calls <- 0L
start <- t
recover <- factory(function(url) {
  if (!calls) denied(url)
  calls <<- calls + 1L
  paste0("new-", calls)
})
stopifnot(probe(recover) == "new-2", t - start == 35, probe(recover) == "new-3")
baseline <- t
other <- factory(function(url) stop("configuration error"))
stopifnot(inherits(try(other("https://api.myfantasyleague.com/"), silent=TRUE), "try-error"), baseline == t)
stopifnot(is.null(factory(function(url) NULL)("https://example.org/")))
cat("Snapshot permit tests passed\n")
