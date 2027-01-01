library(dplyr)
source("R/config_helpers.R")
source("R/saladj_action_report.R")
for (e in parse("scripts/check_saladj_reconciliation.R")) {
  if (is.call(e) && identical(e[[1]], as.name("<-")) &&
      is.call(e[[3]]) && identical(e[[3]][[1]], as.name("function"))) eval(e)
}
drop_case <- function(team, name, amount, time) {
  labels <- c("ACC WK", "Next-year penalty", "ACC")
  tibble(issue = c("WRONG_CONTROL_VALUE","WRONG_CONTROL_VALUE","WRONG_CONTROL_FLAG"),
    stage = "SalAdj Curator controls -> Contract Admin formula", actual_system = "Contract Admin",
    expected_franchise = team, actual_franchise = team, player = paste0(name, " (", labels, ")"),
    control_label = labels, actual_control = c("blank", as.character(amount), "unchecked"),
    expected_control = c("17", "0", "checked"), actual_amount = amount, expected_amount = amount*18,
    penalty_season = 2026, actual_future_amount = amount, expected_future_amount = 0,
    transaction_date = paste("Dec 29, 2026 at", time, "PM ET"), board_only_acc = c(NA, NA, TRUE),
    action = "Set Contract Admin ACC WK")
}
a <- drop_case("NOS","Jeremiah Owusu-Koramoah",3.93,"5:16:22")
b <- drop_case("ARI","Justin Reid",2.17,"7:03:56")
d <- bind_rows(a,b,drop_case("ARI","Rashod Bateman",3,"7:03:56"))
body <- build_checker_email_body(d)
once <- function(x, s) length(strsplit(paste0(s," "),x,fixed=TRUE)[[1]]) == 2
stopifnot(all(vapply(c("Justin Reid","Rashod Bateman","Jeremiah Owusu-Koramoah",
  "Accelerate Cap Hit","$70.74","$39.06","$54.00"),once,logical(1),s=body)),
  !grepl("Set Contract Admin|Error Type",body),grepl("Leave Contract Admin and MFL unchanged",body))
stopifnot(once("ACC WK blank → 17",body))
mixed <- build_checker_email_body(bind_rows(a,mutate(b,expected_control=replace(expected_control,1,"16"))))
stopifnot(grepl("Justin Reid · ACC WK blank → 16",mixed),grepl("Koramoah · ACC WK blank → 17",mixed))
cat(body,"\n")
stopifnot(identical(body,build_checker_email_body(mutate(d,across(everything(),as.character)))))
other <- mutate(a[1,],transaction_date="Dec 28")
stopifnot(grepl("Set Contract Admin", build_checker_email_body(bind_rows(a,other))),
          grepl("Set Contract Admin",build_checker_email_body(mutate(a,board_only_acc=FALSE))),
          nrow(board_acc_summary(bind_rows(a,mutate(a[2,],actual_amount=8)))$rest)==1)
evaluate_cash_trade_limit <- function(...) data.frame(franchise=character())
combined <- render_saladj_action_report(list(report=d,entries=tibble(FRAN=character(),PLAYER=character())),tibble(),2026)
stopifnot(once("Justin Reid",combined),once("Accelerate Cap Hit",combined))
