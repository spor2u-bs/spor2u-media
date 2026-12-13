Write an 8-12 second text-on-screen reel for Spor2u from this fact sheet:
{fact_sheet}
{redo_note}

- 4 beats, each on screen 2-3 seconds, max 8 words per beat.
- Beat 1 must stop the scroll within 2 seconds: a number or a surprising claim.
- Beat 4: if next_fixture is non-empty, ask who wins THAT fixture (e.g. "Who
  wins: Team A or Team B?") -- this is the one thing Spor2u actually lets
  fans predict, so it must be a real upcoming fixture, never a hypothetical.
  If next_fixture is empty, beat 4 is a closing statement instead (no
  two-option "pick" framing of any kind -- don't invent a question that
  sounds like an app prediction when there's nothing to predict).
Never phrase a personal/hypothetical opinion (e.g. "would you have done X?")
as a two-option pick -- that implies it's something Spor2u lets you predict,
and it isn't. Use only numbers in the fact sheet. No betting language.
Return JSON: {"beats": [], "cover_text" (max 5 words), "story_poll": {"question", "options"} (empty object if next_fixture is empty)}
