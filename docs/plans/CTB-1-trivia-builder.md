# CTB-1: trivia bank builder and first batch

## §0 Declarations

- Origination class: greenfield.
- G4 (hands-on test): not declared.
- Source of truth: the Girapp design, section "The Canadian trivia bank" (2026-11-28).
- Search route: Wikipedia and Wikidata public APIs, no key (James, 28 Nov 2026).

## Data

One question record, stored one per line in `data/batches/<name>.jsonl`:

| Field | Type | Notes |
|---|---|---|
| `id` | string | `q-` plus the first 10 hex digits of SHA-1 of the normalized question text. Stable, used to dedupe. |
| `question` | string | Ends with `?` or `:`. |
| `answer` | string | The one correct option. |
| `wrong` | string[3] | Three wrong options, all different from each other and from `answer`. |
| `category` | enum | `geography, history, science, nature, sport, arts, music, screen, food, language, general`. |
| `difficulty` | enum | `easy, medium, hard`. |
| `canadian` | bool | True when the question is about Canada. |
| `origin` | object | `{"kind": "opentdb" or "original", "credit": string or null}`. |
| `status` | enum | `draft, passed, review, dropped`. |
| `sources` | object[] | Up to two `{"url", "title"}`. Empty until checked. |
| `note` | string | Why the checker or the refiner decided what it did. |

The published bank, `bank/questions.json`, holds `passed` records only, without `status` and `note`. `schema/bank.schema.json` describes it.

## Units

### U1. Record model and validation

`triviabank/bank.py`: constants, `make_id`, `validate`, JSONL read and write, `build` (bank file and `review.md`). Evidence: red-first unit tests.

### U2. Model client and web client

`triviabank/llm.py` calls Ollama `/api/chat` with a JSON schema in `format`. `triviabank/web.py` fetches JSON with a fixed User-Agent and a disk cache. Evidence: unit tests with a fake transport.

### U3. Drafting

`triviabank/opentdb.py` fetches multiple-choice questions with a session token and the 5 second rate limit. `triviabank/draft.py` asks the model to keep, rewrite or drop each one, and to write new Canadian questions per category. Evidence: unit tests with a fake model.

### U4. Fact check

`triviabank/wiki.py` searches Wikipedia, picks the passages that match the question, and reads the Wikidata statements of each article. `triviabank/check.py` asks the model to judge the evidence. A question passes only when the model cites two different sources that support the answer, says the wrong options are wrong and the fact is current, and the answer text appears in at least one cited source. Any other result goes to `review`. Evidence: unit tests with a fake model and fake web.

### U5. Command line, README, CI, first batch

`python3 -m triviabank batch | check | build | decide`. README with schema, licence, credit and rebuild steps. A GitHub Actions job runs the tests and validates the bank file. Run one batch of about 50 questions across at least five categories. Evidence: the batch file, the bank file, and the timing in the PR.

## Acceptance criteria

1. `python3 -m unittest` passes with no network and no model.
2. Every record in `bank/questions.json` passes `validate` and has at least two sources.
3. Every record that came from Open Trivia DB names Open Trivia DB in `origin.credit`.
4. The first batch holds about 50 records across at least five categories.
