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
    read <- function(source = get("salaries")) {
      u <- Filter(function(x) identical(x$unit, target), source$leagueUnit)
      stopifnot(length(u) == 1L)
      p <- Filter(function(x) identical(x$id, a$player_id), u[[1]]$player)
      stopifnot(length(p) == 1L)
      award_contract_state(p[[1]], a, season)
    }
    if (read(salaries) == "verified") next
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
