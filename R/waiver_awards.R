# An extension after pickup supersedes the original award for comparison only.
# Never infer an extension from the MFL label alone, or use it to authorize a write.
award_ext_grid <- function() {
  credentials <- get_google_service_account_path()
  stopifnot(nzchar(credentials))
  googlesheets4::gs4_auth(path = credentials)
  id <- Sys.getenv("CONTRACT_ADMIN_SHEET_ID", "1Pyw8qVfiBlXNuX0lW0LdjRnBiijfbo2BXHfZMWwLLaw")
  as.matrix(googlesheets4::read_sheet(ss = id, sheet = "EXT", range = "A1:AY",
    col_names = FALSE, col_types = "c", .name_repair = "minimal"))
}

award_extension_matches <- function(p, a, season, league, grid = award_ext_grid()) {
  if (!isTRUE(season == 2026 && a$verified_source &&
              identical(p$id, a$player_id) && identical(p$contractInfo, paste(season, "iEXT")) &&
              identical(a$contract, paste(season, "UFA")) && a$years == 1 &&
              is.finite(a$salary) && a$salary > 0 && nzchar(p$salary))) return(FALSE)
  team <- Filter(function(f) identical(f$id, a$claiming_franchise_id), league$franchises$franchise)
  if (length(team) != 1L || !isTRUE(grepl("^[A-Z]{2,3}$", team[[1]]$abbrev))) return(FALSE)
  if (!isTRUE(grepl("^[A-Za-z'-]+ .+$", a$player))) return(FALSE)
  name <- paste0(substr(a$player, 1, 1), ". ", sub("^[^ ]+ ", "", a$player))
  offset <- switch(a$conference, NFC = 0L, AFC = 26L, stop("Unknown conference"))
  block <- grid[,offset + c(1,2,3,4,5,7,24,25),drop=FALSE]
  if (!identical(unname(block[1,]), c(paste(a$conference,"PLAYER"),"GM","PREV SAL",
      "PREV YRS","EXT YRS","WEEK","NEW SAL","NEW YRS"))) return(FALSE)
  hit <- which(block[,1] == name & block[,2] == team[[1]]$abbrev)
  if (length(hit) != 1L) return(FALSE)
  row <- unname(block[hit,])
  money <- function(x) {
    if (!isTRUE(grepl("^[$]?[0-9]+([.][0-9]{1,2})?$", x))) return(NA_real_)
    as.numeric(sub("^[$]", "", x))
  }
  isTRUE(money(row[3]) == a$salary && row[4] == "1" && row[5] %in% as.character(1:5) &&
         row[6] %in% as.character(1:18) && money(row[7]) > 0 && money(row[7]) == money(p$salary) &&
         row[8] == as.character(1L + as.integer(row[5])) && identical(p$contractYear, row[8]))
}

# A scheduled time estimates clearance. The next ownership event determines
# whether a drop actually ended with a waiver award, including delayed runs.
match_waiver_awards <- function(drops, arrivals) {
  key <- function(x) paste(x$CONF, x$player_id, sep = "/")
  ds <- split(seq_len(nrow(drops)), key(drops))
  moves <- split(seq_len(nrow(arrivals)), key(arrivals))
  matched <- rep(NA_integer_, nrow(drops))
  for (i in which(arrivals$arrival_type %in% c("WAIVER", "BBID_WAIVER"))) {
    a <- arrivals[i, ]
    k <- key(a)
    prior <- ds[[k]]
    prior <- prior[which(drops$drop_time[prior] < a$arrival_time)]
    if (!length(prior)) next
    last <- prior[drops$drop_time[prior] == max(drops$drop_time[prior])]
    if (length(last) != 1L || !isTRUE(drops$drop_franchise_id[last] != a$arrival_franchise_id)) next
    j <- moves[[k]]
    between <- j[arrivals$arrival_time[j] > drops$drop_time[last] &
                 arrivals$arrival_time[j] <= a$arrival_time]
    if (length(between) == 1L && isTRUE(between == i)) matched[last] <- i
  }
  keep <- which(!is.na(matched))
  data.frame(row_key = drops$drop_row_key[keep],
             waiver_claimed_by_franchise_id = arrivals$arrival_franchise_id[matched[keep]],
             waiver_claimed_at = arrivals$arrival_time[matched[keep]])
}

award_contract_state <- function(p, claim, season) {
  if (!isTRUE(is.finite(claim$salary) && claim$salary > 0 &&
              claim$years %in% 1:6 && !is.na(claim$contract) &&
              grepl("^[[:alnum:] .+^/*-]+$", claim$contract))) stop("Unverified original waiver terms")
  salary <- as.character(p$salary)
  if (length(salary) != 1L || !identical(as.character(p$id), claim$player_id)) stop("Missing salary field or player")
  terms <- identical(as.character(p$contractYear), as.character(claim$years)) &&
           identical(p$contractInfo, claim$contract)
  if (terms && isTRUE(abs(as.numeric(salary) - claim$salary) < 0.001)) return("verified")
  reset <- identical(p$contractYear, "1") && identical(p$contractInfo, paste(season, "UFA"))
  if (salary == "" && (terms || reset)) return("restore")
  stop("Conflicting waiver contract requires review")
}

award_owner <- function(rosters, claim) {
  owners <- unlist(lapply(saladj_waiver_nodes(rosters$franchise), function(f) {
    if ((as.integer(f$id) <= 16L) != (claim$conference == "NFC")) return(NULL)
    if (any(vapply(saladj_waiver_nodes(f$player), function(p) identical(p$id, claim$player_id), TRUE))) f$id
  }))
  identical(unname(owners), claim$claiming_franchise_id)
}

# Only re-read the current copy. A later owner, trade or new drop supersedes
# a historical award. Never write to the league-wide salary unit.
repair_award_contracts <- function(conn, season, claims, now = Sys.time(),
                                   post = httr::POST, status = httr::status_code) {
  times <- as.POSIXct(claims$claimed_at_utc, tz = "UTC")
  recent <- which(times <= now & times >= now - 7 * 86400)
  if (!length(recent)) return(invisible(NULL))
  get <- function(type) saladj_mfl_json(conn, season, type)
  rosters <- get("rosters")
  league <- get("league")
  stopifnot(identical(league$id, "60206"), identical(league$playerLimitUnit, "CONFERENCE"))
  salaries <- get("salaries")
  failures <- character()
  for (i in recent) tryCatch({
    a <- claims[i, ]
    stopifnot(a$conference %in% c("NFC","AFC"),
              (as.integer(a$claiming_franchise_id) <= 16L) == (a$conference == "NFC"))
    if (!award_owner(rosters, a)) next
    unit <- Filter(function(x) identical(toupper(x$name), a$conference), league$conferences$conference)
    stopifnot(length(unit) == 1L, grepl("^[0-9]{2}$", unit[[1]]$id), grepl("^[0-9]+$", a$player_id))
    target <- paste0("CONFERENCE", unit[[1]]$id)
    read <- function(source = get("salaries"), review = FALSE) {
      u <- Filter(function(x) identical(x$unit, target), source$leagueUnit)
      stopifnot(length(u) == 1L)
      p <- Filter(function(x) identical(x$id, a$player_id), u[[1]]$player)
      stopifnot(length(p) == 1L)
      if (review && award_extension_matches(p[[1]], a, season, league)) return("extended")
      award_contract_state(p[[1]], a, season)
    }
    if (read(salaries, review = TRUE) %in% c("verified", "extended")) next
    if (!isTRUE(a$verified_source)) stop("Missing original franchise snapshot")
    auth <- saladj_prepare_mfl_adjustment(conn, season, a$drop_franchise_id, 1, "Verify commissioner access")
    tx <- get("transactions")$transaction
    if (!award_is_current(tx, a, times[i])) stop("Award superseded or unverified")
    if (!award_owner(get("rosters"), a) || read() != "restore") next
    xml <- sprintf('<salaries><leagueUnit unit="%s"><player id="%s" salary="%.2f" contractYear="%d" contractInfo="%s"/></leagueUnit></salaries>',
                   target, a$player_id, a$salary, as.integer(a$years), a$contract)
    url <- sprintf("https://www46.myfantasyleague.com/%d/import?TYPE=salaries&L=60206", season)
    response <- post(url, body = list(APPEND = "1", DATA = xml), encode = "form",
                           auth$auth, handle = auth$session, httr::timeout(20), httr::config(followlocation = FALSE))
    stopifnot(status(response) == 200L, read() == "verified", award_owner(get("rosters"), a))
    message("Verified restored waiver salary for ", a$conference, " player ", a$player_id)
  }, error = function(e) {
    failures <<- c(failures, paste(claims$player_id[i], conditionMessage(e)))
  })
  failures
}

award_is_current <- function(tx, a, at) {
  matches <- 0L
  for (x in tx) {
    if (as.numeric(x$timestamp) < as.numeric(at)) next
    ids <- strsplit(paste(x$added, x$dropped, x$transaction, sep = ","), "[^0-9]+")[[1]]
    if (!a$player_id %in% ids) next
    if (is.null(x$franchise) || !grepl("^[0-9]{4}$", x$franchise)) return(FALSE)
    if ((as.integer(x$franchise) <= 16L) != (a$conference == "NFC")) next
    if (as.numeric(x$timestamp) == as.numeric(at) && x$type %in% c("WAIVER","BBID_WAIVER") &&
        identical(x$franchise, a$claiming_franchise_id) &&
        a$player_id %in% strsplit(x$added, ",")[[1]]) matches <- matches + 1L
    else if (!x$type %in% c("LINEUP", "IR", "TAXI_SQUAD")) return(FALSE)
  }
  matches == 1L
}

# Only the exact single adjustment generated for this drop is eligible.
# Never forward the edit form's other checkboxes, amounts or explanations.
undo_award_penalty <- function(conn, season, a, actual, description, expected,
                               post = httr::POST, status = httr::status_code) {
  stopifnot(length(actual$entries) == 1L, length(actual$cents) == 1L,
            expected > 0, actual$cents == expected)
  entry <- actual$entries[[1]]
  stopifnot(identical(entry$description, description),
            identical(entry$franchise_id, a$drop_franchise_id),
            grepl("^[0-9]+$", entry$id))
  get <- function(type) saladj_mfl_json(conn, season, type)
  at <- as.POSIXct(a$claimed_at_utc, tz = "UTC")
  stopifnot(award_is_current(get("transactions")$transaction, a, at),
            award_owner(get("rosters"), a))
  req <- saladj_prepare_mfl_adjustment(conn, season, a$drop_franchise_id, expected / 100, description)
  field <- paste0("D_", entry$id)
  stopifnot(isTRUE(req$can_delete), sum(req$delete_ids == field, na.rm = TRUE) == 1L,
            identical(req$url, sprintf("https://www46.myfantasyleague.com/%d/csetup", season)),
            identical(req$body$LEAGUE_ID, "60206"), identical(req$body$C, "SALADJ"))
  body <- req$body[c("form_name", "LEAGUE_ID", "C", "input_expires")]
  stopifnot(!anyNA(names(body)))
  body[[field]] <- "on"
  body$DSUBMIT <- "Delete Salary Adjustments"
  live <- Filter(function(x) identical(x$id, entry$id), get("salaryAdjustments")$salaryAdjustment)
  stopifnot(length(live) == 1L, identical(live[[1]]$description, description),
            identical(live[[1]]$franchise_id, entry$franchise_id),
            identical(live[[1]]$amount, entry$amount), identical(live[[1]]$timestamp, entry$timestamp))
  response <- post(req$url, body = body, encode = "form", req$auth, handle = req$session,
                         httr::timeout(20), httr::config(followlocation = FALSE))
  stopifnot(status(response) %in% c(200L,302L,303L))
}
