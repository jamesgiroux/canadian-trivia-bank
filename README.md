# Canadian trivia bank

An open collection of 1,000 multiple-choice questions about Canada and the wider world, written for teens and adults. Use them for a family game, a classroom round, a quiz night or your own app.

- What gives a Nanaimo bar its name? **A city on Vancouver Island**.
- On “The Red Green Show”, what does Red call the handyman’s secret weapon? **Duct tape**.

## Help build it

- [Suggest a question](https://github.com/jamesgiroux/canadian-trivia-bank/issues/new?template=suggest-a-question.yml) you’d love to ask at quiz night.
- [Report a mistake](https://github.com/jamesgiroux/canadian-trivia-bank/issues/new?template=report-a-mistake.yml) if an answer is wrong or another option could also fit.
- [Improve the tool or its docs](CONTRIBUTING.md#improve-the-tool-or-its-docs) with a pull request.

You can send a question or correction without writing code. The [contribution guide](CONTRIBUTING.md) includes a worked example.

## Use the bank

Download [the question file](bank/questions.json). Read from its `questions` list and shuffle each answer with its three wrong options before showing them to players. To draw a question in Python, start in the project folder.

```python
import json
import random

with open("bank/questions.json", encoding="utf-8") as file:
    question = random.choice(json.load(file)["questions"])
options = [question["answer"], *question["wrong"]]
random.shuffle(options)
print(question["question"], *options, sep="\n")
```

You can use, share and adapt the bank under [CC BY-SA 4.0](LICENSE). When sharing it, credit the Canadian trivia bank and [Open Trivia DB](https://opentdb.com/), link to the licence and say what you changed. Share adapted questions under the same licence. The [data guide](docs/data-format.md) covers the fields, credits and a Swift example.

## What’s inside

- 46 categories, from Canadian music and geography to dinosaurs and video games.
- 168 questions tagged as being about Canada.
- 358 easy, 553 medium and 89 hard questions.

## How we check questions

AI models wrote most of the questions. The rest were adapted from Open Trivia DB. A model checked the first 358 against two pages each. For the other 642, a model picked from shuffled options without seeing the answer key and kept only confident matches suitable for family play. Some also have a supporting page. Mistakes can slip through, so please [tell us if you spot one](https://github.com/jamesgiroux/canadian-trivia-bank/issues/new?template=report-a-mistake.yml).

See [how the bank is built](docs/building.md) or [try a sample round](reports/sample-60.md).
