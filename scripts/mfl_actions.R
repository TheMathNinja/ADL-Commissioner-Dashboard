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
        "Content-Type"="application/json", "X-Client"="actions",
        "X-MFL-Queue"=if(path=="permit" && timeout>=6.5) "v1" else "off")
      r <- curl::curl_fetch_memory(paste0("https://league-mfl-budget.fili-mikey.workers.dev/", path), h)
      d <- jsonlite::fromJSON(rawToChar(r$content))
      if (path=="permit" && r$status_code==429L && is.numeric(d$wait) &&
          length(d$wait)==1 && d$wait>0 && d$wait<=60000) return(d$wait)
      if (r$status_code==200L) {
        if (path=="permit" && is.character(d$token) && length(d$token)==1 && nchar(d$token)>=16) {
          held <- if ("heldMs" %in% names(d)) d[["heldMs"]] else 0
          if (!is.numeric(held) || length(held)!=1 || !is.finite(held) ||
              held<0 || held>=5500 || held!=floor(held) || (held>0 && timeout<6.5))
            stop("Invalid permit timing",call.=FALSE)
          return(structure(d$token,held_ms=held))
        }
        if (path=="report" && isTRUE(d$accepted)) return(TRUE)
      }
      stop("Coordinator unavailable", call.=FALSE)
    }
    next_probe <- 0
    grant <- function(url) {
      if (!length(url) || !grepl("^https://([a-z0-9-]+\\.)*myfantasyleague\\.com([/:]|$)",url,ignore.case=TRUE)) return(NULL)
      end <- now()+60
      stale <- 0L
      retried_timeout <- FALSE
      for (i in seq_len(32L)) {
        if (next_probe>=end) break
        remaining <- next_probe-now()
        if (remaining>0) Sys.sleep(remaining)
        start <- now()
        if (start>=end) break
        d <- tryCatch(control("permit","{}",min(7,end-start)),
                      curl_error_operation_timedout=identity, error=function(e) NULL)
        if (inherits(d, "curl_error_operation_timedout")) {
          # Obtain a new permit only. No MFL request has been sent.
          if (retried_timeout || now()+2>=end) break
          retried_timeout <- TRUE
          Sys.sleep(2)
          next
        }
        if (is.null(d)) break
        if (is.character(d)) {
          held <- attr(d,"held_ms")/1000
          next_probe <<- start+held+1
          received <- now()
          if (received>=end) break
          if (received-start+.005<held || received-start-held>1) {
            stale <- stale+1L
            if (stale>=3L) break
            next  # discard this grant and ask the coordinator again
          }
          return(as.character(d))
        }
        next_probe <<- max(next_probe,now()+d/1000)
        # Wait the full refusal interval before spending another request.
        delay <- d/1000+stats::runif(1,0,.090/i^2)
        # Skip a contested slot without shortening the required wait.
        if (i>=3L && d<=1000) delay <- delay+max(0,1-(now()-start))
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
        # Remember the coordinator's minimum cooldown even on lost feedback.
        if (code==429L || (code==503L && length(retry)>0 && nzchar(retry[1]))) {
          seconds <- if (length(retry) && grepl("^[0-9]+$",retry[1])) as.numeric(retry[1]) else 0
          next_probe <<- max(next_probe,now()+max(6,if (is.finite(seconds)) seconds else 0))
        }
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

