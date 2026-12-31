# Contributing

Thanks for looking. This project is small and deliberately so.

## Before you start

- Open an issue describing the change, unless it is a typo or a one-line fix.
- Run the tests: `python3 -m unittest -v test_yaqin_vl`.
- Keep the runtime dependency-free: standard library and SQLite only. A pull
  request that adds a runtime dependency will be declined.

## Rules that matter

1. **No personal data.** Records describe publications and sources. Do not add
   fields that identify readers, journalists or commenters.
2. **No judgements.** The layer reports provenance and corrections. Do not add
   a "true/false" verdict, a score that implies truth, or a ranking of outlets
   by quality.
3. **No scraping code.** Items are registered through the API by an operator or
   a publisher. Crawlers are out of scope.
4. **Arabic first.** Any matching or normalization change must come with tests
   covering Arabic orthography variants.
5. **Public by default.** Anything the API returns is public. Do not add an
   endpoint that requires a commercial contract.

## Licence

By contributing you agree that your contribution is licensed under the MIT
licence in `LICENSE`.
