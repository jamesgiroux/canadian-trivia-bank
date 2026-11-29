# How to write candidate questions

Use this brief to write new questions for the Canadian trivia bank. The writer can be a person or an AI model. Candidates are only drafts: a different, local model checks each one against public sources. The writer never checks its own questions.

## How to write one

1. Choose a category from `categories.json` and follow its brief. The question must be mainly about the category, not only something related to it.
2. Choose one well-known Wikipedia article and one interesting fact from it. Choose a fact that at least one other Wikipedia article, the Wikidata record, or the category's extra source (`extra`) is also likely to state. Two sources must agree before a question can pass.
3. Check that no question in `data/batches/`, `data/samples/` or `bank/questions.json` uses the same fact. If several writers work at once, give each one different categories.
4. Write the question about that fact, with the answer and three wrong options.

## Rules

- The readers are a Canadian family with teens of 13 and up. Ask about things they would enjoy knowing, guessing or talking about. Avoid dull facts, school formulas and details that only experts know.
- Ask for one fact. Name the film, person, place or event, so the question makes sense read out loud. Use at most 25 words, and at most 6 words for each option.
- Nobody could fairly argue for another answer. Avoid facts that can change. If one is worth asking, give it a date.
- Avoid date questions: at most 1 in 10, and only when the date itself is surprising.
- Each wrong option is the same kind of thing as the answer and fits every limit in the question. If the question asks for a lake in Ontario, every option is a lake in Ontario. It should fool someone who does not know the answer, and it must be clearly wrong. No joke options.
- The question and the options do not give the answer away.
- Never use a private person, in the question or as an option. Someone known only from a meme, a viral video or one TikTok dance is private. So is any child.
- Nothing cruel, sexual, or about drugs or alcohol. No dangerous challenges.
- For the Indigenous peoples category, use only a topic listed in `categories.json`, and a fact that one of its pages states. Follow its brief with care.
- Set the difficulty for this family, not for an expert: easy if most of them know it, medium if some know it or can work it out, hard if few know it.
- If the question quotes 4 or more words, at least one page in `titles` must have exactly those words in plain text. Never quote a line of song lyrics.
- Use Canadian spelling and metric units. No em dashes. End each question with a question mark. Do not use "NOT", "of the following", "all of the above" or "none of these".
- Do not copy questions from quiz sites, books or games.

## Format

Write a JSON list. Each item looks like this:

```json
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
```

- `decade` is one of the category's `decades`. If it has none, use `null`.
- `titles` holds 1 to 3 exact English Wikipedia titles that are likely to state the fact. Put the main one first. For an English word question, put the word itself in quotation marks or make it the answer, so the checker can find its Wiktionary page. These titles tell the checker where to look. They do not prove the fact.
- If the category has `needs_page`, add `topic` with the exact title of the listed topic.

Then add the candidates to a batch and check them:

```sh
python3 -m triviabank import 002 candidates.json
python3 -m triviabank check 002
```
