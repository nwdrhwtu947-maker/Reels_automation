# Podcast to Reels · AI video automation for Hinglish creators

Turn a long podcast into a **9:16 reel with animated Roman Hinglish captions**. Review the cut on Telegram, then schedule it for Instagram Reels, YouTube Shorts and Facebook Reels.

[![Before and after — a widescreen podcast framed as a vertical reel with animated word-level captions](docs/media/wide-to-vertical.gif)](docs/media/podcast-to-reel.mp4)

**[Watch the before/after](docs/media/podcast-to-reel.mp4)**　·　[Compare 52 presets](docs/media/52-caption-presets.mp4)　·　[Set up your first reel](docs/SETUP.md#your-first-reel)

## Three demos you can watch without setup

| Video | What to look for | Length |
| --- | --- | ---: |
| [01 · Wide podcast → vertical reel](docs/media/podcast-to-reel.mp4) | Follow the crop guides from the source frame to the speaker and captions on the right. | 7.2 s |
| [02 · One line, nine caption styles](docs/media/hinglish-styles.mp4) | Compare how the same three words read with a highlight, an italic quote or a bold keyword. | 7.2 s |
| [03 · All 52 animated presets](docs/media/52-caption-presets.mp4) | Four styles play at a time. Note the number of the one you want to use. | 32.5 s |

The demos are silent. The first two use a generated studio still and sample timings to demonstrate composition and the project’s caption renderer. The third is the original V2 comparison retained for reference. The current V3 previews are below.

## Caption engine V3

[![Actual V3 renderer comparison across all 52 presets](docs/media/caption-v3-gallery.jpg)](GL-Presets.html)

[Watch a V3 sample render](docs/media/caption-v3-sample.mp4) (silent, generated studio still and simulated word timestamps).

The updated renderer explicitly registers working font files, uses sharper contrast, distinct type treatments and gentler motion. Preset IDs remain unchanged. The gallery uses an existing generated studio still and sample timings. [Open the interactive preview](GL-Presets.html) to test your own words.

## Edit from Telegram

- **Edit with chat** — send `caption sahi karo`, `caption niche`, `preset 19`, `professional editing`, `no music` or `more B-roll`.
- **Add podcast link** — send an authorized YouTube video link. The pipeline selects an excerpt for a new preview.
- **Add script** — send the words actually spoken in the selected podcast. The editor matches them to available source timestamps, and reports when no matching excerpt is available.
- **Fix captions** — re-transcribe and render the same preset with V3. Check names and Hinglish spellings before approving.

New requests are handled when the approval worker polls, normally every 15 minutes. You can run the worker manually from main. All drafts still require approval; the worker also handles any previously approved due uploads.

## How Hinglish captions work

A speaker asks **“आपका business कैसे grow होगा?”** The editor keeps the English words and writes the Hindi sounds in Roman letters. The result reads **“aapka business kaise grow hoga?”**

Faster Whisper supplies word timestamps. The [caption editor](editor_4_7.py) groups up to three words at a time and breaks at pauses or punctuation. [Roman spelling](roman_captions.py) keeps the word order intact. In a 1080 × 1920 export, the 52 V3 styles share a lower-third anchor around **74% of the frame height**.

[![Nine versions of Jaipur ka future, including Attention, Podcast, Aura Glow, Marker and Blue Card](docs/media/typography.gif)](docs/media/hinglish-styles.mp4)

**Try the same line yourself.** Download [GL-Presets.html](GL-Presets.html), open it in a browser and type up to three words. No API keys are needed for the preview.

| For this kind of edit | Try | What changes |
| --- | --- | --- |
| Business advice | **01 · Attention** | A large orange keyword lands under the setup. |
| A reflective interview | **11 · Podcast** | Italic emphasis and quotation marks slow the visual pace. |
| A quick explainer | **08 · Marker** | A yellow highlight follows the active word. |
| A punchy opening | **19 · Aura Glow** | A smaller lead-in leaves space for the bright green keyword. |

To use one look across a series, put its number in [caption_preset.txt](caption_preset.txt). Use `rotate` to cycle through the library or `random` to pick a style per render. [See all caption controls](docs/SETUP.md#change-the-caption-style).

## From podcast search to Telegram approval

1. **Find a moment.** The [finder](agent1_finder.py) checks eligible episodes for subtitles. If a track is missing, it can transcribe a short audio sample. [Gemini helps select](agent2_editor.py) a hook, the main excerpt and a suggested post caption.
2. **Build the draft.** The editor trims pauses, follows the speaker for a vertical crop, adds timed captions and renders an MP4 with FFmpeg. Check the framing when several guests share a shot.
3. **Review on your phone.** Try Podcast, Marker or Aura Glow directly on a new Telegram preview, cycle to the next style, approve a publishing slot or reject the draft.
4. **Check the result.** The [approval worker](approval_worker.py) checks the queue every 15 minutes. Confirm the outcome for each connected account in the [publishing guide](docs/SETUP.md#4-connect-the-publishing-destinations).

**Why “Daily 5”?** GitHub Actions schedules five draft attempts a day. Each run can produce one draft. Publication depends on source availability, successful rendering, approval and platform access.

## Studio editing and delivery

- **Cut to the idea.** Rank recent long-form uploads from your source channels, compare candidate hooks against transcript timestamps and time stock shots to spoken keywords.
- **Follow the speaker.** Lower-face movement helps choose a subject in interview shots. Speech-beat camera cues use eased push-ins when the selected face is safely framed. Cutaways get a restrained motion treatment.
- **Finish the edit.** Exposure-aware color adjustment runs before captions. The editor selects a sharp cover frame, fits a short headline, adds quiet transition sounds and lowers optional local music under speech.
- **Track each upload.** The worker records an intent before contacting each destination and saves the returned media ID. An ambiguous result pauses for review.

Read [studio controls and recovery](docs/SETUP.md#studio-controls) before enabling upload credentials.

## Start here

| Goal | Next step |
| --- | --- |
| Preview the animations locally | [Run the 52-preset test](docs/SETUP.md#test-all-52-presets-locally) |
| Connect your own sources and Telegram bot | [Follow the setup guide](docs/SETUP.md#your-first-reel) |
| Adjust draft and publishing times | [View the IST schedule](docs/SETUP.md#daily-schedule) |
| Diagnose missing transcripts or failed uploads | [Troubleshoot a run](docs/SETUP.md#troubleshooting) |

> **Before you run it** — Use footage, cutaways and music you have permission to publish. This workflow stores draft media in GitHub Releases and saves queue data in Git. In a public repository, drafts can be visible before Telegram approval. Keep credentials in Actions secrets and private client footage out of public releases.

---

Built by **Narendra Kumawat** · **GL Media House**, Jaipur

