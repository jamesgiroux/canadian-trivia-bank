# Canadian trivia bank

Open multiple-choice trivia questions for Canadian families. Each question has four options, one correct answer, a category and a difficulty. The questions suit players aged 13 and older.

An AI model checks every question against free, public sources. A different model writes most of the new questions. The checker passes a question only when two sources agree with the answer. Almost every other question is dropped. A question goes to a short review list only when good sources disagree. A person can pass one of those with at least one source link. Each question lists its sources and says who passed it.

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
| `sources` | One or two pages that support the answer. Always two when `checked_by` is `model`. |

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

Some questions are adapted from [Open Trivia DB](https://opentdb.com), which is also CC BY-SA 4.0. Each of those questions names Open Trivia DB in `origin.credit`. The other questions were written for this bank by AI models: a local one, and an OpenAI one through Codex. Their facts are checked against the sources that each question lists. No question is copied from a quiz website or book.

## Categories

[`categories.json`](categories.json) lists the categories. A new one needs no code change. The [plan](docs/plans/CTB-1-trivia-builder.md#data) explains each field. `core` categories get at least two places in every batch. The others take turns in the places that are left.

## How the bank is built

The tool in [`triviabank/`](triviabank) builds the bank. It uses Python 3.11 or newer on macOS or Linux, and no other packages. It runs its AI work on your own computer with [Ollama](https://ollama.com) and the `gpt-oss:20b` model, so a run costs nothing. It needs no account or key.

On 28 November 2026, the checks started to use a second model too. `gpt-oss:20b` checked the first part of the bank. OpenAI's `gpt-6-luna` checks the rest through Codex, with web search and its other tools blocked. Another Codex model, `gpt-6.2-astra`, writes those questions. Both checkers follow the same rules. The script that calls Codex is not in this repo, and you do not need it to rebuild the bank with the tool here. In the batch files, `checker` names the model when it was `gpt-6-luna`.

1. **Draft.** The tool gets a question from Open Trivia DB, or writes a new one. You can also import questions that another writer, such as a person or a bigger AI model, wrote from the [candidate brief](docs/candidate-brief.md). The writer never checks its own questions.
   - The model keeps an Open Trivia DB question, rewrites it, or drops it. It changes US spelling and units to Canadian spelling and metric units. It drops niche facts, facts that go out of date, and most facts that only people in the United States know.
   - For a new question, the model picks a well-known topic. The tool gets the Wikipedia article, and the model writes a question from its text, in its own words.
2. **Check.** The checks run in this order:
   - **Wording.** The model sees only the question and its options, like a player. A question that is not clear is dropped.
   - **Sources.** The model suggests articles to read, and the tool also searches Wikipedia. It reads up to five articles and up to two Wikidata records. The model reads each source on its own, and does not know which option is marked correct. It picks the option that the source states and copies the exact sentence. The tool confirms that the sentence is in the source. It also confirms that its paragraph, or the title of the page, names the option. A second model call checks that the paragraph proves the main fact: the link between the answer and the main thing that the question asks about. A source can leave out other details, but it must not contradict them. If only one source agrees, the tool searches once more. If the question quotes 4 or more words, the text of at least one of the two sources that the tool counts, or its title, must have those words. Code compares the words, without punctuation or accents. Titles of 4 or more words follow the same rule.
   - **Last check.** If at least two sources agree, the model checks several things. Each wrong option is wrong. Every detail in the question is true. The fact is still current, and nobody could fairly argue for another answer. The wrong options are believable and of the same kind. The question is about its category (and its decade, if it has one), is fun, suits a family with teens, and is not about a private person. The model also sets `canadian` and the difficulty. At most 1 in 10 passed questions can ask for a date.
3. **Decide.** A question passes only when every check passes and no source disagrees. If everything else passes but a source disagrees, the question goes on the review list, [`review.md`](review.md). Any other question is dropped.

   Before a batch was added to the published bank, Claude (the AI agent that ran the tool) also read every question that had passed. It dropped weak ones, or fixed them and sent them for a new check. It also read each question whose sources share few words with it. `build` lists those questions in [`reports/weak/`](reports/weak), with the text of their sources. That list only flags questions for a person to read. It does not pass or drop any. These reads are not part of the automatic check, so running the tool again does not repeat them.

   The check cannot find a mistake that two sources share.
4. **Build.** The tool writes the passed questions to `bank/questions.json` and a readable report for each batch to [`reports/`](reports). It also writes the list of questions with weak sources for each batch to [`reports/weak/`](reports/weak).

Some categories have extra sources:

- **English and languages:** Wiktionary.
- **Famous quotes and movie quotes:** Wikiquote.
- **Bible trivia:** the World English Bible (public domain), from bible-api.com. All of its verses together count as one source, so another kind of source must agree.
- **Indigenous peoples and cultures:** a page that `categories.json` lists for the topic must agree. Most of these pages are from Indigenous organizations.

Work in progress is in [`data/batches/`](data/batches), one JSON Lines file for each batch. Each line is one question, with its `status` (`draft`, `passed`, `review` or `dropped`) and a `note` that says why. Dropped questions stay in the file, so the reason is on record. A small file next to each batch counts how many questions were tried.

## Rebuild or grow the bank

Install Ollama and the model:

```sh
ollama pull gpt-oss:20b
```

Fill a new batch. Give each batch a new name:

```sh
python3 -m triviabank run 002
```

A batch is 60 passed questions. `--size` sets another number for a new batch. A category stops after 20 tries. General knowledge then fills the gaps, with up to 10 tries for each gap. If a run stops, run the same command again, and it carries on. It stops by itself after repeated errors, for example when Ollama is off.

Import questions from the candidate brief as drafts, then check them:

```sh
python3 -m triviabank import 002 candidates.json
python3 -m triviabank check 002
```

Write the bank, the review list and the reports:

```sh
python3 -m triviabank build
```

Pass or drop a question from the review list. It needs at least one source link to pass. `--source` adds a link that you checked:

```sh
python3 -m triviabank decide q-1a2b3c4d5e pass --source https://en.wikipedia.org/wiki/Ottawa
python3 -m triviabank decide q-1a2b3c4d5e drop
```

`decide` can also drop a passed question with a mistake. Run `run` for its batch again to replace it. `decide` waits while a run uses the same batch. It changes the batch file, so run `build` again after it. To check the drafts that are left in a batch, and add no new ones, run `python3 -m triviabank check 002`.

Run the tests. They need no network and no model:

```sh
python3 -m unittest
```

Set `TRIVIA_MODEL` to use another Ollama model, and `OLLAMA_HOST` if Ollama does not run on `http://localhost:11434`. Web replies and Wikidata labels are cached in `.cache/`, so a rerun does not ask for them again. The tool calls each site at most once per second, and some sites less often. It sends `maxlag` to Wikimedia, obeys `Retry-After`, and follows `robots.txt` for listed pages. Wikimedia often asks it to wait, which sets the speed of a run.
