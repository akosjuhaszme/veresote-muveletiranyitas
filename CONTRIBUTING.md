# Közreműködés

Köszönjük, hogy segítenél! Az alkalmazást élesben, valódi keresési bevetéseken használják, ezért a
biztonság és az adatvédelem minden más szempont előtt áll.

## Hibajelentés, javaslat

- Hibát és fejlesztési ötletet GitHub-issue-ban jelezz. Írd le a verziót, a böngészőt/eszközt, a lépéseket
  és a várt, illetve a tapasztalt viselkedést.
- **Biztonsági hibát ne issue-ban jelents**, hanem a [SECURITY.md](SECURITY.md) szerint, privátban.
- **Soha ne tegyél issue-ba vagy pull requestbe** jelszót, API-kulcsot, tokent, `.env`-tartalmat, valós
  bevetés nevét, keresők nevét, helyadatot, nyomvonalat, rádiófelvételt vagy olyan képernyőképet, amelyen
  ezek látszanak. Hibakereséshez a mock módot használd (`docker compose -f docker-compose.mock.yml up`),
  az kitalált adatokkal dolgozik.

## Fejlesztés

1. Forkold a repót, és külön ágon dolgozz.
2. Telepítsd a fejlesztői függőségeket, és futtasd a teszteket:
   ```bash
   pip install -r requirements-dev.txt
   pytest
   ```
   A böngészőtesztek külön futnak: `pytest -m browser` (lásd README, *Böngészőtesztek*).
3. Új funkcióhoz vagy hibajavításhoz írj tesztet. Valós adat helyett kitalált neveket és koordinátákat
   használj; titok (még tesztben is) ne kerüljön a kódba.
4. A felület nyelve magyar; az új szövegek is legyenek magyarul. A kód és a megjegyzések nyelve
   követheti a környező kódot.
5. A pull request leírásában röviden írd le, mit és miért változtattál, és hogyan tesztelted.

## Licenc

A projekt az [AGPL-3.0](LICENSE) licenc alatt érhető el. Pull request beküldésével hozzájárulsz, hogy
a változtatásod ugyanezen licenc alatt kerüljön a projektbe.

---

## Contributing (English)

The application is built for live search-and-rescue operations, so security and privacy come first.

- Report bugs and ideas as GitHub issues. Report **security issues privately** as described in
  [SECURITY.md](SECURITY.md).
- **Never post** passwords, API keys, tokens, `.env` contents, real mission names, searcher names,
  location data, tracks, radio recordings or screenshots showing any of these. Use mock mode for
  reproduction; it uses made-up data.
- Work on a branch in your fork, add tests, and run `pytest` before opening a pull request. Use made-up
  names and coordinates in tests, and keep secrets out of the code.
- The UI language is Hungarian.
- By submitting a pull request you agree that your contribution is licensed under [AGPL-3.0](LICENSE).
