# Writing a trivia question

If you have a question to suggest, [use the short form](https://github.com/jamesgiroux/canadian-trivia-bank/issues/new?template=suggest-a-question.yml). The [contribution guide](../CONTRIBUTING.md#suggest-a-question) shows how to turn a loose clue into a question with one clear answer.

## Choose a fact worth asking about

- Pick a fact a family with teens would enjoy guessing or talking about. Choose the [category](../categories.json) that best describes the main subject.
- Search [published questions](../bank/questions.json), [batches](../data/batches) and [sample drafts](../data/samples) for the same fact. Reversing the clue and answer still asks for the same knowledge.
- Prefer facts that will hold up over time. Use a date only if it makes the clue clear or is itself worth guessing.
- For Indigenous peoples and cultures in Canada, choose a topic listed for that category and check the fact on one of its listed pages. Name the nation or people and use the names they use for themselves.

## Read it aloud

- Name the film, place or event players need to picture. Aim for at most 25 words in the question and six in each option.
- Give one correct answer and three distinct wrong answers. Each should fit the clue’s limits. If you ask for an Ontario lake, every option should be an Ontario lake. Humour is welcome when the choices still make a fair game.
- Keep the language suitable for ages 13 and up. Leave out cruelty, sexual content, drugs, alcohol and dangerous challenges. Use public figures only. Leave out children and people known only from a meme or viral video.
- Write in Canadian English with metric units. End the question with a question mark. Avoid em dashes, negative clues and filler such as “according to”, “of the following”, “all of the above” and “none of these”.
- Write your own clues. Leave out copied quiz questions and song lyric quotes. For other quotations, check the exact words on a page that supports them.
- Rate the difficulty for a family quiz. An easy answer is one most players know. Some will know or work out a medium answer. A hard answer is one few will know.

## Drafts for the source-based checker

Use the [build guide](building.md) for the blind check used in batch 008. The source-based checker used in the first seven batches also accepts drafts. It reads pages through Ollama and defaults to `gpt-oss:20b`. Running this check needs access to the model and the source pages.

For this checker, choose an interesting fact from a well-known Wikipedia article. A second article, Wikidata record or the category’s extra source must also support the fact for it to pass automatically. In a batch, at most one in ten answers can be a date. For a quotation of four or more words, a suggested page must contain the exact wording.

Save the drafts as a JSON array in `candidates.json`. This example imports one question.

```json
[
  {
    "question": "Which city was the first in Canada to host the Winter Olympics?",
    "answer": "Calgary",
    "wrong": ["Vancouver", "Montreal", "Quebec City"],
    "category": "olympics",
    "decade": null,
    "difficulty": "medium",
    "fact": "Calgary hosted the 1988 Winter Olympics, the first Winter Games in Canada.",
    "titles": ["1988 Winter Olympics", "Calgary"]
  }
]
```

- `fact` states the answer in a sentence. In `titles`, give one to three exact English Wikipedia titles for the checker to try, with the main article first.
- For an English word question, put the word in quotation marks or make it the answer so the checker can find its Wiktionary page.
- Use a listed `decade` for a decades question and `null` elsewhere. If the category has `needs_page`, set `topic` to the exact title of a listed topic.

Choose a fresh batch name. These commands import the file as drafts and run the source checks on that batch.

```sh
python3 -m triviabank import olympics-drafts candidates.json
python3 -m triviabank check olympics-drafts
```
