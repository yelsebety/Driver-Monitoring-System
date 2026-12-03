# "My dashboard": what a DRIVER sees after logging in.
#
# Only the driver's own profile, sessions, statistics, score and events, and
# their rank among the drivers WITHOUT other drivers' names ("#2 of 3 drivers"). The data comes
# from the /me endpoints, which take the driver from the login token, so the
# server itself makes sure a driver never gets another driver's data.
#
# The charts and tables are the same as the staff's Driver Dashboard
# (dashboard_body_ui / dashboard_body_server in mod_drivers.R).
#
# Needs: frontend/R/api.R, mod_drivers.R, and from app.R: stat_card(),
# BEHAVIORS, BEHAVIOR_COLORS. uvicorn must be running.

my_dashboard_ui <- function(id) {
  ns <- NS(id)
  tabPanel("My dashboard", value = "my_dashboard",
    br(),
    uiOutput(ns("profile")),
    fluidRow(
      column(5, dateRangeInput(ns("dates"), "My sessions between",
                               start = Sys.Date() - 30, end = Sys.Date())),
      column(3, br(), actionButton(ns("reload"), "Reload"))
    ),
    dashboard_body_ui(ns)
  )
}

my_dashboard_server <- function(id) {
  moduleServer(id, function(input, output, session) {

    # Check the API every 15 s; api_up only changes when the API goes up or down
    api_up <- reactiveVal(api_is_up())
    observe({
      invalidateLater(15000)
      input$reload
      api_up(api_is_up())
    })

    me <- reactive({
      input$reload
      req(api_up())
      tryCatch(api_my_driver(), error = function(e) NULL)
    })

    stats <- reactive({
      input$reload
      req(api_up())
      tryCatch(api_my_statistics(), error = function(e) {
        showNotification(conditionMessage(e), type = "error")
        NULL
      })
    })

    rank <- reactive({
      input$reload
      req(api_up())
      tryCatch(api_my_rank(), error = function(e) NULL)
    })

    output$profile <- renderUI({
      if (!api_up()) return(api_down_message())
      d <- me()
      s <- stats()
      req(d, s)
      consent <- if (!is.null(d$face_consent_at))
        paste("Face data consent given on", format(parse_api_time(d$face_consent_at), "%Y-%m-%d"))
      else "No face data consent recorded"
      fluidRow(
        column(3, div(class = "card",
          div(class = "card-title", "Driver"),
          div(class = "card-value", style = "font-size:22px", d$full_name),
          div(style = "color:#777", if (!is.null(d$email)) d$email else ""),
          div(style = "color:#777", paste("Registered on", format(parse_api_time(d$created_at), "%Y-%m-%d"))),
          div(style = "color:#777", consent)
        )),
        column(2, stat_card("All my sessions", s$total_sessions)),
        column(2, stat_card("Total driving time", format_duration(s$total_driving_seconds))),
        column(5, rank_card(rank()))
      )
    })

    dashboard_body_server(input, output, session, stats = stats, api_up = api_up,
                          load_events = api_my_session_events)
  })
}

# "My rank": the driver's place and score, without other drivers' names
rank_card <- function(r) {
  if (is.null(r)) return(stat_card("My rank", "-"))
  need <- r$rules$min_sessions_for_rank
  score_line <- if (is.null(r$mean)) "No scored sessions yet (a session needs about 30 seconds of driving)."
    else if (is.null(r$ci_low)) sprintf("My score %.0f from 1 session.", r$mean)
    else sprintf("My score %.0f (95%% CI %.0f-%.0f) from %d sessions.",
                 r$mean, r$ci_low, r$ci_high, r$scored_sessions)
  big <- if (!is.null(r$rank)) sprintf("#%d of %d drivers", r$rank, r$ranked_drivers)
         else "Not ranked yet"
  why <- if (is.null(r$rank))
    sprintf("Drivers are ranked after %d scored sessions; you have %d.", need, r$scored_sessions)
  else "Rank 1 = the safest driver. Other drivers' names and scores are private."
  div(class = "card",
    div(class = "card-title", "My rank"),
    div(class = "card-value", style = paste0("color:", score_color(if (is.null(r$mean)) NA else r$mean)), big),
    div(style = "color:#555", score_line),
    div(style = "color:#999; font-size:12px", why)
  )
}