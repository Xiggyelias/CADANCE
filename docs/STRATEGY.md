# Content strategy and learning

Cadence treats content as an experiment the audience can answer. It compares
seven visible creative approaches across Reels and carousels, then favors the
approaches that earn stronger watch time, shares, saves, follows and sales for
this account. A score is evidence about this audience, not a promise that a
post will go viral.

## Reel structure

Each Reel is a small, complete story:

1. **Recognizable moment or question.** The first frame tells the right viewer
   what this is about in a few words.
2. **Curiosity with a clear payoff.** The opening creates one honest question
   from an actual source FAQ. The Reel answers it before it ends; anticipation
   puts that answer in the last beat, while the question treatment answers it
   immediately. Cadence does not invent a question to force a curiosity gap.
3. **Two compact source beats.** Each beat adds a concrete detail, not filler.
4. **Useful close.** End with the source-backed answer or practical step. Do not
   make the viewer follow a numbered series to get the promised information.

The narration is brief. Middle beats stay readable on screen; the final useful
detail is spoken and shown. The post's cover and caption use the same promise.
If a source cannot support a clear, complete Reel, Cadence skips it rather than
filling the gap with a generic wellness slogan.

## Carousel experiments

The dashboard's **Test 3 carousel approaches** action creates a controlled
batch with three different creative treatments when the library has enough
fresh material. Treatments vary the reading path, not just the cover wording:

- **Question and answer:** pose one real question, answer it, then give context.
- **Specific detail:** lead with a concrete source point, explain it, then give
  a next step.
- **Source-backed list:** organize distinct points into a short, useful list.
- **Relatable moment:** start with a familiar situation and end with one small
  action supported by the source.
- **Myth check:** compare a claim with an actual source-backed correction.
- **Payoff last:** add useful context before closing on the practical point.
- **Clear takeaway:** show the main idea first, then explain it.

The test batch avoids repeating the same treatment. Performance and Learning
show which paths earned results. After enough data accumulates, the planner
uses Thompson sampling to favor stronger approaches while continuing to test
alternatives. It evaluates outcomes after a post has had time to gather reach;
early scores remain noisy. A post with no metrics is not treated as a failure.
A published post with two zero-play, zero-reach readings at least six hours
apart after it has been live for 48 hours receives one low reward so the same
weak treatment is less likely to repeat.

## How the model learns

Results are pooled by account and format so each treatment can learn without
splitting into dozens of tiny topic and hour groups. Each post still retains
its topic and posting window for inspection. The reward combines shares, saves,
likes, follows, replay or watch signals, and attributed revenue. Cadence waits
about 20 hours and a minimum reach threshold before learning from a post.

Volume provides more experiments only when each post is distinct and useful.
The daily target is configurable up to 15 posts. Selecting **Prepare 15 Reels**
sets the account target to 15/day and starts a Reel batch. It may create fewer
than 15 posts when the source library lacks enough distinct material or quality
checks reject weak candidates. Cadence spaces slots through audience active
hours instead of publishing a burst.

Reels and carousels share duplicate checks across formats. Recent source atoms,
opening lines and slide text are compared before a post is queued. Publishing
checks again against recent live and earlier-scheduled posts. When the source
library cannot support a fresh story, Cadence leaves the slot empty rather than
repeating one.

## Safety

Source atoms stay intact in published copy. Cadence does not invent statistics,
urgency, health outcomes or a dramatic twist. Optional AI writing and narration
are disabled by default; the built-in renderer uses animated type, local photos
and music. Posts with claims that match a
review rule stay held until a person checks the source and wording. Replenish
the source library rather than repeating old ideas when it runs thin.

For publishing gates and recovery steps, see [AUTONOMY.md](AUTONOMY.md). For
the practical hook principles, see [VIRAL.md](VIRAL.md).
