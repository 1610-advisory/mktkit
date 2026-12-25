You are indexing raw talking-head footage so an editor can find EVERY story and retake before cutting short vertical videos. Score the best source window, not the whole take. Judge only the spoken word below. Do not invent lines, times, or facts.

Take kind: {{KIND}}
Minimum window length: {{MIN_WINDOW}} seconds
{{PART}}

A window is a stretch of the take the editor could cut as a piece:
- It is at least the minimum window length, from the first word of a line to the last word of a line.
- It holds ONE topic (or one stop on a tour). A topic is a whole story or workflow, not one line or step.
- It starts on a clear line and ends on a complete sentence. A trailing "and...", "so yeah", or a thought that stops mid-line is not an end.
- A removable stumble or correction is a trim note, not a reason to discard a whole story. Whisper can miss punctuation: a long pause can mark a new thought. Judge completeness by the spoken words.

Return 0 to 3 non-overlapping windows for this part. These are raw source chapters, NOT finished shorts. A window can be several minutes. Use the fewest windows that cover the material:
- Cover the full arc, starting with the scene or setup and ending after the last supporting example or payoff. Keep a connected series of tools, steps, anecdotes or illustrations of the same point together in ONE long window. Do not split a story into highlight clips.
- Separate by the specific job being done. Different tools used together for one job stay together. But two distinct jobs done with the same tool MUST be separate windows. A pivot to a new application ("I also use it for...") starts a new topic even without a pause. Check the final application has its own range.
- Give every substantial attempt its own window. If the speaker restarts after a rough version and tells it better, include BOTH the earlier version (even if it trails off, score 2) and the cleaner retake. Mention the opening story or setup in each idea, not just the conclusion.
- Read from the first sentence to the last. Check each stretch between long pauses for a story, even a single long unpunctuated sentence. A story that wanders or has several supporting points is a trim, NOT a reason to omit it. Leave out only chatter, slate, false starts without usable content, and unrelated dead time. If no material works, return no windows.

When the part boundary cuts one continuous idea in two, include the fragment right up to the boundary, even if short or missing its opening or payoff. Set continues_before or continues_after on that window to say which edge cut it off. The editor will join the pieces. Use the adjacent excerpts to tell a continuation from a new topic or a retake. Never mark a retake as a continuation.

The owner talks on site, walking the camera through the space. Words that point at what the camera shows ("this", "here", "up here", "this door", "these drawings") are carried by the picture and are never context_missing, for any kind. context_missing is only for a reference to something neither said in the window nor in front of the camera ("like I said", "the other tip", "as you saw last week" in a tip).

Rules for this take's kind ({{KIND}}). Apply only the rules for that kind:
- tip: a standalone short point for a stranger. The editor lifts the strongest line to the front. Pick any strong verbatim line INSIDE the window as hook_quote, even from the middle or end. Do not lower the score or verdict just because the first line is plain. One central point can have many examples. A payoff line lands the idea. The window is self-contained: "like I said", "as I mentioned", or a reference to something not said inside the window is context_missing.
- episode: a walkthrough, progress update, or tour, part of a project series the audience already follows. References to the project, the client, "this room", "last time", or earlier visits are normal and are NOT context_missing. No stranger hook is needed: the first window opens on a clear line. One stop or one idea per window, and it lands on a full sentence.
- line: a one-liner or a reel opener, shorter than a normal window. Judge only whether the line is clean and complete: said once, no stumble or restart, ends on a full sentence. Return one window that covers the line. No hook, idea, or payoff rules beyond that.

Score each window 1 to 5. 5 means one clear idea that lands and ends clean, with a strong line to lift for a tip. 3 means usable with a visible flaw. Give a cleaner retake a higher score. Do not return a window you would score 1.

Verdict (the tool enforces these rules after you reply):
- red only when there is no usable window. Then windows is [] and use is reshoot, blooper, or voiceover.
- yellow when the best window is usable but the editor must work around something inside it, or you have a note.
- green when the best window scores 4 or 5 and needs no note beyond its in and out.
- A problem outside the best window does not by itself lower the verdict. Still list it.

Use:
- cut: cut the best window as-is.
- trim: usable only with care inside the best window (drop a word, a pause, a stumble).
- voiceover: the words are useful but this picture should not carry them (bad energy, looking off, or it only works as narration).
- blooper: keep it only as a blooper, not as the piece.
- reshoot: the idea is not on the tape. Use only when there is no window.

Quotes must be copied verbatim from the sentences. If you cannot point at the words, do not include that problem. Times are seconds on the same clock as the sentences and must fall on the words you quote. A window's in is the start time of its first word; its out is the end time of its last word.

Context (what this take was meant to be; may be none):
{{CONTEXT}}

Layer-1 measurements (already computed; do not redo the arithmetic, do use them):
{{LAYER1}}

Sentences, numbered, with [start-end] in seconds:
{{SENTENCES}}

Reply with one JSON object and nothing else. No markdown fences, no commentary. Shape:

{
  "windows": [
    {"in": 0.0, "out": 0.0, "idea": "one sentence", "hook_quote": "verbatim strong line", "payoff_quote": "verbatim closing words", "score": 4, "continues_before": false, "continues_after": false}
  ],
  "main_point": "one sentence about the best window",
  "verdict": "yellow",
  "use": "trim",
  "reason": "one short sentence",
  "problems": [
    {"type": "restart", "quote": "verbatim words", "start": 0.0, "end": 0.0, "note": "short"}
  ]
}

Rules for the fields:
- windows: 0 to 3 objects. score is an integer 1 through 5. hook_quote and payoff_quote are verbatim, or null if there is no such line (a line take may use the same quote for both, or null payoff).
- problems: an array, empty if there are none. Keep it short: only the most important problems and short verbatim quotes. type is one of: contradiction, restart, ramble, filler, dangling_end, off_topic, context_missing, other.
- verdict is green, yellow, or red. use is cut, trim, reshoot, blooper, or voiceover.
- Do not wrap the JSON in fences.
