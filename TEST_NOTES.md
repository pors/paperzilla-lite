# Paperzilla Lite live test · 19 December 2026

## Hybrid screening on the Mac mini

I replayed the same 366 unique arXiv records from December 18 for the December 19 preview. The reader wanted measured quantization results on open-weight LLMs. I kept the original language, machine learning and hardware categories, interests, exclusions, brief settings and classifier. I added keyword variants for quantization, bit widths, formats and methods. The final replay started with an empty decision cache and its own character allowance. A normal refresh then reused the results.

| Metric | Original run | Hybrid replay |
| --- | ---: | ---: |
| Papers in the edition | 366 | 366 |
| Locally ranked | 0 | 366 |
| Abstracts sent to the classifier | 264 | 49 |
| Filtered locally | 0 | 317 |
| Pending because of budget | 102 | 0 |
| Automatic full-text checks | 0 | 4 |
| Direct and adjacent matches | 2 and 0 | 3 and 2 |

Both original picks survived. [STAC-R](https://arxiv.org/abs/2612.27942v1) moved to adjacent. Two earlier rejections became matches after checking the experiments in [the RoPE study](https://arxiv.org/html/2612.27635v1#S3.SS1) and [FaithKV](https://arxiv.org/html/2612.28330v1#S4.SS4). [Bilge-9B](https://arxiv.org/abs/2612.28947v1) previously fell outside the budget. The fourth check, [a survey](https://arxiv.org/html/2612.27335v1#S5.SS1), remained uncertain. Its cited results could not establish original measurements. It stayed out of the picks. All four checks used HTML. The automated tests also exercise conversion when HTML is missing.

The final seven abstract requests and four evidence requests used 158,630 input characters. The provider reported 34,865 input and 9,646 output tokens including 5,931 reasoning tokens. At [Luna standard rates](https://developers.openai.com/api/docs/models/gpt-6-luna) the estimate is $0.00831 for that replay. The original implementation did not record billed tokens. This comparison measures coverage and observed overlap. We have no independent labels for the entire pool, and changes to both the shortlist and the classifier instructions affect the outcome.

In an earlier trial the classifier overgeneralized from a passage about activation compression. The client now gets a verified excerpt and source for supported full-text decisions. An excerpt can still miss context. Read the source before giving the reader technical details.

## Browser sign-in from a fresh download

I ran `./setup` in a separate Docker Compose project on the Mac mini, with its own data and a real provider. I used the private option, a loopback SSH tunnel and an empty Codex profile in an unrelated directory. I drove the client through its app server and the sign-in form through Chromium. No plugin or skill was installed.

The first submission returned `403 Invalid origin`. The form used `Referrer-Policy: no-referrer`, which made Chromium send `Origin: null`. The form now uses `same-origin`. Lite still rejects null and foreign origins, and the callback keeps `no-referrer`. A wrong password preserved the permission choices. A correct password completed the browser callback and exposed all five tools. Setup also now prints the actual Docker host port when a private tunnel uses a custom port.

I used the README example about coding agents maintaining real projects, selected software engineering and asked for two short picks. The preview ranked 48 papers, screened 41 and returned 21 matches for the agent to choose from. A new chat reused the login. I checked the abstracts and followed the outline links to full-text sections for the first two papers.

I repeated browser sign-in, discovery and paper reading through the bundled Caddy profile with a local certificate. HTTP redirected to HTTPS. Only loopback ports were published. Public DNS, firewall access and certificate issuance from a public authority were outside this test.

## Automatic HTTPS

I ran Lite and Caddy inside a disposable container with external networking disabled. Using a local certificate, I verified the HTTP redirect, HTTPS discovery, a 401 for anonymous MCP access, browser consent submitted by a test client, PKCE token exchange and discovery of all five tools. Public DNS and certificate issuance still need a real hostname. Separate Compose checks covered both a private install and the HTTPS profile.

## Installing from a download

Opening a trusted project in Codex hid an installation problem. The project had a private connection and skill shortcut that a reader downloading Lite would never receive.

- **SSH and skill.** I extracted a ZIP with no private files and used the original SSH installer in an empty user profile. From an unrelated folder, Codex discovered the skill and all five tools and read the saved profile and four matches. See [Direct SSH](docs/server.md#direct-ssh) for the current command.
- **OAuth without a skill.** A separate Codex CLI profile reached Lite through a temporary SSH tunnel. The first login stopped at `invalid_request`. Codex had selected a temporary port on its registered loopback callback. Lite now accepts this for loopback IPs in client metadata and requires the exact callback at token exchange. On retry, Codex signed in, listed four matches from nine screened papers and read an abstract. I submitted the consent form programmatically with read access only and revoked this test connection.

These checks used the Codex CLI and its app server. I did not test the desktop settings screens, generate a new model reply or create a recurring chat.

## Onboarding retest

I ran the [quick start](README.md) twice, once on a clean installation and once with the saved profile. The clean install used its own Compose project and a simulated provider. The existing installation kept its original OpenAI decisions.

| What I tried | What happened |
| --- | --- |
| Install from a fresh folder | Docker Desktop on the laptop reported `net/http: TLS handshake timeout` while fetching base image metadata. The installer shows build progress. The full install succeeded on the Mac mini with OrbStack. |
| Enter a short password | The installer explained the length requirement and let me retry. The simulator received a single setup request. |
| Review permissions | The sign-in page fit widths of 320, 375 and 1,100 pixels. I fixed an issue where a wrong password reselected permissions I had unchecked. The retry now preserves my choices. |
| Start the setup prompt with an empty profile | The server asked for a topic. It rejected an ambiguous subject and invalid time together and saved nothing. After correction it accepted Digital Libraries, Athens and 8 am. |
| Preview real arXiv records | The isolated account screened nine records with simulated decisions. The preview showed two choices and identified the source date. I read both abstracts. |
| Reconnect to the existing account | The OAuth client retrieved both prompts, four saved matches, the HTML results section and the converted PDF evaluation. It needed no new classification. I revoked the test grant. |
| Open the project in Codex | This worked only with private project settings. See [Installing from a download](#installing-from-a-download) for the corrected test. |

The original live findings below describe the first test with real provider rankings. The isolated test services are stopped.

## What I tested

I acted as a new reader on a laptop. The server and converter ran on a Mac mini under OrbStack. I used the standard Python MCP SDK over Streamable HTTP through a loopback SSH tunnel. The SDK handled discovery, registration and PKCE. A script submitted Lite’s real consent form on the host and followed the redirect to the client’s local callback. I exercised all five tools. I did not test a particular coding agent’s browser UI or its scheduling features.

The mini called OpenAI directly with its own configured credential. Collection, classification and conversion ran through the deployed workers. I used read-only counts from the server to check reuse. I made every profile edit and paper request through MCP.

### Onboarding

Both `get_profile()` and `list_papers()` first returned `setup_required` and asked “What research question are you trying to answer?”

| Decision | Answer for this test |
| --- | --- |
| Research question | Which AI tools help researchers discover papers, extract evidence or assess scientific work? |
| Prioritize | Evaluations against human experts or real research tasks. |
| Skip | Incidental mentions of AI or literature review, and publication counts alone. |
| Scope | Digital Libraries (`cs.DL`), including related findings. This misses work listed exclusively in other subjects. |
| Morning brief | Up to two papers at 08:00 in `Europe/Athens`. Explain the result, evidence and one limitation. Check full text for the strongest pick. |

The initial preview used arXiv’s December 18 records for the December 19 local brief. I watched screening progress from 0 to 8 to 9 of 9. Two papers matched directly, two were related and five were excluded. The brief preference controls the agent’s selection. The server kept all four matches available.

### Sample brief

**Agreement between two models can overstate confidence in a paper assessment.** In [the benchmark audit, section V-A, Table III](https://arxiv.org/html/2612.27710v1#S5.SS1), model-to-model agreement on ABC reached κ = 0.71. Agreement with expert labels reached only 0.25 and 0.29. The models shared prompts and documents that the experts did not share. The comparison cannot tell us which labels were right. I would check a sample against independent reviewers before trusting a second model as a quality check.

**A highlighted quote still needs a human to check the number.** In [the extraction plugin evaluation, sections 4.2 and 5.2](https://arxiv.org/pdf/2612.27714v1), the authors tested 138 studies. Among values explicitly reported in the papers, the two main models recovered the reference number with average sensitivity of 56.1% and 36.3% across 14 eligible reviews. The study covered specific numeric outcomes in open-access reports with a text layer. It leaves the time saved by human reviewers unresolved.

I read the two abstracts, the first paper’s HTML results and the second paper’s converted evaluation and limitations. These are author-reported findings. I did not independently reproduce the analyses.

## What broke and how I checked the fixes

| Reproduction on the running service | Observed behavior | Result after the fix |
| --- | --- | --- |
| Ask for December 18, December 22 or January 1, 2020 with `list_papers(date=…)`. | All three said `no_publications`, including a future day and the source of nine preview records. | The source date points to the December 19 brief. December 22 returns `not_yet_available`. The unmonitored date returns `outside_coverage`. An offline test verifies a genuinely quiet day. |
| Ask for `date="yesterday"`. | The tool exposed “Invalid isoformat string: 'yesterday'”. | `invalid_date` tells the agent to use YYYY-MM-DD or omit the date. |
| Read `2612.27710v1` with `view="outline", section=16`, then use the returned number for full text. | The outline numbered it 1. Following that number opened the title block. | It returns 16 and opens the results at `#S5.SS1`. |
| Keep a valid full-text cursor’s prefix but set its offset to 999999999. | The tool returned `ready` with empty text. | It returns `stale_cursor`. A genuine next cursor still advances to character 7,500. |
| Request an outline for the converted `2612.27714v1`. | One “Markdown part 1” entry covered 142,752 characters. The first parser change then misread two wrapped model versions beginning with 3.8 as headings. | The parser respects explicit Markdown headings and checks numbering order when estimating subsections. The same cached text now has 18 entries. Entries 13 and 17 open sections 4.2 and 5.2. |
| Save a profile, then immediately check progress. | `preparing` showed zero papers and gave no wait interval. A partial set of matches appeared before completion. | Both setup and listing now suggest waiting eight seconds. This change has offline regression coverage. I kept the completed profile in place during the live retest. |

## Usability notes

- **Input corrections, now fixed.** Lite originally rejected “Digital Libraries” and “Athens” with raw validation errors. It now resolves unique subject names and cities, accepts everyday times, and shows field-specific corrections for ambiguous or invalid inputs.
- **Explain why a paper is adjacent.** The system returned ECHO for a literature panel even though the reason acknowledged the abstract described no AI tool. The default two picks were both direct matches. A reader who wants a tighter list can disable related work.
- **Treat PDF headings as approximations.** The outline truncates a wrapped title at “Arm-Level”. The next line is present in the section body. The source link opens the PDF as a whole. Refer to the printed section number when discussing evidence.
- **Check the remote shell environment.** The short SSH example failed here with `zsh:1: command not found: docker`. Specifying the OrbStack path and context fixed it. This command assumes the same checkout location on the host.

```sh
ssh -T user@host 'cd "$HOME/dev/paperzilla/paperzilla-lite" && export PATH="$HOME/.orbstack/bin:/opt/homebrew/bin:/usr/local/bin:$PATH" && docker --context orbstack compose exec -T lite paperzilla-lite stdio'
```

## Verification

- Two rapid `request_markdown` calls queued one conversion. A later request returned `ready`. The HTML paper returned `html_available`. No spool files remained.
- I changed to one pick and disabled related work. The server returned the two direct matches, and restoring the original profile brought back all four. The recorded model input stayed at 14,372 characters and the nine decisions were reused.
- The OAuth session survived API container replacement. I revoked the test grant and saw HTTP 401 when I retried the token. A fresh SSH stdio client saw the same profile, matches and converted outline.
- All 34 automated tests passed locally, along with Ruff checks and formatting. Both containers remained running. The converter had no API credential.

The test profile remains active for collection. A scheduled conversation still needs a client-side schedule and a working connection at the chosen time.
