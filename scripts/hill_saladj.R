source("R/mfl_helpers.R")
source("R/saladj_contract_admin.R")
source("R/saladj_sheet_write.R")
source("R/saladj_drop_stage.R")
source("R/saladj_mfl_write.R")
googlesheets4::gs4_auth(path = get_google_service_account_path())
conn <- connect_adl_mfl(2026)
description <- "T. Hill - 2 yrs at $6.65 mil dropped 12/9/26 - accelerated"
apply_now <- identical(Sys.getenv("APPLY"), "true")
check_sheet <- function() {
  g <- saladj_contract_grid("1Pyw8qVfiBlXNuX0lW0LdjRnBiijfbo2BXHfZMWwLLaw","NFC",2026)
  x <- function(i) as.character(g$value(179,i))
  stopifnot(g$sheet_gid == 1728302548, g$has_formulas(179), g$value(1,14)=="(S)",
            x(2)=="46365", x(3)=="14", x(4)=="ATL", x(5)=="T. Hill",
            x(6)=="6.65", x(7)=="2", x(8)=="2026 mEXT", x(10)=="0",
            x(16)=="x", x(19)=="x", x(20)=="",
            (x(14)=="x" && x(9)=="2.99") || (!apply_now && x(14)=="" && x(9)=="5.99"))
  message("Contract Admin row 179 verified: ",x(9))
}
read_live <- function() {
  rows <- saladj_mfl_json(conn,2026,"salaryAdjustments")$salaryAdjustment
  stopifnot(length(rows)>250,!anyDuplicated(vapply(rows,function(r) r$id,"")))
  match <- vapply(rows,function(r) r$franchise_id=="0009" && startsWith(r$description,"T. Hill - "),TRUE)
  held <- rows[match]
  stopifnot(length(held)<=1)
  key <- if (!length(held)) "gap" else {
    e <- held[[1]]
    stopifnot(e$description==description)
    if (as.numeric(e$amount)==2.99) "correct" else {
      stopifnot(e$id=="259", e$timestamp=="1796984495", as.numeric(e$amount)==5.99)
      "original"
    }
  }
  rest <- sort(unname(vapply(rows[!match],function(r) paste(r$franchise_id,r$amount,r$timestamp,r$description,sep="|"),"")))
  list(key=key, rest=rest)
}
sync <- function() {
  check_sheet()
  initial <- read_live()
  message("Live status: ",initial$key)
  if (initial$key=="correct") return()
  stopifnot(initial$key=="original", !file.exists("data/cap_accounting/2026/2026w17_ADLsalarycapcomplete.csv"))
  verify <- function(key) {
    actual <- read_live()
    stopifnot(identical(actual$rest,initial$rest), actual$key==key)
  }
  prepare <- function() {
    req <- saladj_prepare_mfl_adjustment(conn,2026,"0009",2.99,description)
    stopifnot(req$url=="https://www46.myfantasyleague.com/2026/csetup",
              req$body$LEAGUE_ID=="60206",req$body$C=="SALADJ",
              req$body$ADJ_0009=="2.99",req$body$EXP_0009==description)
    req
  }
  submit <- function(req,body) {
    tryCatch(saladj_http("POST",req$url,function() httr::POST(req$url,body=body,encode="form",
      req$auth, handle=req$session,httr::timeout(25),httr::config(followlocation=FALSE)),
      "one verified ATL correction"),error=function(e) message("Uncertain response, checking live state"))
    Sys.sleep(6)
  }
  req <- prepare()
  stopifnot(isTRUE(req$can_delete),sum(req$delete_ids=="D_259",na.rm=TRUE)==1)
  body <- req$body[c("form_name","LEAGUE_ID","C","input_expires")]
  stopifnot(!anyNA(names(body)))
  body$D_259 <- "on"
  body$DSUBMIT <- "Delete Salary Adjustments"
  verify("original")
  if (!apply_now) return(message("Original adjustment and controls verified"))
  submit(req,body)
  verify("gap")
  add <- prepare()
  verify("gap")
  submit(add,add$body)
  verify("correct")
  check_sheet()
  message("Verified ATL 2.99 and all ",length(initial$rest)," unrelated adjustments unchanged")
}
sync()
