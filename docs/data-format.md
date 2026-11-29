# Reading the question file

[Download the bank](../bank/questions.json) to use it offline. It is a single UTF-8 JSON object. Read its `questions` array to get the playable questions.

| Field | What it tells you |
| --- | --- |
| `schema_version` | The format version. A change that breaks the format raises this number. |
| `generated` | The build date, written as year-month-day. |
| `license`, `credit` | The licence name and the credit for material adapted from Open Trivia DB. |
| `count` | The number of questions in the file. |
| `categories` | The `id` and display `name` of each category in use. |
| `questions` | The list of question records. |

## One question

```json
{
  "id": "q-be9e41ee7b",
  "question": "What gives a Nanaimo bar its name?",
  "answer": "A city on Vancouver Island",
  "wrong": ["A city in the Okanagan", "A city on Haida Gwaii", "A city in the Fraser Valley"],
  "category": "food",
  "decade": null,
  "difficulty": "medium",
  "canadian": true,
  "origin": {"kind": "original", "credit": null},
  "checked_by": "model",
  "sources": []
}
```

| Field | How to use it |
| --- | --- |
| `id` | A stable identifier for saved games or reports about a question. It stays the same across rebuilds and published wording edits. |
| `question`, `answer`, `wrong` | Read the question aloud. Shuffle the correct answer with the three wrong options before showing the choices. |
| `category` | Match this ID to an entry in `categories` for its display name. |
| `decade` | For the decades category, one of `80s`, `90s`, `00s`, `10s` or `20s`. Otherwise `null`. |
| `difficulty` | `easy`, `medium` or `hard` for a family quiz. |
| `canadian` | `true` marks a question about Canada. |
| `origin.kind` | `original` for a question written for the bank or `opentdb` for an adaptation from Open Trivia DB. |
| `origin.credit` | The Open Trivia DB credit and licence for an adaptation. An original has `null`. |
| `checked_by` | `model` for an automatic check or `person` for a question approved from the review list. |
| `sources` | Pages used to check the answer, each with a `title` and an HTTPS `url`. In this bank an empty list means a model answered without a lookup, one link means a supporting page was checked, and two links come from the earlier source checks. |

The [JSON Schema](../schema/bank.schema.json) gives the full format using JSON Schema 2020-12.

## Credit when you share

Credit the Canadian trivia bank and [Open Trivia DB](https://opentdb.com/). Keep the original credit on adapted questions. Adaptations can include changes to wording, Canadian spelling, punctuation and answer choices. Link to [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/), say what you changed and use the same licence for adaptations you share.

## Read the file in Swift

This example reads the file from the project folder. In an app, use the URL of your bundled copy.

```swift
import Foundation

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

let url = URL(fileURLWithPath: "bank/questions.json")
let decoder = JSONDecoder()
decoder.keyDecodingStrategy = .convertFromSnakeCase
let bank = try decoder.decode(Bank.self, from: Data(contentsOf: url))
print(bank.questions.count)
```
