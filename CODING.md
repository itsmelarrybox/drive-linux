# CODING.md — convenzioni di codice

Vincanti per ogni riga di codice del repo. Valgono per AI e per umani.

## Lingua e identità

- Codice, identificatori e commenti in inglese; stringhe esposte nel log in inglese, tone asciutto.
- Ogni modulo Python ha docstring che dichiara a quale componente del design appartiene (`design.md` ①–⑤).

## Python

- Python ≥ 3.10, solo stdlib + dipendenze dichiarate in `pyproject.toml`. Nuova dipendenza runtime = discussione esplicita con l'utente prima.
- Type hints su ogni funzione pubblica; `from __future__ import annotations` in testa.
- Formattazione: 4 spazi, righe ≤ 100 colonne, nessun formatter imposto (coerenza col file che si tocca).
- **Frugalità API di primo livello (WA-3)**: nessun percorso di codice può emettere più chiamate CLI del necessario. Ogni chiamata a proton-drive-cli passa da `drivelinux.cli.invoker`; mai invocare il CLI altrove.
- Nessuna gestione credenziali nel codice (design §5).
- Costanti di default (debounce 60s, intervallo 300s) definite **in un solo punto** (`drivelinux.config`).

## Test

- Framework pytest; test in `tests/`, uno file per componente (`test_config.py`, `test_invoker.py`, ...).
- **Regola WA-3 sui test**: frugalità di primo livello anche nei test — mai test contro il CLI reale salvo prove esplicitamente raccolte; il CLI è sempre sostituito da stub. L'unica esecuzione reale è quella di fiducia del task 1.4 e i test end-to-end del blocco 3.
- Tempi accelerati: ogni sleep/tempo passa da un clock iniettabile; mai `time.sleep` nei test.
- Nessun test scrive in `~/.config` o `~/.local/state` reali: tmp_path di pytest.

## Commit

- Conventional Commits (vedi CONTRIBUTING.md).
- Nessun file di secrets, token, output CLI con contenuti utente nei commit.
