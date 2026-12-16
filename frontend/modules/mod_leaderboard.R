# "Leaderboard" tab (Admin and Observer): compare the drivers' driving scores.
#
#   - each active driver's score = mean of their session scores, with a 95% CI
#   - rank (only drivers with enough scored sessions, see the rules on the page)
#   - "Are the drivers really different?": the session scores of each driver,
#     a Kruskal-Wallis test and a Welch ANOVA across drivers, and pairwise
#     Wilcoxon tests (Holm correction for testing several pairs)
#
# The scores come from GET /leaderboard (backend/app/scoring.py has the formula).
# Needs: frontend/R/api.R, mod_drivers.R (score_color, SCORE_RULE_TEXT, api_down_message).

leaderboard_ui <- function(id) {
  ns <- NS(id)
  tabPanel("Leaderboard", value = "leaderboard", icon = icon("trophy"),
    br(),
    fluidRow(
      column(10, uiOutput(ns("rules"))),
      column(2, actionButton(ns("reload"), "Reload"))
    ),
    fluidRow(
      column(6, h4("Ranking"), DTOutput(ns("table"))),
      column(6, plotOutput(ns("ci_plot"), height = "330px"))
    ),
    hr(),
    h4("Are the drivers really different?"),
    helpText("A higher mean can be luck: with few sessions per driver, scores jump around.",
             "These tests ask whether the differences between drivers are bigger than",
             "the differences between one driver's own sessions."),
    fluidRow(
      column(6, plotOutput(ns("box_plot"), height = "330px")),
      column(6, uiOutput(ns("tests")), DTOutput(ns("pairs")))
    ),
    br()
  )
}

leaderboard_server <- function(id) {
  moduleServer(id, function(input, output, session) {

    api_up <- reactiveVal(api_is_up())
    observe({
      invalidateLater(15000)
      input$reload
      api_up(api_is_up())
    })

    lb <- reactive({
      input$reload
      req(api_up())
      tryCatch(api_leaderboard(), error = function(e) {
        showNotification(conditionMessage(e), type = "error")
        NULL
      })
    })

    output$rules <- renderUI({
      if (!api_up()) return(api_down_message())
      l <- lb(); req(l)
      div(class = "card",
        strong("How the score works (0-100, higher is safer). "), SCORE_RULE_TEXT,
        br(),
        sprintf("A driver's score is the mean of their session scores. Drivers are ranked after %d scored sessions; %d driver%s ranked now.",
                l$rules$min_sessions_for_rank, l$ranked_drivers,
                if (l$ranked_drivers == 1) " is" else "s are")
      )
    })

    output$table <- renderDT({
      l <- lb(); req(l)
      d <- l$drivers
      validate(need(nrow(d) > 0, "No active drivers yet."))
      fmt <- function(x) ifelse(is.na(x), "-", sprintf("%.0f", x))
      shown <- data.frame(
        Rank = ifelse(is.na(d$rank), "not ranked", paste0("#", d$rank)),
        Driver = d$full_name,
        Score = fmt(d$mean),
        `95% CI` = ifelse(is.na(d$ci_low), "-", paste0(fmt(d$ci_low), " - ", fmt(d$ci_high))),
        `Scored sessions` = d$scored_sessions,
        # last 3 sessions minus the 3 before (needs 4 scored sessions)
        Trend = utf8(ifelse(is.na(d$trend), "-",
                       ifelse(d$trend >= 3, paste("\u25B2", sprintf("%+.0f", d$trend)),
                              ifelse(d$trend <= -3, paste("\u25BC", sprintf("%+.0f", d$trend)),
                                     paste("\u25B6", sprintf("%+.0f", d$trend)))))),
        check.names = FALSE
      )
      trend_color <- ifelse(is.na(d$trend), "#999", ifelse(d$trend >= 3, "#16a34a",
                            ifelse(d$trend <= -3, "#e11d48", "#999")))
      first <- !duplicated(shown$Trend)
      datatable(shown, rownames = FALSE, selection = "none",
                options = list(dom = "t", pageLength = 50, ordering = FALSE)) |>
        formatStyle("Rank", color = styleEqual("not ranked", "#999")) |>
        formatStyle("Trend", color = styleEqual(shown$Trend[first], trend_color[first]), fontWeight = "bold")
    })

    output$ci_plot <- renderPlot({
      l <- lb(); req(l)
      d <- l$drivers[!is.na(l$drivers$mean), , drop = FALSE]
      validate(need(nrow(d) > 0, "No scored sessions yet."))
      d$label <- ifelse(is.na(d$rank), paste0(d$full_name, " (not ranked)"), d$full_name)
      d$label <- factor(d$label, levels = rev(d$label))
      d$Ranked <- ifelse(is.na(d$rank), "not ranked yet", "ranked")
      ggplot(d, aes(x = mean, y = label, color = Ranked)) +
        geom_errorbarh(aes(xmin = ci_low, xmax = ci_high), height = 0.25, linewidth = 1,
                       na.rm = TRUE) +
        geom_point(size = 4) +
        geom_text(aes(label = sprintf("%.0f", mean)), vjust = -1.1, show.legend = FALSE) +
        scale_color_manual(values = c(ranked = "#1565c0", `not ranked yet` = "#9e9e9e")) +
        coord_cartesian(xlim = c(0, 100)) +
        labs(title = "Driver score with 95% confidence interval",
             x = "Score (0-100)", y = NULL, color = NULL) +
        theme_minimal(base_size = 13) +
        theme(legend.position = "top")
    })

    # Drivers with at least 2 scored sessions can be compared
    compared <- reactive({
      l <- lb(); req(l)
      s <- l$scores
      if (nrow(s) == 0) return(s)
      keep <- names(which(table(s$driver) >= 2))
      s <- s[s$driver %in% keep, , drop = FALSE]
      s$driver <- factor(s$driver, levels = l$drivers$full_name[l$drivers$full_name %in% keep])
      s
    })

    output$box_plot <- renderPlot({
      s <- compared()
      validate(need(nrow(s) > 0 && nlevels(s$driver) >= 1,
                    "Each driver needs at least 2 scored sessions to be compared."))
      ggplot(s, aes(x = driver, y = score)) +
        geom_boxplot(outlier.shape = NA, fill = "#e3f2fd") +
        geom_jitter(width = 0.12, height = 0, size = 2.5, alpha = 0.7) +
        coord_cartesian(ylim = c(0, 100)) +
        labs(title = "Session scores of each driver", x = NULL, y = "Session score") +
        theme_minimal(base_size = 13)
    })

    output$tests <- renderUI({
      s <- compared()
      if (nrow(s) == 0 || nlevels(droplevels(s$driver)) < 2) {
        return(div(class = "card", "At least 2 drivers with 2 or more scored sessions each are needed for the tests."))
      }
      s$driver <- droplevels(s$driver)
      kw <- kruskal.test(score ~ driver, data = s)
      an <- tryCatch(oneway.test(score ~ driver, data = s, var.equal = FALSE),
                     error = function(e) NULL)
      p_txt <- function(p) if (p < 0.001) "p < 0.001" else sprintf("p = %.3f", p)
      verdict <- if (kw$p.value < 0.05)
        "The drivers' scores differ more than chance alone would explain (at the 5% level)."
      else "The differences between drivers could be chance: we cannot say yet that one drives more safely than another. More sessions per driver would make the test stronger."
      div(class = "card",
        p(strong("Kruskal-Wallis test "), sprintf("(no normality assumption): H = %.2f, df = %d, %s",
                                                 kw$statistic, kw$parameter, p_txt(kw$p.value))),
        if (!is.null(an))
          p(strong("Welch ANOVA "), sprintf("(compares means, unequal variances allowed): F = %.2f, %s",
                                           an$statistic, p_txt(an$p.value))),
        p(style = paste0("font-weight:bold; color:", if (kw$p.value < 0.05) "#2e7d32" else "#555"), verdict),
        p(style = "color:#999; font-size:12px",
          sprintf("Based on %d sessions of %d drivers. With few sessions the tests are weak, so read them with care.",
                  nrow(s), nlevels(s$driver))),
        if (nlevels(s$driver) >= 3) strong("Which pairs differ? (Wilcoxon tests, Holm correction)")
      )
    })

    output$pairs <- renderDT({
      s <- compared()
      req(nrow(s) > 0)
      s$driver <- droplevels(s$driver)
      req(nlevels(s$driver) >= 3)
      pw <- suppressWarnings(pairwise.wilcox.test(s$score, s$driver, p.adjust.method = "holm",
                                                  exact = FALSE))
      m <- pw$p.value
      rows <- which(!is.na(m), arr.ind = TRUE)
      out <- data.frame(
        `Driver A` = rownames(m)[rows[, 1]],
        `Driver B` = colnames(m)[rows[, 2]],
        `p (Holm)` = sprintf("%.3f", m[rows]),
        Different = ifelse(m[rows] < 0.05, "yes", "no clear difference"),
        check.names = FALSE
      )
      datatable(out, rownames = FALSE, selection = "none", options = list(dom = "t"))
    })
  })
}