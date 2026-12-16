# Alerts tab (admin and observer): everything about the drivers that needs
# attention, in one list (GET /alerts, backend/app/routers/alerts.py):
#
#   red     licence expired (the driver cannot drive)
#   orange  licence expiring within 30 days, no licence / rejected, score falling
#   blue    a document waits for the admin's approval
#   grey    no car assigned, no national ID
#
# The number of red + orange alerts is shown on the tab itself (a small badge),
# for every staff member, on every page.

ALERT_STYLE <- list(
  danger = list(icon = "circle-exclamation", label = "Urgent"),
  warning = list(icon = "triangle-exclamation", label = "Warning"),
  action = list(icon = "clipboard-check", label = "To approve"),
  info = list(icon = "circle-info", label = "Info"))

alerts_ui <- function(id) {
  ns <- NS(id)
  tabPanel(title = tagList("Alerts", span(id = "alerts-badge", class = "tab-badge")),
           value = "alerts", icon = icon("bell"),
    br(),
    uiOutput(ns("summary")),
    uiOutput(ns("list"))
  )
}

alerts_server <- function(id, versions = NULL, open_driver = NULL) {
  moduleServer(id, function(input, output, session) {
    ns <- session$ns
    filter <- reactiveVal("all")

    data <- reactive({
      input$refresh
      if (!is.null(versions)) versions$sessions()          # documents / cars / sessions changed
      invalidateLater(60000)
      tryCatch(api_alerts(), error = function(e) NULL)
    })

    # the badge on the tab: urgent + warnings
    observe({
      a <- data()
      n <- if (is.null(a)) 0 else (a$counts$danger %||% 0) + (a$counts$warning %||% 0)
      session$sendCustomMessage("dms_alert_badge", list(n = n))
    })

    output$summary <- renderUI({
      a <- data()
      if (is.null(a)) return(api_down_message())
      chip <- function(level, n) {
        st <- ALERT_STYLE[[level]]
        tags$button(type = "button", class = paste("alert-chip", paste0("lvl-", level),
                                                   if (filter() == level) "on"),
                    onclick = sprintf("Shiny.setInputValue('%s', '%s', {priority: 'event'})", ns("pick"), level),
                    icon(st$icon), span(class = "n", n), span(st$label))
      }
      div(class = "alert-summary",
        tags$button(type = "button", class = paste("alert-chip lvl-all", if (filter() == "all") "on"),
                    onclick = sprintf("Shiny.setInputValue('%s', 'all', {priority: 'event'})", ns("pick")),
                    icon("list"), span(class = "n", length(a$items)), span("All")),
        lapply(names(ALERT_STYLE), function(l) chip(l, a$counts[[l]] %||% 0)),
        actionButton(ns("refresh"), "Refresh", icon = icon("rotate"), class = "btn-sm", style = "margin-left:auto"))
    })
    observeEvent(input$pick, filter(input$pick))

    output$list <- renderUI({
      a <- data()
      req(a)
      items <- a$items
      if (filter() != "all") items <- Filter(function(x) x$level == filter(), items)
      if (length(items) == 0)
        return(div(class = "card alert-empty", icon("circle-check"),
                   div(strong("All clear."), " Nothing needs attention here.")))
      div(class = "alert-list", lapply(items, function(x) {
        st <- ALERT_STYLE[[x$level]]
        div(class = paste("alert-item", paste0("lvl-", x$level)),
          span(class = "alert-ico", icon(st$icon)),
          div(class = "alert-text",
            div(class = "alert-title", x$title, span(class = "alert-who", x$driver_name)),
            div(class = "alert-detail", x$detail)),
          if (!is.null(open_driver))
            tags$button(type = "button", class = "btn btn-default btn-sm",
                        onclick = sprintf("Shiny.setInputValue('%s', '%s', {priority: 'event'})",
                                          ns("open"), x$driver_id),
                        "Open driver"))
      }))
    })
    if (!is.null(open_driver)) observeEvent(input$open, open_driver(input$open))
  })
}

`%||%` <- function(a, b) if (is.null(a)) b else a
