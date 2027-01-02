# Changelog

Plain-language history of the 1610 Marketing Toolkit. Newest first.

## 2027-01-02
- seo-kit: the directory, competitor, audit and AI visibility guides now link their study figures and platform rules to a source, with a date where the page shows one. Study figures with no source are gone, and advice from experience is labelled as such. Product Hunt and G2 rules are brought up to date.

## 2026-12-28
- Carousel slides and film boards: numbers in serif type now have an even height by default, so a figure such as $250K is easy to read.

## 2026-12-25
- seo-kit: a website fix can now be checked on set days after it goes live (for search results: 2, 4 and 8 weeks). The weekly check measures it on those days and keeps it open until the last one, because search results need weeks to move.
- Reel bench report: wide tables now scroll inside their own box and the contact sheet fits the screen, so the page no longer scrolls sideways.
- mkt-kit: if your machine has a marketing reference library, the assistant now writes its own draft first and uses the library after that to find what is false, unsafe or missing. In one small blind test this beat a draft made without the library.
- mkt-kit: before it opens that library, the assistant now checks its own draft first, then reads only the few notes for the job.

## 2026-12-24
- One command now makes the next version of a reel from the answers on the review page (`reel.py round`). It takes out the dropped cuts by itself, puts each note on the cut it is about, gives an editor only what is asked, checks that every request was done or has a reason, builds, and sends the new version. The page marks what is new or changed. Cuts you left alone keep the same frames and the same color.
- A change to a reel is faster on the ffmpeg route: only the changed pieces are drawn again, and the finished file is not encoded a second and third time.
- Fewer cuts need a hand exception. An edge between two words may now sit in a clear dip of the sound, so room noise no longer stops the build. When two cuts of one take meet in the same breath, the take now runs on instead of stopping the build, and a picture keeps covering the same words when the cuts under it move. On fourteen real cut plans the number of hand exceptions went from 89 to 8.
- Captions no longer lose a word at the start or end of a cut, or when the hook plays again later. A long cover title wraps instead of running out of the frame.
- Two reels can be drawn at the same time: they take turns piece by piece, so a small change does not wait for a full reel.
- The take check now finds each topic in a long recording, groups the retakes of the same topic, and names the best one (`topics.json`). The edit starts from that window.
- DaVinci Resolve is marked "not ready" for work without a person. A Resolve build stops with a message until one build with a person at the screen has worked. Use the ffmpeg route.

## 2026-12-23
- One edit plan for reels. The same plan now builds in DaVinci Resolve or with ffmpeg: same cuts, framing, corner box, color, captions and checks. You no longer need Resolve open to finish a talking reel, and moving a piece from one to the other needs no rework.
- Cut-by-cut review. Each build writes a list of its cuts. On a review page that takes it, you tap keep, change or drop for each cut; the dropped cuts leave the plan and the rest closes up, with no retyping.
- `reel.py doctor` says in a second if Resolve is ready, and what to fix. A build no longer does minutes of work before it finds that Resolve is closed.
- The cover check no longer fails a good cover. It now looks for the cover's own letters in the picture, not for contrast.
- A photo can be a cutaway: name the image in the plan and the build makes a slow push from it. The B-roll search can also use a cataloged picture library, and takes only pictures that anyone may use.
- Reels can show the speaker in a corner box over a screen recording, and can be delivered in 4K. New edit rules: a dark pad behind text on busy footage, no one-frame flashes, show the screen, one idea per short.
- Reference reels can now be edit plans, compared with the approved render for picture and color.

## 2026-12-21
- seo-kit: each business can keep its own Search Console sign-in. Set `SEO_GSC_TOKEN` to a token path for that business.
- seo-kit: the Search Console script no longer opens a browser sign-in in a scheduled run. It opens one only in a person's terminal.
- The weekly SEO and AI answer checks can each open up to two fix PRs and track which fixes worked. A monthly review tests playbook changes before it opens a PR.

## 2026-12-16
- Added an edit agent. Give it content notes and footage, and it returns finished vertical cuts. One agent cuts, a different one checks, and a third looks at the cut with no background to see if it makes sense. It stops after two rounds, sends good cuts to your review page if you have one, and never posts anything.

## 2026-12-15
- Reels no longer lose the ends of words. When two words run together at a cut, the build now finds the real gap between them instead of trusting the transcript's timing. Every finished reel is also transcribed again, and the check fails if the first or last word of any clip is missing. The cut check also no longer skips back over a whole word to find silence, and cuts stay on the same frame when a reel is rebuilt. Captions leave out a word that is mostly after the cut.
- A color grade set by hand on a shot is now applied. Before, some styles dropped it without a warning.

## 2026-12-09
- ads-kit: the daily review now counts qualified leads from the CRM. It uses the CRM stage named in the config (`conversions.qualified_crm_stage`): a lead that reached that stage or a later one counts as qualified on its lead day. When the owner has turned on send-back, the review also sends each qualified and won lead (with its click ids, and the sale amount for a won lead) to the marketing data tool. The tool can then report it to Google and Meta. These per-lead rows are never counted twice.

## 2026-12-04
- ads-kit capture script: tracking values now stay under the CRM's limits, so a lead with a very long ad tag is no longer refused. Long UTM tags are cut to 200 characters; a click id that is too long is left out (a cut id matches nothing).

## 2026-11-30
- ads-kit 0.3: ads for homes, jobs or credit now follow the ad platforms' special-category rules. Setup asks a person which category the business is in (housing, employment, credit or none) and where the ads run. Campaign builds keep audiences inside the rules (no age, gender or ZIP targeting, a wide enough radius, no lookalikes, the category declared on the Meta campaign). Reviews flag a live campaign that breaks them, and the tracking check reports the category state. The marketing data tool also refuses a new ad or a restart that breaks the rules. The exact scope of "housing" (home insurance, mortgage, home improvement) is not confirmed yet, so when unsure the kit asks.

## 2026-11-26
- ads-kit 0.2: the paid-ads engineer now reads and writes the mktdata tool by its named requests (spend, funnel, outcomes, creatives, the change queue) when a business has it, and keeps working from files when it does not. It still only proposes money changes; a person approves them on the mktdata screen.
- ads-kit: the daily review now checks which outcome source mktdata counts (CSV by default, or the CRM, or Notion) and tells you when CRM counts will not show until the owner switches it.

## 2026-11-25
- ads-kit: the daily ads review now copies CRM sales results (leads, qualified, won) into mktdata first, so the screens and reports show the same numbers.
- Added a paid-ads engineer (the new ads-kit plugin). It maps how leads reach you, proves ad clicks are saved on your forms, builds Google and Meta campaigns, judges ads by qualified leads from your own records, and proposes every money change for you or your set limit to approve.

## 2026-11-21
- Fixed the footage catalog listing macOS "._" helper files (made when a Mac writes to an exFAT drive) as B-roll, edited photos or art. The footage index now skips them.

## 2026-11-10
- Fixed reel captions ending a line or a card on a small word ("out of", "from the", "that I") or leaving one word alone ("person."). Caption breaks now go at sentence ends, commas and pauses, and the two lines of a card are balanced.

## 2026-10-30
- Made the claude.ai design system page complete: components now work as real React parts, the business's own pages and icons can show on it, and it ends with short notes on how to use the system.

## 2026-10-28
- Made DESIGN.md the required brand file for every business. A new script checks it, turns it into one local web page any assistant can make, and builds a private claude.ai design system page from it in Claude sessions. The file stays the source; the pages are views of it.
- Headers on those pages now show the business's real logo file, not the name typed in a font, so a hand-set mark (special numerals, custom spacing) always looks right.
- Added a take check that reads each raw talking take before anyone edits it. It names the best take of each piece and the part to cut, and it flags takes to shoot again.
- Made the shoot organizer run the take check right after it names the clips, so the shoot summary lists the best takes and the reshoots.

## 2026-10-27
- Gave the toolkit its own home page on the 1610 website, with this changelog right under it.
- Added an SEO engineer (the new seo-kit plugin) that checks your website every week, ranks what to fix, and makes the fixes as a reviewable change.
- Added tracking for whether AI assistants name and cite your business, with one OpenRouter key or a key per engine.
- Added weekly site snapshots, speed tests that take the middle of three runs, and search engine pings after a change goes live.
- Added a way to share a toolkit improvement back with everyone, stripped of anything about your business, or to turn that question off for good.
- Added this changelog, also shown as a timeline with a suggestion box on the 1610 website.

## 2026-10-21
- Fixed a crash in the DaVinci Resolve color grading step that stopped reel builds.

## 2026-10-20
- Added per camera color settings and an optional house color preset for graded reels.

## 2026-10-19
- Fixed caption timing so sentence tails stay with their cue and old captions stop being reused.
- Made same-source video joins snap together cleanly instead of leaving gaps or doubled audio.

## 2026-10-11
- Made footage and photo indexing read every plugged-in drive and keep entries when one is unplugged.

## 2026-10-07
- Made talking-head cuts open on the speaker, on camera and moving.

## 2026-09-30
- Added an option to skip color grading entirely on phone footage.
- Improved post scheduling with collaborators, cover frames, and thumbnail handling.

## 2026-09-29
- Added simple reel commands plus editor and checker helpers so cutting a reel takes a few steps (version 4.2.0).
- Fixed grading so phone clips keep their natural look instead of coming out grey or neon.
- Fixed loudness and face detection, and made parallel builds queue instead of colliding.

## 2026-09-25
- Added a choice between DaVinci Resolve and a simpler editing route for reels, with help choosing.
- Added shared editing house rules and quality gates that apply to every reel.
- Made captions bigger by default and repeat the opening hook once on purpose.

## 2026-09-24
- Made the toolkit install as a ready-made plugin for Claude Code and Claude Desktop (version 4.0.0).
- Added color-graded reels in DaVinci Resolve with look previews, house captions, and punch-ins (version 4.1.0).
- Added a newsletter writing pipeline with templates and a built-in copy checker.
- Made transcription run on any machine and added a filter keeping finished videos out of the index.

## 2026-09-21
- Added the full video and content pipeline: reel cutting, quality checks, B-roll search, and blog drafting.
- Made example data generic so the public copy shares no private names, paths, or codes.

## 2026-08-28
- Made every session start by loading the business knowledge pack so advice stays on brand.

## 2026-07-29
- Moved reference detail out of the main instructions so agent tools read the full rules reliably.

## 2026-07-07
- Added automatic posting stats from your social accounts and a tidier layout for shoot folders.

## 2026-06-18
- Released the toolkit publicly: run your marketing in Claude Code with plain text files and spreadsheets.
