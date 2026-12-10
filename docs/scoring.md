# Driving Score and Ranking Methodology

## 1. Overview

The Driver Monitoring System calculates a numerical driving score to summarize the frequency and severity of potentially unsafe driving behaviors during a monitoring session.

Scores range from **0 to 100**:

- 100 represents a session with only Normal behavior events.
- Lower scores indicate a greater proportion of risky behavior events.
- 0 represents the maximum penalty under the scoring formula.

The system calculates scores at two levels:

1. **Session score:** Evaluates the behavior events recorded during one monitoring session.
2. **Driver score:** Calculates the mean of a driver's eligible session scores.

The implementation is located in `backend/app/scoring.py`.

## 2. Behavior Risk Weights

Each behavior is assigned a weight representing its relative contribution to the session penalty.

| Behavior | Risk Weight |
|---|---:|
| Normal | 0.0 |
| Drowsy | 3.0 |
| Using Phone | 2.0 |
| Distracted | 1.5 |
| Eating | 1.0 |
| Drinking | 1.0 |

A higher weight produces a larger score penalty when that behavior occurs.

## 3. Session Score Calculation

The session score is calculated using the proportion of events assigned to each behavior.

### Variables

- \(N\): Total number of behavior events in the session.
- \(n_b\): Number of events assigned to behavior \(b\).
- \(w_b\): Risk weight assigned to behavior \(b\).
- \(s_b\): Proportion of events assigned to behavior \(b\).

The proportion of each behavior is:

\[
s_b = \frac{n_b}{N}
\]

The total penalty is:

\[
P = \sum_b w_b \times s_b
\]

The final session score is:

\[
\boxed{\text{Score} = \max(0,\ 100 \times (1-P))}
\]

The result is rounded to one decimal place.

### Example Calculations

**Example 1: Only Normal behavior**

If every event is classified as Normal:

\[
P = 0
\]

\[
\text{Score} = 100
\]

**Example 2: 10% Drowsy behavior**

\[
P = 3.0 \times 0.10 = 0.30
\]

\[
\text{Score} = 100 \times (1-0.30) = 70
\]

**Example 3: 20% Using Phone behavior**

\[
P = 2.0 \times 0.20 = 0.40
\]

\[
\text{Score} = 100 \times (1-0.40) = 60
\]

**Example 4: One-third Drowsy behavior**

\[
P = 3.0 \times \frac{1}{3} = 1
\]

\[
\text{Score} = 0
\]

## 4. Session Eligibility

Not every session receives a score.

The implementation uses the following minimum requirements:

| Condition | Result |
|---|---|
| Fewer than 30 behavior events | No score |
| Session status is `running` | No score |
| Face check `mismatch`, `not_verified`, or never completed (`pending`) | No score, until an admin reviews it |
| At least 30 events, not running, and face check `verified`, `reviewed`, or not applicable | Score calculated |

Sessions started by a driver's login are checked by the camera: the face in the seat must be the logged-in driver. A session driven by someone else, or by nobody the system knows, would otherwise change the wrong driver's score and rank. An admin can review such a session (*Admin → Sessions to review*) and give it to the right driver; it is then scored for that driver. Older sessions without a login have no face check and are scored as before.

The minimum event threshold is defined by:

```python
MIN_EVENTS = 30
```

Events are generally recorded approximately once per second. Therefore, 30 events represent approximately 30 seconds of recorded monitoring data.

The score is based on event proportions, not direct measurements of elapsed time. The approximation between event proportion and time proportion depends on consistent event logging.

## 5. Driver Score Calculation

A driver's overall score is the arithmetic mean of their eligible session scores.

For \(n\) scored sessions:

\[
\boxed{\bar{x} = \frac{1}{n}\sum_{i=1}^{n}x_i}
\]

Where:

- \(x_i\) is the score of session \(i\).
- \(n\) is the number of scored sessions.
- \(\bar{x}\) is the driver's mean score.

Only sessions that receive a valid session score contribute to the driver score.

### Example

Suppose a driver has three eligible sessions:

| Session | Score |
|---|---:|
| Session 1 | 90 |
| Session 2 | 80 |
| Session 3 | 85 |

The overall driver score is:

\[
\bar{x} = \frac{90+80+85}{3} = 85
\]

The API returns the mean rounded to three decimal places.

## 6. Standard Deviation

The system calculates the sample standard deviation of the driver's session scores when at least two scored sessions are available.

\[
s = \sqrt{\frac{\sum_{i=1}^{n}(x_i-\bar{x})^2}{n-1}}
\]

This measures the variation between a driver's session scores.

A smaller standard deviation indicates more consistent scores across sessions, while a larger value indicates greater variation.

## 7. 95% Confidence Interval

The system calculates a 95% confidence interval for the driver's mean session score using the Student's t-distribution.

\[
\boxed{
CI = \bar{x} \pm t_{0.975,n-1}
\frac{s}{\sqrt{n}}
}
\]

Where:

- \(\bar{x}\) is the mean session score.
- \(s\) is the sample standard deviation.
- \(n\) is the number of scored sessions.
- \(t_{0.975,n-1}\) is the critical t-value for a two-sided 95% interval.

The implementation uses a predefined table of t-values rather than requiring SciPy as a dependency. For degrees of freedom not explicitly listed, it selects the next smaller available degree of freedom, producing a conservative, slightly wider interval. For degrees of freedom above 120, it uses 1.960.

The resulting interval is constrained to the valid score range:

\[
CI_{\text{low}} = \max(0,\ CI_{\text{low}})
\]

\[
CI_{\text{high}} = \min(100,\ CI_{\text{high}})
\]

### Minimum Data Requirements

| Number of scored sessions | Mean | Standard deviation | 95% CI |
|---:|---|---|---|
| 0 | Not available | Not available | Not available |
| 1 | Available | Not available | Not available |
| 2 or more | Available | Available | Available |

The confidence interval describes uncertainty in the estimated mean based on the available session scores. It does not represent a guarantee about an individual driver's future performance.

## 8. Driver Ranking

A driver must have at least three scored sessions to qualify for the leaderboard ranking.

```python
MIN_SESSIONS_FOR_RANK = 3
```

The ranking process:

1. Collects eligible session scores for every active driver.
2. Calculates each driver's mean score.
3. Excludes drivers with fewer than three scored sessions from ranking.
4. Sorts eligible drivers by mean score, highest first.
5. Assigns ranks, allowing ties.

### Ranking Example

| Driver | Scored Sessions | Mean Score | Rank |
|---|---:|---:|---:|
| Driver A | 5 | 92.4 | 1 |
| Driver B | 4 | 88.7 | 2 |
| Driver C | 3 | 88.7 | 2 |
| Driver D | 2 | 95.0 | Not ranked |

Drivers B and C share the same rank because their mean scores are equal when rounded to one decimal place.

Driver D is not ranked despite having a higher mean because they do not meet the minimum session requirement.

The ranking is based on mean scores, not confidence interval overlap.

## 9. API Integration

The scoring functionality is exposed through two main API endpoints.

### `GET /leaderboard`

Available to Admin and Observer accounts.

Returns:

- Active drivers and their mean scores.
- Standard deviation and confidence interval.
- Rank, where eligible.
- Individual session scores.
- Scoring weights and minimum eligibility requirements.

### `GET /me/rank`

Available to Driver accounts.

Returns the logged-in driver's:

- Mean score.
- Standard deviation and confidence interval.
- Personal rank, if eligible.
- Number of ranked drivers.
- Scoring rules.

The endpoint does not reveal other drivers' names or scores.

## 10. Implementation Constants

The main scoring configuration is defined in `backend/app/scoring.py`.

| Constant | Value | Purpose |
|---|---:|---|
| `MIN_EVENTS` | 30 | Minimum events required for a session score |
| `MIN_SESSIONS_FOR_RANK` | 3 | Minimum scored sessions required for ranking |
| `WEIGHTS["Drowsy"]` | 3.0 | Drowsiness penalty |
| `WEIGHTS["Using Phone"]` | 2.0 | Phone usage penalty |
| `WEIGHTS["Distracted"]` | 1.5 | Distraction penalty |
| `WEIGHTS["Eating"]` | 1.0 | Eating penalty |
| `WEIGHTS["Drinking"]` | 1.0 | Drinking penalty |

## 11. Limitations and Considerations

The scoring methodology is designed as a comparative project metric, not a certified measure of driving safety.

Important considerations include:

- **Event frequency:** The calculation assumes events are logged at approximately consistent intervals. Missing or irregular events can affect the relationship between event proportions and actual driving time.
- **Classification accuracy:** Incorrect behavior classifications can influence the final score.
- **Session duration:** Short sessions are excluded from scoring to reduce unreliable comparisons.
- **Sample size:** A driver with few sessions may have an unstable mean and confidence interval.
- **Risk weights:** The weights are predefined project parameters, not validated clinical or road-safety risk coefficients.
- **Driver comparisons:** Differences in driving conditions, camera positioning, lighting, and monitoring quality may affect comparability.

The score should therefore be interpreted alongside the underlying behavior statistics and session history rather than as an independent safety judgment.

## 12. Future Improvements

Potential improvements include:

- Evaluating the scoring weights against a labeled real-world dataset.
- Measuring the relationship between event frequency and actual behavior duration.
- Testing score stability across repeated sessions.
- Comparing scores under different driving conditions.
- Evaluating the effect of false positives and false negatives.
- Reviewing the minimum event and session thresholds using collected evaluation data.