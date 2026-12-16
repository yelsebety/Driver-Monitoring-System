# Drivers pages of the dashboard (data comes from the FastAPI backend, not CSV files)
#
#   "Drivers" tab          - every registered driver, with sessions, last session and
#                            licence status. Click a driver to see their card: picture,
#                            licence (how long it is still valid) and national ID
#                            (frontend/modules/mod_documents.R), and to open their dashboard.
#   "Driver Dashboard" tab - ONE driver: totals, behavior chart, trend across
#                            sessions, session history, and one session's events.
#
# The same dashboard is reused for every driver: it is filtered by driver_id,
# never hard-coded per person.
#
# Needs: frontend/R/api.R (api_* functions), and from app.R: stat_card(),
# BEHAVIORS, BEHAVIOR_COLORS. uvicorn must be running.

RISKY <- c("Drowsy", "Distracted", "Using Phone", "Eating", "Drinking")

format_duration <- function(seconds) {
  seconds <- round(sum(seconds, na.rm = TRUE))
  h <- seconds %/% 3600; m <- (seconds %% 3600) %/% 60; s <- seconds %% 60
  if (h > 0) sprintf("%dh %02dm", h, m) else if (m > 0) sprintf("%dm %02ds", m, s) else sprintf("%ds", s)
}

api_down_message <- function() {
  div(class = "alert-banner", style = "background:#78909c; font-size:18px",
      "Cannot reach the API. Start it with:  uvicorn backend.app.main:app --reload")
}

# ---------------------------------------------------------------------------
# User interface (two tabs)
# ---------------------------------------------------------------------------
drivers_list_ui <- function(id) {
  ns <- NS(id)
  tabPanel("Drivers", value = "drivers", icon = icon("users"),
    br(),
    uiOutput(ns("api_status")),
    fluidRow(
      column(4, textInput(ns("search"), NULL, placeholder = "Search by name or email")),
      column(3, checkboxInput(ns("show_inactive"), "Show deactivated drivers")),
      column(2, actionButton(ns("refresh"), "Refresh"))
    ),
    DTOutput(ns("drivers_table")),
    helpText("Click a driver to see their picture, licence and national ID."),
    driver_card_ui(ns("card"))
  )
}

driver_dashboard_ui <- function(id) {
  ns <- NS(id)
  tabPanel("Driver Dashboard", value = "driver_dashboard", icon = icon("gauge-high"),
    br(),
    fluidRow(
      column(4, selectInput(ns("driver"), "Driver", choices = NULL)),
      column(5, dateRangeInput(ns("dates"), "Sessions between",
                               start = Sys.Date() - 30, end = Sys.Date())),
      column(3, br(), actionButton(ns("reload"), "Reload"))
    ),
    dashboard_body_ui(ns)
  )
}

# The part of a driver dashboard below the filters. Also used by "My dashboard"
# (frontend/modules/mod_my_dashboard.R), where a driver sees only themselves.
dashboard_body_ui <- function(ns) {
  tagList(
    uiOutput(ns("message")),
    uiOutput(ns("cards")),
    uiOutput(ns("score_card")),
    fluidRow(
      column(6, plotOutput(ns("behavior_plot"), height = "300px")),
      column(6, plotOutput(ns("trend_plot"), height = "300px"))
    ),
    h4("Session history"),
    helpText("Click a session to see its timeline and events."),
    DTOutput(ns("sessions_table")),
    uiOutput(ns("session_title")),
    plotOutput(ns("session_timeline"), height = "260px"),
    DTOutput(ns("events_table"))
  )
}

# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------
# parent_session + tabs_id let a click in the Drivers tab switch to the dashboard tab
# wanted: an optional reactiveVal(driver_id) - "open this driver's dashboard" (Alerts tab)
drivers_server <- function(id, parent_session, tabs_id = "main_tabs", is_admin = FALSE, wanted = NULL) {
  moduleServer(id, function(input, output, session) {

    # Check the API every 10 s. api_up only changes when the API goes up or down,
    # so the tables and the selected driver are NOT reloaded every 10 s.
    api_up <- reactiveVal(api_is_up())
    observe({
      invalidateLater(10000)
      input$refresh
      api_up(api_is_up())
    })

    output$api_status <- renderUI({
      if (api_up()) {
        div(style = "color:#2e7d32; font-weight:bold; margin-bottom:10px",
            paste("API connected:", api_base_url()))
      } else {
        api_down_message()
      }
    })

    # ---------- Drivers tab ----------
    drivers_overview <- reactive({
      input$refresh
      req(api_up())
      # One request for every driver's totals (was one statistics request per driver)
      drivers <- tryCatch(api_drivers_overview(include_inactive = isTRUE(input$show_inactive),
                                               search = input$search),
                          error = function(e) NULL)
      req(drivers)
      if (nrow(drivers) == 0) return(drivers)
      drivers$driving_time <- vapply(drivers$total_driving_seconds, format_duration, character(1))
      last <- parse_api_time(drivers$last_session_at)
      drivers$last_session <- ifelse(is.na(last), NA, format(last, "%Y-%m-%d %H:%M"))
      # the licence of each driver (one request for all)
      docs <- tryCatch(api_documents_overview(include_inactive = TRUE), error = function(e) list())
      lic <- setNames(lapply(docs, function(x) x$licence), vapply(docs, function(x) x$driver_id, ""))
      drivers$licence_state <- vapply(drivers$driver_id, function(i)
        if (is.null(lic[[i]])) "missing" else lic[[i]]$state, character(1))
      drivers$licence_text <- vapply(drivers$driver_id, function(i) {
        l <- lic[[i]]
        if (is.null(l)) return("Not uploaded")
        switch(l$state,
          valid = paste("Valid,", sub("^Valid: expires in ", "", sub(" \\(.*$", "", l$message)), "left"),
          expiring = paste("Expires in", if (l$days_left == 0) "0 days (today)" else paste(l$days_left, "days")),
          expired = paste("EXPIRED", -l$days_left, "days ago"),
          pending = "Waiting for approval", rejected = "Rejected", missing = "Not uploaded", l$state)
      }, character(1))
      drivers
    })

    output$drivers_table <- renderDT({
      d <- drivers_overview()
      shown <- data.frame(
        Driver = d$full_name,
        Status = ifelse(d$is_active, "Active", "Deactivated"),
        Sessions = d$sessions,
        `Driving time` = d$driving_time,
        `Last session` = d$last_session,
        Licence = d$licence_text,
        Email = d$email,
        check.names = FALSE
      )
      colors <- c(valid = "#16a34a", expiring = "#f59e0b", expired = "#e11d48", pending = "#3b82f6",
                  rejected = "#e11d48", missing = "#94a3b8")
      datatable(shown, rownames = FALSE, selection = "single",
                options = list(dom = "t", pageLength = 50)) |>
        formatStyle("Licence", fontWeight = "bold",
                    color = styleEqual(shown$Licence[!duplicated(shown$Licence)],
                                       unname(colors[d$licence_state[!duplicated(shown$Licence)]])))
    })

    # All drivers (also deactivated ones) can be opened in the dashboard
    all_drivers <- reactive({
      input$refresh
      input$reload
      req(api_up())
      tryCatch(api_list_drivers(include_inactive = TRUE), error = function(e) NULL)
    })

    observe({
      d <- all_drivers()
      req(d, nrow(d) > 0)
      choices <- setNames(d$driver_id, d$full_name)
      want <- if (is.null(wanted)) NULL else wanted()
      selected <- if (isTruthy(want) && want %in% d$driver_id) want
                  else if (isTruthy(input$driver) && input$driver %in% d$driver_id) input$driver
                  else d$driver_id[1]
      updateSelectInput(session, "driver", choices = choices, selected = selected)
    })

    # Click a driver -> their card (picture, licence, national ID) below the table
    chosen <- reactive({
      d <- drivers_overview()
      row <- input$drivers_table_rows_selected
      if (is.null(row) || is.null(d) || row > nrow(d)) return(NULL)
      d[row, , drop = FALSE]
    })
    open_dashboard <- function(driver_id) {
      updateSelectInput(session, "driver", selected = driver_id)
      updateTabsetPanel(parent_session, tabs_id, selected = "driver_dashboard")
    }
    driver_card_server("card", chosen, is_admin = is_admin, open_dashboard = open_dashboard)

    # ---------- Driver Dashboard tab ----------
    stats <- reactive({
      req(input$driver)
      input$reload
      tryCatch(api_driver_statistics(input$driver), error = function(e) {
        showNotification(conditionMessage(e), type = "error")
        NULL
      })
    })

    dashboard_body_server(input, output, session, stats = stats, api_up = api_up,
                          load_events = api_session_events)
  })
}

# Mean of some session scores with a 95% confidence interval (t distribution).
# The same formula as the API (backend/app/scoring.py).
score_summary <- function(scores) {
  scores <- scores[!is.na(scores)]
  n <- length(scores)
  out <- list(n = n, mean = NA_real_, low = NA_real_, high = NA_real_)
  if (n == 0) return(out)
  out$mean <- mean(scores)
  if (n >= 2) {
    half <- qt(0.975, n - 1) * sd(scores) / sqrt(n)
    out$low <- max(0, out$mean - half)
    out$high <- min(100, out$mean + half)
  }
  out
}

score_color <- function(x) {
  if (is.na(x)) "#78909c" else if (x >= 80) "#2e7d32" else if (x >= 60) "#ef6c00" else "#c62828"
}

score_text <- function(sm) {
  if (sm$n == 0) return("No scored sessions yet")
  ci <- if (is.na(sm$low)) "one session: no interval yet"
        else sprintf("95%% CI %.0f-%.0f", sm$low, sm$high)
  sprintf("%d scored session%s, %s", sm$n, if (sm$n == 1) "" else "s", ci)
}

SCORE_RULE_TEXT <- paste(
  "Each session: 100 minus a penalty for the share of time drowsy (x3), on the phone (x2),",
  "distracted (x1.5), eating or drinking (x1). Sessions under 30 seconds get no score.")

# Fills the outputs of dashboard_body_ui().
#   stats       = reactive: the answer of api_driver_statistics() / api_my_statistics()
#   load_events = function(session_id): api_session_events or api_my_session_events
# Needs inputs "dates" (date range) and outputs from dashboard_body_ui().
dashboard_body_server <- function(input, output, session, stats, api_up, load_events) {
  # When another driver is chosen, set the dates to cover all their sessions
  observeEvent(stats(), {
    s <- stats()
    req(s, !is.null(s$sessions))
    days <- as.Date(s$sessions$started_at, tz = "Africa/Cairo")
    updateDateRangeInput(session, "dates", start = min(days), end = max(max(days), Sys.Date()))
  })

  sessions <- reactive({
    s <- stats()
    req(s)
    if (is.null(s$sessions)) return(NULL)
    days <- as.Date(s$sessions$started_at, tz = "Africa/Cairo")
    keep <- days >= input$dates[1] & days <= input$dates[2]
    s$sessions[keep, , drop = FALSE]
  })

  output$message <- renderUI({
    if (!api_up()) return(api_down_message())
    s <- stats()
    if (!is.null(s) && is.null(s$sessions)) {
      div(class = "card", paste(s$full_name, "has no sessions yet."))
    } else if (!is.null(sessions()) && nrow(sessions()) == 0) {
      div(class = "card", "No sessions in the chosen dates.")
    }
  })

  output$cards <- renderUI({
    ss <- sessions()
    req(ss, nrow(ss) > 0)
    fluidRow(
      column(2, stat_card("Sessions", nrow(ss))),
      column(2, stat_card("Driving time", format_duration(ss$duration_seconds))),
      column(2, stat_card("Drowsy (~s)", sum(ss$Drowsy), BEHAVIOR_COLORS[["Drowsy"]])),
      column(2, stat_card("Distracted (~s)", sum(ss$Distracted), BEHAVIOR_COLORS[["Distracted"]])),
      column(2, stat_card("Phone / Eat / Drink (~s)",
                          sum(ss$`Using Phone`) + sum(ss$Eating) + sum(ss$Drinking),
                          BEHAVIOR_COLORS[["Using Phone"]])),
      column(2, stat_card("Alerts", sum(ss$alert_count), "#c62828"))
    )
  })

  output$score_card <- renderUI({
    ss <- sessions()
    req(ss, nrow(ss) > 0)
    sm <- score_summary(ss$score)
    fluidRow(column(12, div(class = "card",
      div(class = "card-title", "Driving score, chosen sessions (0-100, higher is safer)"),
      div(class = "card-value", style = paste0("color:", score_color(sm$mean)),
          if (is.na(sm$mean)) "-" else sprintf("%.0f", sm$mean),
          span(style = "font-size:15px; color:#777; font-weight:normal; margin-left:12px",
               score_text(sm))),
      div(style = "color:#999; font-size:12px", SCORE_RULE_TEXT)
    )))
  })

  output$behavior_plot <- renderPlot({
    ss <- sessions()
    req(ss, nrow(ss) > 0)
    totals <- data.frame(Behavior = factor(RISKY, levels = rev(RISKY)),
                         Seconds = vapply(RISKY, function(b) sum(ss[[b]]), numeric(1)))
    ggplot(totals, aes(Behavior, Seconds, fill = as.character(Behavior))) +
      geom_col(show.legend = FALSE) +
      geom_text(aes(label = Seconds), hjust = -0.2) +
      coord_flip() +
      scale_fill_manual(values = BEHAVIOR_COLORS) +
      expand_limits(y = max(totals$Seconds) * 1.15 + 1) +
      labs(title = "Risky behavior, all chosen sessions",
           x = NULL, y = "Logged events (about 1 per second)") +
      theme_minimal(base_size = 13)
  })

  output$trend_plot <- renderPlot({
    ss <- sessions()
    req(ss, nrow(ss) > 0)
    ss <- ss[ss$event_count > 0, , drop = FALSE]
    validate(need(nrow(ss) > 0, "No events recorded yet."))
    ss <- ss[order(ss$started_at), , drop = FALSE]      # oldest -> newest
    order_codes <- ss$session_code
    trend <- rbind(
      data.frame(Session = ss$session_code, Behavior = "Drowsy",
                 Percent = 100 * ss$Drowsy / ss$event_count),
      data.frame(Session = ss$session_code, Behavior = "Distracted",
                 Percent = 100 * ss$Distracted / ss$event_count)
    )
    trend$Session <- factor(trend$Session, levels = order_codes)
    ggplot(trend, aes(Session, Percent, color = Behavior, group = Behavior)) +
      geom_line(linewidth = 1) +
      geom_point(size = 3) +
      scale_color_manual(values = BEHAVIOR_COLORS) +
      labs(title = "Share of each session spent drowsy / distracted",
           x = "Session (oldest to newest)", y = "% of the session", color = NULL) +
      theme_minimal(base_size = 13) +
      theme(legend.position = "top")
  })

  output$sessions_table <- renderDT({
    ss <- sessions()
    req(ss, nrow(ss) > 0)
    shown <- data.frame(
      Session = ss$session_code,
      Start = format(ss$started_at, "%Y-%m-%d %H:%M"),
      Car = ifelse(is.na(ss$car), "-", ss$car),
      Duration = ifelse(is.na(ss$duration_seconds), "running",
                        vapply(ss$duration_seconds, format_duration, character(1))),
      Status = ss$status,
      `End reason` = ifelse(is.na(ss$termination_reason), "", ss$termination_reason),
      Score = ifelse(is.na(ss$score), "-", sprintf("%.0f", ss$score)),
      `Face check` = verification_label(ss$verification_status),
      Events = ss$event_count,
      Alerts = ss$alert_count,
      Drowsy = ss$Drowsy,
      Distracted = ss$Distracted,
      Phone = ss$`Using Phone`,
      Eating = ss$Eating,
      Drinking = ss$Drinking,
      check.names = FALSE
    )
    datatable(shown, rownames = FALSE, selection = "single",
              options = list(pageLength = 10, order = list(list(1, "desc"))))
  })

  # ---------- One session ----------
  chosen_session <- reactive({
    ss <- sessions()
    row <- input$sessions_table_rows_selected
    req(ss, row, nrow(ss) >= row)
    ss[row, , drop = FALSE]
  })

  session_events <- reactive({
    tryCatch(load_events(chosen_session()$session_id), error = function(e) NULL)
  })

  output$session_title <- renderUI({
    s <- chosen_session()
    h4(paste0("Session ", s$session_code, " - ", format(s$started_at, "%Y-%m-%d %H:%M")))
  })

  output$session_timeline <- renderPlot({
    ev <- session_events()
    validate(need(!is.null(ev) && nrow(ev) > 0, "This session has no events."))
    ev$Behavior <- factor(ev$behavior, levels = BEHAVIORS)
    ev$Seconds <- as.numeric(difftime(ev$timestamp, min(ev$timestamp), units = "secs"))
    ev$End <- c(ev$Seconds[-1], max(ev$Seconds) + 1)
    ggplot(ev, aes(xmin = Seconds, xmax = pmax(End, Seconds + 0.5), y = Behavior,
                   color = Behavior)) +
      geom_linerange(linewidth = 8, show.legend = FALSE) +
      scale_color_manual(values = BEHAVIOR_COLORS, drop = FALSE) +
      scale_y_discrete(drop = FALSE, limits = rev(BEHAVIORS)) +
      labs(x = "Seconds since session start", y = NULL) +
      theme_minimal(base_size = 13)
  })

  output$events_table <- renderDT({
    ev <- session_events()
    req(ev, nrow(ev) > 0)
    shown <- data.frame(
      Time = format(ev$timestamp, "%H:%M:%S"),
      Behavior = ev$behavior,
      EAR = round(ev$ear, 3),
      `Head pose` = ev$head_pose,
      Confidence = round(ev$confidence, 2),
      Alert = ifelse(ev$alert_triggered, "ON", "OFF"),
      check.names = FALSE
    )
    datatable(shown, rownames = FALSE, filter = "top", options = list(pageLength = 15))
  })
}