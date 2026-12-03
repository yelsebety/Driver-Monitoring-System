# "My dashboard": what a DRIVER sees after logging in.
#
# Only the driver's own profile, sessions, statistics and events. The data comes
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

    output$profile <- renderUI({
      if (!api_up()) return(api_down_message())
      d <- me()
      s <- stats()
      req(d, s)
      enrolled <- !is.null(d$face_consent_at)   # the date the driver agreed to face storage
      fluidRow(
        column(4, div(class = "card",
          div(class = "card-title", "Driver"),
          div(class = "card-value", style = "font-size:22px", d$full_name),
          div(style = "color:#777", if (!is.null(d$email)) d$email else ""),
          div(style = "color:#777", paste("Registered on", format(parse_api_time(d$created_at), "%Y-%m-%d")))
        )),
        column(2, stat_card("All my sessions", s$total_sessions)),
        column(3, stat_card("Total driving time", format_duration(s$total_driving_seconds))),
        column(3, stat_card("Face data consent",
                            if (enrolled) format(parse_api_time(d$face_consent_at), "%Y-%m-%d")
                            else "Not given",
                            if (enrolled) "#2e7d32" else "#78909c"))
      )
    })

    dashboard_body_server(input, output, session, stats = stats, api_up = api_up,
                          load_events = api_my_session_events)
  })
}