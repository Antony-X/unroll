# Running an Unroll pilot

## Self-service lab keys

Run `npm ci` in `api/` before building the Worker. Create a Cloudflare Access self-hosted application protecting the exact path `/account` on the API hostname. Choose the lab membership policy and an identity provider. Cloudflare's email one-time PIN works for eligible users. Set the Worker variables `ACCESS_ISSUER` to the team origin (for example `https://your-team.cloudflareaccess.com`, no trailing slash) and `REGISTRATION_AUD` to that application's audience tag. Deploy the Worker and its two migrations. On the API homepage, **Manage your API key** opens the sign-in flow. Registration stays disabled until configured. [Access application paths](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/app-paths/) · [Email sign-in](https://developers.cloudflare.com/cloudflare-one/integrations/identity-providers/one-time-pin/)

After sign-in, create a key and save it as `UNROLL_API_KEY`. Return to the same page to rotate or revoke it. The Worker verifies the Access JWT's signature, issuer, audience, expiry and user claims. Each account has one active key. Storage contains its SHA-256 digest. Jobs and quotas belong to a stable pseudonymous account, so key rotation preserves both. Revocation takes effect on subsequent requests. Removing Access sign-in permission alone does not revoke an already issued bearer key. The existing operator-issued keys use the separate `API_KEYS` registry. [JWT validation](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/)

## Private voting for unreleased outputs

Use a dedicated deployment and fresh Durable Object namespaces for each confidential panel. Configure these variables on the Worker before creating any jobs.

| Variable | Value |
| --- | --- |
| `VOTER_MODE` | `private` |
| `VOTER_ORIGIN` | HTTPS origin of the dedicated voter hostname, without a trailing slash |
| `ACCESS_ISSUER` | Cloudflare Access team origin |
| `VOTER_AUD` | Audience tag of the private voter application |

Route the voter hostname to this Worker and protect the whole hostname with a separate Access application restricted to the invited panel. The lab uses a second hostname on this same Worker with its Unroll bearer key. Generated vote links point to the voter hostname. On either hostname the Worker requires a signed voter assertion for the page, next pair, vote and uploaded media. Private mode accepts text and job-uploaded media. Each signed-in voter has one server-derived identifier within a job, even across browsers. The human being admitted to the panel can see and copy what they rate. Choose an appropriate panel, consent terms and job expiry for the material. Public-mode links can be opened by anyone who has them.

## Gallery review and rater quality

The phone demo displays a fixed catalog of 40 flower pairs. Its Wrangler build verifies the catalog and 80 image hashes against the reviewed manifest. Before changing a pair, inspect both images and their label, then update the manifest in code review. The general-purpose lab API accepts arbitrary submissions. Keep those jobs out of game placements pending a moderation and age-appropriate review process. [Gallery verifier](../tap_app/verify_gallery.py)

The flower demo tracks first responses to distinct objective check pairs across sessions for a browser. Usual preference votes never enter this calibration. The aggregate review count uses at least four distinct checks and an upper 95% Wilson bound below 80% correct. These are pilot thresholds. Resetting browser storage creates a new identity. The private panel instead deduplicates verified participants within each job. [Tap implementation](../tap_app/worker/reputation.js) · [Wilson interval](https://www.itl.nist.gov/div898/software/dataplot/refman2/auxillar/agcoulci.htm)

## Comparing recruited audiences

Create separate jobs with the same prompt, stable pair IDs, A/B coding, vote target and release time for the intended users and candidate player panel. Recruit them independently. Record invitations, arrivals, incentives and consent outside the public job data. Include objective checks alongside subjective comparisons and retain skips. Keep the lab's evaluation prompts and raters separate from its training round.

Before jobs expire, run the following with the owner's key. The report reads the vote log to a fixed sequence number and prints aggregate JSON without rater identifiers.

```bash
python examples/pilot_report.py target=j_TARGET players=j_PLAYERS
```

The report includes per-pair counts, participation, time from job creation to first choice and time until all pair targets were first met. A missing time means the milestone had not been reached. Use a fixed pair set per pilot. These times include recruitment delays and any delay between job creation and invitation. Compare panels on matched pairs. Keep the variation between people and prompts when estimating uncertainty. [Report code](../examples/pilot_report.py) · [Independent public-data benchmark](../research/)

To compare against an established provider, run the same brief, panel criteria, start time and quality review with each provider. Record eligible responses, completed jobs, turnaround, publisher payouts, review costs and lab invoices. Report unfilled jobs alongside completed jobs. Customer demand, publisher supply, comparative service performance and unit economics need observed pilot transactions.

## Evaluating a paid pilot

For an image-editing lab, agree on one decision up front, such as which candidate editor its customers prefer. Have an independently recruited sample of the lab's target users judge a held-out set. Give the same blinded pairs to an invited panel and to the proposed player panel. Specify the vote quota, delivery deadline and quality exclusions before opening either job.

| Question | Measurement |
| --- | --- |
| Does the audience fit? | For each matched pair, compare each panel's preference share with the target users' share. Report the average absolute error across pairs and the number of target users and prompts. |
| Can the service deliver on time? | Count all pairs due, how many reached the vote quota by the deadline, and how many remained unfilled. |
| Does this improve training? | Compare models trained with and without pilot feedback on fresh prompts. Blind the target-user panel to model identity and report wins, ties and skips. |
| Would the transaction work? | Divide publisher payouts, rewards paid separately, review labor and variable infrastructure costs by accepted votes. Compare that amount with collected lab revenue per accepted vote. If no votes qualify, report the spend and zero accepted votes. |

After exporting the two jobs, run the [panel comparison tool](../research/pilot_compare.md) to calculate observed audience differences, quota coverage and, when supplied, unit costs from an actual ledger.

These are proposed pilot measurements. The public flower run supplies engineering evidence. Commercial validation would come from a paying lab, a participating publisher, and observed delivery and payout records.
