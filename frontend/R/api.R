# Talking to the FastAPI backend from R (httr2 + jsonlite).
#
# Every function here sends an HTTP request to FastAPI and returns the JSON
# answer as an R list. The dashboard never connects to the database itself:
# it always asks FastAPI.
#
# Quick test in R GUI (with uvicorn running in a terminal):
#   setwd("D:/driver-monitoring-system/Driver-Monitoring-System")
#   source("frontend/R/api.R")
#   api_is_up()
#   api_health_db()

library(httr2)

# Where FastAPI runs. 127.0.0.1 = this same computer, 8000 = uvicorn's default port.
# Can be changed without editing this file:  Sys.setenv(DMS_API_URL = "http://127.0.0.1:8001")
api_base_url <- function() {
  Sys.getenv("DMS_API_URL", unset = "http://127.0.0.1:8000")
}

# Sends GET <base>/<path> and returns the JSON answer as an R list.
# Stops with a clear message if the API is off or answers with an error.
api_get <- function(path, query = list(), timeout_seconds = 5) {
  req <- request(api_base_url()) |>
    req_url_path_append(path) |>
    req_url_query(!!!query) |>
    req_timeout(timeout_seconds) |>
    req_error(is_error = function(resp) FALSE)   # we check the status ourselves

  resp <- tryCatch(
    req_perform(req),
    error = function(e) {
      stop("Cannot reach the API at ", api_base_url(),
           ". Is uvicorn running?  (", conditionMessage(e), ")", call. = FALSE)
    }
  )

  body <- resp_body_json(resp, simplifyVector = TRUE)
  if (resp_status(resp) >= 400) {
    detail <- if (!is.null(body$detail)) body$detail else "unknown error"
    stop("API error ", resp_status(resp), " on /", path, ": ", detail, call. = FALSE)
  }
  body
}

# TRUE if the API answers, FALSE if not (never throws an error).
# Useful for showing a green/red "API connected" badge in the dashboard.
api_is_up <- function() {
  ok <- tryCatch(api_get("health", timeout_seconds = 2)$status == "ok",
                 error = function(e) FALSE)
  isTRUE(ok)
}

# Database status as seen by the API: database name, tables, Alembic migration.
api_health_db <- function() {
  api_get("health/db")
}