# idr-case-workflow

A Python library and command-line tool that models how a provider group's out-of-network
payment disputes move through the federal No Surprises Act independent dispute resolution
(IDR) process. It runs on a seeded, fully synthetic dataset.

> **SYNTHETIC DEMO DATA. NOT LEGAL ADVICE.** This is a learning and preparation tool. It
> models a simplified reading of the federal rules as researched on 2026-12-04. It is not
> anyone's actual process or method, and it does not connect to the real IDR portal.

## The problem

When an out-of-network provider treats a patient who is protected by the No Surprises Act
(for example in an emergency), the provider cannot balance-bill the patient. If the provider
thinks the plan paid too little, it can dispute the payment: first in a 30-business-day open
negotiation, then, if that fails, through federal IDR, where an independent entity picks
either the provider's offer or the plan's offer.

The clocks are short and most of them are counted in **business days**, which skip weekends
and federal holidays. Miss the window to send the negotiation notice, or start IDR one day
too early or too late, and the dispute is ineligible. Filing a claim that was never eligible
(a Medicare Advantage plan, a state-law plan, a patient who signed a consent waiver) wastes
fees. In practice much of the money is lost to missed windows and ineligible filings, not to
losing on the merits. This tool is built around those two failure points: the calendar and
the eligibility screen.

## The dispute timeline

```mermaid
flowchart LR
    A[Initial payment<br/>or denial received] -->|notice within 30 BD| B[Open negotiation<br/>notice sent]
    B -->|30 BD| C[Open negotiation<br/>ends]
    C -->|4 BD window starting<br/>the next BD| D[IDR initiated]
    D -->|3 BD| E[IDR entity<br/>selected]
    E -->|10 BD| F[Offers submitted<br/>$ and % of QPA]
    E -->|30 BD| G[Decision]
    G -->|30 CD| H[Payment]
    G --> I[Cooling-off<br/>90 CD single / 30 BD batched]
```

BD = business day (not Saturday, Sunday or a federal holiday). CD = calendar day.

## How it works

All code lives in `src/idr_case_workflow/`. The library never reads the real date; every
calculation takes an `as_of` date or a `Clock`. Only the CLI defaults `--as-of` to today.

| Module | What it does |
| --- | --- |
| `rules.py` | `RulesProfile`: one frozen dataclass holding every deadline length, fee, cutoff date and assumption, plus the sources and known uncertainties. Change a rule with `dataclasses.replace(DEFAULT_RULES, ...)`. |
| `businessdays.py` | The business-day calendar. Computes the 11 federal holidays in 5 U.S.C. 6103(a) by rule for any year, with weekend observance. Small pure helpers: `is_business_day`, `add_business_days(date, n)` (nth BD strictly after), `business_day_window(start, n)` (the n BD beginning on start), `window_after(day, n)`. |
| `timeline.py` | Every federal clock for one case: notice window, negotiation period, 4-BD initiation window, entity selection, offers, decision, payment, cooling-off and the resubmission window. Optional per-case extension override, clearly labeled, never for payment. |
| `eligibility.py` | ELIGIBLE / NOT ELIGIBLE / NEEDS REVIEW per claim, with a plain-English reason that names the rule: covered service type, notice-and-consent, specified state law (including a self-funded plan that opted in), plan types the federal rules do not reach, service date, every deadline check, cooling-off holds, duplicates and missing data. |
| `deadlines.py` | The deadline engine. For each case: stage, current deadline, days left (labeled BD or CD), next action in plain words and a risk flag (OVERDUE, DUE_TODAY, AT_RISK, OK). Exactly on the deadline is on time; one day later is late. |
| `batching.py` | Groups eligible claims into suggested batches under the rule for negotiations that began on or after Nov 1, 2026: max 50 line items, same billing group, same payer entity (same plan for self-funded, same issuer for fully insured), a similar-condition criterion, and the timing test. Explains why each batch is valid, lists claims that cannot be batched and why, and estimates fee savings. |
| `offers.py`, `factors.py` | The offer builder. Offer in dollars and as a percent of QPA, gap to the amount already paid, dollars at stake, fees (single vs batched) and a break-even check. Drafts a template rationale from permitted factors only, always addresses the QPA, and flags prohibited evidence as NOT USABLE. |
| `llm.py` | Optional `--llm` mode that redrafts the rationale wording through an OpenAI-compatible endpoint set in environment variables. Output that mentions a prohibited factor, or adds a dollar amount, is rejected and the template is used instead. Never required; tests mock it. |
| `packet.py` | `idr packet <case-id>` writes a Markdown case packet (optionally HTML): parties, claim facts, eligibility, timeline with who acts, the offer, the rationale, not-usable items, fees and an attachment checklist. |
| `dashboard.py` | Portfolio view: open cases by stage, overdue and due-this-week deadlines, dollars in dispute (QPA-based and offer-based), estimated fees and top payers. `--html` writes one static HTML file with inline CSS and no JavaScript. |
| `generate.py`, `data.py` | Seeded synthetic data generator and JSON/CSV loading. The bundled dataset is `generate --seed 42` built around 2026-12-04. |
| `cli.py`, `demo.py`, `reports.py` | The `idr` command and the text reports. |

### Synthetic data

The fictional group is **Halverson Ridge Acute Care Partners** (NPI 9999000001, TIN
99-0000001, both obviously fake). There are seven fictional payers: three fully insured
issuers, two self-funded plans that share a third-party administrator (so the batching rule
that a shared TPA is not enough can be shown), one Medicare Advantage-style plan and one
Medicaid managed care-style plan (so the eligibility screen has something to reject). There
are three fictional states, one with a fictional specified state law. The 200 claims are
spread across dates relative to 2026-12-04 so that every stage, every risk flag, several
cooling-off cases and every kind of ineligible reason appear. Patient IDs look like
`PT-00123`. Real CPT code numbers are used only as generic service codes; no code
descriptions are included.

## Demo output (excerpt)

From [`docs/demo-output.txt`](docs/demo-output.txt), produced by `idr demo` as of
2026-12-04:

```text
1. CALENDAR CHECKS (business day = not Sat, Sun or a federal holiday)
  Negotiation ends Fri Feb 5, 2027 -> initiate IDR Mon Feb 8, 2027 to Thu Feb 11, 2027
  Single determination Thu Feb 4, 2027 -> cooling-off ends Tue May 4, 2027
      -> resubmission window Wed May 5, 2027 to Wed Jun 16, 2027 (Memorial Day skipped)
  Batched determination Fri Feb 12, 2027 -> cooling-off ends Fri Mar 26, 2027
      -> resubmission window Mon Mar 29, 2027 to Thu Apr 1, 2027 (Washington's Birthday skipped)

3. ELIGIBILITY SCREEN
  ELIGIBLE 155   NOT ELIGIBLE 35   NEEDS REVIEW 10

6. OFFER BUILDER - IDR-0005 (service code 00812)
  OFFER: $599.57 = 150.0% of QPA
  Break-even: Not worth filing alone: expected recovery $150.13 is below total fees $535.00.
      Consider batching or settling.

NOT USABLE (kept out of the rationale)
  - [public_payor_rates] The offer equals 342% of the Medicare fee schedule amount.
      NOT USABLE: public-payor rates (Medicare, Medicaid, CHIP, TRICARE, VA) are a prohibited
          factor.
```

## Quick start

Requires Python 3.11 or later. No runtime dependencies outside the standard library.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1        # macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"

idr demo                                   # the whole story, as of 2026-12-04
idr dashboard --as-of 2026-12-04           # portfolio table
idr dashboard --as-of 2026-12-04 --html dashboard.html
idr packet IDR-0005 --as-of 2026-12-04     # writes packets/IDR-0005.md
idr screen --as-of 2026-12-04 --status "NOT ELIGIBLE"
idr deadlines --as-of 2026-12-04 --risk OVERDUE
idr batch --as-of 2026-12-04
idr offer IDR-0005 --as-of 2026-12-04
idr rules                                  # active rules profile and sources
idr generate --seed 42 --out my_data.json  # or .csv; use with --data my_data.json
```

Every command except `generate` accepts `--as-of YYYY-MM-DD`; without it the CLI uses
today's date (`idr demo` defaults to 2026-12-04).

Run the checks:

```powershell
ruff check . ; ruff format --check .
pytest                                      # enforces 85% coverage
```

Regenerate the golden demo file after an intentional change:

```powershell
idr demo --as-of 2026-12-04 --out docs/demo-output.txt
```

## Rules profile and what could change

`idr rules` prints the active profile. The default profile is named `federal-default`,
`researched_on: 2026-12-04`. Sources:

- https://www.ecfr.gov/current/title-45/section-149.510
- https://www.ecfr.gov/current/title-45/section-149.140
- https://www.federalregister.gov/documents/2026/06/04/2026-11140/federal-independent-dispute-resolution-operations
- https://www.cms.gov/newsroom/fact-sheets/federal-independent-dispute-resolution-operations-final-rule
- https://www.cms.gov/sites/default/files/2026-10/idr-batching-bundling-guidance.pdf
- https://www.cms.gov/initiatives/no-surprise-billing/overview/notices

Known uncertainties, stated plainly:

- **Phase-in.** The 2026 operations rule is being phased in through 2027. Parts of the rule
  text (open negotiation notice and response, initiation, entity selection, offer deadlines)
  apply only after the government announces portal functionality plus 90 days. Check the
  CMS notices page before relying on any date here.
- **Which selection date starts the offer and decision clocks.** It is not clear whether
  they run from joint selection of the IDR entity (3 BD after initiation) or from final
  selection after the conflict-of-interest check. The switch `selection_anchor` is `"joint"`
  by default and can be set to `"final"`; `conflict_review_extra_bd` (default 0) adds the
  lag between the two.
- **Calendar conventions.** Two assumptions are switches:
  `observe_weekend_holidays` (default on: a Saturday holiday is observed Friday, a Sunday
  holiday Monday, so a Jan 1 on a Saturday is observed Dec 31 of the prior year) and
  `day_one_counts_start` (default on: "N business days beginning on day X" counts X as day 1
  if X is a business day, otherwise the next business day). Windows the rule defines as
  starting on "the first business day after" an event, such as the 4-BD initiation window,
  always start on that day regardless of the second switch.
- **Fees** are a table labeled "as of Dec 2026, changes by year": administrative fee $15
  per party per dispute for disputes initiated on or after June 11, 2026 ($115 before);
  entity fee ranges $200-$840 single and $268-$1,173 batched, plus $75-$250 per additional
  25 line items starting with the 26th. Each entity charges a fixed fee inside the range, so
  the tool assumes the midpoint. The loser's entity fee is kept and the winner's returned;
  the administrative fee is not returned.
- **The QPA is calculated by the payer.** This tool never recomputes it. After the 2022 court
  rulings (Texas Medical Association v. HHS, LifeNet v. HHS) removed the QPA-presumption
  standard, the offer builder treats the QPA as a required consideration, not a presumption.
- **The target offer** (default 1.5x QPA) and the 50% win probability used in the
  break-even estimate are illustrative placeholders, not recommendations.

## Limitations

- **Not legal advice.** It is a simplified model for learning and preparation.
- **Federal process only.** State processes, specified state laws and plan types the
  federal rules do not reach are flagged by the eligibility screen, not modeled. The table of
  excluded plan types is simplified.
- **Rules simplified as of 2026-12-04**, with the sources linked above. Only the batching
  rule for open negotiation beginning on or after Nov 1, 2026 is modeled; the cooling-off
  exceptions to the batching timing test are flagged as not modeled.
- **All data is synthetic.** No real people, payers, NPIs, TINs or claims.
- **Version 1.** Fees change every year and must be updated in the rules profile.
- It **does not connect to the real IDR portal** or any payer system.
- There is **no claim of production use, users or results.**

## Credits

Runtime: Python standard library only. Development tools:

- [pytest](https://pytest.org) (MIT) and [pytest-cov](https://github.com/pytest-dev/pytest-cov) (MIT)
- [coverage.py](https://github.com/nedbat/coveragepy) (Apache-2.0)
- [Ruff](https://github.com/astral-sh/ruff) (MIT)
- [setuptools](https://github.com/pypa/setuptools) (MIT) for packaging

## License

MIT. See [LICENSE](LICENSE). Copyright (c) 2026 SeeNeilWork.
