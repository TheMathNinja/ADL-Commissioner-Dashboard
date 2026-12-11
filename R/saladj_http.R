# Share pacing and cooldown across the direct SalAdj requests in this process.
saladj_http <- local({
  next_mfl <- 0
  next_sheets_read <- 0
  cooldown <- list()
  function(method, url, request, operation, retry = method == "GET",
           now = function() as.numeric(Sys.time()), sleep = Sys.sleep) {
    parts <- httr::parse_url(url)
    host <- parts$hostname
    mfl <- endsWith(host, ".myfantasyleague.com")
    service <- if (mfl) "mfl" else host
    sheets_read <- host == "sheets.googleapis.com" && method == "GET"
    # Exclude queries, headers, bodies and spreadsheet identifiers from logs.
    path <- sub("(/?v4/spreadsheets/)[^/]+", "\\1<sheet>", parts$path)
    endpoint <- paste0(host, "/", sub("^/", "", path))
    for (attempt in seq_len(if (retry) 5L else 1L)) {
      ready <- max(if (mfl) next_mfl else if (sheets_read) next_sheets_read else 0, if (is.null(cooldown[[service]])) 0 else cooldown[[service]])
      wait <- ready - now()
      if (wait > 0) sleep(wait)
      if (mfl) next_mfl <<- now() + 6
      if (sheets_read) next_sheets_read <<- now() + 1.3
      response <- request()
      status <- httr::status_code(response)
      if (status != 429L) {
        if (status >= 400L) httr::stop_for_status(response, task = paste(method, endpoint, operation))
        return(response)
      }
      header <- httr::headers(response)[["retry-after"]]
      delay <- suppressWarnings(as.numeric(header))
      if (length(delay) != 1L || !is.finite(delay)) {
        expiry <- if (length(header)) suppressWarnings(curl::parse_date(header)) else NA
        delay <- if (length(expiry) && !is.na(expiry)) as.numeric(expiry) - now() else 0
      }
      backoff <- if (mfl) 6 * 2^(attempt - 1L) else 5 * 2^(attempt - 1L)
      delay <- max(delay, backoff + stats::runif(1, 0, 1))
      cooldown[[service]] <<- now() + delay
      detail <- sprintf("HTTP 429 %s %s (%s), attempt %d; cooldown %.0fs", method, endpoint, operation, attempt, delay)
      message(detail)
      if (!retry || attempt == 5L || delay > 120) stop(detail, call. = FALSE)
    }
  }
})
