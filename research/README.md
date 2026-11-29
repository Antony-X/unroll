# How much does the audience matter?

We used a public survey with 5,000 respondents to test how accurately a small panel estimates a larger audience's preference shares. The survey asked people to rank the same ten sushi items. It provides a comparison population that the one-person Unroll flower run lacks. [Kamishima, KDD 2003 and SUSHI data](https://www.kamishima.net/sushi/)

**Mean absolute error in percentage points against held-out Eastern Japan respondents**

| People sampled | Eastern Japan panel | Western Japan panel |
| ---: | ---: | ---: |
| 1 | 42.19 | 43.10 |
| 5 | 16.69 | 17.26 |
| 25 | 7.33 | 8.08 |
| 100 | 3.74 | 4.85 |

For each of the 45 pairs we compared the panel's preference share with the fraction in an independent reference group who preferred the same item. We averaged the absolute errors over pairs and then over 1,000 panel draws per cell. We split respondents within each current region before sampling. A panel draws people without replacement and keeps each person's entire ranking together. Both target regions, split sizes, input hashes and 5th–95th percentiles over draws are in the results file. Those percentiles describe panel-to-panel variation conditional on this survey and split.

For these items, increasing the panel from one to 25 people reduced the error substantially. At 100 people, matching the Eastern reference region reduced error by 1.11 percentage points. The corresponding reduction for the Western reference was 0.99 points. How well game players match a particular lab's audience requires a separate comparison on that lab's outputs.

Download and extract `sushi3-2016.zip` from the author's site. Install NumPy and run `python research/panel_sampling.py <sushi3-2016-folder>` from the repository root. Only aggregate results are included here. [Benchmark code](panel_sampling.py) · [Full results](panel_sampling_results.json)

For individual taste profiles, see the [held-out respondent benchmark](fingerprint/).
