# Loaded only by selected operational Rscript steps. httr is the transport for
# ffscrapr as well as the direct MFL reads and writes. Never serialize a request.
if (Sys.getenv("GITHUB_ACTIONS") == "true" &&
    (any(grepl("test_mfl_salary_noop_write[.]R", commandArgs())) || !any(grepl("(^|[/=])test[_-]|^--self-test", commandArgs())))) {
  .mfl_actions <- local({
    if (!requireNamespace("httr", quietly=TRUE) ||
        !requireNamespace("jsonlite", quietly=TRUE) ||
        !requireNamespace("curl", quietly=TRUE)) stop("Missing MFL transport dependencies")
    if (nchar(Sys.getenv("MFL_ACTIONS_TOKEN"))<32L) stop("MFL Actions secret missing; request withheld")
    now <- function() as.numeric(Sys.time())
    control <- function(path, payload, timeout) {
      h <- curl::new_handle(post=TRUE, postfields=payload, followlocation=FALSE,
                            timeout_ms=as.integer(timeout*1000+1))
      curl::handle_setheaders(h, Authorization=paste("Bearer", Sys.getenv("MFL_ACTIONS_TOKEN")),
        "User-Agent"="MFL-Shared-Actions/1.0",
        "Content-Type"="application/json", "X-Client"="actions")
      r <- curl::curl_fetch_memory(paste0("https://league-mfl-budget.fili-mikey.workers.dev/", path), h)
      d <- jsonlite::fromJSON(rawToChar(r$content))
      if (path=="permit" && r$status_code==429L && is.numeric(d$wait) &&
          length(d$wait)==1 && d$wait>0 && d$wait<=60000) return(d$wait)
      if (r$status_code==200L) {
        if (path=="permit" && is.character(d$token) && length(d$token)==1 && nchar(d$token)>=16) return(d$token)
        if (path=="report" && isTRUE(d$accepted)) return(TRUE)
      }
      stop("Coordinator unavailable", call.=FALSE)
    }
    grant <- function(url) {
      if (!length(url) || !grepl("^https://([a-z0-9-]+\\.)*myfantasyleague\\.com([/:]|$)",url,ignore.case=TRUE)) return(NULL)
      end <- now()+60
      stale <- 0L
      for (i in seq_len(32L)) {
        start <- now()
        if (start>=end) break
        d <- tryCatch(control("permit","{}",min(3,end-start)), error=function(e) NULL)
        if (is.null(d)) break
        if (is.character(d)) {
          received <- now()
          if (received>=end) break
          if (received-start>1) {
            stale <- stale+1L
            if (stale>=3L) break
            next  # discard this grant and ask the coordinator again
          }
          return(d)
        }
        # Time only the next poll. The coordinator still authorizes each
        # send. Reduce jitter after misses so waiters get a turn.
        rtt <- min(.25,max(0,now()-start))
        delay <- max(.005,d/1000-rtt+stats::runif(1,0,.090/i^2))
        if (now()+delay>=end) break
        Sys.sleep(delay)
      }
      stop("MFL permit unavailable; request withheld",call.=FALSE)
    }
    report <- function(id,r) {
      if (is.null(id)) return(invisible(NULL))
      tryCatch({
        code <- if (inherits(r,"response")) as.integer(r$status_code) else 599L
        retry <- if (inherits(r,"response")) r$headers[["retry-after"]] else NULL
        control("report",jsonlite::toJSON(list(token=id,status=code,
          retry=if (length(retry)) substr(as.character(retry[1]),1,64) else ""), auto_unbox=TRUE),2)
      }, error=function(e) message("::warning::MFL feedback unavailable; preserve original outcome"))
      invisible(NULL)
    }
    list(grant=grant,report=report)
  })
  # Use R's supported tracing interface in the current process only. The
  # original httr library still owns credentials, connections and HTTP errors.
  invisible(base::trace("request_perform", where=asNamespace("httr"), print=FALSE,
    tracer=quote({
      .mfl_grant_id <- .GlobalEnv$.mfl_actions$grant(req$url)
    }), exit=quote({
      if (exists(".mfl_grant_id", inherits=FALSE) && !is.null(.mfl_grant_id))
        .GlobalEnv$.mfl_actions$report(.mfl_grant_id,returnValue(NULL))
    })))
}

