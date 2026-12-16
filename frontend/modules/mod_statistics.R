# "Statistics" tab (Admin and Observer): the results of scripts/run_statistics.R
# as a page instead of plain text.
#
#   - a summary strip: how much data, how many tests found a real difference
#   - one card per test: the question, a badge (significant or not), the answer
#     in plain words, a chart, the exact numbers, and the detail tables
#   - the limitations, and a button to download the full text report
#
# "Re-run statistics" runs the script again with the current data (it uses this
# tab's login for the database). The script writes everything to analysis/output:
#   stats_results.csv, stats_info.csv, stats_limitations.txt, stats_chart_<n>.png,
#   the stats_*.csv detail tables and statistics_summary.txt (the full report).

# Titles for the detail tables (the CSV files the script writes)
STATS_TABLE_TITLES <- c(
  "stats_1_behavior_frequency.csv" = "Risky events per behavior (with 95% CI)",
  "stats_2_session_behavior_table.csv" = "Risky events: session x behavior",
  "stats_2_session_summary.csv" = "Each session: length, risky share and events per minute",
  "stats_4_episode_duration.csv" = "Episode length per behavior (seconds)",
  "stats_5_confidence_by_behavior.csv" = "Confidence per behavior, with the normality test (Shapiro-Wilk)",
  "stats_5_confidence_pairwise.csv" = "Pairs of behaviors (p-values after Holm correction)",
  "stats_6_time_pattern.csv" = "Logistic regression and first-half vs second-half test",
  "stats_6_risk_by_minute.csv" = "Share of risky readings, minute by minute",
  "stats_7_ear_drowsy_vs_normal.csv" = "EAR in Drowsy and Normal readings",
  "stats_driver_scores.csv" = "Driving score per driver (95% CI)"
)

STATS_CSS <- "
  .st-head { display: flex; justify-content: space-between; align-items: flex-end;
             flex-wrap: wrap; gap: 10px; margin: 6px 0 14px 0; }
  .st-head h3 { margin: 0; }
  .st-head .sub { color: var(--text-muted, #666); }
  .st-strip { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
              gap: 12px; margin-bottom: 14px; }
  .st-strip .card { margin-bottom: 0; }
  .st-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(480px, 1fr));
             gap: 16px; }
  .st-card { background: var(--surface, white); border-radius: 16px; padding: 18px 20px;
             border-top: 4px solid #b0bec5; }
  .st-card.sig { border-top-color: #1565c0; }
  .st-card.notsig { border-top-color: #9e9e9e; }
  .st-card.untested { border-top-color: #f9a825; }
  .st-q { display: flex; gap: 10px; align-items: flex-start; }
  .st-num { background: var(--grad, #37474f); color: white; border-radius: 50%; min-width: 28px;
            height: 28px; text-align: center; line-height: 28px; font-weight: bold; }
  .st-q h4 { margin: 3px 0 0 0; font-size: 18px; }
  .st-badge { display: inline-block; border-radius: 12px; padding: 3px 12px; margin: 10px 0 6px 0;
              font-size: 13px; font-weight: bold; color: white; }
  .st-badge.sig { background: #1565c0; }
  .st-badge.notsig { background: #757575; }
  .st-badge.untested { background: #f9a825; color: #333; }
  .st-answer { font-size: 15px; margin: 4px 0 10px 0; }
  .st-numbers { color: var(--text-muted, #666); font-size: 12.5px; margin-top: 6px; }
  .st-card img { max-width: 100%; border-radius: 6px; }
  .st-card details, .st-help details { margin-top: 8px; }
  .st-card summary, .st-help summary { cursor: pointer; color: var(--primary, #1565c0); font-weight: 600; }
  .st-table { border-collapse: collapse; font-size: 12.5px; margin: 8px 0 4px 0; width: 100%; }
  .st-table th, .st-table td { border-bottom: 1px solid var(--border, #e0e0e0); padding: 4px 8px; text-align: left; }
  .st-table th { background: var(--surface-2, #f5f6f8); }
  .st-tablewrap { overflow-x: auto; max-height: 320px; overflow-y: auto; }
  .st-help { background: var(--primary-soft, #e3f2fd); border-radius: 14px; padding: 10px 16px; margin-bottom: 14px; }
  .st-limits { background: rgba(245, 158, 11, .12); border-radius: 14px; padding: 14px 18px; margin: 16px 0; }
  .st-limits li { margin-bottom: 4px; }
"

statistics_ui <- function(id) {
  ns <- NS(id)
  tabPanel("Statistics", icon = icon("square-root-variable"),
    tags$head(tags$style(HTML(STATS_CSS))),
    div(class = "st-head",
      div(h3("Statistical analysis"),
          div(class = "sub", "8 questions about the recorded sessions, each answered with a statistical test.")),
      div(actionButton(ns("run"), "Re-run statistics", class = "btn-primary", icon = icon("rotate")),
          downloadButton(ns("report"), "Download full report"))
    ),
    div(class = "st-help",
      tags$details(
        tags$summary(strong("How to read this page")),
        tags$ul(
          tags$li(strong("p-value: "), "the chance of seeing a difference this big if there were really",
                  " no difference. ", strong("p < 0.05"), " = significant: the difference is unlikely to be chance."),
          tags$li(span(class = "st-badge sig", style = "margin:0", "Significant"), " a real difference was found. ",
                  span(class = "st-badge notsig", style = "margin:0", "Not significant"),
                  " no evidence of a difference (it may still exist, but the data does not show it)."),
          tags$li(strong("Effect size "), "(Cramer's V, epsilon squared, r): how big the difference is in practice,",
                  " from 0 (none) to 1 (very large)."),
          tags$li("Non-parametric tests (Kruskal-Wallis, Mann-Whitney) are used because most of the data",
                  " is not normally distributed (checked with Shapiro-Wilk)."),
          tags$li("Press ", strong("Re-run statistics"), " after recording new sessions.")
        )
      )
    ),
    uiOutput(ns("page")),
    br()
  )
}

statistics_server <- function(id, output_dir, root, on_updated = function() NULL) {
  moduleServer(id, function(input, output, session) {
    ns <- session$ns
    version <- reactiveVal(0)
    out_file <- function(name) file.path(output_dir, name)

    observeEvent(input$run, {
      withProgress(message = "Running statistics (about 10-30 seconds)...", {
        old <- setwd(root)
        on.exit(setwd(old))
        result <- tryCatch({
          source("scripts/run_statistics.R", local = new.env())
          "ok"
        }, error = function(e) conditionMessage(e))
      })
      if (result == "ok") {
        showNotification("Statistics updated.", type = "message")
      } else {
        showNotification(paste("Error:", result), type = "error", duration = NULL)
      }
      version(version() + 1)
      on_updated()
    })

    results <- reactive({
      version()
      path <- out_file("stats_results.csv")
      if (!file.exists(path)) return(NULL)
      read.csv(path, stringsAsFactors = FALSE)
    })
    info <- reactive({
      version()
      path <- out_file("stats_info.csv")
      if (!file.exists(path)) return(NULL)
      read.csv(path, stringsAsFactors = FALSE)
    })

    output$report <- downloadHandler(
      filename = function() paste0("statistics_report_", format(Sys.Date()), ".txt"),
      content = function(file) {
        src <- out_file("statistics_summary.txt")
        if (file.exists(src)) file.copy(src, file) else writeLines("Run the statistics first.", file)
      }
    )

    # ---------- small builders ----------
    stat_card <- function(label, value, note = NULL) {
      div(class = "card",
          div(class = "card-title", label),
          div(class = "card-value", value),
          if (!is.null(note)) div(style = "color:#777; font-size:12px;", note))
    }

    html_table <- function(df) {
      df <- df[, setdiff(names(df), c("driver_id")), drop = FALSE]
      fmt <- function(x) {
        if (is.logical(x)) return(ifelse(is.na(x), "", ifelse(x, "yes", "no")))
        if (is.numeric(x)) return(ifelse(is.na(x), "", format(signif(x, 4), big.mark = ",",
                                                               scientific = FALSE, trim = TRUE)))
        ifelse(is.na(x), "", as.character(x))
      }
      tags$table(class = "st-table",
        tags$thead(tags$tr(lapply(gsub("_", " ", names(df)), tags$th))),
        tags$tbody(lapply(seq_len(nrow(df)), function(i)
          tags$tr(lapply(names(df), function(col) tags$td(fmt(df[[col]][i])))))))
    }

    detail_tables <- function(tables) {
      if (is.na(tables) || tables == "") return(NULL)
      files <- strsplit(tables, ";", fixed = TRUE)[[1]]
      files <- files[file.exists(out_file(files))]
      if (!length(files)) return(NULL)
      tags$details(
        tags$summary("Details: the full tables"),
        lapply(files, function(f) {
          title <- if (f %in% names(STATS_TABLE_TITLES)) STATS_TABLE_TITLES[[f]] else f
          tagList(div(style = "margin-top:10px; font-weight:bold;", title),
                  div(class = "st-tablewrap",
                      html_table(read.csv(out_file(f), stringsAsFactors = FALSE, check.names = FALSE))))
        }))
    }

    # "Yes. The mix ..." -> bold "Yes." then the rest
    answer_text <- function(a) {
      m <- regmatches(a, regexec("^(Yes\\.|No\\.|Not tested[^:]*:)\\s*(.*)$", a))[[1]]
      if (length(m) == 3) tagList(strong(m[2]), " ", m[3]) else a
    }

    test_card <- function(r) {
      state <- if (is.na(r$significant)) "untested" else if (isTRUE(r$significant)) "sig" else "notsig"
      badge <- switch(state,
        sig = sprintf("Significant (p %s)", if (r$p_value < 0.001) "< 0.001" else sprintf("= %.3f", r$p_value)),
        notsig = sprintf("Not significant (p = %.3f)", r$p_value),
        untested = "Not tested")
      div(class = paste("st-card", state),
        div(class = "st-q", div(class = "st-num", r$id), h4(r$question)),
        span(class = paste("st-badge", state), badge),
        div(class = "st-answer", answer_text(r$answer)),
        if (!is.na(r$chart) && file.exists(out_file(r$chart)))
          imageOutput(ns(paste0("chart_", r$id)), height = "auto"),
        div(class = "st-numbers", strong("Test: "), r$test, br(), strong("Result: "), r$numbers),
        detail_tables(r$tables))
    }

    # ---------- the page ----------
    output$page <- renderUI({
      res <- results()
      inf <- info()
      if (is.null(res) || is.null(inf)) {
        return(div(class = "card",
                   h4("No results yet"),
                   p("Press ", strong("Re-run statistics"), " to analyse the recorded sessions.")))
      }
      tested <- res[!is.na(res$significant), ]
      limits_path <- out_file("stats_limitations.txt")
      limits <- if (file.exists(limits_path)) readLines(limits_path, warn = FALSE) else character()
      limits <- trimws(limits[nzchar(trimws(limits))])

      tagList(
        div(class = "st-strip",
          stat_card("Sessions", inf$sessions,
                    tags$details(tags$summary("which ones"), inf$session_list)),
          stat_card("Readings", format(inf$rows, big.mark = ","), "about one per second"),
          stat_card("Risky events", format(inf$risky_episodes, big.mark = ","),
                    sprintf("of %s events in total", format(inf$episodes, big.mark = ","))),
          stat_card("Real differences found",
                    sprintf("%d of %d", sum(tested$significant), nrow(tested)),
                    sprintf("tests with p < %s", inf$alpha)),
          stat_card("Updated", substr(inf$generated, 12, 16),
                    paste0(substr(inf$generated, 1, 10), " - data: ", inf$source))
        ),
        div(class = "st-grid", lapply(seq_len(nrow(res)), function(i) test_card(res[i, ]))),
        if (length(limits))
          div(class = "st-limits",
              h4(icon("triangle-exclamation"), " Limitations"),
              tags$ul(lapply(limits, tags$li)))
      )
    })

    # one image output per test (shown inside the cards)
    lapply(1:8, function(i) {
      output[[paste0("chart_", i)]] <- renderImage({
        version()
        res <- results()
        r <- if (is.null(res)) NULL else res[res$id == i, ]
        path <- if (is.null(r) || nrow(r) == 0 || is.na(r$chart)) "" else out_file(r$chart)
        list(src = path, width = "100%", alt = paste("Chart for test", i))
      }, deleteFile = FALSE)
    })
  })
}
