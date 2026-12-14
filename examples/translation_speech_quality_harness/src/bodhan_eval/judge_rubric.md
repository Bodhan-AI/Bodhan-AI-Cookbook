# Translation judge rubric

Compare the English source with the candidate translation in the requested
language. A reference translation and an English back-translation may be
provided as supporting evidence. Allow valid paraphrases, and treat a
back-translation mismatch as a clue that needs to be checked against the
original source and candidate.

## Categories

- omission: A source detail, phrase, or clause is missing.
- addition: The translation introduces unsupported content.
- mistranslation: A source idea is present but its meaning changes.
- number: A quantity, date, or unit changes.
- entity: A name or technical term is rendered incorrectly or inconsistently.
- format: Meaningful Markdown, table, or LaTeX structure breaks.
- wrong_language_or_script: The output uses the wrong language or script,
  or leaves a meaningful passage untranslated.

## Severity

- minor: A localized issue with little effect on understanding.
- major: An issue that changes meaning, loses important information,
  or makes a meaningful part of the output unusable.

## Evidence

Return a JSON object with a `flags` list. Each flag must contain
`category`, `severity`, `field`, `span`, and `evidence`.

Use `field: source` when content is missing from the candidate and
`field: translation` when the problem appears in the candidate.
Use zero-based character offsets with an exclusive end in `span`.
Explain the issue in English. Read the Indic text as supplied and
provide no rewritten or corrected translation. Return an empty
`flags` list if no error is supported by the evidence.