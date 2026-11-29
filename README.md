# Canadian trivia bank

Open multiple-choice trivia questions for Canadian families. Each question has four options, one correct answer, a category and a difficulty. The questions suit players aged 13 and older.

The first 358 questions, in batches 001 through 007, passed a model check against two pages. For later questions, a Codex model sees four shuffled options and picks an answer without seeing the answer key. A question passes when the model confidently picks the marked answer and finds the question suitable for family play. The bank records a page link for questions checked with a lookup. An empty list means the answer was checked by a model alone.

Of the 642 additions in batch 008, 410 came from Open Trivia DB and 232 were written for this bank. Each passed a blind Codex check. Of those published, 104 have one supporting page and 538 have no lookup. A fixed-seed Wikipedia check of 40 candidates supported 38 answers. Two inconclusive lookups led to replacements. [Read the audit](reports/008-audit.md) or [try 60 random additions](reports/sample-60.md).

The bank feeds the pub quiz in Girapp, a family iPhone app. Anyone can use it under the licence below.

## Use the bank

The bank is one file: [`bank/questions.json`](bank/questions.json). Its schema is [`schema/bank.schema.json`](schema/bank.schema.json) (JSON Schema 2020-12).

```json
{
 "schema_version": 1,
 "generated": "2026-11-28",
 "license": "CC BY-SA 4.0",
 "credit": "Includes questions adapted from Open Trivia DB (https://opentdb.com), CC BY-SA 4.0",
 "count": 1,
 "categories": [{"id": "canadian-history", "name": "Canadian history"}],
 "questions": [
  {
   "id": "q-1a2b3c4d5e",
   "question": "In what year did Canada become a country through Confederation?",
   "answer": "1867",
   "wrong": ["1812", "1885", "1931"],
   "category": "canadian-history",
   "decade": null,
   "difficulty": "easy",
   "canadian": true,
   "origin": {"kind": "original", "credit": null},
   "checked_by": "model",
   "sources": [
    {"url": "https://en.wikipedia.org/wiki/Canadian_Confederation", "title": "Canadian Confederation"},
    {"url": "https://en.wikipedia.org/wiki/Canada", "title": "Canada"}
   ]
  }
 ]
}
```

| Field | Meaning |
|---|---|
| `id` | Stable id. It stays the same when the bank is rebuilt. |
| `question` | The question, written to be read out loud. |
| `answer` | The correct option. |
| `wrong` | The three wrong options. Shuffle them with `answer` before you show them. |
| `category` | The id of a category. The `categories` list at the top of the file gives the name of each one in use. |
| `decade` | `80s`, `90s`, `00s`, `10s` or `20s` for a question in the decades category. Otherwise `null`. |
| `difficulty` | `easy`, `medium` or `hard`. |
| `canadian` | `true` when the question is about Canada. |
| `origin.kind` | `opentdb` for a question adapted from Open Trivia DB, `original` for a question written for this bank. |
| `origin.credit` | The credit line for an Open Trivia DB question. `null` for an original question. |
| `checked_by` | `model` when the automatic check passed the question. `person` when a person passed it from the review list. |
| `sources` | Pages consulted to check the answer. An empty list means a blind model check, one link means a page was checked and two links come from the original source-based process. |

In Swift, the file decodes with `JSONDecoder` and `.convertFromSnakeCase`:

```swift
struct Bank: Decodable {
    let schemaVersion: Int
    let generated: String
    let license: String
    let credit: String
    let count: Int
    let categories: [Category]
    let questions: [Question]
}

struct Category: Decodable, Identifiable {
    let id: String
    let name: String
}

struct Question: Decodable, Identifiable {
    struct Origin: Decodable { let kind: String; let credit: String? }
    struct Source: Decodable { let url: URL; let title: String }
    let id: String
    let question: String
    let answer: String
    let wrong: [String]
    let category: String
    let decade: String?
    let difficulty: String
    let canadian: Bool
    let origin: Origin
    let checkedBy: String
    let sources: [Source]
}
```

A change that breaks this shape raises `schema_version`.

## Licence and credit

The bank is shared under [CC BY-SA 4.0](LICENSE). If you share it or a changed copy, credit this project and Open Trivia DB, and use the same licence.

Every question marked `opentdb` is an adaptation of Open Trivia DB material. Changes include wording, Canadian spelling, punctuation and answer options. Each adaptation carries the original credit and CC BY-SA 4.0 licence in `origin.credit`. Original questions were written for this bank.

## Rebuild the bank

Use Python 3.11 or later. Rebuilding from the checked-in batch files and running the tests both work offline. The build applies [wording edits](data/wording.json) to previously published questions by ID so saved games still recognize them.

```sh
python3 -m triviabank build
python3 -m unittest
```

## Add questions

1. Run `python3 -m triviabank.light fetch` to save the multiple-choice pool in `.cache/light/opentdb.json`. The download uses a session token, takes up to 50 items per request and leaves at least 5.5 seconds between requests. A finished download is reused.
2. Run the blind check with a signed-in Codex CLI. The checker works in groups of 40, with web search disabled. Decisions are cached so interrupted checks can resume.

   ```sh
   python3 -m triviabank.light check .cache/light/opentdb.json .cache/light/kept.jsonl
   ```

3. Pick questions to fill the themes, using the IDs in [categories.json](categories.json). Compare them with existing questions and remove repeated facts, including questions that reverse the clue and the answer. Use Canadian spelling and preserve official names, titles and quotations.
4. For themes the pool cannot fill, draft original questions with a different Codex model. For example, run `python3 -m triviabank.light draft canadian-history 20 .cache/light/drafts.json` and pass that file to the same `check` command. For recent facts, TikTok, YouTube, K-pop and quoted lines, read one page that supports the answer and keep its title and HTTPS URL in `sources`. Drop a candidate when the page is inconclusive. Describe lyrics in your own words.
5. Save the selected JSON Lines records under a fresh name in `data/batches/`, then run the build. Girapp players can flag a question during play.

The legacy source readings and batch reports remain in [reports](reports). They document the first 358 questions. The later blind checks do not establish independent source agreement.
