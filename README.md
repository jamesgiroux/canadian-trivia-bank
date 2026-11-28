# Canadian trivia bank

Open multiple-choice trivia questions for Canadian families. Each question has four options, one correct answer, a category and a difficulty. The questions suit players aged 13 and older.

Every question in the bank was checked against Wikipedia and Wikidata. A question goes in the bank only when two sources agree with its answer. Each question lists those two sources.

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
 "questions": [
  {
   "id": "q-1a2b3c4d5e",
   "question": "In what year did Canada become a country through Confederation?",
   "answer": "1867",
   "wrong": ["1812", "1885", "1931"],
   "category": "history",
   "difficulty": "easy",
   "canadian": true,
   "origin": {"kind": "original", "credit": null},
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
| `category` | One of `geography`, `history`, `science`, `nature`, `sport`, `arts`, `music`, `screen` (film and TV), `food`, `language`, `general`. |
| `difficulty` | `easy`, `medium` or `hard`. |
| `canadian` | `true` when the question is about Canada. |
| `origin.kind` | `opentdb` for a question adapted from Open Trivia DB, `original` for a question written for this bank. |
| `origin.credit` | The credit line for an Open Trivia DB question. `null` for an original question. |
| `sources` | The two pages that agree with the answer. |

In Swift, the file decodes with `JSONDecoder` and `.convertFromSnakeCase`:

```swift
struct Bank: Decodable {
    let schemaVersion: Int
    let generated: String
    let license: String
    let credit: String
    let count: Int
    let questions: [Question]
}

struct Question: Decodable, Identifiable {
    struct Origin: Decodable { let kind: String; let credit: String? }
    struct Source: Decodable { let url: URL; let title: String }
    let id: String
    let question: String
    let answer: String
    let wrong: [String]
    let category: String
    let difficulty: String
    let canadian: Bool
    let origin: Origin
    let sources: [Source]
}
```

A change that breaks this shape raises `schema_version`.

## Licence and credit

The bank is shared under [CC BY-SA 4.0](LICENSE). If you share it or a changed copy, credit this project and Open Trivia DB, and use the same licence.

Some questions are adapted from [Open Trivia DB](https://opentdb.com), which is also CC BY-SA 4.0. Each of those questions names Open Trivia DB in `origin.credit`. The other questions were written for this bank by a local AI model, from facts in Wikipedia articles (also CC BY-SA 4.0). No question is copied from a quiz website or book.

## How the bank is built

The tool in [`triviabank/`](triviabank) builds the bank. It uses Python 3.11 or newer and no other packages. All AI work runs on your own computer with [Ollama](https://ollama.com) and the `gpt-oss:20b` model, so a run costs nothing.

1. **Draft.** The tool fetches questions from Open Trivia DB. The model keeps each one, rewrites it, or drops it. It rewrites US spelling and units into Canadian spelling and metric units. It drops facts that only people in the United States know, niche facts, and facts that can go out of date. The model also writes new questions about Canada. For these, it picks well-known Canadian topics, and the tool fetches each topic's Wikipedia article. The model writes each question from the article text, in its own words, not from memory. The article link is kept in the question's `note`.
2. **Check.** For each draft, the tool searches Wikipedia twice: once for the question, and once for the answer with the question's key words. It takes the paragraphs that match the question from up to four articles. It also reads the Wikidata statements of the best-matching article. The model reads this evidence. It says whether the answer is correct, whether the three wrong options are wrong, and whether the fact is still current. It names the sources that state the fact.
3. **Decide.** A question passes when all of these are true:
   - The model says the answer is correct, the wrong options are wrong, and the fact is current.
   - The model names at least two different sources that state the fact.
   - At least one of those sources contains the answer word for word.

   Any other question goes on the review list, [`review.md`](review.md), for a person to read.
4. **Build.** The tool writes the passed questions to `bank/questions.json`.

Work in progress lives in [`data/batches/`](data/batches), one JSON Lines file per batch. Each line is one question with a `status` (`draft`, `passed`, `review` or `dropped`) and a `note` that says why. Dropped questions stay in the file, so the reason is on record.

## Rebuild or grow the bank

Install Ollama and the model:

```sh
ollama pull gpt-oss:20b
```

Draft and check a new batch. Give each batch a new name:

```sh
python3 -m triviabank batch 002 --otdb 40 --new 24
```

`--otdb` sets how many Open Trivia DB questions to fetch. `--new` sets how many new Canadian questions to write. `--otdb-categories` and `--new-categories` choose the categories. Questions already in any batch are skipped.

If a run stops, check the drafts that are left:

```sh
python3 -m triviabank check 002
```

Write the bank and the review list:

```sh
python3 -m triviabank build
```

Pass or drop a question from the review list. A question needs two sources to pass:

```sh
python3 -m triviabank decide q-1a2b3c4d5e pass
python3 -m triviabank decide q-1a2b3c4d5e drop
```

Run the tests. They need no network and no model:

```sh
python3 -m unittest
```

Set `TRIVIA_MODEL` to use another Ollama model, and `OLLAMA_HOST` if Ollama does not run on `http://localhost:11434`. Web replies are cached in `.cache/`, so a rerun does not ask Wikipedia again.
