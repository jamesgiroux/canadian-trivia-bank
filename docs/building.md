# Building the trivia bank

## Rebuild and test offline

Use Python 3.11 or later. Run both commands from the project folder.

```sh
python3 -m triviabank build
python3 -m unittest
```

Both commands use the Python standard library. The build reads [the batch files](../data/batches), validates records marked as passed and writes [the public bank](../bank/questions.json). It applies [wording edits](../data/wording.json) by question ID so saved games can still recognize a question. It also writes the [review list](../review.md) and rebuilds the [reports](../reports) for batches checked against two sources.

## Prepare a new batch

Downloading questions needs internet access. Drafting and checking new questions need a signed-in Codex CLI.

1. Fetch multiple-choice questions from Open Trivia DB.

   ```sh
   python3 -m triviabank.light fetch
   ```

   The download uses a session token, requests up to 50 items at a time and waits at least 5.5 seconds between requests. It saves its progress and reuses the completed file.

2. Check the pool. The checker sees groups of up to 40 questions with shuffled choices. It has no answer key or web search. It keeps a question only if it confidently picks the marked answer and judges it clear, accurate and suitable for a family quiz. It caches replies so checks can resume.

   ```sh
   python3 -m triviabank.light check .cache/light/opentdb.json .cache/light/kept.jsonl
   ```

3. To fill a gap, choose a [category](../categories.json) and draft original questions. The default writer is `gpt-6.2-sol` and the checker is `gpt-6-luna`. Both commands accept `--model`. The checker requires a different model from the recorded writer.

   ```sh
   python3 -m triviabank.light draft canadian-history 20 .cache/light/drafts.json
   python3 -m triviabank.light check .cache/light/drafts.json .cache/light/originals.jsonl
   ```

4. Review your selection against the bank for repeated facts, including clues that swap the question and answer. Use Canadian spelling and preserve official names, titles and quotations. For recent facts, TikTok, YouTube, K-pop and quoted lines, read a page that supports the answer. Save its title and HTTPS URL in the record’s `sources` list. Drop the question if the page is inconclusive. Describe lyrics in your own words. See the [writing guide](candidate-brief.md).
5. Save the selected records, one JSON object per line, under a fresh `.jsonl` name in [the batch folder](../data/batches). Rebuild and run the tests as above. Check that the expected questions made it into the public file.

## How the published questions were checked

**Batches 001 to 007.** For each of the first 358 questions, a model read two pages separately. Both had to support the answer. The [batch reports](../reports) preserve the source readings. The [writing guide](candidate-brief.md#drafts-for-the-source-based-checker) describes the draft format for this checker.

**Batch 008.** All 642 additions passed the blind check. Of these, 410 were adapted from Open Trivia DB and 232 were written for this bank. A supporting page is recorded for 104 questions. The other 538 passed on the model’s answer alone.

The [sample audit](../reports/008-audit.md) records a repeatable random draw of 40 candidates. Wikipedia supported 38 answers. Two inconclusive results led to replacements before publication. You can also [try 60 questions from this batch](../reports/sample-60.md).
