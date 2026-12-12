# Inferential statistics for the Driver Monitoring System
#
# Run from the project root:   Rscript scripts/run_statistics.R
#
# Data: from the database through FastAPI if uvicorn is running, otherwise from
# the CSV files in data/sessions. Force one with DMS_DATA_SOURCE=api or =csv.
#
# The database needs a login (admin or observer). From the terminal the script
# asks for your email and password; or set them first (PowerShell):
#     $env:DMS_EMAIL = "you@example.com"; $env:DMS_PASSWORD = "your password"
# From the dashboard's Statistics tab, your dashboard login is used automatically.
#
# Turns each "Expected Analysis" item from the project brief into a tested claim
# and saves the tables to analysis/output/stats_*.csv, a plain-English summary
# to analysis/output/statistics_summary.txt, and box plots.
#
# For the dashboard's Statistics page it also saves:
#   stats_results.csv      one row per test: the question, the answer in plain
#                          words, significant yes/no, the numbers
#   stats_info.csv         how much data was analysed
#   stats_limitations.txt  the limitations, one per line
#   stats_chart_<n>.png    one chart per test
#
# Unit of analysis
#   - Frequency / session tests use EPISODES (consecutive rows with the same
#     behavior merged into one event). Rows are logged about once per second, so
#     neighbouring rows are not independent; counting events avoids inflating n.
#   - Confidence and EAR tests use rows, because they describe the detector's
#     output per measurement. This dependence is noted as a limitation.

suppressPackageStartupMessages({
  library(dplyr)
  library(ggplot2)
})
source("frontend/utils/data_loader.R")
source("frontend/R/api.R")
source("frontend/R/data_source.R")

api_script_login()      # frontend/R/api.R: needed for the database (skipped inside the dashboard)

# CSV sessions S01-S04 were recorded before Eating/Drinking detection existed, so
# including them would compare code versions rather than drivers.
# (Only for the CSV files: in the database, S01-S04 are new sessions.)
EXCLUDE_CSV_SESSIONS <- c("S01", "S02", "S03", "S04")
ALPHA <- 0.05
OUT <- "analysis/output"
dir.create(OUT, recursive = TRUE, showWarnings = FALSE)
set.seed(42)   # for the Monte Carlo p-values

raw_df <- load_dms_data(sessions_dir = "data/sessions")
DATA_SOURCE <- attr(raw_df, "source")
EXCLUDE_SESSIONS <- if (DATA_SOURCE == "csv") EXCLUDE_CSV_SESSIONS else character()
all_df <- add_derived(raw_df)
df <- all_df %>% filter(!Session_ID %in% EXCLUDE_SESSIONS)
BEHAVIOR_LEVELS_ALL <- c("Normal", "Drowsy", "Distracted", "Using Phone", "Eating", "Drinking")
df$Behavior <- factor(df$Behavior, levels = BEHAVIOR_LEVELS_ALL)
episodes <- make_episodes(df) %>%
  mutate(Behavior = factor(Behavior, levels = BEHAVIOR_LEVELS_ALL))
risky_ep <- episodes %>% filter(Behavior != "Normal") %>% droplevels()

# ---------- helpers ----------
summary_lines <- character()
say <- function(...) {
  line <- paste0(...)
  summary_lines <<- c(summary_lines, line)
  cat(line, "\n")
}
fmt_p <- function(p) ifelse(p < 0.001, "< 0.001", sprintf("= %.3f", p))
verdict <- function(p, yes, no) {
  if (length(p) == 0 || is.na(p)) return("-> Could not be tested: not enough varied data.")
  if (p < ALPHA) yes else no
}
save_csv <- function(x, name) write.csv(x, file.path(OUT, name), row.names = FALSE)

cramers_v <- function(tab) {
  chi <- suppressWarnings(chisq.test(tab, correct = FALSE))$statistic
  k <- min(dim(tab)) - 1
  as.numeric(sqrt(chi / (sum(tab) * k)))
}

# Wilson 95% confidence interval for a proportion
wilson <- function(x, n, conf = 0.95) {
  z <- qnorm(1 - (1 - conf) / 2)
  p <- x / n
  centre <- (p + z^2 / (2 * n)) / (1 + z^2 / n)
  half <- z * sqrt(p * (1 - p) / n + z^2 / (4 * n^2)) / (1 + z^2 / n)
  c(centre - half, centre + half)
}

# Epsilon-squared effect size for Kruskal-Wallis
epsilon_sq <- function(kw, n) as.numeric(kw$statistic / (n - 1))

# ---------- results for the dashboard's Statistics page ----------
results <- list()
# One row per test. yes / no: the answer in plain words when the test is / is
# not significant. tables: the CSV files with the details (separated by ";").
record <- function(id, question, test, numbers, p, yes, no, chart, tables) {
  p <- if (length(p) == 0) NA else as.numeric(p)
  significant <- if (is.na(p)) NA else p < ALPHA
  answer <- if (is.na(significant)) no else if (significant) yes else no
  results[[length(results) + 1]] <<- data.frame(
    id = id, question = question, test = test, numbers = numbers,
    p_value = signif(p, 3), significant = significant, answer = answer,
    chart = chart, tables = tables, stringsAsFactors = FALSE)
}
save_chart <- function(plot, name, width = 8, height = 5) {
  ggsave(file.path(OUT, name), plot, width = width, height = height, dpi = 130, bg = "white")
  name
}
# The same color for each behavior in every chart
# (the same colors as the dashboard, frontend/app.R)
BEHAVIOR_COLORS <- c("Normal" = "#2e7d32", "Drowsy" = "#c62828", "Distracted" = "#ef6c00",
                     "Using Phone" = "#6a1b9a", "Eating" = "#00838f", "Drinking" = "#1565c0")
theme_stats <- theme_minimal(base_size = 13) +
  theme(plot.title = element_text(face = "bold"), panel.grid.minor = element_blank())

say("DRIVER MONITORING SYSTEM - INFERENTIAL STATISTICS")
say("Generated: ", format(Sys.time(), "%Y-%m-%d %H:%M"))
say("Data source: ", ifelse(DATA_SOURCE == "database", "database (Neon, through FastAPI)",
                            "CSV files in data/sessions"))
say("Sessions analysed: ", paste(sort(unique(df$Session_ID)), collapse = ", "),
    if (length(EXCLUDE_SESSIONS)) paste0("  (excluded: ", paste(EXCLUDE_SESSIONS, collapse = ", "), ")") else "")
say("Rows: ", nrow(df), "   Episodes: ", nrow(episodes),
    "   Risky episodes: ", nrow(risky_ep), "   Significance level: ", ALPHA)

# =============================================================================
# 1. Frequency and percentage of each risky behavior
#    H0: all five risky behaviors occur equally often (as episodes)
# =============================================================================
say("\n1. FREQUENCY OF RISKY BEHAVIORS")
freq <- risky_ep %>% count(Behavior, name = "Episodes") %>%
  mutate(Percent = 100 * Episodes / sum(Episodes))
ci <- t(sapply(freq$Episodes, wilson, n = sum(freq$Episodes)))
freq$CI_low_pct <- round(100 * ci[, 1], 1)
freq$CI_high_pct <- round(100 * ci[, 2], 1)
freq$Percent <- round(freq$Percent, 1)
time_share <- df %>% group_by(Behavior) %>%
  summarise(Seconds = round(sum(Duration), 1), .groups = "drop") %>%
  mutate(Time_Percent = round(100 * Seconds / sum(Seconds), 1))
freq <- freq %>% left_join(time_share, by = "Behavior")
print(freq)

gof <- chisq.test(freq$Episodes)
say(sprintf("Chi-square goodness-of-fit: X2(%d) = %.2f, p %s",
            gof$parameter, gof$statistic, fmt_p(gof$p.value)))
say(verdict(gof$p.value,
            paste0("-> Risky behaviors are NOT equally frequent. Most common: ",
                   freq$Behavior[which.max(freq$Episodes)], "."),
            "-> No evidence that the risky behaviors differ in frequency."))
save_csv(freq, "stats_1_behavior_frequency.csv")
top <- freq[which.max(freq$Episodes), ]
record(1, "Do all risky behaviors happen equally often?",
       "Chi-square goodness-of-fit",
       sprintf("X2(%d) = %.2f, p %s", gof$parameter, gof$statistic, fmt_p(gof$p.value)),
       gof$p.value,
       sprintf("No. Some risky behaviors happen much more often than others. The most common is %s (%.0f%% of all risky events).",
               top$Behavior, top$Percent),
       "Yes. The risky behaviors happen about equally often.",
       save_chart(
         ggplot(freq, aes(reorder(Behavior, -Episodes), Percent, fill = Behavior)) +
           geom_col(show.legend = FALSE, width = 0.7) +
           geom_errorbar(aes(ymin = CI_low_pct, ymax = CI_high_pct), width = 0.2) +
           geom_text(aes(y = CI_high_pct, label = paste0(Episodes, " events")), vjust = -0.6) +
           scale_fill_manual(values = BEHAVIOR_COLORS) +
           labs(title = "Share of risky events by behavior",
                subtitle = "Bars: % of risky events. Lines: 95% confidence interval",
                x = NULL, y = "% of risky events") +
           theme_stats,
         "stats_chart_1.png"),
       "stats_1_behavior_frequency.csv")

# =============================================================================
# 2. Comparison of sessions
#    H0: the mix of risky behaviors is the same in every session
# =============================================================================
say("\n2. SESSION x BEHAVIOR (risky episodes)")
tab_sb <- table(risky_ep$Session_ID, risky_ep$Behavior)
print(tab_sb)
# Many expected counts are < 5, so the p-value is estimated by Monte Carlo
indep <- suppressWarnings(chisq.test(tab_sb, simulate.p.value = TRUE, B = 10000))
v <- cramers_v(tab_sb)
say(sprintf("Chi-square test of independence (Monte Carlo, B = 10000): X2 = %.2f, p %s, Cramer's V = %.2f",
            indep$statistic, fmt_p(indep$p.value), v))
say(verdict(indep$p.value,
            "-> The behavior mix differs between sessions.",
            "-> No evidence that sessions differ in their mix of risky behaviors."),
    sprintf(" Effect size is %s.",
            ifelse(v < 0.1, "negligible", ifelse(v < 0.3, "small",
                                                 ifelse(v < 0.5, "medium", "large")))))
save_csv(as.data.frame.matrix(tab_sb) %>% tibble::rownames_to_column("Session_ID"),
         "stats_2_session_behavior_table.csv")

# Risky share per session (time-based), with Wilson CIs on the row share
sess <- df %>% group_by(Session_ID) %>%
  summarise(Rows = n(), Risky_Rows = sum(Risky),
            Minutes = round(max(Seconds) / 60, 2),
            Risky_Episodes = sum(episodes$Session_ID == first(Session_ID) &
                                   episodes$Behavior != "Normal"),
            .groups = "drop") %>%
  mutate(Risky_Percent = round(100 * Risky_Rows / Rows, 1),
         Events_per_Minute = round(Risky_Episodes / Minutes, 2))
print(sess)
save_csv(sess, "stats_2_session_summary.csv")

mix <- risky_ep %>% count(Session_ID, Behavior)
record(2, "Does each session have its own mix of risky behaviors?",
       "Chi-square test of independence (Monte Carlo)",
       sprintf("X2 = %.2f, p %s, Cramer's V = %.2f", indep$statistic, fmt_p(indep$p.value), v),
       indep$p.value,
       "Yes. The mix of risky behaviors is different from one session to another.",
       "No. Every session has a similar mix of risky behaviors; the differences are what chance would give.",
       save_chart(
         ggplot(mix, aes(Session_ID, n, fill = Behavior)) +
           geom_col(position = "fill", width = 0.8) +
           scale_fill_manual(values = BEHAVIOR_COLORS) +
           scale_y_continuous(labels = function(x) paste0(100 * x, "%")) +
           coord_flip() +
           labs(title = "Mix of risky behaviors in each session",
                x = NULL, y = "Share of the session's risky events", fill = NULL) +
           theme_stats + theme(legend.position = "bottom"),
         "stats_chart_2.png", height = max(5, 1.8 + 0.22 * n_distinct(mix$Session_ID))),
       "stats_2_session_behavior_table.csv")

# =============================================================================
# 3. Number of risky events per session: Poisson rate model
#    H0: every session has the same rate of risky events per minute
# =============================================================================
say("\n3. RATE OF RISKY EVENTS PER SESSION (Poisson GLM)")
# A session with a single row has length 0 minutes, so it has no rate: left out
sess_rate <- sess %>% filter(Minutes > 0)
if (nrow(sess_rate) < nrow(sess))
  say("   Left out (too short to have a rate): ",
      paste(sess$Session_ID[sess$Minutes <= 0], collapse = ", "))
pois_full <- glm(Risky_Episodes ~ Session_ID + offset(log(Minutes)),
                 family = poisson, data = sess_rate)
pois_null <- glm(Risky_Episodes ~ 1 + offset(log(Minutes)),
                 family = poisson, data = sess_rate)
lrt <- anova(pois_null, pois_full, test = "LRT")
p_lrt <- lrt$`Pr(>Chi)`[2]
overall_rate <- exp(coef(pois_null)[1])
dispersion <- sum(residuals(pois_null, type = "pearson")^2) / pois_null$df.residual
say(sprintf("Overall rate: %.2f risky events per minute.", overall_rate))
say(sprintf("Likelihood-ratio test (session effect): Chi2(%d) = %.2f, p %s",
            lrt$Df[2], lrt$Deviance[2], fmt_p(p_lrt)))
say(sprintf("Dispersion of the equal-rate model = %.2f (values well above 1 mean extra session-to-session variation).",
            dispersion))
say(verdict(p_lrt, "-> Sessions differ in how often risky events happen.",
            "-> No evidence that the event rate differs between sessions."))
record(3, "Do some sessions have more risky events per minute than others?",
       "Poisson regression (likelihood-ratio test)",
       sprintf("Chi2(%d) = %.2f, p %s; average %.2f risky events per minute",
               lrt$Df[2], lrt$Deviance[2], fmt_p(p_lrt), overall_rate),
       p_lrt,
       sprintf("Yes. Some sessions have many more risky events per minute than others (average: %.1f per minute).",
               overall_rate),
       sprintf("No. All sessions have about the same number of risky events per minute (about %.1f).",
               overall_rate),
       save_chart(
         ggplot(sess_rate, aes(reorder(Session_ID, Events_per_Minute), Events_per_Minute)) +
           geom_col(fill = "#5c6bc0", width = 0.75) +
           geom_hline(yintercept = overall_rate, linetype = "dashed") +
           annotate("text", x = 0.6, y = overall_rate, hjust = -0.05, vjust = -0.6,
                    label = sprintf("average %.1f", overall_rate)) +
           coord_flip() +
           labs(title = "Risky events per minute in each session",
                x = NULL, y = "Risky events per minute") +
           theme_stats,
         "stats_chart_3.png", height = max(5, 1.8 + 0.22 * nrow(sess_rate))),
       "stats_2_session_summary.csv")

# =============================================================================
# 4. Duration of events by behavior
#    H0: episodes of every risky behavior last equally long
# =============================================================================
say("\n4. EPISODE DURATION BY BEHAVIOR")
dur <- risky_ep %>% group_by(Behavior) %>%
  summarise(Episodes = n(),
            Mean_s = round(mean(Seconds), 2), SD_s = round(sd(Seconds), 2),
            Median_s = round(median(Seconds), 2),
            Q1_s = round(quantile(Seconds, 0.25), 2),
            Q3_s = round(quantile(Seconds, 0.75), 2),
            Max_s = round(max(Seconds), 2), .groups = "drop")
print(dur)
kw_dur <- kruskal.test(Seconds ~ Behavior, data = risky_ep)
say(sprintf("Kruskal-Wallis: H(%d) = %.2f, p %s, epsilon^2 = %.2f",
            kw_dur$parameter, kw_dur$statistic, fmt_p(kw_dur$p.value),
            epsilon_sq(kw_dur, nrow(risky_ep))))
say(verdict(kw_dur$p.value,
            paste0("-> Episode length depends on the behavior. Longest median: ",
                   dur$Behavior[which.max(dur$Median_s)], "."),
            "-> No evidence that episode length differs between behaviors."))
save_csv(dur, "stats_4_episode_duration.csv")
longest <- dur[which.max(dur$Median_s), ]
record(4, "Do some risky behaviors last longer than others?",
       "Kruskal-Wallis",
       sprintf("H(%d) = %.2f, p %s, epsilon^2 = %.2f", kw_dur$parameter, kw_dur$statistic,
               fmt_p(kw_dur$p.value), epsilon_sq(kw_dur, nrow(risky_ep))),
       kw_dur$p.value,
       sprintf("Yes. How long an episode lasts depends on the behavior. The longest is %s (median %.1f s).",
               longest$Behavior, longest$Median_s),
       "No. Risky episodes last about equally long whatever the behavior.",
       save_chart(
         ggplot(risky_ep, aes(Behavior, pmax(Seconds, 0.5), fill = Behavior)) +
           geom_boxplot(show.legend = FALSE, outlier.alpha = 0.4) +
           scale_fill_manual(values = BEHAVIOR_COLORS) +
           scale_y_log10() +
           labs(title = "How long each risky episode lasts",
                subtitle = "Log scale: each step is 10 times longer",
                x = NULL, y = "Seconds") +
           theme_stats,
         "stats_chart_4.png"),
       "stats_4_episode_duration.csv")

# =============================================================================
# 5. Confidence scores by behavior
#    Step 1: normality check (decides parametric vs non-parametric)
#    Step 2: H0: confidence has the same distribution for every behavior
# =============================================================================
say("\n5. CONFIDENCE SCORE BY BEHAVIOR")
conf <- df %>% filter(!is.na(Confidence)) %>% droplevels()
shap <- conf %>% group_by(Behavior) %>%
  summarise(n = n(),
            Mean = round(mean(Confidence), 3), SD = round(sd(Confidence), 3),
            Median = round(median(Confidence), 3),
            Shapiro_W = if (n() >= 3 && n() <= 5000 && sd(Confidence) > 0)
              round(shapiro.test(Confidence)$statistic, 3) else NA,
            Shapiro_p = if (n() >= 3 && n() <= 5000 && sd(Confidence) > 0)
              signif(shapiro.test(Confidence)$p.value, 3) else NA,
            .groups = "drop")
print(shap)
n_nonnormal <- sum(shap$Shapiro_p < ALPHA, na.rm = TRUE)
say(sprintf("Shapiro-Wilk: %d of %d behaviors are not normally distributed -> use non-parametric tests.",
            n_nonnormal, nrow(shap)))
kw_conf <- kruskal.test(Confidence ~ Behavior, data = conf)
say(sprintf("Kruskal-Wallis: H(%d) = %.2f, p %s, epsilon^2 = %.2f",
            kw_conf$parameter, kw_conf$statistic, fmt_p(kw_conf$p.value),
            epsilon_sq(kw_conf, nrow(conf))))
# Post-hoc: pairwise Wilcoxon rank-sum, Holm-corrected for multiple comparisons
pw <- suppressWarnings(pairwise.wilcox.test(conf$Confidence, conf$Behavior,
                                            p.adjust.method = "holm", exact = FALSE))
pw_df <- as.data.frame(as.table(pw$p.value)) %>%
  filter(!is.na(Freq)) %>%
  rename(Behavior_1 = Var1, Behavior_2 = Var2, p_holm = Freq) %>%
  mutate(p_holm = signif(p_holm, 3), Significant = p_holm < ALPHA)
print(pw_df)
say(verdict(kw_conf$p.value,
            sprintf("-> Confidence differs between behaviors; %d of %d pairs differ after Holm correction.",
                    sum(pw_df$Significant), nrow(pw_df)),
            "-> No evidence that confidence differs between behaviors."))
save_csv(shap, "stats_5_confidence_by_behavior.csv")
save_csv(pw_df, "stats_5_confidence_pairwise.csv")

ggsave(file.path(OUT, "stats_confidence_boxplot.png"),
       ggplot(conf, aes(Behavior, Confidence, fill = Behavior)) +
         geom_boxplot(show.legend = FALSE, outlier.alpha = 0.4) +
         scale_fill_manual(values = BEHAVIOR_COLORS) +
         labs(title = "Confidence score by behavior",
              subtitle = sprintf("Kruskal-Wallis p %s", fmt_p(kw_conf$p.value)),
              x = NULL, y = "Confidence") +
         theme_stats,
       width = 8, height = 5, dpi = 150, bg = "white")
record(5, "Is the system more sure about some behaviors than others?",
       "Shapiro-Wilk (normality), then Kruskal-Wallis with Holm-corrected pairs",
       sprintf("H(%d) = %.2f, p %s, epsilon^2 = %.2f; %d of %d behaviors not normal",
               kw_conf$parameter, kw_conf$statistic, fmt_p(kw_conf$p.value),
               epsilon_sq(kw_conf, nrow(conf)), n_nonnormal, nrow(shap)),
       kw_conf$p.value,
       sprintf("Yes. The confidence score depends on the behavior: %d of %d pairs of behaviors differ.",
               sum(pw_df$Significant), nrow(pw_df)),
       "No. The system is about equally confident for every behavior.",
       "stats_confidence_boxplot.png",
       "stats_5_confidence_by_behavior.csv;stats_5_confidence_pairwise.csv")

# =============================================================================
# 6. Time-based pattern
#    H0: the chance that a row is risky does not change with time in the session
# =============================================================================
say("\n6. TIME PATTERN (logistic regression)")
logit <- glm(Risky ~ Minutes + Session_ID, family = binomial, data = df)
co <- summary(logit)$coefficients["Minutes", ]
or <- exp(co["Estimate"])
or_ci <- exp(co["Estimate"] + c(-1, 1) * qnorm(0.975) * co["Std. Error"])
say(sprintf("Risky ~ Minutes + Session: odds ratio per minute = %.2f (95%% CI %.2f-%.2f), p %s",
            or, or_ci[1], or_ci[2], fmt_p(co["Pr(>|z|)"])))
say(verdict(co["Pr(>|z|)"],
            sprintf("-> Risk %s as a session goes on (controlling for session).",
                    ifelse(or > 1, "increases", "decreases")),
            "-> No evidence that risky behavior becomes more or less likely over the session."))

# Simple version for the report: first half vs second half of each session
halves <- df %>% group_by(Session_ID) %>%
  mutate(Half = ifelse(Seconds <= max(Seconds) / 2, "First half", "Second half")) %>%
  ungroup()
tab_half <- table(halves$Half, ifelse(halves$Risky, "Risky", "Normal"))
print(tab_half)
chi_half <- chisq.test(tab_half)
say(sprintf("First vs second half: risky %.1f%% vs %.1f%%, X2(1) = %.2f, p %s",
            100 * tab_half[1, "Risky"] / sum(tab_half[1, ]),
            100 * tab_half[2, "Risky"] / sum(tab_half[2, ]),
            chi_half$statistic, fmt_p(chi_half$p.value)))
say("   Note: the halves test pools all sessions; the logistic model controls for session,",
    " so if they disagree, trust the logistic model (the difference comes from which sessions are long).")
save_csv(data.frame(Term = "Minutes", Odds_Ratio = round(or, 3),
                    CI_low = round(or_ci[1], 3), CI_high = round(or_ci[2], 3),
                    p_value = signif(co["Pr(>|z|)"], 3),
                    First_half_risky_pct = round(100 * tab_half[1, "Risky"] / sum(tab_half[1, ]), 1),
                    Second_half_risky_pct = round(100 * tab_half[2, "Risky"] / sum(tab_half[2, ]), 1),
                    Halves_chi2_p = signif(chi_half$p.value, 3)),
         "stats_6_time_pattern.csv")

by_minute <- df %>% mutate(Minute = floor(Minutes) + 1) %>%
  group_by(Minute) %>%
  summarise(Rows = n(), Risky_Percent = 100 * mean(Risky), .groups = "drop") %>%
  filter(Rows >= 20)                       # minutes with too few readings are left out
save_csv(by_minute, "stats_6_risk_by_minute.csv")
record(6, "Does risk change as the session goes on?",
       "Logistic regression (Risky ~ Minutes + Session)",
       sprintf("odds ratio per minute = %.2f (95%% CI %.2f-%.2f), p %s",
               or, or_ci[1], or_ci[2], fmt_p(co["Pr(>|z|)"])),
       co["Pr(>|z|)"],
       sprintf("Yes. Risk %s as the session goes on: each extra minute multiplies the odds of risky behavior by %.2f.",
               ifelse(or > 1, "goes up", "goes down"), or),
       "No. There is no sign that drivers become more or less risky as the session goes on.",
       save_chart(
         ggplot(by_minute, aes(Minute, Risky_Percent)) +
           geom_line(color = "#5c6bc0") +
           geom_point(aes(size = Rows), color = "#5c6bc0") +
           scale_size_area(max_size = 5) +
           labs(title = "Share of risky readings, minute by minute",
                subtitle = "All sessions together; bigger dot = more readings",
                x = "Minute of the session", y = "% of readings that are risky", size = "Readings") +
           theme_stats,
         "stats_chart_6.png"),
       "stats_6_time_pattern.csv;stats_6_risk_by_minute.csv")

# =============================================================================
# 7. Does EAR separate Drowsy from Normal? (validates the EAR threshold)
#    H0: EAR has the same distribution in Drowsy and Normal rows
# =============================================================================
say("\n7. EAR: DROWSY vs NORMAL")
ear <- df %>% filter(Behavior %in% c("Normal", "Drowsy"), !is.na(EAR), EAR > 0) %>%
  droplevels()
ear_sum <- ear %>% group_by(Behavior) %>%
  summarise(n = n(), Mean = round(mean(EAR), 3), SD = round(sd(EAR), 3),
            Median = round(median(EAR), 3),
            Pct_below_0.21 = round(100 * mean(EAR < 0.21), 1), .groups = "drop")
print(ear_sum)
mw <- wilcox.test(EAR ~ Behavior, data = ear, exact = FALSE)
n1 <- sum(ear$Behavior == "Normal"); n2 <- sum(ear$Behavior == "Drowsy")
rank_biserial <- 1 - 2 * mw$statistic / (n1 * n2)   # +1 = Drowsy always lower
welch <- t.test(EAR ~ Behavior, data = ear)
say(sprintf("Mann-Whitney U = %.0f, p %s, rank-biserial r = %.2f",
            mw$statistic, fmt_p(mw$p.value), abs(rank_biserial)))
say(sprintf("Welch t-test (for comparison): t = %.2f, p %s, mean difference = %.3f",
            welch$statistic, fmt_p(welch$p.value), diff(rev(welch$estimate))))
say(verdict(mw$p.value,
            "-> EAR is significantly lower in Drowsy rows: the EAR rule separates the two states.",
            "-> EAR does not clearly separate Drowsy from Normal."))
save_csv(ear_sum, "stats_7_ear_drowsy_vs_normal.csv")

ggsave(file.path(OUT, "stats_ear_boxplot.png"),
       ggplot(ear, aes(Behavior, EAR, fill = Behavior)) +
         geom_boxplot(show.legend = FALSE, outlier.alpha = 0.4) +
         scale_fill_manual(values = BEHAVIOR_COLORS) +
         geom_hline(yintercept = 0.21, linetype = "dashed") +
         annotate("text", x = 2.45, y = 0.215, label = "threshold 0.21", vjust = 0, hjust = 1) +
         coord_cartesian(ylim = c(0, 0.6)) +
         labs(title = "Eye Aspect Ratio: Drowsy vs Normal",
              subtitle = sprintf("Mann-Whitney p %s  (y-axis cut at 0.6; %d readings above it hidden)",
                                 fmt_p(mw$p.value), sum(ear$EAR > 0.6)),
              x = NULL, y = "EAR") +
         theme_stats,
       width = 7, height = 5, dpi = 150, bg = "white")
record(7, "Does the eye measure (EAR) really separate Drowsy from Normal?",
       "Mann-Whitney U (and Welch t-test for comparison)",
       sprintf("U = %.0f, p %s, rank-biserial r = %.2f; Welch t = %.2f",
               mw$statistic, fmt_p(mw$p.value), abs(rank_biserial), welch$statistic),
       mw$p.value,
       "Yes. The eyes are clearly more closed (lower EAR) when the system says Drowsy, so the drowsiness rule works.",
       "No. EAR does not clearly separate Drowsy from Normal.",
       "stats_ear_boxplot.png",
       "stats_7_ear_drowsy_vs_normal.csv")

# =============================================================================
# 8. Do the drivers differ? (driving scores, database only)
#    Session score 0-100 = 100 x (1 - weighted share of risky behavior), see
#    backend/app/scoring.py. Unit = one session, so the observations are
#    independent sessions (not correlated rows).
# =============================================================================
say("\n8. DRIVER COMPARISON (driving score per session)")
lb <- if (DATA_SOURCE == "database") tryCatch(api_leaderboard(), error = function(e) NULL) else NULL
DRIVERS_Q <- "Do the drivers' scores differ?"
if (is.null(lb)) {
  say("   Skipped: needs the database (the CSV files have no drivers).")
  record(8, DRIVERS_Q, "Kruskal-Wallis on session scores", "not tested", NA, "",
         "Not tested: the driver scores come from the database.", NA, NA)
} else {
  drivers_tab <- lb$drivers
  save_csv(drivers_tab, "stats_driver_scores.csv")
  for (i in seq_len(nrow(drivers_tab))) {
    d <- drivers_tab[i, ]
    say(sprintf("   %-20s %s  score %s  95%% CI %s  (%d scored sessions)",
                d$full_name,
                if (is.na(d$rank)) "not ranked" else sprintf("rank #%d   ", d$rank),
                if (is.na(d$mean)) "-" else sprintf("%.1f", d$mean),
                if (is.na(d$ci_low)) "-" else sprintf("%.1f-%.1f", d$ci_low, d$ci_high),
                d$scored_sessions))
  }
  sc <- lb$scores
  keep <- names(which(table(sc$driver) >= 2))
  sc <- sc[sc$driver %in% keep, , drop = FALSE]
  scored <- drivers_tab[!is.na(drivers_tab$mean), , drop = FALSE]
  chart8 <- if (nrow(scored) == 0) NA else save_chart(
    ggplot(scored, aes(reorder(full_name, mean), mean)) +
      geom_errorbar(aes(ymin = pmax(ifelse(is.na(ci_low), mean, ci_low), 0),
                        ymax = pmin(ifelse(is.na(ci_high), mean, ci_high), 100)), width = 0.2) +
      geom_point(size = 4, color = "#5c6bc0") +
      geom_text(aes(label = paste0(round(mean), "  (", scored_sessions, " sessions)")),
                vjust = -1.1) +
      coord_flip(ylim = c(0, 100)) +
      labs(title = "Average driving score per driver",
           subtitle = "Lines: 95% confidence interval (none with only 1 session)",
           x = NULL, y = "Driving score (0-100, higher = safer)") +
      theme_stats,
    "stats_chart_8.png", height = max(4, 1.8 + 0.5 * nrow(scored)))
  if (length(keep) < 2) {
    say("   Tests skipped: at least 2 drivers with 2 or more scored sessions are needed.")
    record(8, DRIVERS_Q, "Kruskal-Wallis on session scores", "not tested", NA, "",
           "Not tested yet: at least 2 drivers with 2 or more scored sessions are needed.",
           chart8, "stats_driver_scores.csv")
  } else {
    sc$driver <- factor(sc$driver)
    kw <- kruskal.test(score ~ driver, data = sc)
    say(sprintf("   Kruskal-Wallis: H = %.2f, df = %d, p %s, epsilon-squared = %.2f",
                kw$statistic, kw$parameter, fmt_p(kw$p.value), epsilon_sq(kw, nrow(sc))))
    welch <- tryCatch(oneway.test(score ~ driver, data = sc, var.equal = FALSE), error = function(e) NULL)
    if (!is.null(welch)) say(sprintf("   Welch ANOVA: F = %.2f, p %s", welch$statistic, fmt_p(welch$p.value)))
    say("   ", verdict(kw$p.value,
                       "-> The drivers' scores differ more than chance would explain.",
                       "-> No significant difference between drivers (more sessions per driver would help)."))
    record(8, DRIVERS_Q, "Kruskal-Wallis on session scores (and Welch ANOVA)",
           sprintf("H(%d) = %.2f, p %s, epsilon^2 = %.2f", kw$parameter, kw$statistic,
                   fmt_p(kw$p.value), epsilon_sq(kw, nrow(sc))),
           kw$p.value,
           "Yes. The drivers' scores differ more than chance would explain.",
           "No. The drivers' scores do not differ more than chance would explain (more sessions per driver would help).",
           chart8, "stats_driver_scores.csv")
    if (nlevels(sc$driver) >= 3) {
      pw <- suppressWarnings(pairwise.wilcox.test(sc$score, sc$driver, p.adjust.method = "holm", exact = FALSE))
      m <- pw$p.value
      idx <- which(!is.na(m), arr.ind = TRUE)
      pairs <- data.frame(driver_a = rownames(m)[idx[, 1]], driver_b = colnames(m)[idx[, 2]],
                          p_holm = m[idx], stringsAsFactors = FALSE)
      save_csv(pairs, "stats_driver_pairwise.csv")
      for (k in seq_len(nrow(pairs)))
        say(sprintf("   %s vs %s: Holm-adjusted p %s", pairs$driver_a[k], pairs$driver_b[k], fmt_p(pairs$p_holm[k])))
    }
    ggsave(file.path(OUT, "stats_driver_scores_boxplot.png"),
           ggplot(sc, aes(driver, score)) +
             geom_boxplot(fill = "#e3f2fd", outlier.shape = NA) +
             geom_jitter(width = 0.12, height = 0, alpha = 0.7) +
             coord_cartesian(ylim = c(0, 100)) +
             labs(title = "Driving score per session, by driver",
                  subtitle = sprintf("Kruskal-Wallis p %s", fmt_p(kw$p.value)),
                  x = NULL, y = "Session score (0-100)") +
             theme_minimal(),
           width = 7, height = 5, dpi = 150, bg = "white")
  }
}

# =============================================================================
say("\nLIMITATIONS")
say("- Rows are logged about once per second, so consecutive rows are correlated;",
    " row-level tests (5, 6, 7) treat them as independent and p-values may be optimistic.")
say("- Sessions were recorded by the project team, not a random sample of drivers.")
say("- The classifier output flickers (median episode = 1 s), which splits one real action into",
    " several short episodes and inflates event counts and rates (tests 1-4).")
say("- Normal confidence measures 'distance from triggering a rule', while the other behaviors use",
    " rule strength or YOLO confidence, so confidence values are not on exactly the same scale.")
say("- Labels are the system's predictions, not verified ground truth.")
say("- Driving-score weights (drowsy 3, phone 2, distracted 1.5, eating/drinking 1) are a design",
    " choice, not estimated from crash data; with few sessions per driver the driver tests are weak.")

writeLines(summary_lines, file.path(OUT, "statistics_summary.txt"))

# ---------- files for the dashboard's Statistics page ----------
save_csv(bind_rows(results), "stats_results.csv")
save_csv(data.frame(
  generated = format(Sys.time(), "%Y-%m-%d %H:%M"),
  source = ifelse(DATA_SOURCE == "database", "Database (Neon)", "CSV files"),
  sessions = n_distinct(df$Session_ID),
  session_list = paste(sort(unique(df$Session_ID)), collapse = ", "),
  rows = nrow(df), episodes = nrow(episodes), risky_episodes = nrow(risky_ep),
  alpha = ALPHA), "stats_info.csv")
lim_start <- which(summary_lines == "\nLIMITATIONS")
writeLines(sub("^- ", "", summary_lines[(lim_start + 1):length(summary_lines)]),
           file.path(OUT, "stats_limitations.txt"))
cat("\nSaved tables, plots and statistics_summary.txt to", OUT, "\n")