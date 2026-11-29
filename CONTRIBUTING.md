# Contributing to the Canadian trivia bank

You can suggest a question or flag a mistake with a GitHub account. Both forms take plain text.

## Suggest a question

1. Pick a fact that would be fun to guess or learn at a quiz night for ages 13 and up. Search [the bank](bank/questions.json) to see whether someone has already asked it, even the other way round.
2. Write a short question in your own words and read it aloud. Aim for one clear answer. Give three wrong options that are believable or funny and clearly wrong. If the answer is a city, try three other cities.
3. Open [Suggest a question](https://github.com/jamesgiroux/canadian-trivia-bank/issues/new?template=suggest-a-question.yml). Give it a short title, paste your question and answers, and submit. A link to a page that supports the answer helps, especially for a recent fact, a quotation, TikTok, YouTube or K-pop.

Get straight to the clue. Skip “According to…” and leave out dates unless the question needs one. Use Canadian spelling. Leave out copied quiz questions, song lyric quotes and private people, including children and people known only from a viral post.

“What does Red Green use to fix things?” is a weak clue. More than one tool would fit.

The bank narrows it down by asking “On ‘The Red Green Show’, what does Red call the handyman’s secret weapon?” The answer is **duct tape**. The other choices are electrical tape, masking tape and packing tape. The nickname singles out one answer, and all four choices sound at home in a workshop.

By submitting a question, you share it under [CC BY-SA 4.0](LICENSE) so others can use and adapt it with credit.

## Report a mistake

1. Open [Report a mistake](https://github.com/jamesgiroux/canadian-trivia-bank/issues/new?template=report-a-mistake.yml) and give your report a short title.
2. Paste the question or its ID. Say what’s wrong. If two answers could fit, tell us which ones. Include a correction or a source link if you have one.
3. Submit the form.

## After you send a question or correction

Both forms open public GitHub issues. A maintainer can use the issue to check a fact, edit a clue or select a question for a future batch. A suggestion appears in the bank only after it has been selected, checked and included in a published build.

## Improve the tool or its docs

1. Fork the repository and make a branch for your change.
2. Edit the documentation or the Python tool. The [build guide](docs/building.md) explains how to rebuild and run the tests offline. The [data guide](docs/data-format.md) describes the published file.
3. Test your change and open a pull request against `main`. Tell readers what changed and how you checked it. If it addresses an issue, include the issue number.
