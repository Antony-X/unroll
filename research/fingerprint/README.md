# Can ten choices predict what someone will pick next?

We tested this question on item set B of Toshihiro Kamishima's SUSHI survey. Each of 5,000 people ranked ten items. For each split we fit models on 3,000 respondents, selected hyperparameters on 1,000 and evaluated on the remaining 1,000. Each test respondent supplied ten pairwise choices from their ranking as calibration. The metric is accuracy on other pairs from that respondent, averaged equally across respondents. Rankings are recorded survey answers. No player recruitment was involved. [Dataset and original paper](https://www.kamishima.net/sushi/)

| Predictor | Evaluation pairs may reuse calibration items | Evaluation items disjoint from that person's calibration items |
| --- | ---: | ---: |
| One population ranking (Bradley–Terry) | 66.5% | 66.3% |
| Learned low-dimensional taste fingerprint | 72.9% | 66.9% |
| Personal weights on supplied item features | 69.7% | 66.8% |
| Separate personal adjustment for each item | 78.3% | 66.3% |

Values are means across the three seeded splits, rounded to one decimal point. No calibration pair appears in that person's evaluation pairs. When items recur, the ten comparisons can reveal something about individual items directly or through transitivity. When all the evaluation items are new to that person's calibration set, the improvement from the learned fingerprint is small. Whether calibration on examples of generated content helps select an audience for a new model output still needs a prospective pilot.

The learned fingerprint is a short vector fitted to a respondent's calibration choices. It shifts the model's item scores according to the taste patterns observed in the training respondents. The separate item-adjustment baseline can remember a preference for a particular item, which helps explain its advantage when items recur. The experiment measures preference prediction. The flower app uses separate objective checks for vote quality.

## Reproduce

Download and extract the author's `sushi3-2016.zip`. With NumPy and PyTorch installed, run the evaluation from the repository root.

```bash
python research/fingerprint/evaluate.py --data /path/to/sushi3-2016 --seed 0 --output reproduced.json
```

Use seeds 0, 1 and 2 for the three published splits. The full files include calibration sizes, tuning scores and paired bootstrap intervals over test respondents. The explicitly labeled diagnostic fits on evaluation labels and is excluded from the table above. The splits reuse the same survey and do not constitute independent replications. [Seed 0](seed0.json) · [Seed 1](seed1.json) · [Seed 2](seed2.json)

A fresh CPU rerun of seed 0 reproduced both ten-choice fingerprint accuracies. Across the eight table entries for that split, the largest change in accuracy was 0.007 percentage points.
