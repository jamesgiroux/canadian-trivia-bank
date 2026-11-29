# CTB-1: trivia bank builder and batch 1

## §0 Declarations

- Origination class: greenfield.
- G4 (hands-on test): not declared. James reads the report of each batch, and his feedback applies to the next one.
- Source of truth: the Girapp design, section "The Canadian trivia bank" (2026-11-28), and James's later decisions below.

Decisions from James, 28 Nov 2026:

- Wikipedia and Wikidata are the main sources. Wiktionary, Wikiquote (for quotes) and a public-domain Bible text are allowed where those are weak. No keys, no accounts, no change to Ollama.
- A question passes only when two sources agree. A question that fails a check is dropped. The review list holds only questions where a person's judgement would settle it, at most about 20 per 1,000.
- A batch is 60 passed questions. Each core category gets at least 2. The added categories rotate through the other places. General knowledge fills gaps. A category that has too few passing facts is reported, and the rule stays the same.
- Categories are data. A new one needs no code change.
- Every question suits a family with teens of 13 and up. No question about a private person.
- Requests to outside services hold no personal details, account name or repository URL.

## Data

`categories.json` is a list of categories, in rotation order:

| Field | Meaning |
|---|---|
| `id`, `name` | The id in each question, and the name to show. |
| `core` | `true` for the categories that James chose. |
| `brief` | What the questions are about. It goes into the model's prompts. |
| `opentdb` | Optional. Open Trivia DB category ids to take questions from. |
| `decades` | Optional. The decades to rotate through. |
| `extra` | Optional. `wiktionary`, `wikiquote` or `bible`: one more kind of source. |
| `topics` | Optional. Chosen Wikipedia titles to use first, each with `pages`: links to trusted pages on that topic. |
| `needs_page` | Optional. When `true`, use only the chosen `topics`. A question passes only when one of its topic's `pages` agrees. |

One question record is one line in `data/batches/<name>.jsonl`:

| Field | Type | Notes |
|---|---|---|
| `id` | string | `q-` plus the first 10 hex digits of SHA-1 of the normalized question text. |
| `question`, `answer`, `wrong` | string, string, string[3] | Four different options. |
| `category` | string | An id from `categories.json`. |
| `decade` | string or null | Set when the category has `decades`. Otherwise `null`. |
| `difficulty` | enum | `easy, medium, hard`. |
| `canadian` | bool | Set by the check. |
| `origin` | object | `{"kind": "opentdb" or "original", "credit": string or null}`. |
| `checked_by` | enum or null | `model` (two sources) or `person` (one or two sources). |
| `sources` | object[] | Up to two `{"url", "title"}`. |
| `status` | enum | `draft, passed, review, dropped`. Internal. |
| `note`, `evidence`, `topic`, `seconds` | | Internal. `topic` is the chosen topic title, if any. `seconds` is the time spent since the last saved record. The sum over a batch is its run time. |

`bank/questions.json` holds the passed questions without the internal fields. It also holds `categories`: the `id` and `name` of each category in use. `schema/bank.schema.json` describes it. The schema gives a pattern for category ids, not a list, so a new category does not change it.

## Units

### U1. Record model, validation and safe files

`triviabank/bank.py`. Evidence: red-first unit tests.

### U2. Model client and web client

`triviabank/llm.py` and `triviabank/web.py`. Evidence: unit tests with a fake transport.

### U3. Drafting

`triviabank/opentdb.py` and `triviabank/draft.py`. Evidence: unit tests with a fake model.

### U4. Fact check

`triviabank/wiki.py` and `triviabank/check.py`. The README describes the steps. Evidence: unit tests with a fake model and fake web, then a trial on questions with a known result.

### U5. README, CI and command line

Evidence: the GitHub Actions run.

### U6. Categories as data

- Load `categories.json` in `bank.py` and validate it. Remove the category list, the Open Trivia DB map and the category defaults from the code.
- `refine` and `generate` get one category from the file, with its name and brief. `refine` drops a question that does not fit it. Drop facts that are only known in the United States, unless the category is `american-pop-culture`. The record's category is always the requested one.
- For a category with `decades`, `generate` gets one decade and saves it. Use the decade with the fewest passed questions in all batches. On a tie, use the first in the list.
- A category with chosen `topics` uses those that are not used yet first. With `needs_page`, it uses only those and may use each one again. If not, the model suggests more.
- The last check also says if the question fits the category (and its decade, if it has one), if it suits a family with teens of 13 and up, and if it is about a private person. A private person is anyone who is not a public figure: someone known only from a meme or viral video, or any child. A failed answer drops the question. Each of these fields is a strict boolean, and a missing one drops the question.
- Evidence: red-first unit tests, with a test that a new category in a test file works with no code change.

### U7. More sources

- `wiktionary`: the check reads the Wiktionary page of the answer, and of each wrong option if it is one word. It uses the TextExtracts API, like Wikipedia. Keep short lines: a definition is often under 40 characters. Each page is one source.
- `wikiquote`: the check reads the Wikiquote pages of the answer and of the suggested titles. Each page is one source.
- `bible`: the check asks the model for 1 to 3 verse references, such as `Genesis 6:14-16`. It reads them from `https://bible-api.com/<reference>?translation=web` (World English Bible, public domain). It saves that link, and the title is the reference plus "(World English Bible)". All Bible links together count as one source, also in published-record validation. Skip a reference that is not found. Wait at least 2.5 seconds between calls to that site.
- Topic `pages`: fetch the HTML, take its visible text with `html.parser`, and cache it. Obey each site's `robots.txt` with `urllib.robotparser`, also cached. If `robots.txt` cannot be read, skip the page, except when the site answers 404 for it. Each page is one source. `generate` also gets the text of the topic's pages.
- Evidence: red-first unit tests with fake replies.

### U8. Batches of 60

`python3 -m triviabank run <name> [--size 60]` fills one batch. It can stop and start again at any time, and it works out where it is from the saved records.

- Places: 2 for each core category. The places that are left go to the added categories, one each, fewest passed questions in the other batches first, then file order. If there are more places than added categories, go round again. `--size` must be at least 2 for each core category.
- First, check the drafts that are already in the batch. Then fill each category, and ask for no more drafts than the places left. Take turns between Open Trivia DB and new questions when the category has `opentdb` ids. If one way gives nothing, use the other.
- A category stops when it is full or when 20 of its questions were tried in this batch. Then `general` fills every gap, up to 10 more tries for each gap. It never goes past `--size` passed questions.
- Every draft counts as one try, also a draft that is dropped before the check. Every turn that gives no new draft also counts, so the run always ends. Save this count in the batch, so a restart keeps it.
- After 5 errors in a row, save the work and stop with a non-zero exit code. After a restart, the failed draft is tried again.
- Evidence: red-first unit tests with a fake model and fake sources: a full batch, a category that comes up short, a restart, and the stop after errors.

### U9. Batch report

`build` also writes `reports/<name>.md` for each batch, for James to read on GitHub:

- Totals: passed, tried, pass rate (passed divided by tried), run time, time for each passed question, and an estimate of the hours for 1,000 passed questions at this rate.
- A table with one row per category: its name, "James" or "added", places, tried, passed. Then the categories that came up short.
- The list of added categories.
- Each passed question, grouped by category: its number, text, decade if it has one, four options in a stable mixed order with the correct one in bold and marked "(correct)", difficulty, source links, Open Trivia DB credit if it applies, and its id.
- Escape Markdown characters in all question text.
- Evidence: red-first unit tests.

## Acceptance criteria

1. `python3 -m unittest` passes with no network and no model.
2. Every question in `bank/questions.json` is valid. One that the model passed has two different sources.
3. Every question from Open Trivia DB names it in `origin.credit`.
4. The Swift structs in the README decode `bank/questions.json`.
5. Batch 1 has 60 passed questions and a report. Each core category has at least 2, or the report says which came up short.
6. The check passes clear facts and blocks known bad questions in a trial that is recorded in the pull request.
