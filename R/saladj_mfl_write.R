if (!exists("saladj_http", mode = "function")) source("R/saladj_http.R")

# The commissioner form is discovered from the official report on each write.
# Revalidate the origin, league, editable fields, and submit control before POST.
saladj_mfl_form <- function(report, report_url, fetch, franchise_id, amount, description) {
  expected_origin <- sub("^([a-z]+://[^/]+).*", "\\1", report_url)
  season_path <- sub("^[^:]+://[^/]+(/[^/]+).*", "\\1", report_url)
  league_id <- httr::parse_url(report_url)$query$L
  validate_url <- function(url) {
    parts <- httr::parse_url(url)
    if (!startsWith(url, paste0(expected_origin, season_path, "/")) ||
        (!is.null(parts$query$L) && !identical(parts$query$L, league_id))) {
      stop("Unexpected MFL salary-adjustment URL")
    }
    url
  }
  links <- rvest::html_elements(report, "table a[href]")
  edit <- links[trimws(rvest::html_text2(links)) == "Edit"]
  forms <- lapply(unique(rvest::html_attr(edit, "href")), function(href) {
    url <- xml2::url_absolute(href, report_url)
    if (!startsWith(url, paste0(expected_origin, season_path, "/"))) return(NULL)
    page <- fetch(validate_url(url))
    form <- rvest::html_elements(page, "form")
    if (identical(Sys.getenv("ADL_SALADJ_FORM_PROBE"), "true")) {
      message("MFL edit page path: ", httr::parse_url(url)$path, "; forms: ", length(form),
              "; adjustment inputs: ", length(rvest::html_elements(page, "input[name^=ADJ_]")))
    }
    form <- Filter(function(x) length(rvest::html_elements(x, paste0("input[name='ADJ_", franchise_id, "']"))) == 1L, as.list(form))
    if (length(form) != 1L) return(NULL)
    list(form = form[[1]], url = url)
  })
  forms <- Filter(Negate(is.null), forms)
  if (length(forms) != 1L) stop("Could not verify the commissioner salary-adjustment editor")
  item <- forms[[1]]
  form <- item$form
  if (!identical(tolower(rvest::html_attr(form, "method")), "post")) stop("Unexpected MFL form method")
  controls <- rvest::html_elements(form, "input[name], button[name]")
  names <- rvest::html_attr(controls, "name")
  types <- tolower(rvest::html_attr(controls, "type"))
  values <- rvest::html_attr(controls, "value")
  values[is.na(values)] <- ""
  adjust <- paste0("ADJ_", franchise_id)
  explain <- paste0("EXP_", franchise_id)
  targets <- grepl("^(ADJ|EXP)_[0-9]{4}$", names)
  if (anyDuplicated(names[targets]) || !all(c(adjust, explain) %in% names[targets]) || any(nzchar(values[targets]))) {
    stop("Unexpected or nonempty MFL adjustment inputs")
  }
  submit <- which(types %in% "submit" & trimws(ifelse(nzchar(values), values, rvest::html_text2(controls))) == "Update Salary Adjustments")
  if (length(submit) != 1L) stop("Could not verify the MFL salary-adjustment submit control")
  keep <- targets | types %in% "hidden"
  keep[submit] <- TRUE
  if (anyDuplicated(names[keep])) stop("Duplicate MFL form controls")
  body <- as.list(stats::setNames(values[keep], names[keep]))
  action <- validate_url(xml2::url_absolute(rvest::html_attr(form, "action"), item$url))
  form_league <- body[["L"]]
  if (is.null(form_league)) form_league <- body[["LEAGUE_ID"]]
  if (is.null(form_league)) form_league <- httr::parse_url(action)$query$L
  if (!identical(form_league, league_id)) stop("Could not verify the MFL salary-adjustment league")
  body[[adjust]] <- formatC(amount, digits = 2, format = "f", decimal.mark = ".")
  body[[explain]] <- description
  deletion <- names[types == "checkbox" & grepl("^D_[0-9]+$", names)]
  can_delete <- sum(names == "DSUBMIT" & values == "Delete Salary Adjustments", na.rm = TRUE) == 1L
  list(url = action, body = body, delete_ids = deletion, can_delete = can_delete)
}

saladj_mfl_json <- function(conn, season, type) {
  url <- sprintf("https://www46.myfantasyleague.com/%d/export", season)
  response <- saladj_http("GET", url, function() httr::GET(url, query = list(TYPE = type, L = "60206", JSON = "1"),
                        conn$auth_cookie, httr::timeout(20), httr::config(followlocation = FALSE),
                        httr::add_headers("Cache-Control" = "no-cache")), paste("MFL export", type))
  if (httr::status_code(response) != 200L) stop("MFL export unavailable: ", type)
  data <- httr::content(response, as = "parsed")[[type]]
  if (is.null(data)) stop("MFL did not return ", type)
  data
}

saladj_prepare_mfl_adjustment <- function(conn, season, franchise, amount, description) {
  if (is.null(conn$auth_cookie)) stop("MFL commissioner login unavailable")
  report <- sprintf("https://www46.myfantasyleague.com/%d/options?L=60206&O=142&SORT=FID&FRANCHISE_ID=0000&DAYS=999", season)
  origin <- "https://www46.myfantasyleague.com"
  session <- httr::handle(origin)
  auth <- conn$auth_cookie
  get <- function(url, retry = TRUE) saladj_http("GET", url, function() httr::GET(url,
    handle = session, auth, httr::timeout(20), httr::config(followlocation = FALSE)),
    "MFL commissioner editor session", retry = retry)
  fetch <- function(url) {
    response <- get(url)
    if (httr::status_code(response) != 200L) stop("MFL commissioner form unavailable")
    xml2::read_html(httr::content(response, as = "text", encoding = "UTF-8"))
  }
  page <- fetch(report)
  links <- rvest::html_elements(page, "a[href]")
  role <- links[trimws(rvest::html_text2(links)) == "Become Commissioner"]
  if (length(role)) {
    href <- unique(rvest::html_attr(role, "href"))
    if (length(href) != 1L) stop("Ambiguous MFL commissioner mode link")
    url <- xml2::url_absolute(href, report)
    parsed <- httr::parse_url(url)
    if (!startsWith(url, sprintf("%s/%d/logout?", origin, season)) ||
        !identical(parsed$query$L, "60206") || is.null(parsed$query$BECOME)) {
      stop("Unexpected MFL commissioner mode link")
    }
    response <- get(url, retry = FALSE)
    if (!httr::status_code(response) %in% c(200L, 302L, 303L)) stop("MFL commissioner mode unavailable")
    cookies <- httr::cookies(response)
    if (nrow(cookies)) {
      existing <- strsplit(if (is.null(auth$options$cookie)) "" else auth$options$cookie, ";\\s*")[[1]]
      existing <- existing[!sub("=.*", "", existing) %in% cookies$name]
      auth <- httr::config(cookie = paste(c(existing, paste0(cookies$name, "=", cookies$value)), collapse = "; "))
    }
    page <- fetch(report)
  }
  request <- saladj_mfl_form(page, report, fetch, franchise, amount, description)
  request$session <- session
  request$auth <- auth
  request
}

saladj_mfl_drop_io <- function(conn, season, franchise, player, day, description) {
  read <- function() {
    data <- saladj_waiver_nodes(saladj_mfl_json(conn, season, "salaryAdjustments")$salaryAdjustment)
    if (!length(data) || any(vapply(data, function(row) is.null(row$id) || is.null(row$franchise_id), TRUE))) {
      return(list(verified = FALSE, verification_issue = "salary-adjustment feed was empty or omitted adjustment/franchise IDs"))
    }
    entries <- Filter(function(row) {
      text <- as.character(row$description)
      if (length(text) != 1L || !identical(row$franchise_id, franchise)) return(FALSE)
      date <- sub("^.*[Dd]ropped[ ]+([0-9]{1,2}/[0-9]{1,2}/[0-9]{2,4}).*$", "\\1", text)
      isTRUE(saladj_sheet_day(date) == day) && description_matches_expected(text, player, FALSE)
    }, data)
    amounts <- vapply(entries, function(row) parse_amount(row$amount), 0)
    list(entries = entries, verified = all(is.finite(amounts)), cents = round(amounts * 100),
         verification_issue = "matching adjustment has an unreadable amount")
  }
  post <- function(sheet) {
    req <- saladj_prepare_mfl_adjustment(conn, season, franchise, sheet$expected_cents / 100, description)
    response <- saladj_http("POST", req$url, function() httr::POST(req$url, body = req$body, encode = "form", req$auth, handle = req$session,
                           httr::timeout(25), httr::config(followlocation = FALSE)), "MFL salary adjustment submit")
    if (!httr::status_code(response) %in% c(200L, 302L, 303L)) stop("MFL did not acknowledge salary adjustment")
  }
  list(read = read, post = post)
}
