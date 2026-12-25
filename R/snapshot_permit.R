# One process per outer snapshot attempt. Only delay the client's next
# permit request. Never retry the HTTP operation here or retain a grant.
snapshot_permit <- function(grant, clock = function() unname(proc.time()[3]), pause = Sys.sleep) {
  force(grant)
  withheld <- "MFL permit unavailable; request withheld"
  resume <- NULL
  waited <- FALSE
  function(url) {
    if (!is.null(resume) && length(url) &&
        grepl("^https://([a-z0-9-]+[.])*myfantasyleague[.]com([/:]|$)", url, ignore.case = TRUE)) {
      if (waited) stop(withheld, call. = FALSE)
      waited <<- TRUE
      delay <- resume - clock()
      if (delay > 0) pause(delay)
    }
    tryCatch({
      id <- grant(url)
      if (!is.null(id)) resume <<- NULL
      id
    }, error = function(e) {
      if (identical(conditionMessage(e), withheld)) resume <<- clock() + 35
      stop(e)
    })
  }
}
