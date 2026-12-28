# Exercise the production permit loop without MFL, credentials or real sleeps.
find_grant <- function(x, target=quote(grant)) {
  if (!is.call(x) && !is.expression(x)) return(NULL)
  if (is.call(x) && identical(x[[1]], quote(`<-`)) && identical(x[[2]], target)) return(x[[3]])
  for (item in as.list(x)) {
    found <- find_grant(item,target)
    if (!is.null(found)) return(found)
  }
}
check <- function(timeout, recover, expected) {
  calls <- 0L
  now <- function() 1
  Sys.sleep <- function(...) NULL
  control <- function(...) {
    calls <<- calls+1L
    if (recover && calls==2L) return("fresh-token-for-test")
    if (timeout) stop(errorCondition("timeout",class="curl_error_operation_timedout"))
    stop("invalid response")
  }
  next_probe <- 0
  grant <- eval(find_grant(parse("scripts/mfl_actions.R")))
  value <- tryCatch(grant("https://www46.myfantasyleague.com/2026/export"), error=function(e) NULL)
  stopifnot(calls==expected, identical(value, if (timeout && recover) "fresh-token-for-test" else NULL))
}
check(TRUE,TRUE,2)
check(TRUE,FALSE,2)
check(FALSE,TRUE,1)
local({
  clock <- 0
  calls <- 0L
  now <- function() clock
  Sys.sleep <- function(delay) {
    stopifnot(delay >= refused/1000)
    clock <<- clock+delay
  }
  refused <- 0
  control <- function(...) {
    calls <<- calls+1L
    phase <- clock %% 1
    clock <<- clock+.100
    if (calls>1L && phase<.025) return("fresh-token-for-test")
    refused <<- ceiling((1-phase)*1000)
    refused
  }
  next_probe <- 0
  grant <- eval(find_grant(parse("scripts/mfl_actions.R")))
  stopifnot(grant("https://www46.myfantasyleague.com/2026/export")=="fresh-token-for-test",calls<=4L)
})
local({
  clock <- 10
  next_probe <- 0
  polls <- c()
  now <- function() clock
  Sys.sleep <- function(delay) clock <<- clock+delay
  control <- function(...) {
    polls <<- c(polls, clock)
    clock <<- clock+.125
    paste0("fresh-",length(polls))
  }
  grant <- eval(find_grant(parse("scripts/mfl_actions.R")))
  for (n in 1:3) stopifnot(grant("https://api.myfantasyleague.com/2026/export")==paste0("fresh-",n))
  stopifnot(identical(polls,c(10,11,12)))
  next_probe <- clock+61
  stopifnot(inherits(try(grant("https://api.myfantasyleague.com/2026/export"),silent=TRUE),"try-error"),length(polls)==3)
})
local({
  # Extract the report closure from the same source without activating httr.
  expr <- parse("scripts/mfl_actions.R")
  clock <- 10
  now <- function() clock
  next_probe <- 0
  posts <- character()
  control <- function(path,...) posts <<- c(posts,path)
  report <- eval(find_grant(expr, quote(report)))
  report("test",structure(list(status_code=503L,headers=list("retry-after"="90")),class="response"))
  grant <- eval(find_grant(expr))
  stopifnot(next_probe==100, inherits(try(grant("https://www46.myfantasyleague.com/2026/export"),silent=TRUE),"try-error"),identical(posts,"report"))
})
