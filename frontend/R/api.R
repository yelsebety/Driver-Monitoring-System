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
# ---------------------------------------------------------------------------
# Drivers and sessions
# ---------------------------------------------------------------------------

# All drivers (active only unless include_inactive = TRUE), as a data frame
api_list_drivers <- function(include_inactive = FALSE, search = NULL) {
  query <- list(include_inactive = tolower(as.character(include_inactive)))
  if (!is.null(search) && nzchar(trimws(search))) query$search <- trimws(search)
  res <- api_get("drivers", query = query)
  if (length(res) == 0) {
    return(data.frame(driver_id = character(), full_name = character(),
                      email = character(), is_active = logical(),
                      created_at = character(), stringsAsFactors = FALSE))
  }
  res$email[is.na(res$email)] <- ""
  as.data.frame(res, stringsAsFactors = FALSE)
}

# One driver's totals and every session's counts (GET /drivers/{id}/statistics).
# Returns a list; $sessions is a data frame with one column per behavior.
api_driver_statistics <- function(driver_id) {
  req <- request(api_base_url()) |>
    req_url_path_append("drivers", driver_id, "statistics") |>
    req_timeout(10) |>
    req_error(is_error = function(resp) FALSE)
  resp <- tryCatch(req_perform(req), error = function(e) {
    stop("Cannot reach the API at ", api_base_url(), ". Is uvicorn running?", call. = FALSE)
  })
  body <- resp_body_json(resp, simplifyVector = FALSE)
  if (resp_status(resp) >= 400) stop("API error ", resp_status(resp), ": ", body$detail, call. = FALSE)

  behaviors <- c("Normal", "Drowsy", "Distracted", "Using Phone", "Eating", "Drinking")
  rows <- lapply(body$sessions, function(s) {
    counts <- vapply(behaviors, function(b) {
      n <- s$behavior_counts[[b]]
      if (is.null(n)) 0L else as.integer(n)
    }, integer(1))
    data.frame(
      session_id = s$session_id,
      session_code = s$session_code,
      identity_status = s$identity_status,
      started_at = parse_api_time(s$started_at),
      ended_at = parse_api_time(if (is.null(s$ended_at)) NA else s$ended_at),
      duration_seconds = if (is.null(s$duration_seconds)) NA_integer_ else as.integer(s$duration_seconds),
      status = s$status,
      termination_reason = if (is.null(s$termination_reason)) NA_character_ else s$termination_reason,
      event_count = as.integer(s$event_count),
      alert_count = as.integer(s$alert_count),
      t(counts),
      check.names = FALSE,
      stringsAsFactors = FALSE
    )
  })
  body$sessions <- if (length(rows)) do.call(rbind, rows) else NULL
  body
}

# The events of one session, in time order, as a data frame
api_session_events <- function(session_id, limit = 10000) {
  ev <- api_get(paste0("sessions/", session_id, "/events"), query = list(limit = limit))
  if (length(ev) == 0) return(NULL)
  ev <- as.data.frame(ev, stringsAsFactors = FALSE)
  ev$timestamp <- parse_api_time(ev$timestamp)
  ev
}

# "2026-11-29T20:00:01Z" or "...+02:00" -> date-time shown in Cairo time.
# (Base R only: lubridate is blocked on some of our laptops.)
parse_api_time <- function(x, tz = "Africa/Cairo") {
  x <- as.character(x)
  x <- sub("Z$", "+0000", x)
  x <- sub("([+-][0-9]{2}):([0-9]{2})$", "\\1\\2", x)
  out <- as.POSIXct(x, format = "%Y-%m-%dT%H:%M:%OS%z", tz = "UTC")
  attr(out, "tzone") <- tz
  out
}