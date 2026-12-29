source("R/waiver_awards.R")
source("R/saladj_waivers.R")
source("R/saladj_drop_stage.R")
local({
  at <- as.POSIXct("2026-12-22 10:00:00", tz="UTC")
  d <- data.frame(CONF=c("NFC","NFC","AFC"), player_id="14247",
    drop_row_key=c("old","nos","other"), drop_franchise_id="0011",
    drop_time=at-c(16,6,2)*86400)
  arrivals <- data.frame(CONF="NFC", player_id="14247", arrival_time=at,
    arrival_franchise_id="0008", arrival_type="WAIVER")
  stopifnot(identical(match_waiver_awards(d, arrivals)$row_key, "nos"))
  prior <- transform(arrivals, arrival_time=at-3600, arrival_type="FREE_AGENT")
  stopifnot(!nrow(match_waiver_awards(d, rbind(prior, arrivals))),
            !nrow(match_waiver_awards(d, prior)))
  claim <- data.frame(player_id="14247", claiming_franchise_id="0008", conference="NFC",
    salary=2.1, years=1, contract="2026 UFA", verified_source=TRUE,
    claimed_at_utc="2026-12-22 10:00:00", drop_franchise_id="0011")
  p <- list(id="14247", salary="", contractYear="1", contractInfo="2026 UFA")
  rookie <- transform(claim, salary=1.24, years=3, contract="2025 3.16")
  stopifnot(award_contract_state(p,rookie,2026)=="restore",
    inherits(try(award_contract_state(modifyList(p,list(salary="4.00")),claim,2026),silent=TRUE),"try-error"))
  award <- list(franchise="0008",type="WAIVER",timestamp=as.character(as.numeric(at)),added="14247,")
  later <- modifyList(award,list(type="FREE_AGENT",timestamp=as.character(as.numeric(at)+10)))
  stopifnot(award_is_current(list(award),claim,at), !award_is_current(list(later,award),claim,at))
  entry <- list(id="269", description="original", franchise_id="0011", amount="1.26",timestamp="1")
  env <- environment()
  # Local dependencies for exercising both write paths without network access.
  saladj_mfl_json <- function(conn, season, type) switch(type,
    rosters=list(franchise=list(list(id="0008",player=list(p)),list(id="0023",player=list(p)))),
    league=list(id="60206",playerLimitUnit="CONFERENCE",conferences=list(conference=list(list(id="00",name="NFC")))),
    salaries=list(leagueUnit=list(list(unit="CONFERENCE00",player=list(p)))),
    transactions=list(transaction=list(award)),salaryAdjustments=list(salaryAdjustment=list(entry)))
  saladj_prepare_mfl_adjustment <- function(...) list(url="https://www46.myfantasyleague.com/2026/csetup",
    body=list(form_name="adj",LEAGUE_ID="60206",C="SALADJ",input_expires="1",DEL_ALL_ADJ="on"),
    can_delete=TRUE,delete_ids=c("D_164","D_269"))
  environment(repair_award_contracts) <- env
  environment(undo_award_penalty) <- env
  writes <- 0L
  save <- function(url,body,...) {
    stopifnot(body$APPEND=="1", grepl('CONFERENCE00',body$DATA),grepl('salary="2.10"',body$DATA))
    writes <<- writes+1L
    p$salary <<- "2.10"
    200L
  }
  for (i in 1:2) stopifnot(!length(repair_award_contracts(NULL,2026,claim,at,save,identity)))
  stopifnot(writes==1L)
  actual <- list(entries=list(entry),cents=126,verified=TRUE)
  del <- function(url,body,...) {
    stopifnot(body$D_269=="on",is.null(body$DEL_ALL_ADJ),is.null(body$D_164))
    actual <<- list(verified=TRUE,cents=numeric())
    200L
  }
  result <- saladj_process_drop("claimed",function()NULL,function()TRUE,NULL,function()actual,NULL,NULL,
    undo=function(x)undo_award_penalty(NULL,2026,claim,x,"original",126,del,identity))
  stopifnot(result=="reversed",!length(actual$cents))
})
message("Waiver award replay and isolated write tests passed")
# Read-only iEXT review. Exercise the full caller with a trap on any write.
local({
  at <- as.POSIXct("2026-12-22 10:00:00", tz="UTC")
  claim <- data.frame(player_id="14247", player="Dre Greenlaw", claiming_franchise_id="0008",
    conference="NFC", salary=2.1, years=1, contract="2026 UFA", verified_source=TRUE,
    claimed_at_utc="2026-12-22 10:00:00")
  p <- list(id="14247", salary="2.49", contractYear="2", contractInfo="2026 iEXT")
  league <- list(id="60206",playerLimitUnit="CONFERENCE",
    conferences=list(conference=list(list(id="00",name="NFC"))),
    franchises=list(franchise=list(list(id="0008",abbrev="MIN"))))
  grid <- matrix("",2,51)
  grid[1,c(1:5,7,24,25)] <- c("NFC PLAYER","GM","PREV SAL","PREV YRS","EXT YRS","WEEK","NEW SAL","NEW YRS")
  grid[2,c(1:5,7,24,25)] <- c("D. Greenlaw","MIN","$2.10","1","1","15","$2.49","2")
  env <- environment()
  award_ext_grid <- function() grid
  environment(award_extension_matches) <- env
  environment(repair_award_contracts) <- env
  saladj_mfl_json <- function(conn,season,type) switch(type,
    league=league, rosters=list(franchise=list(list(id="0008",player=list(p)))),
    salaries=list(leagueUnit=list(list(unit="CONFERENCE00",player=list(p)))))
  writes <- 0L
  check <- function() repair_award_contracts(NULL,2026,claim,at,function(...) {writes <<- writes+1L;stop("write")},identity)
  stopifnot(!length(check()))
  for (j in c(1:5,7,24,25)) {
    bad <- grid
    bad[2,j] <- "invalid"
    stopifnot(!award_extension_matches(p,claim,2026,league,bad))
  }
  stopifnot(!award_extension_matches(p,claim,2026,league,rbind(grid,grid[2,])),
            !award_extension_matches(p,transform(claim,verified_source=FALSE),2026,league,grid))
  p$salary <- "2.50"
  stopifnot(length(check())==1L,writes==0L)
})
